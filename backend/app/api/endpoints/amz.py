"""
Amazon 商品只读数据接口。

V2 先复用 V1 已采集到的本地商品快照 ``backend/data/amz_catalog.db``，
用于推荐页和探索页，不参与 MP 原有媒体业务数据。
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Literal, Optional
from urllib.parse import urlparse

import httpx
from fastapi import Depends, HTTPException, Query
from starlette.responses import Response

from app.adapters.web.security.access import verify_token
from app.api.response import ResponseAPIRouter
from app.application.amz.enrich import queue_library_asin
from app.application.amz.recommend import fetch_board
from app.runtime.settings import get_runtime_setting
from app.schemas.token import TokenPayload

router = ResponseAPIRouter()
logger = logging.getLogger(__name__)


def _config_dir() -> Path:
    """配置/数据目录：以运行配置 CONFIG_PATH 为准。

    发行版由启动器注入 ``CONFIG_DIR``（exe 同级 ``data\\``），开发时退到 ``backend\\config``。
    绝不能按源码位置硬编码 ``parents[3] / "config"``：打包后的 ``runtime\\backend``
    下面没有 ``user.db``，详情接口会一律 404「本地库中未找到 ASIN」。
    """
    try:
        configured = get_runtime_setting("CONFIG_PATH")
        if configured:
            return Path(str(configured))
    except Exception:  # noqa: BLE001 - 启动早期读不到配置时退回源码目录
        pass
    return Path(__file__).resolve().parents[3] / "config"


# V1 采集快照（可选，存在才读）与 MP 主库，都在配置目录下；按调用时解析，
# 避免模块导入早于配置加载时把路径算错。
def _catalog_db_path() -> Path:
    return _config_dir() / "amz_catalog.db"


def _user_db_path() -> Path:
    return _config_dir() / "user.db"

# 商品图代理缓存：榜单页一次要拉十几张，缓存后翻页/切来源不再回源
_IMAGE_CACHE: "OrderedDict[str, tuple[bytes, str]]" = OrderedDict()
_IMAGE_CACHE_MAX = 240

# 推荐分区短缓存：四个分区各查一次索引，切页频繁时不重复打库；采集增量仍能在一分钟内看到
_HOME_CACHE: dict[tuple[int, int], tuple[float, dict[str, Any]]] = {}
_SOURCES_CACHE: dict[int, tuple[float, list[dict[str, Any]]]] = {}
# 详情页横滑三区块短缓存：同一 ASIN 反复打开/来回跳转时不重复打库
_RELATED_CACHE: dict[tuple[str, int, int], tuple[float, dict[str, Any]]] = {}
# 细分类目 -> asin 集合（137 万行关系表，一次 DISTINCT 约 130ms），按节点短缓存
_NODE_ASINS_CACHE: dict[tuple[str, int], tuple[float, list[str]]] = {}
_AMZ_VIEW_CACHE_TTL = 60.0
_NODE_ASINS_TTL = 300.0

# 结果落盘缓存：主库 900MB，进程重启后第一次读索引页要十几秒（冷 IO + 采集器长事务）。
# 首屏结果写成一个几十 KB 的 JSON 文件，重启后直接命中，再由预热线程在后台刷新。
# 不写数据库：采集器会长时间持写锁，实测建一张表要等 22 秒，缓存写入不能排在它后面。
_VIEW_CACHE_TTL_HOME = 1800.0
_VIEW_CACHE_TTL_SOURCES = 1800.0
_VIEW_CACHE_TTL_DISCOVER = 600.0
_VIEW_WARM_DELAY = 5.0
_VIEW_CACHE_LOCK = threading.Lock()
_VIEW_CACHE_MAX_ENTRIES = 64


def _view_cache_file() -> Path:
    return _user_db_path().parent / "amz_view_cache.json"


def _view_cache_load() -> dict[str, Any]:
    try:
        with _view_cache_file().open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _view_cache_store(data: dict[str, Any]) -> None:
    target = _view_cache_file()
    temp = target.with_name(target.name + ".tmp")
    try:
        with temp.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(temp, target)
    except OSError as exc:
        logger.debug("amz-view-cache 落盘失败：%s", exc)


def _cache_get(key: str, ttl: float) -> Optional[Any]:
    """读首屏缓存；文件缺失、条目过期或损坏都当没命中。"""
    with _VIEW_CACHE_LOCK:
        entry = _view_cache_load().get(key)
    if not isinstance(entry, dict):
        return None
    try:
        if time.time() - float(entry.get("built_at") or 0) > ttl:
            return None
    except (TypeError, ValueError):
        return None
    payload = entry.get("payload")
    return payload if payload is not None else None


def _cache_put(key: str, payload: Any) -> None:
    """把首屏结果写进缓存文件；超过上限按最旧淘汰。"""
    with _VIEW_CACHE_LOCK:
        data = _view_cache_load()
        data[key] = {"payload": payload, "built_at": time.time()}
        if len(data) > _VIEW_CACHE_MAX_ENTRIES:
            ordered = sorted(data, key=lambda name: float(data[name].get("built_at") or 0))
            for stale in ordered[: len(data) - _VIEW_CACHE_MAX_ENTRIES]:
                data.pop(stale, None)
        _view_cache_store(data)


def warm_views() -> None:
    """后台预热首屏，避免服务刚起来时第一次打开推荐/探索撞上冷读。

    由启动初始化在线程里调用；任何异常都吞掉，不能影响服务起来。
    """
    time.sleep(_VIEW_WARM_DELAY)
    conn = _connect_user()
    if conn is None:
        return
    try:
        site_ids = [int(row["id"]) for row in conn.execute("SELECT id FROM amz_sites")]
    except sqlite3.Error:
        conn.close()
        return
    conn.close()
    for site_id in site_ids:
        started = time.perf_counter()
        try:
            payload = _build_home(site_id, 10)
            _HOME_CACHE[_home_key(site_id, 10)] = (time.monotonic(), payload)
            _cache_put(f"home:{site_id}:10", payload)
            logger.info("amz-view-cache 预热推荐 site=%s 用时 %.0fms", site_id, (time.perf_counter() - started) * 1000)
        except Exception as exc:  # noqa: BLE001 - 预热失败不影响服务
            logger.warning("amz-view-cache 预热推荐失败 site=%s: %s", site_id, exc)
        try:
            rows = _build_sources(site_id)
            _SOURCES_CACHE[site_id] = (time.monotonic(), rows)
            _cache_put(f"sources:{site_id}", rows)
        except Exception as exc:  # noqa: BLE001
            logger.warning("amz-view-cache 预热类目失败 site=%s: %s", site_id, exc)


def _home_key(site_id: int, limit: int) -> tuple[int, int]:
    return (site_id, limit)


def _cached_home(site_id: int, limit: int) -> Optional[dict[str, Any]]:
    """返回仍在有效期内的推荐分区结果，过期则丢弃。"""
    hit = _HOME_CACHE.get(_home_key(site_id, limit))
    if hit and time.monotonic() - hit[0] < _AMZ_VIEW_CACHE_TTL:
        return hit[1]
    return None

_PRODUCT_FIELDS = """
    p.asin,
    p.title,
    p.image_url,
    p.price,
    p.rating,
    p.reviews,
    p.category_name,
    p.product_url,
    p.bsr_root,
    p.bsr_sub,
    p.bsr_root_name,
    p.bsr_sub_name,
    p.listed_days,
    p.first_seen,
    p.last_seen
