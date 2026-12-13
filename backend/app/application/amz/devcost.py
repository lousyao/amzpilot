"""产品开发成本计算：全局配置、中行汇率、模板填充与下载历史。

为什么改 XML 而不是用表格库重建工作簿：
用户提供的模板是第三方长期维护的版本（v20.52.6），用 100 多个命名区域 +
``_xlfn.LET`` 公式实现 US/UK/CA/DE 四国 FBA 分段费率、淡旺季系数、佣金和
退货成本，另有「实时汇率」页对接中行牌价。任何表格库读进来再写回去都会丢
命名区域、数组常量、单元格元数据（``cm``）和绘图，公式直接变 ``#NAME?``。
这里只在 zip 层替换输入单元格，公式、样式、费率表原样保留。
"""

from __future__ import annotations

import asyncio
import json
import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import httpx
from sqlalchemy import select

from app.db.models.amz import (
    AmzCostExport,
    AmzCostSetting,
    AmzFxRate,
    AmzProduct,
    AmzProductCost,
    AmzSite,
)
from app.db.session import AsyncSessionFactory
from app.runtime.log import logger
from app.runtime.settings import get_runtime_setting

TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "product-cost-template.xlsx"
EXPORT_DIR_NAME = "cost_exports"
KEEP_DAYS = 7

# 模板「实时汇率」页用的中文币种名，和它 VLOOKUP 的键完全一致，不能改字。
CURRENCY_NAMES = {
    "USD": "美元",
    "EUR": "欧元",
    "GBP": "英镑",
    "CAD": "加拿大元",
    "JPY": "日元",
    "AUD": "澳大利亚元",
    "MXN": "墨西哥比索",
    "SGD": "新加坡元",
}
BOC_URL = "https://www.boc.cn/sourcedb/whpj/"

DEFAULT_SETTINGS: dict[str, str] = {
    # 海运费（头程）：模板第 2 行 I2-L2 的默认就是 8 元/kg
    "shipping_rate": "8",
    # 分国家覆盖，空表示沿用全局
    "shipping_overrides": "{}",
    # auto = 中行牌价，manual = 用 fx_manual
    "fx_mode": "auto",
    "fx_manual": "{}",
}

INPUT_COLUMNS = "BCDEFGHIJKLMNO W".replace(" ", "")
FORMULA_COLUMNS = "PQRSTUV"


# ---------------------------------------------------------------- 目录


def data_dir() -> Path:
    """运行时数据目录：优先 CONFIG_PATH，退回源码 config。"""
    configured = get_runtime_setting("CONFIG_PATH")
    if configured:
        return Path(str(configured))
    return Path(__file__).resolve().parents[3] / "config"


def export_dir() -> Path:
    path = data_dir() / EXPORT_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------- 全局配置


