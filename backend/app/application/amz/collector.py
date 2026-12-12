"""
Amazon 采集器。

采集流程刻意采用 MP 的分层方式：站点配置 -> 采集运行记录 -> 类目树 -> 叶子类目商品。
不直接搬 V1 采集器，而是把“只采叶子、按站点限流、增量断点、可观测运行”重新实现。

数据源：Amazon Best Sellers / New Releases 的 HTML。
- 类目层级来自 ``zg_bs_nav_<slug>_<level>_<parent>`` 或 ``zg_bsnr_nav_<slug>_<level>_<parent>``；
- 商品来自榜单卡片的 ``p13n-sc-uncoverable-faceout`` / ``data-asin`` 结构；
- 站点 Cookie 中强制 USD + en_US，避免非美国出口被重定向为 CNY。
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import func, select

from app.db.models.amz import (
    AmzCategory,
    AmzProduct,
    AmzProductCategory,
    AmzRun,
    AmzSite,
    AmzSnapshot,
)
from app.db.session import AsyncSessionFactory
from app.runtime.log import logger
from app.runtime.stop import runtime_stop_state
from app.application.amz.site import (
    DEFAULT_UA,
    merged_settings,
    proxy_url,
    request_headers,
)

NAV_REF_RE = re.compile(r"zg_[a-z0-9]+_nav_([a-z0-9-]+)_(\d+)(?:_(\d+))?")
NODE_ID_RE = re.compile(r"/(\d{4,})(?:/|$)")
ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
PRICE_RE = re.compile(r"[\d,]+(?:\.\d+)?")
# 本进程启动时间：采集运行都在进程内执行，早于这个时间的 running 记录必然是上一个进程遗留的。
PROCESS_STARTED_AT = datetime.now()
# 兜底阈值：即使时间比较失效，超过这个时长的 running 也一定会被收尾。
STALE_RUN_MAX_AGE = timedelta(hours=3)


@dataclass(frozen=True, slots=True)
class SiteConfig:
    """脱离 ORM Session 的采集站点快照。"""

    id: int
    name: str
    marketplace: str
    base_url: str
    cookie: Optional[str]
    ua: Optional[str]
    currency: str
    language: str
    timeout: int
    request_interval: float
    proxy: Optional[str]
    settings: dict[str, Any]

    @classmethod
    def from_model(cls, site: AmzSite) -> "SiteConfig":
        """从 ORM 站点构造采集快照。"""
        return cls(
            id=site.id,
            name=site.name,
            marketplace=site.marketplace or "",
            base_url=site.base_url.rstrip("/"),
            cookie=site.cookie,
            ua=site.ua,
            currency=site.currency or "USD",
            language=site.language or "en_US",
            timeout=site.timeout or 30,
            request_interval=max(0.5, float(site.request_interval or 2.0)),
            proxy=proxy_url(site),
            settings=merged_settings(site),
        )


@dataclass(slots=True)
class NavNode:
    """类目导航节点。"""

    node_id: str
    name: str
    parent_id: Optional[str]
    level: int
    url: str
    slug: str
    sort: int


@dataclass(slots=True)
class ScrapedProduct:
    """榜单商品卡片字段。"""

    asin: str
    title: str
    image_url: str
    product_url: str
    price: Optional[float]
    rating: Optional[float]
    reviews: Optional[int]
    rank: int


def _node_from_anchor(anchor: Any, base_url: str, sort: int) -> Optional[NavNode]:
    """从类目导航链接解析 node、层级、父节点和绝对 URL。"""
    href = anchor.get("href") or ""
    match = NAV_REF_RE.search(href)
    if not match:
        return None
    slug, level_text, parent_id = match.group(1), int(match.group(2)), match.group(3)
    absolute = urljoin(base_url + "/", href)
    numeric = NODE_ID_RE.search(urlparse(absolute).path)
    node_id = numeric.group(1) if numeric else slug
    name = anchor.get_text(" ", strip=True)
    if not name or name.lower().startswith("hello, sign in"):
        return None
    return NavNode(
        node_id=node_id,
        name=name,
        parent_id=parent_id,
        level=level_text,
        url=absolute,
        slug=slug,
        sort=sort,
    )


def parse_nav_nodes(
    html: str,
    base_url: str,
    parent_id: Optional[str] = None,
    parent_level: Optional[int] = None,
) -> list[NavNode]:
    """解析页面类目导航，只保留当前节点的直接子节点（根页面 level=0）。"""
    soup = BeautifulSoup(html, "lxml")
    nodes: dict[str, NavNode] = {}
    sort = 0
    # Best Sellers 用 zg_bs_nav，New Releases 用 zg_bsnr_nav；
    # 这里统一按 zg_*_nav 前缀匹配，避免根路径切换后一个类目都解析不到。
    for anchor in soup.select('a[href*="zg_"]'):
        node = _node_from_anchor(anchor, base_url, sort)
        if not node:
            continue
        if parent_id is None:
            # 根页面只接受顶层类目。
            if node.level != 0:
                continue
        else:
            # 亚马逊左侧导航同时包含“祖先、当前类目、同级类目”。
            # 只有 level = 当前层级 + 1 的链接才是真正的子类目；
            # 同级链接是兄弟，不能当作子节点，否则会形成循环。
            if parent_level is None or node.level != parent_level + 1:
                continue
            node.parent_id = parent_id
        if node.node_id in nodes:
            continue
        nodes[node.node_id] = node
        sort += 1
    return list(nodes.values())


def _to_float(value: Optional[str]) -> Optional[float]:
    """从含货币符号和千分位的文本中取数值。"""
    if not value:
        return None
    match = PRICE_RE.search(value.replace("$", "").replace("USD", ""))
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def parse_price(card: Any) -> Optional[float]:
    """解析榜单卡片价格，优先使用整数位/小数位节点，避免 $3219 被读成 3219。"""
    price = card.select_one(".a-price")
    if not price:
        # 部分榜单模板不用 a-price，而是直接给价格文本加上 price class。
        for element in card.select('[class*="price"]'):
            text = element.get_text(" ", strip=True)
            if re.search(r"\$\s*\d", text):
                return _to_float(text)
        return None
    whole = price.select_one(".a-price-whole")
    fraction = price.select_one(".a-price-fraction")
    if whole is not None:
        whole_text = whole.get_text("", strip=True).replace(",", "")
        fraction_text = fraction.get_text("", strip=True) if fraction is not None else ""
        whole_text = re.sub(r"\D", "", whole_text)
        fraction_text = re.sub(r"\D", "", fraction_text)
        if whole_text:
            return float(f"{whole_text}.{fraction_text or '00'}")
    offscreen = price.select_one(".a-offscreen")
    if offscreen is not None:
        text = offscreen.get_text("", strip=True)
        if "." in text:
            return _to_float(text)
        digits = re.sub(r"\D", "", text)
        if digits:
            # Amazon 的 offscreen 在无小数位时会把分拼在整数后面。
            return float(f"{digits[:-2]}.{digits[-2:]}") if len(digits) > 2 else float(digits)
    return None


def parse_products(html: str, base_url: str, rank_offset: int = 0) -> list[ScrapedProduct]:
    """解析 Best Sellers/New Releases 商品卡片。"""
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select(
        "div.p13n-sc-uncoverable-faceout, div.zg-grid-general-faceout, div#gridItemRoot"
    )
    seen: set[str] = set()
    products: list[ScrapedProduct] = []
    for card in cards:
        asin = (card.get("data-asin") or card.get("id") or "").strip().upper()
        if not ASIN_RE.match(asin) or asin in seen:
            continue
        seen.add(asin)

        rank = None
        badge = card.select_one(".zg-bdg-text")
        if badge is None:
            root = card.find_parent("div", id="gridItemRoot")
            if root is not None:
                badge = root.select_one(".zg-bdg-text")
        if badge is not None:
            rank_match = re.search(r"([\d,]+)", badge.get_text(" ", strip=True))
            if rank_match:
                rank = int(rank_match.group(1).replace(",", ""))
        if rank is None:
            rank = rank_offset + len(products) + 1

        title_el = card.select_one("div._cDEzb_p13n-sc-css-line-clamp-3_g3dy1") or card.select_one(
            "div[class*='line-clamp']"
        )
        title = title_el.get_text(" ", strip=True) if title_el else ""
        if not title:
            title_link = card.select_one("a[href*='/dp/']")
            title = title_link.get_text(" ", strip=True) if title_link else ""

        image_url = ""
        image = card.select_one("img")
        if image is not None:
            dynamic = image.get("data-a-dynamic-image") or ""
            if dynamic:
                try:
                    candidates = json.loads(dynamic)
                    image_url = max(candidates, key=lambda item: candidates[item][0])
                except (ValueError, TypeError):
                    image_url = ""
            image_url = image_url or image.get("src") or image.get("data-src") or ""

        link = card.select_one("a[href*='/dp/']")
        product_url = urljoin(base_url + "/", link.get("href")) if link is not None else ""

        rating = None
        icon_alt = card.select_one(".a-icon-alt")
        if icon_alt is not None:
            rating_match = re.search(r"([\d.]+)\s+out of 5", icon_alt.get_text(" ", strip=True))
            if rating_match:
                rating = float(rating_match.group(1))

        reviews = None
        review_link = card.select_one("a[href*='product-reviews']")
        if review_link is not None:
            aria = review_link.get("aria-label") or ""
            aria_match = re.search(r"([\d,]+)\s+ratings?", aria)
            if aria_match:
                reviews = int(aria_match.group(1).replace(",", ""))
            if reviews is None:
                review_text = re.sub(r"\D", "", review_link.get_text(" ", strip=True))
                reviews = int(review_text) if review_text else None

        products.append(
            ScrapedProduct(
                asin=asin,
                title=title,
                image_url=image_url,
                product_url=product_url or f"{base_url}/dp/{asin}",
                price=parse_price(card),
                rating=rating,
                reviews=reviews,
                rank=rank,
            )
        )
    return products


def next_page_url(html: str, base_url: str) -> Optional[str]:
    """从榜单分页条中取“Next page”链接。"""
    soup = BeautifulSoup(html, "lxml")
    for anchor in soup.select('a[href*="pg="]'):
        text = anchor.get_text(" ", strip=True).lower()
        if "next page" in text:
            return urljoin(base_url + "/", anchor.get("href") or "")
    return None


def parse_lazy_config(html: str) -> Optional[dict[str, Any]]:
    """解析 ACP 懒加载卡片所需的 path、token 和首屏商品清单。"""
    soup = BeautifulSoup(html, "lxml")
    node = soup.select_one("[data-acp-path][data-acp-params]")
    if node is None:
        return None
    path = (node.get("data-acp-path") or "").strip()
    params = (node.get("data-acp-params") or "").strip()
    if not path or not params:
        return None
    recs = node.select_one("[data-client-recs-list]")
    if recs is None:
        return None
    try:
        items = json.loads(recs.get("data-client-recs-list") or "[]")
    except (ValueError, TypeError):
        return None
    if not items:
        return None
    return {"path": path, "params": params, "items": items}


def build_lazy_body(items: list[Any], node_id: str) -> dict[str, Any]:
    """构造 ACP nextPage 请求体：用第二段 25 个 ASIN 换回隐藏的 25 个卡片。"""
    start = 25
    seed = items[start : start + 25]
    ids = [json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in seed]
    return {
        "faceoutkataname": "GeneralFaceout",
        "ids": ids,
        "indexes": list(range(start, start + len(ids))),
        "linkparameters": "",
        "offset": str(start),
        "reftagprefix": f"zg_bsnr_g_{node_id}",
    }


class CollectorStopped(RuntimeError):
    """系统进入停止阶段后从采集循环中逃出的信号，不是采集错误。"""


class AmazonCollector:
    """按站点配置抓取并写入 Amazon 业务表。"""

    def __init__(self, site: SiteConfig, run_id: int) -> None:
        self.site = site
        self.run_id = run_id
        self.settings = site.settings
        self._request_count = 0
        self._blocked = False
        self._block_reason = ""

    @property
    def should_stop(self) -> bool:
        """是否该在下一个安全点结束采集。

        沿用 MP 的 ``runtime_stop_state`` 契约：面板停止服务或进程收到退出信号后，
        采集不能在后台继续跑满优雅停机时长，否则只能被强杀。
        """
        return self._blocked or runtime_stop_state.is_system_stopped

    def _raise_if_stopped(self) -> None:
        """停止阶段直接抛出 CollectorStopped，由采集循环统一收尾。"""
        if runtime_stop_state.is_system_stopped:
            raise CollectorStopped("系统正在停止，中止采集")

    async def _client(self) -> httpx.AsyncClient:
        """构造带站点 Cookie/UA/代理的异步 HTTP 客户端。"""
        headers = request_headers(self.site)
        return httpx.AsyncClient(
            headers=headers,
            timeout=self.site.timeout,
            follow_redirects=True,
            proxy=self.site.proxy,
        )

    async def _fetch(self, client: httpx.AsyncClient, url: str) -> str:
        """按站点请求间隔访问并返回 HTML。"""
        self._raise_if_stopped()
        await asyncio.sleep(self.site.request_interval)
        self._raise_if_stopped()
        try:
            response = await asyncio.wait_for(client.get(url), timeout=self.site.timeout + 15)
        except asyncio.TimeoutError as error:
            raise RuntimeError(
                f"请求超时 {self.site.timeout + 15}s：{url}"
            ) from error
        except Exception as error:  # noqa: BLE001
            raise RuntimeError(
                f"请求失败 {type(error).__name__}: {error!r} {url}"
            ) from error
        self._request_count += 1
        text = response.text
        if response.status_code in {403, 429, 503}:
            self._blocked = True
            self._block_reason = f"HTTP {response.status_code}"
            raise RuntimeError(f"Amazon 限流/拦截 {response.status_code}: {url}")
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}: {url}")
        lowered = text.lower()
        if "captcha" in lowered or "enter the characters you see below" in lowered:
            self._blocked = True
            self._block_reason = "captcha"
            raise RuntimeError(f"命中 Amazon 验证码：{url}")
        return text

    async def _post_acp(
        self,
        client: httpx.AsyncClient,
        url: str,
        body: dict[str, Any],
        params: str,
        referer: str,
    ) -> str:
        """请求 ACP nextPage 接口，补齐首屏未渲染的商品卡片。"""
        self._raise_if_stopped()
        await asyncio.sleep(self.site.request_interval)
        self._raise_if_stopped()
        try:
            response = await asyncio.wait_for(
                client.post(
                    url,
                    json=body,
                    headers={
                        "accept": "*/*",
                        "content-type": "application/json;charset=UTF-8",
                        "x-requested-with": "XMLHttpRequest",
                        "x-amz-acp-params": params,
                        "referer": referer,
                    },
                ),
                timeout=self.site.timeout + 15,
            )
        except asyncio.TimeoutError as error:
            raise RuntimeError(
                f"懒加载请求超时 {self.site.timeout + 15}s：{url}"
            ) from error
        except Exception as error:  # noqa: BLE001
            raise RuntimeError(
                f"懒加载请求失败 {type(error).__name__}: {error!r} {url}"
            ) from error
        self._request_count += 1
        text = response.text
        if response.status_code in {403, 429, 503}:
            self._blocked = True
            self._block_reason = f"HTTP {response.status_code}"
            raise RuntimeError(f"Amazon 限流/拦截 {response.status_code}: {url}")
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}: {url}")
        lowered = text.lower()
        if "captcha" in lowered or "enter the characters you see below" in lowered:
            self._blocked = True
            self._block_reason = "captcha"
            raise RuntimeError(f"命中 Amazon 验证码：{url}")
        return text

    async def _update_run(self, **fields: Any) -> None:
        """把运行进度写回 amz_runs，前端轮询即可看到。"""
        async with AsyncSessionFactory() as db:
            run = await db.get(AmzRun, self.run_id)
            if not run:
                return
            for key, value in fields.items():
                setattr(run, key, value)
            await db.commit()

    async def _upsert_category(
        self,
        node: NavNode,
        *,
        is_leaf: Optional[bool] = None,
        product_count: Optional[int] = None,
        expanded: bool = False,
    ) -> None:
        """写入/更新一个类目节点。"""
        async with AsyncSessionFactory() as db:
            existing = (
                await db.execute(
                    select(AmzCategory).where(
                        AmzCategory.site_id == self.site.id,
                        AmzCategory.node_id == node.node_id,
                    )
                )
            ).scalars().first()
            if existing is None:
                existing = AmzCategory(
                    site_id=self.site.id,
                    node_id=node.node_id,
                    parent_node_id=node.parent_id,
                    name=node.name,
                    level=node.level,
                    slug=node.slug,
                    url=node.url,
                    sort=node.sort,
                    is_leaf=bool(is_leaf),
                    is_collect_enabled=True,
                    product_count=product_count,
                    expanded_at=datetime.now() if expanded else None,
                )
                db.add(existing)
            else:
                existing.parent_node_id = node.parent_id or existing.parent_node_id
                existing.name = node.name or existing.name
                existing.level = node.level
                existing.slug = node.slug or existing.slug
                existing.url = node.url or existing.url
                existing.sort = node.sort
                if is_leaf is not None:
                    existing.is_leaf = is_leaf
                if product_count is not None:
                    existing.product_count = product_count
                if expanded:
                    existing.expanded_at = datetime.now()
            await db.commit()

    async def sync_tree(self, *, collect_leaf_products: bool = False) -> dict[str, Any]:
        """按待展开队列增量推进类目树，只把确认无子节点的类目标记为叶子。

        不再每轮从根页面重新 BFS。根页面只在本地完全没有类目时抓一次；
        后续每轮从 ``expanded_at IS NULL`` 的节点中取最深的一批继续展开。
        这样既不会无限重复抓已展开页面，也能让全站类目树分多轮持续向前推进。

        当 ``collect_leaf_products`` 为真时，展开到一个叶子类目后，直接使用
        同一页 HTML 解析商品并入库，而不是等所有类目都展开完再统一采商品。
        """
        max_depth = max(1, int(self.settings.get("tree_max_depth", 8)))
        max_nodes = max(1, int(self.settings.get("tree_max_nodes", 3000)))
        batch_size = max(1, min(max_nodes, int(self.settings.get("tree_batch_size", 300))))
        root_path = self.settings.get("category_root_path", "/gp/bestsellers")
        root_url = urljoin(self.site.base_url + "/", str(root_path))

        started = datetime.now()
        logger.info(
            f"[amz] 类目树开始：site={self.site.name} root={root_url} "
            f"batch={batch_size} max_depth={max_depth}"
        )
        processed = 0
        errors = 0
        products_total = 0
        leaf_products = 0

        async with await self._client() as client:
            async with AsyncSessionFactory() as db:
                existing_count = (
                    await db.execute(
                        select(func.count()).select_from(AmzCategory).where(
                            AmzCategory.site_id == self.site.id
                        )
                    )
                ).scalar_one()

            if not existing_count:
                # 只有空库才抓根页面；已有节点时直接续跑待展开队列。
                try:
                    root_html = await self._fetch(client, root_url)
                    root_nodes = parse_nav_nodes(root_html, self.site.base_url)
                    logger.info(f"[amz] 类目树根节点：{len(root_nodes)} 个")
                    for node in root_nodes:
                        node.parent_id = None
                        node.level = 0
                        await self._upsert_category(node)
                except Exception as error:
                    logger.error(f"[amz] 根类目页失败：{error}")
                    await self._update_run(
                        status="failed",
                        finished_at=datetime.now(),
                        message=f"根类目页失败：{error}",
                    )
                    raise RuntimeError(f"根类目页失败：{error}") from error
            else:
                logger.info(f"[amz] 本地已有类目 {existing_count} 个，跳过根页面，继续待展开节点")

            async with AsyncSessionFactory() as db:
                pending = (
                    await db.execute(
                        select(AmzCategory)
                        .where(
                            AmzCategory.site_id == self.site.id,
                            AmzCategory.expanded_at.is_(None),
                            AmzCategory.is_collect_enabled.is_(True),
                        )
                        .order_by(
                            AmzCategory.level.desc(),
                            AmzCategory.priority.asc(),
                            AmzCategory.sort.asc(),
                            AmzCategory.id.asc(),
                        )
                        .limit(batch_size)
                    )
                ).scalars().all()

            if not pending:
                async with AsyncSessionFactory() as db:
                    leaf_count = int(
                        (
                            await db.execute(
                                select(func.count()).select_from(AmzCategory).where(
                                    AmzCategory.site_id == self.site.id,
                                    AmzCategory.is_leaf.is_(True),
                                )
                            )
                        ).scalar_one()
                    )
                message = f"类目树本轮无待展开节点，当前叶子 {leaf_count} 个"
                logger.info(f"[amz] {message}")
                await self._update_run(
                    message=message,
                    stats_json={
                        "leaf_count": leaf_count,
                        "request_count": self._request_count,
                        "duration_seconds": round((datetime.now() - started).total_seconds(), 1),
                    },
                )
                return {
                    "categories_total": 0,
                    "leaf_count": leaf_count,
                    "errors": 0,
                    "pending_remaining": 0,
                    "tree_complete": True,
                }

            logger.info(f"[amz] 本轮待展开 {len(pending)} 个节点，开始按分支深入展开")
            await self._update_run(
                categories_total=processed,
                message=f"类目树启动：本轮待展开 {len(pending)} 个",
            )

            # 使用本地队列做深度优先：发现子类目后立刻继续下钻，
            # 命中叶子类目就当场采商品，再回来处理下一个类目。
            queue = list(pending)
            visited: set[str] = set()
            consecutive_errors = 0
            while queue and processed < batch_size:
                if self.should_stop:
                    logger.warning("[amz] 系统停止或检测到风控信号，结束本轮类目树展开")
                    break
                node = queue.pop(0)
                if node.node_id in visited:
                    continue
                visited.add(node.node_id)
                processed += 1
                nav = NavNode(
                    node_id=node.node_id,
                    name=node.name,
                    parent_id=getattr(node, "parent_node_id", None) or getattr(node, "parent_id", None),
                    level=node.level,
                    url=node.url,
                    slug=node.slug or "",
                    sort=node.sort or 0,
                )
                logger.info(
                    f"[amz] 类目展开 {processed}/{batch_size}：{nav.name} "
                    f"level={nav.level} 队列剩余≈{len(queue)} {nav.url}"
                )
                try:
                    html = await self._fetch(client, nav.url)
                    consecutive_errors = 0
                    if nav.level >= max_depth:
                        # 到达配置的最大层级时不再向下展开，按叶子处理并采商品。
                        children = []
                    else:
                        children = parse_nav_nodes(
                            html,
                            self.site.base_url,
                            parent_id=nav.node_id,
                            parent_level=nav.level,
                        )
                    is_leaf = not children
                    await self._upsert_category(
                        nav,
                        is_leaf=is_leaf,
                        product_count=0,
                        expanded=True,
                    )
                    for child in children:
                        await self._upsert_category(child)
                    # 子类目插到队首，优先把当前分支做到叶子并采商品。
                    if children:
                        queue[0:0] = [
                            child for child in children if child.node_id not in visited
                        ]

                    product_count = 0
                    if is_leaf and collect_leaf_products:
                        products = await self._collect_leaf_products(client, nav, html)
                        await self._save_products(nav, products)
                        product_count = len(products)
                        products_total += product_count
                        leaf_products += 1

                    await self._update_run(
                        categories_total=processed,
                        products_total=products_total,
                        message=(
                            f"类目树：{nav.name}，子类目 {len(children)}，"
                            f"{'叶子，商品 ' + str(product_count) + ' 件' if is_leaf else '继续待展开'}"
                        ),
                    )
                except CollectorStopped:
                    logger.info("[amz] 系统正在停止，结束本轮类目展开")
                    break
                except Exception as error:
                    errors += 1
                    consecutive_errors += 1
                    logger.warning(
                        f"[amz] 类目展开失败 {nav.name}: {type(error).__name__}: {error!r}"
                    )
                    # 连续失败说明网络/风控整体不通，继续跑只是浪费配额，直接结束本轮。
                    if consecutive_errors >= 8:
                        logger.warning("[amz] 连续 8 个类目全部失败，提前结束本轮")
                        break
                    if getattr(self, "_blocked", False):
                        break
                    continue

            async with AsyncSessionFactory() as db:
                leaf_count = int(
                    (
                        await db.execute(
                            select(func.count()).select_from(AmzCategory).where(
                                AmzCategory.site_id == self.site.id,
                                AmzCategory.is_leaf.is_(True),
                            )
                        )
                    ).scalar_one()
                )
                pending_remaining = int(
                    (
                        await db.execute(
                            select(func.count()).select_from(AmzCategory).where(
                                AmzCategory.site_id == self.site.id,
                                AmzCategory.expanded_at.is_(None),
                            )
                        )
                    ).scalar_one()
                )

            message = (
                f"类目树本轮完成：处理 {processed}，叶子 {leaf_count}，"
                f"新采叶子 {leaf_products}，商品 {products_total}，"
                f"待展开 {pending_remaining}，失败 {errors}"
            )
            logger.info(f"[amz] {message}")
            await self._update_run(
                categories_total=processed,
                categories_ok=leaf_count,
                message=message,
                stats_json={
                    "tree_errors": errors,
                    "leaf_count": leaf_count,
                    "leaf_products": leaf_products,
                    "product_errors": 0,
                    "pending_remaining": pending_remaining,
                    "request_count": self._request_count,
                    "duration_seconds": round((datetime.now() - started).total_seconds(), 1),
                    "batched": True,
                },
            )
        return {
            "categories_total": processed,
            "leaf_count": leaf_count,
            "leaf_products": leaf_products,
            "products_total": products_total,
            "errors": errors,
            "pending_remaining": pending_remaining,
            "tree_complete": pending_remaining == 0,
            "blocked": self._blocked,
            "block_reason": self._block_reason,
        }

    async def _ancestor_chain(self, db: Any, node_id: str) -> list[AmzCategory]:
        """读取叶子到根节点的祖先链。"""
        rows = (
            await db.execute(select(AmzCategory).where(AmzCategory.site_id == self.site.id))
        ).scalars().all()
        by_id = {row.node_id: row for row in rows}
        chain: list[AmzCategory] = []
        current = by_id.get(node_id)
        seen: set[str] = set()
        while current is not None and current.node_id not in seen:
            seen.add(current.node_id)
            chain.append(current)
            current = by_id.get(current.parent_node_id) if current.parent_node_id else None
        return chain

    async def _save_products(self, node: AmzCategory, products: list[ScrapedProduct]) -> None:
        """写入商品主表、关系表与历史快照，并补全祖先类目关系。"""
        async with AsyncSessionFactory() as db:
            category = (
                await db.execute(
                    select(AmzCategory).where(
                        AmzCategory.site_id == self.site.id,
                        AmzCategory.node_id == node.node_id,
                    )
                )
            ).scalars().first()
            if not category:
                return
            category.last_collected_at = datetime.now()
            category.product_count = len(products)

            chain = await self._ancestor_chain(db, node.node_id)
            ancestor_ids = {item.node_id for item in chain}

            for product in products:
                existing = (
                    await db.execute(
                        select(AmzProduct).where(
                            AmzProduct.site_id == self.site.id,
                            AmzProduct.asin == product.asin,
                        )
                    )
                ).scalars().first()
                if existing is None:
                    existing = AmzProduct(
                        site_id=self.site.id,
                        asin=product.asin,
                        title=product.title,
                        image_url=product.image_url,
                        product_url=product.product_url,
                        category_name=node.name,
                        rank=product.rank,
                        price=product.price,
                        rating=product.rating,
                        reviews=product.reviews,
                        first_seen=datetime.now(),
                        last_seen=datetime.now(),
                    )
                    db.add(existing)
                else:
                    existing.title = product.title or existing.title
                    existing.image_url = product.image_url or existing.image_url
                    existing.product_url = product.product_url or existing.product_url
                    existing.category_name = node.name or existing.category_name
                    existing.rank = product.rank
                    existing.price = product.price if product.price is not None else existing.price
                    existing.rating = product.rating if product.rating is not None else existing.rating
                    existing.reviews = product.reviews if product.reviews is not None else existing.reviews
                    existing.last_seen = datetime.now()

                for category_row in chain:
                    relation = (
                        await db.execute(
                            select(AmzProductCategory).where(
                                AmzProductCategory.site_id == self.site.id,
                                AmzProductCategory.asin == product.asin,
                                AmzProductCategory.node_id == category_row.node_id,
                            )
                        )
                    ).scalars().first()
                    if relation is None:
                        db.add(
                            AmzProductCategory(
                                site_id=self.site.id,
                                asin=product.asin,
                                node_id=category_row.node_id,
                                category_name=category_row.name,
                                level=category_row.level,
                                is_direct=category_row.node_id == node.node_id,
                                rank=product.rank if category_row.node_id == node.node_id else None,
                            )
                        )
                    else:
                        relation.is_direct = relation.is_direct or category_row.node_id == node.node_id
                        if category_row.node_id == node.node_id:
                            relation.rank = product.rank
                        relation.last_seen = datetime.now()

                snapshot = (
                    await db.execute(
                        select(AmzSnapshot).where(
                            AmzSnapshot.site_id == self.site.id,
                            AmzSnapshot.asin == product.asin,
                            AmzSnapshot.node_id == node.node_id,
                            AmzSnapshot.run_id == self.run_id,
                            AmzSnapshot.source == "ranking",
                        )
                    )
                ).scalars().first()
                if snapshot is None:
                    db.add(
                        AmzSnapshot(
                            site_id=self.site.id,
                            asin=product.asin,
                            node_id=node.node_id,
                            run_id=self.run_id,
                            source="ranking",
                            rank=product.rank,
                            price=product.price,
                            rating=product.rating,
                            reviews=product.reviews,
                        )
                    )
                else:
                    snapshot.rank = product.rank
                    snapshot.price = product.price
                    snapshot.rating = product.rating
                    snapshot.reviews = product.reviews
            await db.commit()

    async def _collect_leaf_products(
        self,
        client: httpx.AsyncClient,
        node: AmzCategory,
        first_html: str,
    ) -> list[ScrapedProduct]:
        """采集叶子类目的完整商品列表：首屏 + ACP 懒加载 + 下一页。"""
        max_pages = max(1, int(self.settings.get("product_max_pages", 2)))
        products = parse_products(first_html, self.site.base_url)
        seen = {product.asin for product in products}
        page_url = next_page_url(first_html, self.site.base_url)
        current_html = first_html
        current_url = node.url
        pages = 1

        while True:
            self._raise_if_stopped()
            # 每个分页最多有 50 个 ASIN，但服务端只渲染 30 个；
            # 剩余 20 个由 ACP nextPage 接口返回，不能只靠翻页。
            lazy = parse_lazy_config(current_html)
            visible = parse_products(current_html, self.site.base_url)
            if lazy and len(lazy["items"]) > len(visible):
                url = urljoin(self.site.base_url + "/", lazy["path"]) + "nextPage"
                try:
                    lazy_html = await self._post_acp(
                        client,
                        url,
                        build_lazy_body(lazy["items"], node.node_id),
                        lazy["params"],
                        current_url,
                    )
                    for product in parse_products(
                        lazy_html,
                        self.site.base_url,
                        rank_offset=len(products),
                    ):
                        if product.asin not in seen:
                            seen.add(product.asin)
                            products.append(product)
                except Exception as error:
                    logger.warning(f"[amz] 懒加载商品失败 {node.name}: {error}")
                    if self._blocked:
                        return products

            if not page_url or pages >= max_pages:
                break
            current_url = page_url
            current_html = await self._fetch(client, page_url)
            for product in parse_products(
                current_html,
                self.site.base_url,
                rank_offset=len(products),
            ):
                if product.asin not in seen:
                    seen.add(product.asin)
                    products.append(product)
            pages += 1
            page_url = next_page_url(current_html, self.site.base_url)

        return products

    async def collect_products(self, max_categories: Optional[int] = None) -> dict[str, Any]:
        """按优先级和上次采集时间，轮转采集叶子类目商品。"""
        limit = max(
            1,
            int(max_categories or self.settings.get("max_categories_per_run", 50)),
        )
        async with AsyncSessionFactory() as db:
            rows = (
                await db.execute(
                    select(AmzCategory)
                    .where(
                        AmzCategory.site_id == self.site.id,
                        AmzCategory.is_leaf.is_(True),
                        AmzCategory.is_collect_enabled.is_(True),
                    )
                    .order_by(
                        AmzCategory.pinned_until.desc().nullslast(),
                        AmzCategory.priority.asc(),
                        AmzCategory.last_collected_at.asc().nullsfirst(),
                    )
                    .limit(limit)
                )
            ).scalars().all()
        if not rows:
            logger.info("[amz] 商品采集：没有可采集的叶子类目")
            await self._update_run(message="没有可采集的叶子类目，请先同步类目树")
            return {"categories_ok": 0, "products_total": 0}

        logger.info(f"[amz] 商品采集开始：叶子类目 {len(rows)} 个，limit={limit}")
        ok = 0
        products_total = 0
        errors = 0
        async with await self._client() as client:
            for index, node in enumerate(rows, start=1):
                if self.should_stop:
                    logger.warning("[amz] 系统停止或检测到风控信号，结束本轮商品采集")
                    break
                try:
                    html = await self._fetch(client, node.url)
                    products = await self._collect_leaf_products(client, node, html)
                    if products:
                        await self._save_products(node, products)
                    else:
                        async with AsyncSessionFactory() as db:
                            current = (
                                await db.execute(
                                    select(AmzCategory).where(AmzCategory.id == node.id)
                                )
                            ).scalars().first()
                            if current:
                                current.last_collected_at = datetime.now()
                                await db.commit()
                    ok += 1
                    products_total += len(products)
                    logger.info(
                        f"[amz] 商品采集 {index}/{len(rows)}：{node.name} "
                        f"{len(products)} 件，累计 {products_total} 件"
                    )
                    await self._update_run(
                        categories_total=len(rows),
                        categories_ok=ok,
                        products_total=products_total,
                        message=f"商品采集：{node.name}，本类目 {len(products)} 件，累计 {products_total} 件",
                    )
                except CollectorStopped:
                    logger.info("[amz] 系统正在停止，结束本轮商品采集")
                    break
                except Exception as error:
                    errors += 1
                    logger.warning(
                        f"[amz] 商品采集失败 {node.name}: {type(error).__name__}: {error!r}"
                    )
                    await self._update_run(
                        message=f"商品采集失败 {node.name}: {error}",
                        stats_json={"product_errors": errors, "request_count": self._request_count},
                    )
        return {
            "categories_ok": ok,
            "products_total": products_total,
            "errors": errors,
            "blocked": self._blocked,
            "block_reason": self._block_reason,
        }


async def recover_stale_runs(*, only_previous_process: bool = False) -> int:
    """收尾上一个进程遗留的 running 采集记录。

    采集运行在进程内执行，进程被杀/重启后记录会永久停在 running，
    而 ``collect_due_sites`` 会因此一直判为“已有任务运行中”，采集彻底停摆。
    这里把「启动时间早于本进程」或「超过兜底时长」的 running 记录置为 interrupted。

    :param only_previous_process: 只回收早于本进程的记录（手动采集入口用），
        避免把本进程正在跑的长任务按兜底时长误判为遗留。
    """
    now = datetime.now()
    cutoff = PROCESS_STARTED_AT - timedelta(minutes=1)
    async with AsyncSessionFactory() as db:
        rows = (
            await db.execute(select(AmzRun).where(AmzRun.status == "running"))
        ).scalars().all()
        recovered = 0
        site_ids: set[int] = set()
        for run in rows:
            started = run.started_at or now
            if only_previous_process:
                stale = started < cutoff
            else:
                stale = started < cutoff or now - started > STALE_RUN_MAX_AGE
            if stale:
                run.status = "failed"
                run.finished_at = now
                run.message = (run.message or "") + "（采集进程中断，已自动收尾）"
                recovered += 1
                site_ids.add(int(run.site_id))
        if site_ids:
            # 站点侧也清掉可能残留的错误，避免前端一直显示红字。
            await db.execute(
                AmzSite.__table__.update()
                .where(AmzSite.id.in_(site_ids))
                .values(last_error="")
            )
        await db.commit()
    if recovered:
        logger.warning(f"[amz] 回收孤立采集运行 {recovered} 条，采集调度恢复")
    return recovered


async def collect_due_sites() -> dict[str, Any]:
    """调度入口：只采集已到周期且当前没有运行记录的站点。"""
    from app.application.amz.site import ensure_default_site, collect_enabled, is_supplier_site

    await recover_stale_runs()

    async with AsyncSessionFactory() as db:
        await ensure_default_site(db)
        sites = (
            await db.execute(
                select(AmzSite).where(AmzSite.is_active.is_(True)).order_by(AmzSite.pri, AmzSite.id)
            )
        ).scalars().all()
        # 货源站点（1688）不参与 Amazon 采集调度；采集开关关闭的站点也不进调度，
        # 但它仍然可以在前端被切换/加商品（手动“去采集”不受此开关限制）。
        sites = [site for site in sites if not is_supplier_site(site) and collect_enabled(site)]
        site_rows = [
            (site.id, site.name, site.last_collect_at, merged_settings(site))
            for site in sites
        ]
    results: list[dict[str, Any]] = []
    for site_id, name, last_collect_at, settings in site_rows:
        if runtime_stop_state.is_system_stopped:
            logger.info("[amz] 系统正在停止，不再调度新的站点采集")
            break
        interval = max(1, int(settings.get("interval_minutes", 720)))
        due = last_collect_at is None or (datetime.now() - last_collect_at).total_seconds() >= interval * 60
        if not due:
            continue
        async with AsyncSessionFactory() as db:
            running = (
                await db.execute(
                    select(AmzRun).where(
                        AmzRun.site_id == site_id,
                        AmzRun.status == "running",
                    )
                )
            ).scalars().first()
        if running:
            results.append({"site_id": site_id, "status": "skipped", "message": "已有采集任务运行中"})
            continue
        try:
            result = await collect_site(site_id, mode="full", trigger="schedule")
            results.append({"site_id": site_id, "name": name, **result})
        except Exception as error:
            logger.exception(f"[amz] 定时采集失败：{name} {error}")
            results.append({"site_id": site_id, "name": name, "status": "failed", "message": str(error)})
    return {"sites": results}


async def _create_run(site_id: int, kind: str, trigger: str) -> AmzRun:
    """创建采集运行记录。"""
    async with AsyncSessionFactory() as db:
        run = AmzRun(
            site_id=site_id,
            kind=kind,
            status="running",
            trigger=trigger,
            started_at=datetime.now(),
        )
        db.add(run)
        await db.commit()
        await db.refresh(run)
        return run


async def _finish_run(run_id: int, status: str, message: str, stats: dict[str, Any]) -> None:
    """写入运行终态。"""
    async with AsyncSessionFactory() as db:
        run = await db.get(AmzRun, run_id)
        if not run:
            return
        run.status = status
        run.finished_at = datetime.now()
        run.message = message
        run.stats_json = {**(run.stats_json or {}), **stats}
        if not run.categories_total:
            run.categories_total = stats.get("categories_total", 0)
        if not run.categories_ok:
            run.categories_ok = stats.get("categories_ok", 0)
        if not run.products_total:
            run.products_total = stats.get("products_total", 0)
        await db.commit()


_COLLECT_LOCK = asyncio.Lock()


async def collect_site(
    site_id: int,
    *,
    mode: str = "full",
    trigger: str = "manual",
    max_categories: Optional[int] = None,
) -> dict[str, Any]:
    """执行一个站点的采集并返回结果。

    进程内串行：定时任务与手动触发不会同时跑两个 run，避免重复请求和写冲突。
    """
    if _COLLECT_LOCK.locked():
        logger.warning(f"[amz] 站点 {site_id} 已有采集任务在跑，忽略本次触发（{trigger}）")
        return {"status": "skipped", "message": "已有采集任务运行中"}
    async with _COLLECT_LOCK:
        return await _collect_site_inner(
            site_id, mode=mode, trigger=trigger, max_categories=max_categories
        )


async def _collect_site_inner(
    site_id: int,
    *,
    mode: str = "full",
    trigger: str = "manual",
    max_categories: Optional[int] = None,
) -> dict[str, Any]:
    """执行一个站点的采集并返回结果。"""
    async with AsyncSessionFactory() as db:
        site = await db.get(AmzSite, site_id)
        if not site:
            raise RuntimeError(f"Amazon 站点不存在：{site_id}")
        from app.application.amz.site import is_supplier_site

        if is_supplier_site(site):
            raise RuntimeError(f"站点 {site.name} 是货源站点，不参与 Amazon 采集")
        config = SiteConfig.from_model(site)
        running = (
            await db.execute(
                select(AmzRun).where(
                    AmzRun.site_id == site_id,
                    AmzRun.status == "running",
                )
            )
        ).scalars().first()
        if running:
            return {
                "run_id": running.id,
                "status": "skipped",
                "message": "已有采集任务运行中",
            }
    run = await _create_run(site_id, mode, trigger)
    logger.info(f"[amz] 采集启动：site={site_id} mode={mode} trigger={trigger} run={run.id}")
    collector = AmazonCollector(config, run.id)
    tree_stats: dict[str, Any] = {}
    product_stats: dict[str, Any] = {}
    try:
        if mode in {"tree", "full"}:
            # full 模式边展开边采：命中叶子类目时立刻用同一页 HTML 采商品。
            tree_stats = await collector.sync_tree(collect_leaf_products=(mode == "full"))
        if mode == "products":
            product_stats = await collector.collect_products(max_categories=max_categories)
        elif mode == "full":
            product_stats = {
                "categories_ok": int(tree_stats.get("leaf_products", 0)),
                "products_total": int(tree_stats.get("products_total", 0)),
            }
        errors = int(tree_stats.get("errors", 0)) + int(product_stats.get("errors", 0))
        blocked = bool(tree_stats.get("blocked") or product_stats.get("blocked"))
        status = "success" if errors == 0 and not blocked else "partial"
        if mode == "tree":
            message = (
                f"类目树本轮完成：处理 {tree_stats.get('categories_total', 0)}，"
                f"叶子 {tree_stats.get('leaf_count', 0)}，"
                f"待展开 {tree_stats.get('pending_remaining', 0)}"
            )
        elif mode == "products":
            message = (
                f"商品采集完成：叶子类目 {product_stats.get('categories_ok', 0)}，"
                f"商品 {product_stats.get('products_total', 0)}"
            )
        else:
            message = (
                f"全量采集完成：本轮展开类目 {tree_stats.get('categories_total', 0)}，"
                f"新增叶子 {tree_stats.get('leaf_products', 0)}，"
                f"待展开 {tree_stats.get('pending_remaining', 0)}，"
                f"商品 {product_stats.get('products_total', 0)}"
            )
        if blocked:
            message += f"；检测到风控信号：{tree_stats.get('block_reason') or product_stats.get('block_reason')}"
        await _finish_run(
            run.id,
            status,
            message,
            {
                **tree_stats,
                **product_stats,
                "request_count": collector._request_count,
            },
        )
        logger.info(f"[amz] 采集结束：run={run.id} mode={mode} status={status} {message}")
        async with AsyncSessionFactory() as db:
            current = await db.get(AmzSite, site_id)
            if current:
                current.last_collect_at = datetime.now()
                current.last_error = "" if errors == 0 else message
                await db.commit()
        return {"run_id": run.id, "status": status, "message": message, **tree_stats, **product_stats}
    except CollectorStopped:
        # 面板停止服务 / 进程退出时走这里：把 run 收尾成 interrupted，
        # 不再继续请求 Amazon，让 Uvicorn 的优雅停机能在面板超时前完成。
        logger.info(f"[amz] 采集被系统停止中断：run={run.id}")
        await _finish_run(
            run.id,
            "interrupted",
            "系统正在停止，采集已中止",
            {"request_count": collector._request_count},
        )
        return {"run_id": run.id, "status": "interrupted", "message": "系统正在停止，采集已中止"}
    except Exception as error:
        logger.exception(f"[amz] 采集失败：{error}")
        await _finish_run(run.id, "failed", str(error), {"error": str(error)})
        async with AsyncSessionFactory() as db:
            current = await db.get(AmzSite, site_id)
            if current:
                current.last_error = str(error)
                await db.commit()
        return {"run_id": run.id, "status": "failed", "message": str(error)}