"""


def _connect() -> sqlite3.Connection:
    """以只读方式打开采集快照，避免开发服务写坏 V1 数据。"""
    conn = sqlite3.connect(f"file:{_catalog_db_path().as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _row_to_product(row: sqlite3.Row) -> dict[str, Any]:
    """把数据库行收敛为前端商品卡片需要的字段。"""
    return {
        "asin": row["asin"],
        "title": row["title"] or "",
        "image_url": row["image_url"] or "",
        "price": row["price"],
        "rating": row["rating"],
        "reviews": row["reviews"],
        "category": row["category_name"] or "",
        "url": row["product_url"] or f"https://www.amazon.com/dp/{row['asin']}",
        "bsr_root": row["bsr_root"],
        "bsr_sub": row["bsr_sub"],
        "bsr_root_name": row["bsr_root_name"] or "",
        "bsr_sub_name": row["bsr_sub_name"] or "",
        "listed_days": row["listed_days"],
        "first_seen": row["first_seen"],
        "last_seen": row["last_seen"],
    }


def _connect_user(budget: float | None = None) -> Optional[sqlite3.Connection]:
    """只读打开 MP 主库；文件不存在时返回 None。

    :param budget: 单条查询的秒数上限；None 表示按原行为跑完。小库查询正常几十毫秒，
        但主库近 700MB 时首次读索引页偶尔会拖到几十秒，这条通道给详情页横滑区块兜底，
        超时抛 ``interrupted``，调用方降级为空区块而不是把请求挂住。
    """
    path = _user_db_path()
    if not path.exists():
        return None
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    if budget:
        deadline = time.monotonic() + budget
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)
    return conn


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    return str(value)


def _catalog_category_path(conn: sqlite3.Connection, node_id: str) -> list[str]:
    """沿 category_tree 向上补完整类目路径。"""
    tree = {
        row["node_id"]: (row["name"], row["parent_id"])
        for row in conn.execute("SELECT node_id, name, parent_id FROM category_tree")
    }
    names: list[str] = []
    current = node_id
    hops = 0
    while current and current in tree and hops < 8:
        name, parent_id = tree[current]
        if name:
            names.insert(0, name)
        current = parent_id
        hops += 1
    return names


def _detail_from_catalog(asin: str) -> Optional[dict[str, Any]]:
    """从 V1 采集快照读取完整商品详情（推荐/探索页的数据源）。"""
    if not _catalog_db_path().exists():
        return None
    with _connect() as conn:
        row = conn.execute("SELECT * FROM products WHERE asin = ? LIMIT 1", (asin,)).fetchone()
        if row is None:
            return None
        category_rows = conn.execute(
            """
            SELECT node_id, category_id, category_name, rank, hit_count, last_seen
            FROM product_categories
            WHERE asin = ? AND is_direct = 1
            ORDER BY rank ASC
            """,
            (asin,),
        ).fetchall()
        categories = []
        for item in category_rows:
            path = _catalog_category_path(conn, item["node_id"])
            categories.append(
                {
                    "node_id": item["node_id"],
                    "category_id": item["category_id"],
                    "name": item["category_name"] or (path[-1] if path else ""),
                    "path_names": path,
                    "rank": item["rank"],
                    "hit_count": item["hit_count"],
                    "last_seen": _iso(item["last_seen"]),
                }
            )
        category_name = row["category_name"] or ""
        if category_name.strip().lower() in ("", "new releases") and categories:
            category_name = categories[0]["name"]
        return {
            "asin": row["asin"],
            "title": row["title"] or "",
            "brand": row["brand"] or "",
            "image_url": row["image_url"] or "",
            "product_url": row["product_url"] or f"https://www.amazon.com/dp/{row['asin']}",
            "category_name": category_name,
            "rank": row["rank"],
            "price": row["price"],
            "list_price": row["list_price"],
            "rating": row["rating"],
            "reviews": row["reviews"],
            "sales_30d": row["sales_30d"],
            "sales_30d_child": row["sales_30d_child"],
            "revenue_30d": row["revenue_30d"],
            "fba_fee": row["fba_fee"],
            "bsr": row["bsr"],
            "bsr_root": row["bsr_root"],
            "bsr_root_name": row["bsr_root_name"] or "",
            "bsr_sub": row["bsr_sub"],
            "bsr_sub_name": row["bsr_sub_name"] or "",
            "listed_days": row["listed_days"],
            "street_date": row["street_date"] or "",
            "date_first_available": row["date_first_available"] or "",
            "seller": row["seller"] or "",
            "merchant": row["merchant"] or "",
            "stock": row["stock"],
            "availability": row["availability"] or "",
            "variants": row["variants"],
            "package_length_in": row["package_length_in"],
            "package_width_in": row["package_width_in"],
            "package_height_in": row["package_height_in"],
            "package_weight_lb": row["package_weight_lb"],
            "first_seen": _iso(row["first_seen"]),
            "last_seen": _iso(row["last_seen"]),
            "categories": categories,
            "source": "v1-catalog",
        }


def _user_category_path(
    by_node: dict[str, sqlite3.Row], node_id: str
) -> list[str]:
    names: list[str] = []
    current = node_id
    hops = 0
    while current and current in by_node and hops < 8:
        row = by_node[current]
        if row["name"]:
            names.insert(0, row["name"])
        current = row["parent_node_id"]
        hops += 1
    return names


def _detail_from_user(asin: str, site_id: int | None = None) -> Optional[dict[str, Any]]:
    """MP 主库兜底：新采集入库但还没进 V1 快照的商品。"""
    conn = _connect_user()
    if conn is None:
        return None
    with conn:
        if site_id:
            row = conn.execute(
                "SELECT * FROM amz_products WHERE asin = ? AND site_id = ? "
                "ORDER BY last_seen DESC LIMIT 1",
                (asin, site_id),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM amz_products WHERE asin = ? ORDER BY last_seen DESC LIMIT 1",
                (asin,),
            ).fetchone()
        if row is None:
            return None
        tree_rows = conn.execute(
            "SELECT node_id, name, parent_node_id FROM amz_categories WHERE site_id = ?",
            (row["site_id"],),
        ).fetchall()
        by_node = {item["node_id"]: item for item in tree_rows}
        category_rows = conn.execute(
            """
            SELECT node_id, category_name, level, rank, last_seen
            FROM amz_product_categories
            WHERE site_id = ? AND asin = ? AND is_direct = 1
            ORDER BY rank ASC
            """,
            (row["site_id"], asin),
        ).fetchall()
        categories = []
        for item in category_rows:
            path = _user_category_path(by_node, item["node_id"])
            categories.append(
                {
                    "node_id": item["node_id"],
                    "category_id": item["node_id"],
                    "name": item["category_name"] or (path[-1] if path else ""),
                    "path_names": path,
                    "rank": item["rank"],
                    "hit_count": 1,
                    "last_seen": _iso(item["last_seen"]),
                }
            )
        return {
            "asin": row["asin"],
            "title": row["title"] or "",
            "brand": row["brand"] or "",
            "image_url": row["image_url"] or "",
            "product_url": row["product_url"] or f"https://www.amazon.com/dp/{asin}",
            "category_name": row["category_name"] or (categories[0]["name"] if categories else ""),
            "rank": row["rank"],
            "price": row["price"],
            "rating": row["rating"],
            "reviews": row["reviews"],
            "sales_30d": row["sales_30d"],
            "stock": row["stock"],
            "availability": row["availability"] or "",
            "bsr_root": row["bsr_root"],
            "bsr_root_name": row["bsr_root_name"] or "",
            "bsr_sub": row["bsr_sub"],
            "bsr_sub_name": row["bsr_sub_name"] or "",
            "listed_days": row["listed_days"],
            "first_seen": _iso(row["first_seen"]),
            "last_seen": _iso(row["last_seen"]),
            "categories": categories,
            "source": "mp-user",
        }


def _detail_extra(asin: str, site_id: int | None = None) -> dict[str, Any]:
    """读取 v2 商品详情表：A+、五点、描述、评论与队列状态。

    V1 快照没有这些字段；推荐/自选库点击时用这里合并，避免前端看到详情页
    只有榜单浅字段。同一 ASIN 可能同时存在多个站点（如 US / CA 价格不同），
    传入 ``site_id`` 时只取该站点的那一条。
    """
    conn = _connect_user()
    if conn is None:
        return {}
    with conn:
        try:
            if site_id:
                row = conn.execute(
                    """
                    SELECT * FROM amz_product_details
                    WHERE asin = ? AND site_id = ?
                    ORDER BY fetched_at DESC, id DESC
                    LIMIT 1
                    """,
                    (asin, site_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM amz_product_details
                    WHERE asin = ?
                    ORDER BY fetched_at DESC, id DESC
                    LIMIT 1
                    """,
                    (asin,),
                ).fetchone()
        except sqlite3.OperationalError:
            return {}
    if row is None:
        return {}

    def load(value: Any, fallback: Any) -> Any:
        try:
            return json.loads(value) if value else fallback
        except (TypeError, ValueError):
            return fallback

    return {
        "asin": row["asin"],
        "title": row["title"] or "",
        "brand": row["brand"] or "",
        "image_url": row["image_url"] or "",
        "product_url": row["product_url"] or f"https://www.amazon.com/dp/{asin}",
        "price": row["price"],
        "list_price": row["list_price"],
        "rating": row["rating"],
        "reviews": row["reviews"],
        "bsr_root": row["bsr_root"],
        "bsr_root_name": row["bsr_root_name"] or "",
        "bsr_sub": row["bsr_sub"],
        "bsr_sub_name": row["bsr_sub_name"] or "",
        "category_name": row["category_name"] or "",
        "category_path": load(row["category_path_json"], []),
        "bullets": load(row["bullets_json"], []),
        "description": row["description"] or "",
        "aplus_blocks": load(row["aplus_blocks_json"], []),
        "reviews_list": load(row["reviews_json"], []),
        "reviews_status": row["reviews_status"] or "",
        "reviews_error": row["reviews_error"] or "",
        "images": load(row["images_json"], []),
        "attributes": load(row["attributes_json"], {}),
        "detail_status": row["status"] or "",
        "detail_fetched_at": _iso(row["fetched_at"]),
        "detail_error": row["last_error"] or "",
        "date_first_available": load(row["detail_json"], {}).get("date_first_available", "") if row["detail_json"] else "",
        "seller": load(row["detail_json"], {}).get("seller", "") if row["detail_json"] else "",
        "variations": load(row["detail_json"], {}).get("variations", {}) if row["detail_json"] else {},
        "variations_error": load(row["detail_json"], {}).get("variations_error", "") if row["detail_json"] else "",
    }