async def get_settings(db: Any, site_id: int = 1) -> dict[str, Any]:
    rows = (
        (await db.execute(select(AmzCostSetting).where(AmzCostSetting.site_id == site_id)))
        .scalars()
        .all()
    )
    values = dict(DEFAULT_SETTINGS)
    for row in rows:
        values[row.key] = row.value or ""

    def _json_float(raw: str, upper_key: bool = False) -> dict[str, float]:
        try:
            data = json.loads(raw or "{}")
        except (TypeError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        result: dict[str, float] = {}
        for key, value in data.items():
            if value in (None, ""):
                continue
            try:
                result[str(key).upper() if upper_key else str(key)] = float(value)
            except (TypeError, ValueError):
                continue
        return result

    try:
        shipping = float(values.get("shipping_rate") or 8)
    except ValueError:
        shipping = 8.0
    return {
        "site_id": site_id,
        "shipping_rate": shipping,
        "shipping_overrides": _json_float(values.get("shipping_overrides") or "{}"),
        "fx_mode": "manual" if values.get("fx_mode") == "manual" else "auto",
        "fx_manual": _json_float(values.get("fx_manual") or "{}", upper_key=True),
    }


async def save_settings(db: Any, site_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, str] = {}
    if payload.get("shipping_rate") is not None:
        updates["shipping_rate"] = str(float(payload["shipping_rate"]))
    if "shipping_overrides" in payload:
        raw = payload.get("shipping_overrides") or {}
        updates["shipping_overrides"] = json.dumps(
            {str(k): float(v) for k, v in raw.items() if v not in (None, "")}, ensure_ascii=False
        )
    if "fx_mode" in payload:
        updates["fx_mode"] = "manual" if payload.get("fx_mode") == "manual" else "auto"
    if "fx_manual" in payload:
        raw = payload.get("fx_manual") or {}
        updates["fx_manual"] = json.dumps(
            {str(k).upper(): float(v) for k, v in raw.items() if v not in (None, "")},
            ensure_ascii=False,
        )
    if updates:
        existing = {
            row.key: row
            for row in (
                (await db.execute(select(AmzCostSetting).where(AmzCostSetting.site_id == site_id)))
                .scalars()
                .all()
            )
        }
        for key, value in updates.items():
            row = existing.get(key)
            if row is None:
                db.add(AmzCostSetting(site_id=site_id, key=key, value=value))
            else:
                row.value = value
                row.updated_at = datetime.now()
        await db.commit()
    return await get_settings(db, site_id)


# ---------------------------------------------------------------- 汇率


def _parse_boc(html: str) -> list[dict[str, Any]]:
    """解析中国银行外汇牌价页：一币种一行，内容在 tr[data-currency] 上。"""
    items: list[dict[str, Any]] = []
    for match in re.finditer(
        r"<tr[^>]*data-currency=['\"]([^'\"]+)['\"][^>]*>(.*?)</tr>", html, re.S
    ):
        name = match.group(1).strip()
        cells = [
            re.sub(r"<[^>]+>", "", cell).strip()
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", match.group(2), re.S)
        ]
        if len(cells) < 6:
            continue

        def _num(value: str) -> Optional[float]:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        items.append(
            {
                "name": name,
                "spot_buy": _num(cells[1]),
                "cash_buy": _num(cells[2]),
                "spot_sell": _num(cells[3]),
                "cash_sell": _num(cells[4]),
                "mid": _num(cells[5]),
                "published_at": cells[6] if len(cells) > 6 else "",
            }
        )
    return items


async def refresh_fx(force: bool = False) -> dict[str, Any]:
    """抓中行牌价并落库；模板折算价 = 中行折算价 / 100。"""
    day_key = datetime.now().strftime("%Y-%m-%d")
    async with AsyncSessionFactory() as db:
        if not force:
            latest = (
                (await db.execute(select(AmzFxRate).order_by(AmzFxRate.fetched_at.desc())))
                .scalars()
                .first()
            )
            if latest and latest.fetched_at and latest.fetched_at.strftime("%Y-%m-%d") == day_key:
                return {
                    "success": True,
                    "cached": True,
                    "fetched_at": latest.fetched_at.isoformat(),
                }

        try:
            async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
                resp = await client.get(BOC_URL, headers={"User-Agent": "Mozilla/5.0"})
                resp.raise_for_status()
                parsed = _parse_boc(resp.text)
        except Exception as error:  # noqa: BLE001 - 外部页面不稳定，失败只提示不改旧值
            logger.warning("[amz-cost] 中行汇率抓取失败：%s", error)
            return {"success": False, "message": f"汇率抓取失败：{error}"}

        if not parsed:
            return {"success": False, "message": "汇率页解析为空，中行页面结构可能已变化"}

        wanted = {name: code for code, name in CURRENCY_NAMES.items()}
        now = datetime.now()
        existing = {row.code: row for row in (await db.execute(select(AmzFxRate))).scalars().all()}
        saved: list[str] = []
        published = ""
        for item in parsed:
            code = wanted.get(item["name"])
            if not code or item["mid"] is None:
                continue
            row = existing.get(code) or AmzFxRate(code=code)
            if code not in existing:
                db.add(row)
            row.name = item["name"]
            row.rate_to_cny = round(item["mid"] / 100, 6)
            row.spot_buy = item["spot_buy"]
            row.cash_buy = item["cash_buy"]
            row.spot_sell = item["spot_sell"]
            row.cash_sell = item["cash_sell"]
            row.source = "boc"
            row.published_at = item["published_at"]
            row.fetched_at = now
            saved.append(code)
            published = published or item["published_at"]
        await db.commit()
        return {
            "success": True,
            "cached": False,
            "codes": saved,
            "fetched_at": now.isoformat(),
            "published_at": published,
        }


async def refresh_fx_job() -> dict[str, Any]:
    """定时任务入口：12 小时一次必须真抓，不能落到当天缓存。"""
    return await refresh_fx(force=True)


async def list_fx(db: Any) -> dict[str, Any]:
    rows = (await db.execute(select(AmzFxRate).order_by(AmzFxRate.code))).scalars().all()
    return {
        "items": [
            {
                "code": row.code,
                "name": row.name or CURRENCY_NAMES.get(row.code, row.code),
                "rate_to_cny": row.rate_to_cny,
                "published_at": row.published_at,
                "fetched_at": row.fetched_at.isoformat() if row.fetched_at else None,
                "source": row.source,
            }
            for row in rows
        ]
    }


async def effective_rates(db: Any, site_id: int) -> dict[str, float]:
    """auto 用中行缓存，manual 人工值覆盖同名币种。"""
    settings = await get_settings(db, site_id)
    rates: dict[str, float] = {}
    for row in (await db.execute(select(AmzFxRate))).scalars().all():
        if row.rate_to_cny:
            rates[row.code] = float(row.rate_to_cny)
    if settings["fx_mode"] == "manual":
        rates.update(settings["fx_manual"])
    return rates


# ---------------------------------------------------------------- 导出任务


async def purge_expired(db: Any) -> int:
    """删除超过 7 天的生成文件；行保留为 expired，历史里仍能看到。"""
    rows = (
        (await db.execute(select(AmzCostExport).where(AmzCostExport.expires_at < datetime.now())))
        .scalars()
        .all()
    )
    removed = 0
    for row in rows:
        if row.file_path:
            try:
                Path(row.file_path).unlink(missing_ok=True)
                removed += 1
            except OSError as error:
                logger.warning("[amz-cost] 删除过期成本表失败 %s: %s", row.file_path, error)
        if row.status != "expired":
            row.status = "expired"
            row.file_path = ""
            row.file_size = 0
    if rows:
        await db.commit()
    return removed


def _shipping_for(settings: dict[str, Any], code: str) -> float:
    overrides = settings.get("shipping_overrides") or {}
    if code in overrides:
        return float(overrides[code])
    return float(settings.get("shipping_rate") or 8)


async def create_export(
    db: Any,
    site: AmzSite,
    asins: list[str],
    overrides: dict[str, dict[str, Any]],
) -> AmzCostExport:
    unique: list[str] = []
    for asin in asins:
        value = str(asin or "").strip().upper()
        if value and value not in unique:
            unique.append(value)
    if not unique:
        raise ValueError("请先选择商品")
    if len(unique) > 200:
        raise ValueError("单次最多 200 个商品")

    code = (site.marketplace or "US").upper()
    settings = await get_settings(db, site.id)
    shipping = _shipping_for(settings, code)
    fx = await effective_rates(db, site.id)

    products = {
        row.asin: row
        for row in (
            await db.execute(
                select(AmzProduct).where(AmzProduct.site_id == site.id, AmzProduct.asin.in_(unique))
            )
        )
        .scalars()
        .all()
    }
    costs = {
        row.asin: row
        for row in (
            await db.execute(
                select(AmzProductCost).where(
                    AmzProductCost.site_id == site.id, AmzProductCost.asin.in_(unique)
                )
            )
        )
        .scalars()
        .all()
    }

    rows: list[dict[str, Any]] = []
    for asin in unique:
        product = products.get(asin)
        cost = costs.get(asin)
        extra = overrides.get(asin) or {}
        purchase = extra.get("purchase_price")
        if purchase in (None, ""):
            purchase = cost.cost_cny if cost else None
        price = extra.get("price")
        if price in (None, ""):
            price = product.price if product else None
        rows.append(
            {
                "asin": asin,
                "title": (product.title if product else "") or "",
                "site": code,
                "price": price,
                "purchase": purchase,
                "length": extra.get("length"),
                "width": extra.get("width"),
                "height": extra.get("height"),
                "weight": extra.get("weight"),
                "coupon_type": extra.get("coupon_type") or "",
                "coupon_value": extra.get("coupon_value"),
                "backend_fba": extra.get("backend_fba"),
                "category": (product.category_name if product else "") or "",
                "note": extra.get("note") or "",
                "listed_at": product.first_seen.date() if product and product.first_seen else None,
            }
        )

    now = datetime.now()
    export = AmzCostExport(
        site_id=site.id,
        asins_json=json.dumps(unique, ensure_ascii=False),
        params_json=json.dumps(
            {"rows": rows, "fx": fx, "shipping": shipping},
            ensure_ascii=False,
            default=str,
        ),
        asin_count=len(unique),
        status="pending",
        created_at=now,
        expires_at=now + timedelta(days=KEEP_DAYS),
    )
    db.add(export)
    await db.commit()
    await db.refresh(export)
    return export


async def render_export(export_id: int) -> dict[str, Any]:
    """后台渲染：失败只写 error 字段，不把异常抛给调度器。

    每条 SQL 都用独立会话：``commit`` 会让 ORM 对象过期，跨会话边读边写会触发
    greenlet 之外的惰性加载而直接炸掉。
    """
    async with AsyncSessionFactory() as db:
        export = await db.get(AmzCostExport, export_id)
        if export is None:
            return {"success": False, "message": "任务不存在"}
        params = json.loads(export.params_json or "{}")
        asin_count = int(export.asin_count or 0)
        export.status = "running"
        await db.commit()

    rows = params.get("rows") or []
    fx = params.get("fx") or {}
    try:
        async with AsyncSessionFactory() as purge_db:
            await purge_expired(purge_db)
        file_name = (
            f"产品开发成本计算_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{asin_count}件.xlsx"
        )
        target = export_dir() / file_name
        await asyncio.to_thread(_build_xlsx, TEMPLATE_PATH, target, rows, fx)
        size = target.stat().st_size

        async with AsyncSessionFactory() as db:
            export = await db.get(AmzCostExport, export_id)
            if export is not None:
                export.file_name = file_name
                export.file_path = str(target)
                export.file_size = size
                export.status = "ready"
                export.finished_at = datetime.now()
                export.error = ""
                await db.commit()
        return {"success": True, "file": str(target)}
    except Exception as error:  # noqa: BLE001
        logger.exception("[amz-cost] 生成成本表失败 #%s", export_id)
        async with AsyncSessionFactory() as db:
            export = await db.get(AmzCostExport, export_id)
            if export is not None:
                export.status = "failed"
                export.error = str(error)[:500]
                export.finished_at = datetime.now()
                await db.commit()
        return {"success": False, "message": str(error)}


async def export_dict(row: AmzCostExport) -> dict[str, Any]:
    remain = 0.0
    if row.expires_at:
        remain = max(0.0, (row.expires_at - datetime.now()).total_seconds() / 86400)
    return {
        "id": row.id,
        "site_id": row.site_id,
        "file_name": row.file_name,
        "file_size": row.file_size,
        "asin_count": row.asin_count,
        "status": row.status,
        "error": row.error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "remain_days": round(remain, 1),
        "can_download": bool(row.file_path) and Path(row.file_path).is_file(),
    }


# ---------------------------------------------------------------- 模板填充

_CELL_RE = re.compile(r'<c\s[^>]*?r="([A-Z]+)4"[^>]*?(?:/>|>.*?</c>)', re.S)


def _cells_of_row(inner: str) -> dict[str, str]:
    return {match.group(1): match.group(0) for match in _CELL_RE.finditer(inner)}


def _style_of(cell: str) -> str:
    found = re.search(r'\bs="(\d+)"', cell)
    return found.group(1) if found else "0"


def _num_cell(column: str, row_no: int, style: str, value: Any) -> str:
    if value in (None, ""):
        return f'<c r="{column}{row_no}" s="{style}"/>'
    try:
        number = float(value)
    except (TypeError, ValueError):
        return f'<c r="{column}{row_no}" s="{style}"/>'
    if number.is_integer():
        text = str(int(number))
    else:
        text = f"{number:.6f}".rstrip("0").rstrip(".")
    return f'<c r="{column}{row_no}" s="{style}"><v>{text}</v></c>'


def _str_cell(column: str, row_no: int, style: str, value: Any) -> str:
    if value in (None, ""):
        return f'<c r="{column}{row_no}" s="{style}"/>'
    text = (
        str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    return f'<c r="{column}{row_no}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _formula_cell(cell: str, column: str, row_no: int) -> str:
    """公式列保留 <f>，去掉缓存 <v> 和字符串缓存标记，行号就地重编。"""
    body = re.sub(r"<v\b[^>]*>.*?</v>", "", cell, flags=re.S)
    body = body.replace(' t="str"', "")
    body = body.replace(f'r="{column}4"', f'r="{column}{row_no}"')
    body = re.sub(rf'\bref="({column})4"', rf'ref="\g<1>{row_no}"', body)
    if body.endswith("/>"):
        body = body[:-2] + "></c>"
    return body


def _to_serial(value: Any) -> Optional[float]:
    """Excel 日期序列号；任务参数走 JSON，日期到这里已经是字符串。"""
    if not value:
        return None
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, str):
        text = value.strip()[:19]
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                value = datetime.strptime(text, fmt).date()
                break
            except ValueError:
                continue
        else:
            return None
    if isinstance(value, date):
        return float((value - date(1899, 12, 30)).days)
    return None


def _fill_sheet1(xml: str, rows: list[dict[str, Any]]) -> str:
    """第 4 行当样板复制 N 份，删掉模板自带的示例数据行。"""
    match = re.search(r'(<row [^>]*r="4"[^>]*>)(.*?)(</row>)', xml, re.S)
    if not match:
        raise ValueError("模板缺少第 4 行样板")
    inner = match.group(2)
    cells = _cells_of_row(inner)
    styles = {column: _style_of(cell) for column, cell in cells.items()}

    cleaned = re.sub(r'<row [^>]*r="(?:[5-9]|[1-9]\d+)"[^>]*>.*?</row>', "", xml, flags=re.S)
    cleaned = cleaned.replace(match.group(0), "@@ROWS@@", 1)

    blocks: list[str] = []
    for index, row in enumerate(rows or [{}]):
        row_no = 4 + index
        parts: list[str] = []
        for column in sorted(cells):
            style = styles.get(column, "0")
            if column == "A":
                # 图片列留空：写 IMAGE() 公式在老版 Excel/WPS 会直接 #NAME?
                parts.append(f'<c r="{column}{row_no}" s="{style}"/>')
            elif column == "B":
                parts.append(_str_cell(column, row_no, style, row.get("title")))
            elif column == "C":
                parts.append(_str_cell(column, row_no, style, row.get("site")))
            elif column == "D":
                parts.append(_str_cell(column, row_no, style, row.get("asin")))
            elif column == "E":
                parts.append(_str_cell(column, row_no, style, row.get("note")))
            elif column == "F":
                parts.append(_num_cell(column, row_no, style, _to_serial(row.get("listed_at"))))
            elif column == "G":
                parts.append(_num_cell(column, row_no, style, row.get("price")))
            elif column == "H":
                parts.append(_num_cell(column, row_no, style, row.get("purchase")))
            elif column == "I":
                parts.append(_num_cell(column, row_no, style, row.get("length")))
            elif column == "J":
                parts.append(_num_cell(column, row_no, style, row.get("width")))
            elif column == "K":
                parts.append(_num_cell(column, row_no, style, row.get("height")))
            elif column == "L":
                parts.append(_num_cell(column, row_no, style, row.get("weight")))
            elif column == "M":
                parts.append(_str_cell(column, row_no, style, row.get("coupon_type")))
            elif column == "N":
                parts.append(_num_cell(column, row_no, style, row.get("coupon_value")))
            elif column == "O":
                parts.append(_num_cell(column, row_no, style, row.get("backend_fba")))
            elif column == "W":
                parts.append(_str_cell(column, row_no, style, row.get("category")))
            elif column in FORMULA_COLUMNS:
                parts.append(_formula_cell(cells[column], column, row_no))
            else:
                parts.append(cells[column].replace(f'r="{column}4"', f'r="{column}{row_no}"'))
        blocks.append(
            f'<row r="{row_no}" spans="1:23" ht="60" customHeight="1">{"".join(parts)}</row>'
        )

    dimension = f"A1:W{3 + len(blocks)}"
    cleaned = re.sub(r'<dimension ref="[^"]*"', f'<dimension ref="{dimension}"', cleaned, count=1)
    return cleaned.replace("@@ROWS@@", "".join(blocks), 1)


def _fmt(value: float, digits: int = 6) -> str:
    """去掉 Excel 会嫌弃的浮点尾巴（46369.000000000004 这类）。"""
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")


def _fill_fx_sheet(xml: str, shared: list[str], rates: dict[str, float]) -> str:
    """把中行牌价写进「实时汇率」页：只改折算价、日期、时间和 1RMB 折算列。"""
    if not rates:
        return xml

    today_serial = _to_serial(date.today()) or 0.0
    now = datetime.now()
    fraction = (now.hour * 3600 + now.minute * 60 + now.second) / 86400

    def _row_text(body: str) -> str:
        first = re.search(r'<c\s[^>]*?r="A\d+"[^>]*?(?:/>|>.*?</c>)', body, re.S)
        if not first:
            return ""
        cell = first.group(0)
        if 't="s"' in cell:
            ref = re.search(r"<v>(\d+)</v>", cell)
            if ref and int(ref.group(1)) < len(shared):
                return shared[int(ref.group(1))].strip()
            return ""
        return re.sub(r"<[^>]+>", "", cell).strip()

    def _replace(match: re.Match[str]) -> str:
        row_no, attrs, body = match.group(1), match.group(2), match.group(3)
        name = _row_text(body)
        updates: dict[str, float] = {"G": today_serial, "H": fraction}
        for code, rate in rates.items():
            if CURRENCY_NAMES.get(code) == name:
                updates["F"] = round(rate * 100, 4)
                updates["I"] = round(rate, 6)
                break
        for column, value in updates.items():
            cell_pattern = rf'<c\s[^>]*?r="{column}{row_no}"[^>]*?(?:/>|>.*?</c>)'
            found = re.search(cell_pattern, body, re.S)
            if not found:
                continue
            style = _style_of(found.group(0))
            new_cell = f'<c r="{column}{row_no}" s="{style}"><v>{_fmt(value)}</v></c>'
            body = body.replace(found.group(0), new_cell, 1)
        return f'<row r="{row_no}"{attrs}>{body}</row>'

    return re.sub(r'<row r="(\d+)"([^>]*)>(.*?)</row>', _replace, xml, flags=re.S)


def _build_xlsx(template: Path, target: Path, rows: list[dict[str, Any]], fx: dict[str, float]) -> None:
    if not template.is_file():
        raise FileNotFoundError(f"成本模板缺失：{template}")
    with zipfile.ZipFile(template) as zin:
        payload = {item.filename: zin.read(item.filename) for item in zin.infolist()}

    sheet1 = payload["xl/worksheets/sheet1.xml"].decode("utf-8")
    payload["xl/worksheets/sheet1.xml"] = _fill_sheet1(sheet1, rows).encode("utf-8")

    if "xl/worksheets/sheet2.xml" in payload:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in payload:
            text = payload["xl/sharedStrings.xml"].decode("utf-8")
            shared = [
                re.sub(r"<[^>]+>", "", item)
                for item in re.findall(r"<si>(.*?)</si>", text, re.S)
            ]
        sheet2 = payload["xl/worksheets/sheet2.xml"].decode("utf-8")
        payload["xl/worksheets/sheet2.xml"] = _fill_fx_sheet(sheet2, shared, fx).encode("utf-8")

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in payload.items():
            zout.writestr(name, data)