def _peer_stats(asin: str, site_id: int | None = None) -> dict[str, Any]:
    """同类竞品数量：同一最深层类目节点下，本地已采集的 ASIN 数。

    不额外发请求，只用已经采到的类目关系，所以是「本地样本」口径：
    ``peer_count`` 是同节点 ASIN 数（不含自己），``peer_reviews_50`` 是其中
    评论数 ≥50 的条数，用来判断这个细分类目里有多少成熟链接。
    """
    conn = _connect_user()
    if conn is None:
        return {}
    with conn:
        try:
            if site_id:
                node = conn.execute(
                    """
                    SELECT node_id, category_name, level
                    FROM amz_product_categories
                    WHERE asin = ? AND site_id = ?
                    ORDER BY level DESC, is_direct DESC
                    LIMIT 1
                    """,
                    (asin, site_id),
                ).fetchone()
            else:
                node = conn.execute(
                    """
                    SELECT node_id, category_name, level
                    FROM amz_product_categories
                    WHERE asin = ?
                    ORDER BY level DESC, is_direct DESC
                    LIMIT 1
                    """,
                    (asin,),
                ).fetchone()
            if node is None or not node["node_id"]:
                return {}
            peer_count = conn.execute(
                "SELECT COUNT(DISTINCT asin) FROM amz_product_categories WHERE node_id = ? AND asin <> ?",
                (node["node_id"], asin),
            ).fetchone()[0]
            mature = conn.execute(
                """
                SELECT COUNT(DISTINCT c.asin)
                FROM amz_product_categories c
                JOIN amz_products p ON p.asin = c.asin AND p.site_id = c.site_id
                WHERE c.node_id = ? AND c.asin <> ? AND p.reviews >= 50
                """,
                (node["node_id"], asin),
            ).fetchone()[0]
        except sqlite3.OperationalError:
            return {}
    return {
        "peer_node_id": node["node_id"],
        "peer_node_name": node["category_name"] or "",
        "peer_count": int(peer_count or 0),
        "peer_reviews_50": int(mature or 0),
    }


def _trend_points(rows: list[Any], limit: int) -> dict[str, Any]:
    points = [
        {
            "captured_at": _iso(row["captured_at"]),
            "price": row["price"],
            "list_price": row.get("list_price"),
            "prime_price": row.get("prime_price"),
            "coupon_price": row.get("coupon_price"),
            "coupon_text": row.get("coupon_text") or "",
            "rank": row["rank"],
            "bsr_root": row["bsr_root"],
            "bsr_sub": row["bsr_sub"],
            "rating": row["rating"],
            "reviews": row["reviews"],
        }
        for row in rows[-limit:]
    ]
    prices = [p["price"] for p in points if p["price"] not in (None, 0)]
    ranks = [p["rank"] for p in points if p["rank"] is not None]
    first = points[0]["captured_at"] if points else None
    last = points[-1]["captured_at"] if points else None
    window_days = None
    if first and last:
        try:
            window_days = max(1, (datetime.fromisoformat(last) - datetime.fromisoformat(first)).days + 1)
        except ValueError:
            window_days = None
    return {
        "points": points,
        "observations": len(points),
        "window_days": window_days,
        "price_min": min(prices) if prices else None,
        "price_max": max(prices) if prices else None,
        "price_avg": round(sum(prices) / len(prices), 2) if prices else None,
        "rank_best": min(ranks) if ranks else None,
    }


_PRICE_COLUMNS = ("list_price", "prime_price", "coupon_text", "coupon_price")


def _price_column_sql(conn: Any, table: str) -> str:
    """存在则取真列，不存在补 NULL，兼容未补列的老库。"""
    try:
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except Exception:
        existing = set()
    parts = []
    for column in _PRICE_COLUMNS:
        parts.append(column if column in existing else f"NULL AS {column}")
    return ", ".join(parts)


def _trend(asin: str, limit: int, range_days: int = 0) -> dict[str, Any]:
    """合并 V1 快照与 v2 详情快照，按天数区间取数并按天聚合。

    :param range_days: 0 表示全部；否则只取最近 N 天
    """
    rows: list[dict[str, Any]] = []
    since = (datetime.now() - timedelta(days=range_days)).isoformat(sep=" ") if range_days else None
    if _catalog_db_path().exists():
        with _connect() as conn:
            extra = _price_column_sql(conn, "snapshots")
            sql = f"""
                    SELECT captured_at, price, rank, bsr_root, bsr_sub, rating, reviews, {extra}
                    FROM snapshots
                    WHERE asin = ?
                    """
            params: list[Any] = [asin]
            if since:
                sql += " AND captured_at >= ? "
                params.append(since)
            sql += " ORDER BY captured_at DESC LIMIT ? "
            params.append(max(limit, 500))
            rows.extend(dict(row) for row in conn.execute(sql, tuple(params)).fetchall())
    conn = _connect_user()
    if conn is not None:
        with conn:
            try:
                extra = _price_column_sql(conn, "amz_snapshots")
                sql = f"""
                        SELECT captured_at, price, rank, bsr_root, bsr_sub, rating, reviews, {extra}
                        FROM amz_snapshots
                        WHERE asin = ?
                        """
                params = [asin]
                if since:
                    sql += " AND captured_at >= ? "
                    params.append(since)
                sql += " ORDER BY captured_at DESC LIMIT ? "
                params.append(max(limit, 500))
                rows.extend(dict(row) for row in conn.execute(sql, tuple(params)).fetchall())
            except sqlite3.OperationalError:
                pass
    if not rows:
        return _trend_points([], limit)
    rows.sort(key=lambda row: str(row.get("captured_at") or ""))
    # 按天聚合：同一天只保留最后一条，避免一天多次采集把曲线切成锯齿。
    by_day: dict[str, dict[str, Any]] = {}
    for row in rows:
        day = str(row.get("captured_at") or "")[:10]
        if not day:
            continue
        prev = by_day.get(day)
        if prev is None:
            by_day[day] = row
            continue
        merged = dict(prev)
        for field in ("price", "rank", "bsr_root", "bsr_sub"):
            if merged.get(field) in (None, 0) and row.get(field) not in (None, 0):
                merged[field] = row[field]
        if row.get("rating") is not None:
            merged["rating"] = row["rating"]
        if row.get("reviews") is not None:
            merged["reviews"] = row["reviews"]
        merged["captured_at"] = row.get("captured_at")
        by_day[day] = merged
    rows = [by_day[key] for key in sorted(by_day)]
    # 同一天同一来源可能重复；按时间和价格/指标组合去重，保留最新一条。
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, Any, Any, Any, Any]] = set()
    for row in rows:
        key = (
            str(row.get("captured_at") or "")[:19],
            row.get("price"),
            row.get("rank"),
            row.get("bsr_root"),
            row.get("bsr_sub"),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return _trend_points(deduped, limit)


def _query_products(
    conn: sqlite3.Connection,
    where: str = "",
    order_by: str = "p.reviews DESC",
    limit: int = 20,
    offset: int = 0,
    category: Optional[str] = None,
    site_id: Optional[int] = None,
    tables: tuple[str, str] = ("amz_products", "amz_product_categories"),
    dedupe: bool = True,
    require_image: bool = True,
) -> list[dict[str, Any]]:
    """按可选大类筛选商品；同一 ASIN 可能在多个子类目出现，这里去重。

    默认读 MP 主库的 amz_products（采集实时写入）；V1 快照库字段同名，
    需要时把 tables 传成 ("products", "product_categories") 即可复用。
    amz_products 对 (site_id, asin) 唯一，未关联类目时可以关掉 dedupe，
    否则 GROUP BY 会退化成全表扫描 + 临时 B 树排序（实测 19 万行要 100 秒以上）。

    ``require_image=False`` 时不把 image_url/title 写进 WHERE：这两个条件没有索引，
    会让 28 万行商品表的排序退化成全表扫描（首页四个分区合计 40 秒以上）。
    """
    products_table, categories_table = tables
    clauses: list[str] = []
    if require_image:
        clauses.extend(["p.image_url IS NOT NULL", "p.image_url <> ''", "p.title IS NOT NULL"])
    if where:
        clauses.append(where)
    if site_id is not None:
        clauses.append("p.site_id = ?")
    join = ""
    if category:
        join = (
            f"JOIN {categories_table} pc ON pc.asin = p.asin "
            "AND pc.level = 0 AND pc.category_name = ?"
        )
        if site_id is not None:
            join += " AND pc.site_id = p.site_id"
    group_by = "GROUP BY p.asin" if dedupe else ""
    sql = f"""
        SELECT {_PRODUCT_FIELDS}
        FROM {products_table} p
        {join}
        WHERE {' AND '.join(clauses)}
        {group_by}
        ORDER BY {order_by}
        LIMIT ? OFFSET ?
    """
    # 参数顺序必须严格跟随 SQL 中占位符出现顺序：join → where → limit/offset
    params: list[Any] = []
    if category:
        params.append(category)
    if site_id is not None:
        params.append(site_id)
    params.extend([limit, offset])
    return [_row_to_product(row) for row in conn.execute(sql, params)]


@router.get("/home", summary="Amazon 首页推荐分区")
def home(
    site_id: int = Query(default=1, ge=1),
    _: TokenPayload = Depends(verify_token),
    limit: int = Query(default=10, ge=1, le=30),
) -> Any:
    """按热销、高分、性价比和上新四个维度返回商品推荐。"""
    cached = _cached_home(site_id, limit)
    if cached is not None:
        return cached
    # 进程重启后内存缓存是空的，先读上次落库的结果，避免首屏撞上冷读
    persisted = _cache_get(f"home:{site_id}:{limit}", _VIEW_CACHE_TTL_HOME)
    if persisted:
        _HOME_CACHE[_home_key(site_id, limit)] = (time.monotonic(), persisted)
        return persisted
    payload = _build_home(site_id, limit)
    _HOME_CACHE[_home_key(site_id, limit)] = (time.monotonic(), payload)
    _cache_put(f"home:{site_id}:{limit}", payload)
    return payload


def _build_home(site_id: int, limit: int) -> dict[str, Any]:
    """实时计算四个推荐分区（无缓存路径，供接口与启动预热共用）。"""
    conn = _connect_user()
    if conn is None:
        raise HTTPException(status_code=503, detail="商品库尚未初始化")
    # amz_products 对 (site_id, asin) 唯一，四个分区都不关联类目表，直接关掉 GROUP BY 走索引
    with conn:
        sections = [
            {
                "key": "bestsellers",
                "title": "热销推荐",
                "subtitle": "按评价数量排序的真实采集商品",
                "products": _query_products(
                    conn, "p.reviews > 0", "p.reviews DESC", limit, site_id=site_id, dedupe=False, require_image=False
                ),
            },
            {
                "key": "top-rated",
                "title": "高分好物",
                "subtitle": "评分 4.3 星以上，优先展示高评价商品",
                "products": _query_products(
                    conn,
                    "p.rating >= 4.3 AND p.reviews > 0",
                    "p.rating DESC, p.reviews DESC",
                    limit,
                    site_id=site_id,
                    dedupe=False,
                    require_image=False,
                ),
            },
            {
                "key": "value",
                "title": "高性价比",
                "subtitle": "20 美元以下的高分商品",
                "products": _query_products(
                    conn,
                    "p.price > 0 AND p.price <= 20 AND p.rating >= 4.0",
                    "p.rating DESC, p.reviews DESC",
                    limit,
                    site_id=site_id,
                    dedupe=False,
                    require_image=False,
                ),
            },
            {
                "key": "new",
                "title": "潜力新品",
                "subtitle": "最近入库、评价正在积累的商品",
                # listed_days 只有详情页能拿到，列表采集几乎全为 NULL；
                # 按它过滤会让这个分区永远是空的，还逼着 SQLite 扫 34 万行。
                # 改用 first_seen（首次入库时间）倒序，走 (site_id, first_seen) 索引。
                "products": _query_products(
                    conn,
                    "p.first_seen IS NOT NULL",
                    "p.first_seen DESC",
                    limit,
                    site_id=site_id,
                    dedupe=False,
                    require_image=False,
                ),
            },
        ]
        # COUNT(DISTINCT asin) 在 19 万行上要 100 秒以上，这里依赖唯一约束直接用 COUNT(*)；
        # image_url 过滤没有索引，会把 28 万行的统计拖到 170ms 以上，前端已按图缺失兜底。
        total = conn.execute(
            "SELECT COUNT(*) FROM amz_products WHERE site_id = ?",
            (site_id,),
        ).fetchone()[0]
    payload = {"sections": sections, "source": "amz-products", "site_id": site_id, "total": total}
    return payload


@router.get("/recommend/board", summary="Amazon 榜单推荐（Best Sellers / New Releases）")
async def recommend_board(
    board: Literal["bestsellers", "new-releases"] = Query(default="bestsellers"),
    site_id: Optional[int] = Query(default=None),
    limit: int = Query(default=10, ge=1, le=30),
    _: TokenPayload = Depends(verify_token),
) -> Any:
    """直接读取亚马逊美国站榜单页，按榜单返回前 N 个商品。"""
    try:
        return await fetch_board(board, site_id, limit)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"榜单抓取失败：{error}") from error


@router.get("/discover/sources", summary="Amazon 探索大类")
def discover_sources(
    site_id: int = Query(default=1, ge=1),
    _: TokenPayload = Depends(verify_token),
) -> Any:
    """返回已采集商品的一级大类及商品数量（实时读采集库）。"""
    cached = _cached_sources(site_id)
    if cached is not None:
        return cached
    persisted = _cache_get(f"sources:{site_id}", _VIEW_CACHE_TTL_SOURCES)
    if persisted:
        _SOURCES_CACHE[site_id] = (time.monotonic(), persisted)
        return persisted
    payload = _build_sources(site_id)
    _SOURCES_CACHE[site_id] = (time.monotonic(), payload)
    _cache_put(f"sources:{site_id}", payload)
    return payload


def _build_sources(site_id: int) -> list[dict[str, Any]]:
    """实时统计一级大类与商品数（无缓存路径，供接口与启动预热共用）。"""
    conn = _connect_user()
    if conn is None:
        return []
    with conn:
        # 不能 JOIN amz_products：优化器会先扫 174 万行类目关系再逐条回连商品，
        # 实测 101 秒。大类计数本身就是「该大类下有多少个 level=0 的 ASIN」，
        # 只读关系表即可，走 (site_id, level, category_name) 覆盖索引约 350ms。
        rows = conn.execute(
            """
            SELECT category_name AS name, COUNT(DISTINCT asin) AS count
            FROM amz_product_categories
            WHERE site_id = ? AND level = 0 AND category_name <> ''
            GROUP BY category_name
            ORDER BY count DESC, name ASC
            """,
            (site_id,),
        ).fetchall()
    return [{"name": row["name"], "count": row["count"]} for row in rows]


def _cached_sources(site_id: int) -> Optional[list[dict[str, Any]]]:
    """一级大类数量短缓存，同时供大类列表复用做 total。"""
    hit = _SOURCES_CACHE.get(site_id)
    if hit and time.monotonic() - hit[0] < _AMZ_VIEW_CACHE_TTL:
        return hit[1]
    return None


# 探索页排序键。listed_days 在库里几乎全为 NULL（只有详情页能拿到上架日期），
# 按它排序等于随机，改为「首次入库时间」倒序，语义是「最新采到的新品」。
_DISCOVER_ORDER: dict[str, str] = {
    "reviews": "p.reviews DESC",
    "rating": "p.rating DESC, p.reviews DESC",
    "price_asc": "p.price ASC, p.reviews DESC",
    "price_desc": "p.price DESC, p.reviews DESC",
    "newest": "p.first_seen DESC",
}

# 排序前必须排除的空值：SQLite 认为 NULL 小于任何值，DESC 时 NULL 排最前，
# ASC 时也排最前，于是每次排序都先扫一遍全表的空值行再逐行做类别判定。
# 实测 Automotive 按 newest 要 147 秒、按 price_asc 要 5.3 秒，加上非空条件后改善两个数量级。
_DISCOVER_REQUIRED: dict[str, str] = {
    "reviews": "p.reviews IS NOT NULL",
    "rating": "p.rating IS NOT NULL",
    "price_asc": "p.price IS NOT NULL AND p.price > 0",
    "price_desc": "p.price IS NOT NULL AND p.price > 0",
    "newest": "p.first_seen IS NOT NULL",
}

# 大类 -> ASIN 集合（大类动辄 9 万条，一次索引扫描约 80ms），按（大类，站点）短缓存
_CATEGORY_ASINS_CACHE: dict[tuple[str, int], tuple[float, list[str]]] = {}
_CATEGORY_ASINS_TTL = 300.0
# 类目 ASIN 集合上限：单条 SQL 的 IN 参数上限按 SQLite 默认 32766 留余量
_CATEGORY_ASINS_LIMIT = 30000
# 低于这个规模直接用 IN 点查：走 (site_id, asin) 唯一索引，几十行到几千行都是毫秒级。
# 再大就不能 IN（要么超参数上限，要么点查次数过多），改用 CTE 物化。
_DISCOVER_IN_MAX = 3000


def _category_asins(conn: sqlite3.Connection, category: str, site_id: int) -> list[str]:
    """取某大类下 level=0 的 ASIN 集合，走 (site_id, level, category_name) 索引。"""
    key = (category, site_id)
    hit = _CATEGORY_ASINS_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < _CATEGORY_ASINS_TTL:
        return hit[1]
    rows = conn.execute(
        "SELECT DISTINCT asin FROM amz_product_categories "
        "WHERE site_id = ? AND level = 0 AND category_name = ? LIMIT ?",
        (site_id, category, _CATEGORY_ASINS_LIMIT + 1),
    ).fetchall()
    asins = [row["asin"] for row in rows]
    _CATEGORY_ASINS_CACHE[key] = (time.monotonic(), asins)
    if len(_CATEGORY_ASINS_CACHE) > 128:
        _CATEGORY_ASINS_CACHE.clear()
    return asins


def _discover_page(
    conn: sqlite3.Connection,
    category: str,
    site_id: int,
    sort: str,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    """探索页单页商品，按大类规模分两条路径。

    大类动辄 9 万个 ASIN。原来的 ``JOIN 商品表 ORDER BY reviews`` 要把 9 万行整行
    （含 title / image_url 大字段）读出来做临时 B 树排序，冷缓存首次实测 33 秒。
    这里不再对大表整行排序：

    - 3000 条以内：先取 ASIN 集合（覆盖索引，约 2ms），再用 ``INDEXED BY`` 强制走
      ``(site_id, asin)`` 唯一索引点查。不强制的话 SQLite 会为了免排序去扫整条
      ``(site_id, reviews)`` 索引，低占比大类要扫十几万行才凑够 30 个（实测 70 秒）；
    - 更大的大类：用 ``MATERIALIZED`` CTE 只把排好序的 30 个 ASIN 物化出来，
      再回表取整行，避免把 9 万行宽表数据搬进临时 B 树（实测 12ms）。
    """
    order_by = _DISCOVER_ORDER.get(sort, _DISCOVER_ORDER["reviews"])
    required = _DISCOVER_REQUIRED.get(sort, _DISCOVER_REQUIRED["reviews"])
    asins = _category_asins(conn, category, site_id)
    if not asins:
        return []
    if len(asins) <= _DISCOVER_IN_MAX:
        placeholders = ",".join("?" for _ in asins)
        sql = (
            f"SELECT {_PRODUCT_FIELDS} FROM amz_products p "
            f"INDEXED BY sqlite_autoindex_amz_products_1 "
            f"WHERE p.site_id = ? AND p.asin IN ({placeholders}) AND {required} "
            f"ORDER BY {order_by} LIMIT ? OFFSET ?"
        )
        return [_row_to_product(row) for row in conn.execute(sql, (site_id, *asins, limit, offset))]
    cte_order = order_by.replace("p.", "p2.")
    cte_required = required.replace("p.", "p2.")
    sql = (
        "WITH top AS MATERIALIZED ("
        "  SELECT p2.asin FROM amz_products p2 WHERE p2.site_id = ? AND " + cte_required + " AND EXISTS ("
        "    SELECT 1 FROM amz_product_categories pc WHERE pc.site_id = p2.site_id "
        "    AND pc.asin = p2.asin AND pc.level = 0 AND pc.category_name = ?"
        "  ) ORDER BY " + cte_order + " LIMIT ? OFFSET ?"
        ") "
        f"SELECT {_PRODUCT_FIELDS} FROM top JOIN amz_products p ON p.asin = top.asin AND p.site_id = ?"
    )
    return [
        _row_to_product(row)
        for row in conn.execute(sql, (site_id, category, limit, offset, site_id))
    ]


@router.get("/products/{asin}", summary="Amazon 单品详情")
def product_detail(
    asin: str,
    site_id: int | None = Query(default=None, ge=1, description="按站点取值，缺省取最新一条"),
    _: TokenPayload = Depends(verify_token),
) -> Any:
    """单品详情：先用 V1 完整快照，再用 MP 主库兜底。

    同一 ASIN 在 US / CA 等站点价格与 BSR 完全不同，前端应带 ``site_id``，
    否则会拿到别的站点最新抓的那一条（例如美国卡片显示加元价）。
    """
    keyword = asin.strip().upper()
    detail = (_detail_from_catalog(keyword) if site_id in (None, 1) else None) or _detail_from_user(
        keyword, site_id
    )
    extra = _detail_extra(keyword, site_id)
    if detail is None and extra:
        # 商品刚加入商品库、榜单还没收录时，详情可能已由队列抓完；先返回可用详情。
        detail = {
            "asin": keyword,
            "rank": None,
            "sales_30d": None,
            "stock": None,
            "availability": "",
            "listed_days": None,
            "first_seen": None,
            "last_seen": extra.get("detail_fetched_at"),
            "categories": [],
            "source": "v2-detail",
        }
    if detail is None:
        raise HTTPException(status_code=404, detail=f"本地库中未找到 ASIN {keyword}")
    if extra:
        for key in (
            "title",
            "brand",
            "image_url",
            "product_url",
            "price",
            "list_price",
            "rating",
            "reviews",
            "bsr_root",
            "bsr_root_name",
            "bsr_sub",
            "bsr_sub_name",
            "category_name",
            "category_path",
            "bullets",
            "description",
            "aplus_blocks",
            "reviews_list",
            "reviews_status",
            "reviews_error",
            "images",
            "attributes",
            "detail_status",
            "detail_fetched_at",
            "detail_error",
            "date_first_available",
            "seller",
            "variations",
        ):
            value = extra.get(key)
            if value not in (None, "", [], {}):
                detail[key] = value
    detail.update(_peer_stats(keyword, site_id))
    return detail


@router.post("/products/{asin}/detail", summary="重新排队商品完整详情")
async def product_detail_refresh(
    asin: str,
    site_id: int = Query(default=1, ge=1),
    _: TokenPayload = Depends(verify_token),
) -> Any:
    """手动触发一次详情页采集队列，用于失败重试或立即刷新。"""
    keyword = asin.strip().upper()
    if len(keyword) != 10:
        raise HTTPException(status_code=422, detail="ASIN 必须是 10 位")
    await queue_library_asin(site_id, keyword, source="manual", force=True)
    return {"success": True, "asin": keyword, "queued": True, "message": "已进入详情采集队列"}


@router.get("/products/{asin}/related", summary="商品变体 / 同类目推荐 / 相似产品")
def product_related(
    asin: str,
    site_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=20, ge=1, le=60),
    _: TokenPayload = Depends(verify_token),
) -> Any:
    """详情页右侧/下方的三个横向区块。

    - ``variants``：详情页变体矩阵（真实采集，来自 ``detail_json.variations``）
    - ``ads``：同细分类目节点下 BSR 靠前的本地已采商品（Amazon 详情页的
      Sponsored 广告位需要解析真实页面区块，当前采集未落库，这里给同节点样本）
    - ``similar``：同节点、价格在本品 ±40% 区间的商品
    """
    keyword = asin.strip().upper()
    _t0 = time.monotonic()
    cache_key = (keyword, int(site_id or 0), int(limit))
    cached = _RELATED_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < _AMZ_VIEW_CACHE_TTL:
        return cached[1]
    conn = _connect_user(budget=15.0)
    if conn is None:
        return {"variants": {}, "ads": [], "similar": []}


    def _card(row: Any) -> dict[str, Any]:
        return {
            "asin": row["asin"],
            "title": row["title"] or "",
            "image_url": row["image_url"] or "",
            "price": row["price"],
            "rating": row["rating"],
            "reviews": row["reviews"],
            "bsr_root": row["bsr_root"],
            "bsr_sub": row["bsr_sub"],
            "url": row["product_url"] or f"https://www.amazon.com/dp/{row['asin']}",
        }

    try:
            site = site_id
            base = conn.execute(
                "SELECT site_id, price FROM amz_products WHERE asin = ? ORDER BY last_seen DESC LIMIT 1",
                (keyword,),
            ).fetchone()
            if not site:
                site = base["site_id"] if base else 1

            variants: dict[str, Any] = {}
            detail_payload: dict[str, Any] = {}
            drow = conn.execute(
                "SELECT detail_json FROM amz_product_details WHERE asin = ? AND site_id = ? "
                "ORDER BY fetched_at DESC, id DESC LIMIT 1",
                (keyword, site),
            ).fetchone()
            if drow and drow["detail_json"]:
                try:
                    detail_payload = json.loads(drow["detail_json"]) or {}
                except (TypeError, ValueError):
                    detail_payload = {}
                raw = (detail_payload or {}).get("variations") or {}
                raw_items = raw.get("items") or []
                if raw_items:
                    # 变体最多 24 条，逐条查 amz_products 会打 24 次库；一次 IN 查询取齐。
                    wanted = [str(item.get("asin") or "") for item in raw_items[:24]]
                    wanted = [value for value in dict.fromkeys(wanted) if value]
                    sub_map: dict[str, Any] = {}
                    if wanted:
                        placeholders = ",".join("?" for _ in wanted)
                        # 不能带 ORDER BY last_seen：34 万行的表上优化器会放弃 asin 点查，
                        # 改成顺着 (site_id, last_seen) 索引全站扫一遍再过滤，实测 77 秒。
                        for sub in conn.execute(
                            f"SELECT asin, title, image_url, price, product_url, last_seen FROM amz_products "
                            f"WHERE site_id = ? AND asin IN ({placeholders})",
                            (site, *wanted),
                        ).fetchall():
                            kept = sub_map.get(sub["asin"])
                            if kept is None or str(sub["last_seen"] or "") > str(kept["last_seen"] or ""):
                                sub_map[sub["asin"]] = sub
                    items: list[dict[str, Any]] = []
                    for item in raw_items[:24]:
                        sub = sub_map.get(str(item.get("asin") or ""))
                        items.append(
                            {
                                "asin": item.get("asin") or "",
                                "values": item.get("values") or [],
                                "selected": bool(item.get("selected")),
                                "title": (sub["title"] if sub else "") or "",
                                # 详情页色块自带的缩略图最准，其次本地库，最后按 ASIN 拼 Amazon 图
                                "image_url": (item.get("image") or "")
                                or ((sub["image_url"] if sub else "") or "")
                                or f"https://images-na.ssl-images-amazon.com/images/P/{item.get('asin')}.01._SCLZZZZZZZ_.jpg",
                                "price": item.get("price") if item.get("price") is not None
                                else (sub["price"] if sub else None),
                                "url": (sub["product_url"] if sub else "")
                                or f"https://www.amazon.com/dp/{item.get('asin')}",
                            }
                        )
                    variants = {
                        "dimensions": raw.get("dimensions") or [],
                        "count": len(items),
                        "items": items,
                    }

            ads: list[dict[str, Any]] = []
            similar: list[dict[str, Any]] = []
            node: Any = None

            # 详情页解析到的真实区块优先：similar 是 sims-simsContainer_feature_div_*，
            # 广告是 sims-sponsoredProducts_*（本页没有就保持本地样本并标注来源）。
            # 这一段只按 ASIN 点查，几十毫秒，放在最前面，后面本地采样超时也不影响它。
            ads_source = "local"
            similar_source = "local"
            real_sponsored = detail_payload.get("sponsored") or []
            real_similar = detail_payload.get("similar") or []
            wanted_real = [
                str(item.get("asin") or "").upper()
                for item in (list(real_sponsored) + list(real_similar))[:48]
                if item.get("asin")
            ]
            real_map: dict[str, Any] = {}
            if wanted_real:
                unique_real = list(dict.fromkeys(wanted_real))
                placeholders = ",".join("?" for _ in unique_real)
                # 同上：不带 ORDER BY，避免优化器退化成全站顺序扫。
                for row in conn.execute(
                    f"SELECT asin, title, image_url, price, rating, reviews, bsr_root, bsr_sub, "
                    f"product_url, last_seen FROM amz_products WHERE site_id = ? AND asin IN ({placeholders})",
                    (site, *unique_real),
                ).fetchall():
                    kept = real_map.get(row["asin"])
                    if kept is None or str(row["last_seen"] or "") > str(kept["last_seen"] or ""):
                        real_map[row["asin"]] = row

            def _merge_real(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
                """以 Amazon 区块的顺序和 ASIN 为准，本地库只补空字段。"""
                merged: list[dict[str, Any]] = []
                for item in items[:limit]:
                    asin_value = str(item.get("asin") or "").upper()
                    if not asin_value:
                        continue
                    row = real_map.get(asin_value)
                    merged.append(
                        {
                            "asin": asin_value,
                            "title": (row["title"] if row else "") or item.get("title") or "",
                            "image_url": item.get("image_url") or ((row["image_url"] if row else "") or ""),
                            "price": item.get("price") if item.get("price") is not None
                            else (row["price"] if row else None),
                            "rating": item.get("rating") if item.get("rating") is not None
                            else (row["rating"] if row else None),
                            "reviews": row["reviews"] if row else None,
                            "bsr_root": row["bsr_root"] if row else None,
                            "bsr_sub": row["bsr_sub"] if row else None,
                            "url": item.get("url") or ((row["product_url"] if row else "") or ""),
                            "source": "amazon",
                        }
                    )
                return merged

            if real_sponsored:
                merged_ads = _merge_real(real_sponsored)
                if merged_ads:
                    ads, ads_source = merged_ads, "amazon"
            if real_similar:
                merged_similar = _merge_real(real_similar)
                if merged_similar:
                    similar, similar_source = merged_similar, "amazon"

            # 本地同节点采样只作为真实区块缺失时的兜底。节点取 ASIN 在深层节点上
            # 可能上万行，单独兜底：超时/中断只丢这一块，不把整页打成空。
            if not ads or not similar:
                try:
                    node = conn.execute(
                        "SELECT node_id FROM amz_product_categories WHERE asin = ? AND site_id = ? "
                        "ORDER BY level DESC, is_direct DESC LIMIT 1",
                        (keyword, site),
                    ).fetchone()
                    if node and node["node_id"]:
                        # 不能把「节点 -> amz_products」写成 JOIN：SQLite 会选 (site_id) 前缀索引，
                        # 先按站点扫 28 万行商品再回连类目，单次要 80s 以上。
                        # 拆成「先取节点内 asin（走覆盖索引），再按 asin IN 点查」。
                        node_key = (str(node["node_id"]), site)
                        node_hit = _NODE_ASINS_CACHE.get(node_key)
                        if node_hit and time.monotonic() - node_hit[0] < _NODE_ASINS_TTL:
                            node_asins = node_hit[1]
                        else:
                            node_asins = [
                                row["asin"]
                                for row in conn.execute(
                                    "SELECT DISTINCT asin FROM amz_product_categories "
                                    "WHERE site_id = ? AND node_id = ? AND asin <> ? LIMIT 400",
                                    (site, node["node_id"], keyword),
                                ).fetchall()
                            ]
                            _NODE_ASINS_CACHE[node_key] = (time.monotonic(), node_asins)
                            if len(_NODE_ASINS_CACHE) > 512:
                                _NODE_ASINS_CACHE.clear()
                        pool: list[dict[str, Any]] = []
                        if node_asins:
                            placeholders = ",".join("?" for _ in node_asins)
                            rows = conn.execute(
                                "SELECT asin, title, image_url, price, rating, reviews, "
                                "bsr_root, bsr_sub, product_url FROM amz_products "
                                f"WHERE site_id = ? AND asin IN ({placeholders})",
                                (site, *node_asins),
                            ).fetchall()
                            # 同 ASIN 可能有多条（不同 last_seen），只保留最新一条。
                            dedup: dict[str, Any] = {}
                            for row in rows:
                                dedup.setdefault(row["asin"], row)
                            pool = [_card(row) for row in dedup.values()]
                            pool.sort(
                                key=lambda item: (
                                    item["bsr_sub"] is None,
                                    item["bsr_sub"] or 0,
                                    -(item["rating"] or 0),
                                )
                            )
                        if not ads:
                            ads = pool[:limit]
                        if not similar:
                            base_price = base["price"] if base else None
                            if base_price:
                                low, high = base_price * 0.6, base_price * 1.6
                                similar = [
                                    item for item in pool if item.get("price") and low <= item["price"] <= high
                                ][:limit]
                            if not similar:
                                similar = pool[:limit]
                except sqlite3.Error as node_err:
                    logger.warning("[amz] related 同节点兜底失败 %s: %s", keyword, node_err)

    except sqlite3.Error as err:
        # 查询超时/锁等待时宁可让三排留空，也不要把整页拖住。
        logger.warning("[amz] related 查询失败 %s: %s (+%.3fs)", keyword, err, time.monotonic() - _t0)
        return {"variants": {}, "ads": [], "similar": []}

    payload = {
        "site_id": site,
        "node_id": node["node_id"] if node else "",
        "variants": variants,
        "ads": ads,
        "similar": similar,
        "sources": {"ads": ads_source, "similar": similar_source},
    }
    _RELATED_CACHE[cache_key] = (time.monotonic(), payload)
    if len(_RELATED_CACHE) > 256:
        _RELATED_CACHE.clear()
    return payload


@router.get("/products/{asin}/trend", summary="Amazon 单品历史走势")
def product_trend(
    asin: str,
    limit: int = Query(default=200, ge=2, le=500),
    range_days: int = Query(default=0, ge=0, le=1095, description="0=全部，否则最近 N 天"),
    _: TokenPayload = Depends(verify_token),
) -> Any:
    """价格、榜单排名、大类/子类 BSR 的快照序列（按天聚合，供双轴走势图）。"""
    return _trend(asin.strip().upper(), limit, range_days)


@router.get("/products/{asin}/revisions", summary="Amazon 单品内容变更记录")
def product_revisions(
    asin: str,
    limit: int = Query(default=50, ge=1, le=200),
    _: TokenPayload = Depends(verify_token),
) -> Any:
    """标题 / 亮点 / 五点被卖家改动的时间点与前后内容。"""
    conn = _connect_user()
    items: list[dict[str, Any]] = []
    if conn is not None:
        with conn:
            try:
                rows = conn.execute(
                    """
                    SELECT captured_at, changes_json
                    FROM amz_product_revisions
                    WHERE asin = ?
                    ORDER BY captured_at DESC
                    LIMIT ?
                    """,
                    (asin.strip().upper(), limit),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
        for row in rows:
            try:
                changes = json.loads(row["changes_json"] or "[]")
            except ValueError:
                changes = []
            items.append(
                {
                    "captured_at": _iso(row["captured_at"]),
                    "changes": changes,
                }
            )
    return {"asin": asin.strip().upper(), "items": items, "total": len(items)}


@router.get("/image", summary="Amazon 商品图片代理", response_model=None, response_class=Response)
async def amazon_image(url: str) -> Response:
    """代理 Amazon CDN 商品图，避免浏览器直连 CDN 触发防盗链或限流。"""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    allowed_host = (
        host == "m.media-amazon.com"
        or host == "images.amazon.com"
        or host.endswith(".media-amazon.com")
        or host.endswith(".ssl-images-amazon.com")
    )
    if parsed.scheme not in {"http", "https"} or not allowed_host:
        raise HTTPException(status_code=400, detail="仅允许 Amazon 商品图片地址")

    cached = _IMAGE_CACHE.get(url)
    if cached is not None:
        _IMAGE_CACHE.move_to_end(url)
        return Response(
            content=cached[0],
            media_type=cached[1],
            headers={"Cache-Control": "public, max-age=86400", "X-Image-Cache": "hit"},
        )

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
            upstream = await client.get(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
                    "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
                },
            )
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"图片获取失败：{error}") from error

    content_type = upstream.headers.get("content-type", "image/jpeg")
    if upstream.status_code != 200 or not content_type.startswith("image/"):
        raise HTTPException(status_code=502, detail="Amazon 图片不可用")
    if len(upstream.content) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="图片过大")

    media_type = content_type.split(";")[0]
    # 榜单页一次要拉十几张图，进程内缓存避免每次都回源 CDN
    _IMAGE_CACHE[url] = (upstream.content, media_type)
    while len(_IMAGE_CACHE) > _IMAGE_CACHE_MAX:
        _IMAGE_CACHE.popitem(last=False)

    return Response(
        content=upstream.content,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/discover", summary="Amazon 大类商品列表")
def discover(
    _: TokenPayload = Depends(verify_token),
    category: str = Query(default="Electronics", description="Amazon 一级大类名称"),
    page: int = Query(default=1, ge=1),
    count: int = Query(default=30, ge=1, le=100),
    sort: Literal["reviews", "rating", "price_asc", "price_desc", "newest"] = "reviews",
    site_id: int = Query(default=1, ge=1),
) -> Any:
    """按大类分页返回商品，供探索页无限滚动使用。"""
    offset = (page - 1) * count
    cache_key = f"discover:{site_id}:{category}:{sort}:{count}:{page}"
    # 只缓存首屏默认排序：翻页和换排序是用户主动深挖，实时查更准确；
    # 而且 17 个大类 × 5 种排序都落盘会把缓存文件撑到 2MB，读写反而不划算。
    use_cache = page == 1 and sort == "reviews"
    if use_cache:
        persisted = _cache_get(cache_key, _VIEW_CACHE_TTL_DISCOVER)
        if persisted:
            return persisted
    conn = _connect_user()
    if conn is None:
        return {"category": category, "page": page, "count": count, "total": 0, "items": [], "site_id": site_id}
    with conn:
        products = _discover_page(conn, category, site_id, sort, count, offset)
        # 大类总数已由 /discover/sources 算过（同口径 DISTINCT asin），命中缓存就不再重扫
        total = None
        for source in _cached_sources(site_id) or []:
            if source.get("name") == category:
                total = int(source.get("count") or 0)
                break
        if total is None:
            total = conn.execute(
                """
                SELECT COUNT(DISTINCT asin)
                FROM amz_product_categories
                WHERE site_id = ? AND level = 0 AND category_name = ?
                """,
                (site_id, category),
            ).fetchone()[0]
    payload = {
        "category": category,
        "page": page,
        "count": count,
        "total": total,
        "items": products,
        "site_id": site_id,
    }
    if use_cache:
        _cache_put(cache_key, payload)
    return payload
