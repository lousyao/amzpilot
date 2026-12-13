"""Amazon 商品详情补全与排队消费。

榜单卡片只覆盖浅字段。自选库/竞品库/选品库要求 A+、五点、详细描述和评论，
因此这里单独维护 ``amz_product_details``：

- 添加 ASIN 时只入队，不在 API 请求里等待 Amazon；
- 后台 worker 每分钟消费少量 pending，按站点请求间隔串行访问，避免放大风控；
- 每天把三个商品库引用的 ASIN 重置为 pending，刷新一次完整详情。

评论页需要 Amazon 登录态；未登录时记录 ``login_required``，不伪造评论。
"""

from __future__ import annotations

import asyncio
import json
import random
import re
from datetime import datetime, timedelta
from typing import Any, Optional

from bs4 import BeautifulSoup
from sqlalchemy import func, select, update

from app.application.amz.cdp import fetch_html as cdp_fetch_html
from app.application.amz.collector import AmazonCollector, SiteConfig
from app.application.amz.internal_browser import (
    cdp_address,
    cdp_enabled,
    detail_channel,
    fetch_html as internal_browser_fetch_html,
    looks_blocked,
    browser_wait_ms,
)
from app.application.amz.site import merged_settings
from app.db.models.amz import (
    AmzLibraryItem,
    AmzProduct,
    AmzProductCategory,
    AmzProductDetail,
    AmzProductRevision,
    AmzSite,
    AmzSnapshot,
)
from app.db.session import AsyncSessionFactory
from app.runtime.log import logger
from app.runtime.stop import runtime_stop_state

_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
_DETAIL_LOCK = asyncio.Lock()
_NUMBER_RE = re.compile(r"[\d,]+(?:\.\d+)?")
_BSR_RE = re.compile(
    r"#([\d,]+)\s+in\s+([A-Za-z0-9][A-Za-z0-9 &'’./+\-]*?)"
    r"(?=\s*(?:#|\(|ASIN|Customer Reviews|Date First|$))",
    re.IGNORECASE,
)
_INVALID_IMAGE = "grey-pixel.gif"


def _json(value: Any) -> str:
    """统一 JSON 序列化，避免中文被转义。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(value: str, fallback: Any) -> Any:
    """读取 JSON，坏数据回退。"""
    try:
        return json.loads(value) if value else fallback
    except (TypeError, ValueError):
        return fallback


def _text(node: Any, separator: str = " ") -> str:
    """安全提取文本。"""
    if node is None:
        return ""
    return re.sub(r"\s+", " ", node.get_text(separator, strip=True)).strip()


def _number(value: str) -> Optional[float]:
    """从价格/评分文本提取数字。"""
    match = _NUMBER_RE.search(value or "")
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def _integer(value: str) -> Optional[int]:
    """从“1,234 ratings”提取整数。"""
    number = _number(value)
    return int(number) if number is not None else None


def _first_price(soup: BeautifulSoup) -> tuple[Optional[float], Optional[float]]:
    """返回当前价与划线价。"""
    price_selectors = (
        "#corePrice_feature_div .a-price .a-offscreen",
        "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
        "#price_inside_buybox",
        "#priceblock_ourprice",
        "#priceblock_dealprice",
        ".a-price .a-offscreen",
    )
    price = None
    for selector in price_selectors:
        node = soup.select_one(selector)
        if node and _number(_text(node)) is not None:
            price = _number(_text(node))
            break
    list_price = None
    for selector in (
        ".basisPrice .a-offscreen",
        "#listPrice .a-offscreen",
        "#priceblock_listprice",
    ):
        node = soup.select_one(selector)
        if node and _number(_text(node)) is not None:
            list_price = _number(_text(node))
            break
    # 划线价必须高于现价，否则是页面上的同名价格块，不能当“原价”
    if list_price is not None and price is not None and list_price <= price:
        list_price = None
    return price, list_price


def _coupon(soup: BeautifulSoup, price: Optional[float]) -> tuple[str, Optional[float]]:
    """解析 Coupon 文案与券后价。没有券时返回空值，不编造。"""
    text = ""
    for selector in (
        "#couponBadge",
        "#promoPriceBlockMessage_feature_div .a-color-success",
        "#promoPriceBlockMessage_feature_div",
        '[data-csa-c-content-id*="coupon"]',
        ".couponBadge",
    ):
        node = soup.select_one(selector)
        if node:
            text = _text(node)
            if text:
                break
    if not text:
        node = soup.find(string=re.compile(r"with coupon|apply .{0,3}\$?\d", re.I))
        if node:
            text = str(node).strip()
    text = re.sub(r"\s+", " ", text).strip()[:120]
    if not text or price is None:
        return text, None
    percent = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    if percent:
        value = price * (1 - float(percent.group(1)) / 100)
        return text, round(value, 2) if value > 0 else None
    amount = re.search(r"\$\s*(\d+(?:\.\d+)?)", text)
    if amount:
        value = price - float(amount.group(1))
        return text, round(value, 2) if value > 0 else None
    return text, None


def _prime_price(soup: BeautifulSoup) -> Optional[float]:
    """Prime 专属价。多数商品没有独立 Prime 价，取不到就返回 None。"""
    for selector in (
        "#prime-price",
        "#primePriceFeature_div .a-offscreen",
        '[data-csa-c-content-id*="prime-price"] .a-offscreen',
        ".prime-price",
    ):
        node = soup.select_one(selector)
        if node:
            value = _number(_text(node))
            if value:
                return value
    return None


def _rating_reviews(soup: BeautifulSoup) -> tuple[Optional[float], Optional[int]]:
    """解析星级与评价数。"""
    rating = None
    node = soup.select_one("#acrPopover")
    if node:
        rating = _number(node.get("title", "") or _text(node))
    if rating is None:
        node = soup.select_one("span.a-icon-alt")
        if node:
            rating = _number(_text(node))
    reviews = None
    node = soup.select_one("#acrCustomerReviewText")
    if node:
        reviews = _integer(node.get("aria-label", "") or _text(node))
    if reviews is None:
        node = soup.select_one('[data-hook="total-review-count"], #reviewsMedley .a-size-base')
        if node:
            reviews = _integer(_text(node))
    return rating, reviews


def _brand(soup: BeautifulSoup) -> str:
    """解析品牌/店铺名。"""
    node = soup.select_one("#bylineInfo")
    value = _text(node)
    value = re.sub(r"^Brand:\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"^Visit the\s+", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+Store$", "", value, flags=re.IGNORECASE)
    value = value.strip(" .")
    if value and value.lower() not in {"brand", "visit the store"}:
        return value
    node = soup.select_one("#brand")
    return _text(node) if node else ""


def _landing_image(soup: BeautifulSoup) -> str:
    """取主图最高分辨率地址。"""
    node = soup.select_one("#landingImage")
    if not node:
        return ""
    dynamic = node.get("data-a-dynamic-image")
    if dynamic:
        try:
            values = json.loads(dynamic)
            if values:
                best = max(
                    values.items(),
                    key=lambda item: (item[1][0] if len(item[1]) > 0 else 0)
                    * (item[1][1] if len(item[1]) > 1 else 0),
                )
                return best[0]
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    for attr in ("data-old-hires", "hiRes", "src"):
        value = node.get(attr)
        if value:
            return re.sub(r"\._AC_[A-Z0-9_,]+\.", ".", value)
    return ""


def _gallery_images(soup: BeautifulSoup, landing: str) -> list[str]:
    """解析主图与缩略图，缩略图提升到 500px。"""
    images = [landing] if landing else []
    for node in soup.select("#altImages img"):
        src = node.get("src") or node.get("data-src") or ""
        if not src or _INVALID_IMAGE in src:
            continue
        src = re.sub(r"\._SS\d+_", "._SL500_", src)
        src = re.sub(r"\._AC_US\d+_", "._AC_SL500_", src)
        if src not in images:
            images.append(src)
    return images[:12]


def _bullets(soup: BeautifulSoup) -> list[str]:
    """五点描述。"""
    values: list[str] = []
    for node in soup.select(
        "#feature-bullets li .a-list-item, #feature-bullets li, "
        "#featurebullets_feature_div li .a-list-item, #featurebullets_feature_div li"
    ):
        value = _text(node)
        if not value or value.lower() in {"make sure this fits by entering your model number."}:
            continue
        if value not in values:
            values.append(value)
    return values[:12]


def _description(soup: BeautifulSoup, aplus_text: str) -> str:
    """详细描述；新版页面可能把描述并进 A+，此时回退 A+ 文本。"""
    for selector in ("#productDescription", "#bookDescription_feature_div"):
        text = _text(soup.select_one(selector))
        if text:
            return text
    node = soup.select_one("#productDescription_feature_div")
    text = _text(node)
    if text and text.lower() not in {"product description", "description"}:
        return text
    if aplus_text:
        # A+ 通常以 “Product description” 开头，去掉标题，保留正文。
        return re.sub(r"^Product description\s*", "", aplus_text, flags=re.IGNORECASE)[:8000]
    return ""


def _aplus(soup: BeautifulSoup) -> tuple[str, str, list[dict[str, Any]]]:
    """返回 A+ 原文、文本和可渲染块（图片 + 段落）。"""
    node = soup.select_one("#aplus")
    if not node:
        return "", "", []
    for style in node.select("style, script, noscript"):
        style.decompose()
    html = str(node)[:1_200_000]
    aplus_text = _text(node)
    blocks: list[dict[str, Any]] = []
    seen_text: set[str] = set()
    for item in node.select("img"):
        src = item.get("data-src") or item.get("src") or ""
        if not src or _INVALID_IMAGE in src:
            continue
        if src.startswith("//"):
            src = "https:" + src
        if src.startswith("/"):
            src = "https://www.amazon.com" + src
        blocks.append({"type": "image", "url": src})
        if len([block for block in blocks if block["type"] == "image"]) >= 24:
            break
    for item in node.select("h1, h2, h3, h4, p, li"):
        value = _text(item)
        if len(value) < 30 or value in seen_text:
            continue
        seen_text.add(value)
        blocks.append({"type": "text", "text": value})
        if len([block for block in blocks if block["type"] == "text"]) >= 36:
            break
    return html, aplus_text, blocks[:60]


def _attributes(soup: BeautifulSoup) -> dict[str, str]:
    """提取商品信息表，保留可展示的键值。"""
    attrs: dict[str, str] = {}

    def add(key: str, value: str) -> None:
        key = re.sub(r"\s+", " ", key).strip(" :")
        value = re.sub(r"\s+", " ", value).strip()
        if not key or not value or key in attrs:
            return
        if len(key) > 60 or len(value) > 300:
            return
        if key.lower().startswith(("feedback", "would you like", "customer reviews")):
            return
        attrs[key] = value

    for row in soup.select(
        "#prodDetails table tr, #productOverview_feature_div table tr, "
        "#productFactsDesktopExpander table tr, #productFactsDesktop_feature_div table tr"
    ):
        cells = row.select("td, th")
        if len(cells) >= 2:
            add(_text(cells[0]), _text(cells[1]))

    # Amazon Haul 新版详情把参数放在 haul-productFacts-desktop-row。
    for row in soup.select(".haul-productFacts-desktop-row"):
        label = row.select_one(".haul-productFacts-desktop-label")
        value = row.select_one(".haul-productFacts-desktop-value")
        if label and value:
            add(_text(label), _text(value))

    for item in soup.select("#detailBullets_feature_div li"):
        text = _text(item)
        if ":" in text:
            key, value = text.split(":", 1)
            add(key.replace("\u200e", "").replace("\u200f", ""), value)
    return {key: value for key, value in list(attrs.items())[:40]}


def _best_sellers_rank(soup: BeautifulSoup) -> tuple[Optional[int], str, Optional[int], str]:
    """解析大类/子类 BSR；Amazon 详情页只给一个主 BSR 和若干子排名。"""
    chunks = []
    for selector in ("#prodDetails", "#detailBullets_feature_div", "#productDetails_detailBullets_sections1"):
        node = soup.select_one(selector)
        if node:
            chunks.append(_text(node))
    text = " ".join(chunks)
    if not text:
        text = _text(soup.select_one("#productDetails_feature_div")) or _text(soup)
    matches = _BSR_RE.findall(text)
    root = int(matches[0][0].replace(",", "")) if matches else None
    root_name = matches[0][1].strip(" .") if matches else ""
    sub = int(matches[1][0].replace(",", "")) if len(matches) > 1 else None
    sub_name = matches[1][1].strip(" .") if len(matches) > 1 else ""
    return root, root_name, sub, sub_name


def _category_path(soup: BeautifulSoup) -> tuple[list[str], list[str]]:
    """从面包屑解析类目路径和 node id。"""
    names: list[str] = []
    nodes: list[str] = []
    for node in soup.select("#wayfinding-breadcrumbs_feature_div a"):
        name = _text(node)
        if not name:
            continue
        href = node.get("href") or ""
        match = re.search(r"(?:node=|/bestsellers/.*?/|/gp/bestsellers/.*?/)(\d{4,})", href)
        names.append(name)
        nodes.append(match.group(1) if match else "")
    return names, nodes


def _date_first_available(attrs: dict[str, str]) -> str:
    """取上架日期文本。"""
    for key in ("Date First Available", "First Available", "Release Date"):
        if key in attrs:
            return attrs[key]
    return ""


def _manufacture_year(attrs: dict[str, str]) -> str:
    """新版详情页常常没有上架日期，只留制造年份；仅作为粗粒度兜底。"""
    for key in ("Manufacture Year", "Manufacturer Year", "Model Year"):
        value = attrs.get(key)
        if value and re.fullmatch(r"\d{4}", value.strip()):
            return value.strip()
    return ""


def _bought_signal(soup: BeautifulSoup) -> tuple[Optional[int], str, str]:
    """解析「近月销量」文案；必须排除快速查看浮层的周口径。

    返回 ``(数量, 原文, 周期)``，周期为 ``month`` / ``week`` / 空。
    """
    # 快速查看浮层写的是 past week，和主页面 past month 口径不同。
    for selector in (
        "#productQuickView_feature_div",
        "#a-popover-pqvOverlay",
        "#pqv-bought-in-last-month",
    ):
        for node in soup.select(selector):
            node.decompose()

    scope = soup.select_one("#centerCol") or soup.select_one("#ppd") or soup
    text = _text(scope)
    match = re.search(
        r"([\d][\d,.]*)\s*([KkMm]?)\+?\s*bought in past (month|week)", text, re.IGNORECASE
    )
    if not match:
        return None, "", ""
    raw = f"{match.group(1)}{match.group(2)}+ bought in past {match.group(3)}"
    amount = float(match.group(1).replace(",", ""))
    suffix = match.group(2).lower()
    if suffix == "k":
        amount *= 1000
    elif suffix == "m":
        amount *= 1_000_000
    return int(amount), raw, match.group(3).lower()


def _offer_info(soup: BeautifulSoup) -> tuple[str, str, str]:
    """解析发货方/卖家，并派生履约方式 AMZ / FBA / FBM / UNKNOWN。"""
    ships = ""
    for selector in (
        '[offer-display-feature-name="desktop-fulfiller-info"] .offer-display-feature-text',
        "#fulfillerInfoFeature_feature_div .offer-display-feature-text",
    ):
        node = soup.select_one(selector)
        if node:
            ships = _text(node)
            break

    sold = ""
    for selector in (
        '[offer-display-feature-name="desktop-merchant-info"] .offer-display-feature-text',
        "#merchantInfoFeature_feature_div .offer-display-feature-text",
        "#sellerProfileTriggerId",
    ):
        node = soup.select_one(selector)
        if node:
            sold = _text(node)
            break

    if not ships or not sold:
        box = _text(soup.select_one("#tabular-buybox, #buybox"))
        if box:
            ships = ships or (_re_first(box, r"Ships from\s+([^\n]{1,60}?)\s+Sold by") or "")
            sold = sold or (_re_first(box, r"Sold by\s+([^\n]{1,60})") or "")

    # 卖家区块常把「10k+ Orders fulfilled」「1+ Years on Amazon」一起塞进来，截断成卖家名。
    sold = re.split(r"\s+\d[\d,.]*[kK]?\+?\s*Orders fulfilled|\s+\d+\+?\s*Years on Amazon", sold)[0]
    sold = sold.strip(" .")

    ships_l = ships.lower().strip()
    sold_l = sold.lower().strip()
    sold_is_amazon = sold_l.startswith("amazon")
    if "amazon" in ships_l:
        fulfillment = "AMZ" if sold_is_amazon else "FBA"
    elif ships_l:
        fulfillment = "FBM"
    else:
        fulfillment = "UNKNOWN"
    return ships[:120], sold[:120], fulfillment


def _re_first(text: str, pattern: str) -> Optional[str]:
    match = re.search(pattern, text, re.IGNORECASE)
    return match.group(1).strip() if match else None


def _listed_days(date_text: str) -> Optional[int]:
    """按上架日期估算上架天数。"""
    if not date_text:
        return None
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return max(0, (datetime.now() - datetime.strptime(date_text.strip(), fmt)).days)
        except ValueError:
            continue
    return None


_DIMENSION_LABELS = {
    "size_name": "尺寸",
    "color_name": "颜色",
    "style_name": "款式",
    "pattern_name": "图案",
    "flavor_name": "口味",
    "item_package_quantity": "包装数量",
    "number_of_items": "件数",
    "customer_package_type": "包装类型",
    "configuration": "配置",
}


def _variations(soup: BeautifulSoup, asin: str) -> dict[str, Any]:
    """解析变体（颜色/尺寸等）矩阵。

    Amazon 新版详情把变体数据塞在 ``twister-js-init-dpx-data`` 脚本里的
    ``dimensionValuesDisplayData``（ASIN → 各维度取值），老版则是
    ``#twister li[data-defaultasin]``。两条路都试，拿不到就返回空，不造假。

    同一份页面里 ``#inline-twister-row-*`` 还会给每个色块带缩略图和价格
    （实测 color 行 5 个色块里 4 个有 img、2 个有价），这里一并取出来，
    拿不到的保持 None，由详情接口回落到本地库或入队补采。
    """
    html = str(soup)
    dimensions: list[str] = []
    match = re.search(r'"dimensionsDisplay"\s*:\s*\[([^\]]*)\]', html) or re.search(
        r'"dimensions"\s*:\s*\[([^\]]*)\]', html
    )
    if match:
        dimensions = [item.strip().strip('"') for item in match.group(1).split(",") if item.strip()]
    dimensions = [_DIMENSION_LABELS.get(name, name) for name in dimensions]

    # 色块自带的主图与价格：只在 inline twister 里有，按 ASIN 建表后统一回填。
    # 新版页面色块的属性是 data-asin，老版是 data-defaultasin，两个都认。
    swatch_meta: dict[str, dict[str, Any]] = {}
    for row in soup.select("[id^='inline-twister-row']"):
        for node in row.select("li"):
            found = (node.get("data-asin") or node.get("data-defaultasin") or "").strip().upper()
            if not found or found in swatch_meta:
                continue
            img = node.select_one("img")
            image = ""
            if img:
                image = (img.get("src") or img.get("data-src") or "").strip()
            price_node = node.select_one(".a-color-price, .a-price .a-offscreen, .a-offscreen")
            price = _number(price_node.get_text(" ", strip=True)) if price_node else None
            if price is None:
                price_match = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", node.get_text(" ", strip=True))
                price = _number(price_match.group(1)) if price_match else None
            swatch_meta[found] = {"image": image, "price": price}

    items: list[dict[str, Any]] = []
    block = re.search(r'"dimensionValuesDisplayData"\s*:\s*\{(.*?)\}', html, re.S)
    if block:
        for found_asin, values in re.findall(r'"(B0[A-Z0-9]{8})"\s*:\s*\[([^\]]*)\]', block.group(1)):
            parsed_values = [value.strip().strip('"') for value in values.split(",") if value.strip()]
            items.append({"asin": found_asin, "values": parsed_values})

    if not items:
        for node in soup.select("#twister li[data-defaultasin]"):
            found_asin = (node.get("data-defaultasin") or "").strip()
            if not found_asin:
                continue
            label = (node.get("title") or _text(node) or "").strip()
            items.append({"asin": found_asin, "values": [label] if label else []})

    seen: set[str] = set()
    unique: list[dict[str, Any]] = []

    def _clean_values(values: list[str]) -> list[str]:
        """Amazon 的颜色标签常粘着容量数字（如 ``Red160``），去掉尾部重复数字。"""
        tokens = {re.sub(r"\D", "", value) for value in values if re.sub(r"\D", "", value)}
        cleaned: list[str] = []
        for value in values:
            text = value.strip()
            for token in tokens:
                if token and text.endswith(token) and len(text) > len(token):
                    head = text[: -len(token)].strip()
                    if head:
                        text = head
                    break
            cleaned.append(text)
        return cleaned

    for item in items:
        key = item["asin"].upper()
        if key in seen:
            continue
        seen.add(key)
        meta = swatch_meta.get(key) or {}
        unique.append(
            {
                "asin": key,
                "values": _clean_values(item["values"]),
                "selected": key == asin.upper(),
                "image": meta.get("image") or "",
                "price": meta.get("price"),
            }
        )
    if not unique:
        return {}
    if not dimensions:
        depth = max(len(item["values"]) for item in unique)
        dimensions = [f"维度{index + 1}" for index in range(depth)]
    return {"dimensions": dimensions, "count": len(unique), "items": unique}


def _sims_containers(soup: BeautifulSoup, prefix: str) -> list[Any]:
    """按容器 id 前缀找出推荐轮播区块。

    Amazon 的相似位是 ``sims-simsContainer_feature_div_0/1/2``（每个区块
    6 张 ``.a-carousel-card``），广告位是 ``sims-sponsoredProducts_feature_div_*``
    与 ``#sp_detail``。没有对应区块时返回空列表，不拼凑。
    """
    return [node for node in soup.select("[id]") if (node.get("id") or "").startswith(prefix)]


def _carousel_items(containers: list[Any], limit: int = 24) -> list[dict[str, Any]]:
    """把轮播区块里的卡片解析成商品卡；字段缺失留空。"""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node in containers:
        for card in node.select(".a-carousel-card"):
            link = card.select_one("a[href*='/dp/'], a[href*='/gp/product/']")
            if not link:
                continue
            found = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", link.get("href") or "")
            if not found:
                continue
            asin = found.group(1).upper()
            if asin in seen:
                continue
            seen.add(asin)
            img = card.select_one("img")
            image = ""
            if img:
                image = (img.get("src") or img.get("data-src") or "").strip()
            price_node = card.select_one(".a-price .a-offscreen, .a-color-price")
            rating_node = card.select_one(".a-icon-alt")
            # 相似位卡片的标题不一定在 span 里：本页样本整块没有 .a-truncate-full，
            # 商品名只出现在图片 alt 上，纯文本 span 拿到的是「Get it as soon as ...」配送文案。
            title_node = card.select_one(".a-truncate-full")
            title = (title_node.get_text(" ", strip=True) if title_node else "").strip()
            if len(title) < 8:
                for cand in card.select("a.a-link-normal span, .a-size-base-plus, .a-size-base"):
                    text = cand.get_text(" ", strip=True)
                    if len(text) > 12 and not text.lower().startswith("get it as soon"):
                        title = text
                        break
            if len(title) < 8 and img:
                title = (img.get("alt") or "").strip()
            items.append(
                {
                    "asin": asin,
                    "title": title,
                    "image_url": image,
                    "price": _number(price_node.get_text(" ", strip=True)) if price_node else None,
                    "rating": _number(rating_node.get_text(" ", strip=True)) if rating_node else None,
                    "url": f"https://www.amazon.com/dp/{asin}",
                }
            )
            if len(items) >= limit:
                return items
    return items


def _similar_products(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """详情页真实「相似产品」位（sims-simsContainer_feature_div_*）。"""
    return _carousel_items(_sims_containers(soup, "sims-simsContainer_feature_div_"))


def _sponsored_products(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """详情页真实「广告」位；本页没有该区块时返回空列表，不用本地样本顶替。"""
    items = _carousel_items(_sims_containers(soup, "sims-sponsoredProducts"))
    if items:
        return items
    return _carousel_items(_sims_containers(soup, "sp_detail"))


def parse_detail_html(html: str, asin: str) -> dict[str, Any]:
    """解析 Amazon 商品详情页；字段缺失保持空值，不伪造。"""
    soup = BeautifulSoup(html, "lxml")
    if soup.select_one("#captcha-container, form[action*='validateCaptcha']"):
        raise RuntimeError("详情页命中 Amazon 验证码")
    title = _text(soup.select_one("#productTitle"))
    if not title:
        raise RuntimeError("详情页没有商品标题，可能被登录页或风控页拦截")

    price, list_price = _first_price(soup)
    coupon_text, coupon_price = _coupon(soup, price)
    prime_price = _prime_price(soup)
    rating, reviews = _rating_reviews(soup)
    landing = _landing_image(soup)
    bullets = _bullets(soup)
    aplus_html, aplus_text, aplus_blocks = _aplus(soup)
    description = _description(soup, aplus_text)
    attrs = _attributes(soup)
    bsr_root, bsr_root_name, bsr_sub, bsr_sub_name = _best_sellers_rank(soup)
    path_names, path_nodes = _category_path(soup)
    category_name = path_names[-1] if path_names else ""

    availability = _text(soup.select_one("#availability"))
    seller = _text(
        soup.select_one(
            '[data-csa-c-content-id="desktop-merchant-info"] .a-size-medium.a-text-bold, '
            "#merchant-info, #sellerProfileTriggerId"
        )
    )
    if seller.lower().startswith("learn more about the seller"):
        seller = ""

    bought_count, bought_text, bought_period = _bought_signal(soup)
    ships_from, sold_by, fulfillment = _offer_info(soup)
    manufacture_year = _manufacture_year(attrs)
    variations = _variations(soup, asin)
    # 详情页真实的「相似产品」与「广告」位。没有对应区块就是空列表，
    # 由接口层决定回落到本地样本还是留空，解析层不编造商品。
    similar_products = _similar_products(soup)
    sponsored_products = _sponsored_products(soup)

    return {
        "asin": asin,
        "title": title,
        "brand": _brand(soup),
        "image_url": landing,
        "images": _gallery_images(soup, landing),
        "product_url": f"https://www.amazon.com/dp/{asin}",
        "price": price,
        "list_price": list_price,
        "prime_price": prime_price,
        "coupon_text": coupon_text,
        "coupon_price": coupon_price,
        "highlight": (attrs.get("Item Highlight") or ""),
        "rating": rating,
        "reviews": reviews,
        "bullets": bullets,
        "description": description,
        "aplus_html": aplus_html,
        "aplus_text": aplus_text,
        "aplus_blocks": aplus_blocks,
        "attributes": attrs,
        "bsr_root": bsr_root,
        "bsr_root_name": bsr_root_name,
        "bsr_sub": bsr_sub,
        "bsr_sub_name": bsr_sub_name,
        "category_name": category_name,
        "category_path": path_names,
        "category_nodes": path_nodes,
        "date_first_available": _date_first_available(attrs),
        "listed_days": _listed_days(_date_first_available(attrs)),
        "manufacture_year": manufacture_year,
        "bought_count": bought_count,
        "bought_text": bought_text,
        "bought_period": bought_period,
        "ships_from": ships_from,
        "sold_by": sold_by,
        "fulfillment": fulfillment,
        "availability": availability,
        "seller": seller,
        "variations": variations,
        "similar": similar_products,
        "sponsored": sponsored_products,
    }


def parse_review_html(html: str) -> tuple[list[dict[str, Any]], str, str]:
    """解析评论页；需要登录或没有评论时返回状态，不造假。"""
    soup = BeautifulSoup(html, "lxml")
    lowered = html.lower()
    if "sign in" in lowered and (
        soup.select_one("#ap_signin_form, #signInSubmit")
        or "sign in or create account" in lowered
    ):
        return [], "login_required", "Amazon 评论页需要登录，当前 Cookie 没有登录态"
    if "no customer reviews" in lowered:
        return [], "none", ""

    blocks = soup.select('[data-hook="review"]')
    items: list[dict[str, Any]] = []
    for block in blocks[:10]:
        title_node = block.select_one('[data-hook="review-title"]')
        body_node = block.select_one('[data-hook="review-body"]')
        rating_node = block.select_one('[data-hook="review-star-rating"] .a-icon-alt, .review-rating .a-icon-alt')
        date_node = block.select_one('[data-hook="review-date"]')
        author_node = block.select_one(".a-profile-name, [data-hook='review-author']")
        verified_node = block.select_one('[data-hook="avp-badge"]')
        items.append(
            {
                "title": _text(title_node),
                "body": _text(body_node),
                "rating": _number(_text(rating_node)),
                "date": _text(date_node),
                "author": _text(author_node),
                "verified": bool(verified_node),
            }
        )
    if not items:
        return [], "unavailable", "评论页已返回，但没有解析到评论块"
    return items, "ready", ""


async def _fetch_reviews(site: SiteConfig, asin: str) -> tuple[list[dict[str, Any]], str, str]:
    """抓评论首页；失败只影响评论，不使整个详情失败。"""
    collector = AmazonCollector(site, run_id=0)
    url = (
        f"{site.base_url}/product-reviews/{asin}/"
        "?reviewerType=all_reviews&pageNumber=1&formatType=current_format"
    )
    try:
        if detail_channel(site) != "http":
            try:
                html = await internal_browser_fetch_html(
                    site,
                    url,
                    wait_selector="#cm_cr-review_list, #reviewsMedley, #histogramTable",
                    ready_selector="#cm_cr-review_list, #reviewsMedley",
                    wait_ms=browser_wait_ms(site),
                )
                if html and not looks_blocked(html):
                    return parse_review_html(html)
            except Exception as error:  # noqa: BLE001
                logger.warning(f"[amz-detail] 内置浏览器抓评论失败，回落 httpx {asin}: {error}")
        async with await collector._client() as client:
            html = await collector._fetch(client, url)
        return parse_review_html(html)
    except Exception as error:
        logger.warning(f"[amz-detail] 评论抓取失败 {asin}: {error}")
        return [], "error", str(error)[:500]


async def _fetch_detail(site: SiteConfig, asin: str) -> str:
    """抓取商品详情页 HTML。

    正式通道是 AmzPilot 内置浏览器（程序自带 Chromium，站点 Cookie/UA/代理生效）；
    CDP 只在「设定 → 站点 → 站点选项」打开调试开关、或站点自己开了 ``use_cdp`` 时使用；
    ``detail_channel=http`` 或前面通道都失败时才回落到 httpx。
    """
    url = f"{site.base_url}/dp/{asin}?th=1&psc=1"
    settings_map = site.settings or {}
    channel = detail_channel(site)

    if cdp_enabled(site) or channel == "cdp":
        try:
            html = await cdp_fetch_html(
                url,
                wait_seconds=float(settings_map.get("cdp_wait_seconds") or 3),
                base_url=cdp_address(site),
            )
            if html and "productTitle" in html and not looks_blocked(html):
                return html
            logger.warning(f"[amz-detail] CDP 返回疑似风控页，改用内置浏览器：{asin}")
        except Exception as error:  # noqa: BLE001
            logger.warning(f"[amz-detail] CDP 抓取失败，改用内置浏览器：{asin} {error}")

    if channel != "http":
        try:
            html = await internal_browser_fetch_html(
                site,
                url,
                wait_selector=(
                    "#prodDetails, #detailBullets_feature_div, table.prodDetTable, "
                    "#productDetails_techSpec_section_1, #productOverview_feature_div"
                ),
                wait_ms=browser_wait_ms(site),
            )
            if html and "productTitle" in html and not looks_blocked(html):
                return html
            logger.warning(f"[amz-detail] 内置浏览器返回疑似风控页，回落 httpx：{asin}")
        except Exception as error:  # noqa: BLE001
            logger.warning(f"[amz-detail] 内置浏览器抓取失败，回落 httpx：{asin} {error}")

    collector = AmazonCollector(site, run_id=0)
    async with await collector._client() as client:
        return await collector._fetch(client, url)


async def _upsert_product(
    db: Any,
    site_id: int,
    parsed: dict[str, Any],
) -> None:
    """把详情页字段回写商品主表，榜单已有记录则更新。"""
    product = (
        await db.execute(
            select(AmzProduct).where(
                AmzProduct.site_id == site_id,
                AmzProduct.asin == parsed["asin"],
            )
        )
    ).scalars().first()
    now = datetime.now()
    if product is None:
        product = AmzProduct(
            site_id=site_id,
            asin=parsed["asin"],
            first_seen=now,
        )
        db.add(product)
    product.title = parsed["title"] or product.title
    product.image_url = parsed["image_url"] or product.image_url
    product.product_url = parsed["product_url"] or product.product_url
    product.brand = parsed["brand"] or product.brand
    product.category_name = parsed["category_name"] or product.category_name
    product.price = parsed["price"] if parsed["price"] is not None else product.price
    product.rating = parsed["rating"] if parsed["rating"] is not None else product.rating
    product.reviews = parsed["reviews"] if parsed["reviews"] is not None else product.reviews
    product.bsr_root = parsed["bsr_root"] if parsed["bsr_root"] is not None else product.bsr_root
    product.bsr_root_name = parsed["bsr_root_name"] or product.bsr_root_name
    product.bsr_sub = parsed["bsr_sub"] if parsed["bsr_sub"] is not None else product.bsr_sub
    product.bsr_sub_name = parsed["bsr_sub_name"] or product.bsr_sub_name
    product.availability = parsed["availability"] or product.availability
    product.listed_days = parsed["listed_days"] if parsed["listed_days"] is not None else product.listed_days
    # 只有「past month」口径才能写进 sales_30d，周口径不混用。
    if parsed.get("bought_count") is not None and parsed.get("bought_period") == "month":
        product.sales_30d = int(parsed["bought_count"])
    product.detail_json = _json(
        {
            "description": parsed["description"][:8000],
            "attributes": parsed["attributes"],
            "category_path": parsed["category_path"],
            "date_first_available": parsed["date_first_available"],
            "manufacture_year": parsed.get("manufacture_year") or "",
            "bought_text": parsed.get("bought_text") or "",
            "bought_period": parsed.get("bought_period") or "",
            "ships_from": parsed.get("ships_from") or "",
            "sold_by": parsed.get("sold_by") or "",
            "fulfillment": parsed.get("fulfillment") or "UNKNOWN",
            "seller": parsed["seller"],
            "variations": parsed.get("variations") or {},
        }
    )
    product.features_json = _json(
        {
            "bullets": parsed["bullets"],
            "aplus_text": parsed["aplus_text"][:8000],
            "images": parsed["images"],
        }
    )
    product.last_seen = now

    # 变体矩阵里带的缩略图/价格回填到子体行：子体只出现在候选列表里时
    # （没有自己的详情页），主图和价格一直是空的，卡片就显示「—」和空图。
    variant_items = (parsed.get("variations") or {}).get("items") or []
    variant_meta = {
        str(item.get("asin") or "").upper(): item
        for item in variant_items
        if item.get("asin") and (item.get("image") or item.get("price") is not None)
    }
    if variant_meta:
        subs = (
            await db.execute(
                select(AmzProduct).where(
                    AmzProduct.site_id == site_id,
                    AmzProduct.asin.in_(list(variant_meta)),
                )
            )
        ).scalars().all()
        known = {(sub.asin or "").upper() for sub in subs}
        for sub in subs:
            meta = variant_meta.get((sub.asin or "").upper()) or {}
            if not sub.image_url and meta.get("image"):
                sub.image_url = meta["image"]
            if sub.price is None and meta.get("price") is not None:
                sub.price = meta["price"]
        # 子体只在色块列表里出现、从没被当成榜单商品采过时，库里根本没有这条记录，
        # 详情页变体条就是「—」加空图。先按色块给的图和价建行，标题等详情采集补。
        for variant_key, meta in variant_meta.items():
            if variant_key in known:
                continue
            db.add(
                AmzProduct(
                    site_id=site_id,
                    asin=variant_key,
                    first_seen=now,
                    last_seen=now,
                    image_url=meta.get("image") or None,
                    price=meta.get("price"),
                    product_url=f"https://www.amazon.com/dp/{variant_key}",
                )
            )

    # 面包屑最深类目补一条直接关系；没有 node id 时只更新主表类目名。
    nodes = parsed.get("category_nodes") or []
    path = parsed.get("category_path") or []
    if nodes and path and nodes[-1]:
        existing = (
            await db.execute(
                select(AmzProductCategory).where(
                    AmzProductCategory.site_id == site_id,
                    AmzProductCategory.asin == parsed["asin"],
                    AmzProductCategory.node_id == nodes[-1],
                )
            )
        ).scalars().first()
        if existing is None:
            existing = AmzProductCategory(
                site_id=site_id,
                asin=parsed["asin"],
                node_id=nodes[-1],
                category_name=path[-1],
                level=max(0, len(path) - 1),
                is_direct=True,
                rank=parsed.get("bsr_sub"),
            )
            db.add(existing)
        else:
            existing.category_name = path[-1]
            existing.rank = parsed.get("bsr_sub") or existing.rank
            existing.last_seen = now

    # 每天一张 detail 快照，供 K 线；失败不阻断详情入库。
    node_id = nodes[-1] if nodes and nodes[-1] else "detail"
    run_id = int(now.strftime("%Y%m%d"))
    snapshot = (
        await db.execute(
            select(AmzSnapshot).where(
                AmzSnapshot.site_id == site_id,
                AmzSnapshot.asin == parsed["asin"],
                AmzSnapshot.node_id == node_id,
                AmzSnapshot.run_id == run_id,
                AmzSnapshot.source == "detail",
            )
        )
    ).scalars().first()
    if snapshot is None:
        snapshot = AmzSnapshot(
            site_id=site_id,
            asin=parsed["asin"],
            node_id=node_id,
            run_id=run_id,
            source="detail",
            captured_at=now,
        )
        db.add(snapshot)
    snapshot.price = parsed["price"]
    snapshot.list_price = parsed.get("list_price")
    snapshot.prime_price = parsed.get("prime_price")
    snapshot.coupon_text = parsed.get("coupon_text") or ""
    snapshot.coupon_price = parsed.get("coupon_price")
    snapshot.rating = parsed["rating"]
    snapshot.reviews = parsed["reviews"]
    snapshot.bsr_root = parsed["bsr_root"]
    snapshot.bsr_root_name = parsed["bsr_root_name"]
    snapshot.bsr_sub = parsed["bsr_sub"]
    snapshot.bsr_sub_name = parsed["bsr_sub_name"]
    snapshot.captured_at = now


def _record_revision(
    db: Any,
    *,
    site_id: int,
    asin: str,
    now: datetime,
    old_title: str,
    old_bullets: list[str],
    old_highlight: str,
    parsed: dict[str, Any],
) -> None:
    """标题 / 亮点 / 五点发生变化时记一条变更，供详情卡时间轴展示。

    首次采集（旧值为空）不算变更，避免把首次入库当成“卖家改过”。
    """
    changes: list[dict[str, Any]] = []
    new_title = (parsed.get("title") or "").strip()
    if old_title and new_title and old_title.strip() != new_title:
        changes.append({"field": "title", "label": "标题", "before": old_title, "after": parsed["title"]})

    new_bullets = [str(item).strip() for item in (parsed.get("bullets") or [])]
    old_bullet_norm = [str(item).strip() for item in (old_bullets or [])]
    if old_bullet_norm and new_bullets and old_bullet_norm != new_bullets:
        changes.append(
            {
                "field": "bullets",
                "label": "五点描述",
                "before": old_bullet_norm,
                "after": new_bullets,
            }
        )

    new_highlight = (parsed.get("highlight") or "").strip()
    if old_highlight and new_highlight and old_highlight.strip() != new_highlight:
        changes.append(
            {"field": "highlight", "label": "亮点", "before": old_highlight, "after": parsed.get("highlight")}
        )

    if not changes:
        return
    db.add(
        AmzProductRevision(
            site_id=site_id,
            asin=asin,
            captured_at=now,
            changes_json=_json(changes),
        )
    )


async def _sync_library_items(db: Any, site_id: int, parsed: dict[str, Any]) -> None:
    """同一 ASIN 可能同时在选品/自选/竞品库，全部回填基础字段。"""
    items = (
        await db.execute(
            select(AmzLibraryItem).where(
                AmzLibraryItem.site_id == site_id,
                AmzLibraryItem.asin == parsed["asin"],
            )
        )
    ).scalars().all()
    for item in items:
        item.title = parsed["title"] or item.title
        item.image_url = parsed["image_url"] or item.image_url
        item.product_url = parsed["product_url"] or item.product_url
        item.price = parsed["price"] if parsed["price"] is not None else item.price
        item.rating = parsed["rating"] if parsed["rating"] is not None else item.rating
        item.reviews = parsed["reviews"] if parsed["reviews"] is not None else item.reviews
        item.category_name = parsed["category_name"] or item.category_name
        item.updated_at = datetime.now()


async def enrich_detail(detail_id: int) -> dict[str, Any]:
    """抓取并保存一个 ASIN 的完整详情。"""
    async with AsyncSessionFactory() as db:
        detail = await db.get(AmzProductDetail, detail_id)
        if detail is None:
            return {"status": "missing", "detail_id": detail_id}
        site = await db.get(AmzSite, detail.site_id)
        if site is None or not site.is_active:
            detail.status = "failed"
            detail.last_error = "站点不存在或已停用"
            await db.commit()
            return {"status": "failed", "detail_id": detail_id, "message": detail.last_error}
        site_config = SiteConfig.from_model(site)
        asin = detail.asin
        detail.status = "fetching"
        detail.attempts = (detail.attempts or 0) + 1
        await db.commit()

    try:
        html = await _fetch_detail(site_config, asin)
        parsed = parse_detail_html(html, asin)
        # 风控空页 / 页面异常时解析出来的是"有壳无肉"：标题在、价格与 BSR 全空。
        # 这种结果不能标 ready，否则会写进一条空快照把 K 线打断，且 24 小时内不再重试。
        if (
            parsed.get("price") in (None, 0)
            and parsed.get("bsr_root") in (None, 0)
            and not parsed.get("bullets")
            and not parsed.get("aplus_blocks")
        ):
            raise RuntimeError("详情页无有效商品数据（价格/BSR/五点/A+ 全空，疑似风控空页）")
        review_items, review_status, review_error = ([], "skipped", "")
        if parsed.get("reviews") and parsed["reviews"] > 0:
            review_items, review_status, review_error = await _fetch_reviews(site_config, asin)
        elif parsed.get("reviews") == 0:
            review_status = "none"

        async with AsyncSessionFactory() as db:
            detail = await db.get(AmzProductDetail, detail_id)
            if detail is None:
                return {"status": "missing", "detail_id": detail_id}
            now = datetime.now()
            # 改动前的标题 / 五点 / 亮点，用于生成变更记录
            old_title = detail.title or ""
            try:
                old_bullets = json.loads(detail.bullets_json or "[]")
            except Exception:
                old_bullets = []
            try:
                old_highlight = json.loads(detail.detail_json or "{}").get("highlight") or ""
            except Exception:
                old_highlight = ""
            detail.status = "ready"
            detail.title = parsed["title"]
            detail.brand = parsed["brand"]
            detail.image_url = parsed["image_url"]
            detail.product_url = parsed["product_url"]
            detail.price = parsed["price"]
            detail.list_price = parsed["list_price"]
            detail.rating = parsed["rating"]
            detail.reviews = parsed["reviews"]
            detail.bsr_root = parsed["bsr_root"]
            detail.bsr_root_name = parsed["bsr_root_name"]
            detail.bsr_sub = parsed["bsr_sub"]
            detail.bsr_sub_name = parsed["bsr_sub_name"]
            detail.category_name = parsed["category_name"]
            detail.category_path_json = _json(parsed["category_path"])
            detail.bullets_json = _json(parsed["bullets"])
            detail.description = parsed["description"]
            detail.aplus_html = parsed["aplus_html"]
            detail.aplus_blocks_json = _json(parsed["aplus_blocks"])
            detail.reviews_json = _json(review_items)
            detail.reviews_status = review_status
            detail.reviews_error = review_error
            detail.images_json = _json(parsed["images"])
            detail.attributes_json = _json(parsed["attributes"])
            detail.detail_json = _json(
                {
                    "date_first_available": parsed["date_first_available"],
                    "listed_days": parsed["listed_days"],
                    "manufacture_year": parsed.get("manufacture_year") or "",
                    "bought_text": parsed.get("bought_text") or "",
                    "bought_period": parsed.get("bought_period") or "",
                    "ships_from": parsed.get("ships_from") or "",
                    "sold_by": parsed.get("sold_by") or "",
                    "fulfillment": parsed.get("fulfillment") or "UNKNOWN",
                    "highlight": parsed.get("highlight") or "",
                    "coupon_text": parsed.get("coupon_text") or "",
                    "coupon_price": parsed.get("coupon_price"),
                    "prime_price": parsed.get("prime_price"),
                    "list_price": parsed.get("list_price"),
                    "availability": parsed["availability"],
                    "seller": parsed["seller"],
                    "category_path": parsed["category_path"],
                    "variations": parsed.get("variations") or {},
                    "similar": parsed.get("similar") or [],
                    "sponsored": parsed.get("sponsored") or [],
                }
            )
            detail.last_error = ""
            detail.fetched_at = now
            detail.next_refresh_at = now + timedelta(hours=24)
            _record_revision(
                db,
                site_id=detail.site_id,
                asin=asin,
                now=now,
                old_title=old_title,
                old_bullets=old_bullets,
                old_highlight=old_highlight,
                parsed=parsed,
            )
            await _upsert_product(db, detail.site_id, parsed)
            await _sync_library_items(db, detail.site_id, parsed)
            # 变体里缺价或缺图的子体排进详情队列，采到后由 _upsert_product 自动补全；
            # 每次最多 6 个，避免变体多的商品把风控配额一次打满。
            pending_variants = [
                str(item.get("asin")).upper()
                for item in ((parsed.get("variations") or {}).get("items") or [])
                if item.get("asin")
                and str(item.get("asin")).upper() != asin.upper()
                and (not item.get("image") or item.get("price") is None)
            ][:6]
            for variant_asin in pending_variants:
                await queue_detail(db, site_id=detail.site_id, asin=variant_asin, source="variant")
            # 待确认库用详情字段复判一次：不合格的自动移出，避免人工逐个点。
            from app.application.amz.selection import recheck_pending

            await recheck_pending(db, site_id=detail.site_id, asin=asin, parsed=parsed)
            await db.commit()
        logger.info(
            f"[amz-detail] 完成 {asin}: 五点 {len(parsed['bullets'])}，"
            f"A+图块 {len(parsed['aplus_blocks'])}，评论 {len(review_items)}({review_status})"
        )
        return {
            "status": "ready",
            "detail_id": detail_id,
            "asin": asin,
            "bullets": len(parsed["bullets"]),
            "reviews_status": review_status,
        }
    except Exception as error:
        logger.warning(f"[amz-detail] 失败 {asin}: {error}")
        async with AsyncSessionFactory() as db:
            detail = await db.get(AmzProductDetail, detail_id)
            if detail is not None:
                detail.status = "pending" if (detail.attempts or 0) < 3 else "failed"
                detail.last_error = str(error)[:2000]
                detail.queued_at = datetime.now() + timedelta(minutes=5 * (detail.attempts or 1))
                await db.commit()
        return {"status": "failed", "detail_id": detail_id, "asin": asin, "message": str(error)}


async def process_detail_queue(limit: int = 4) -> dict[str, Any]:
    """后台消费 pending 详情；单实例串行，按站点请求间隔访问。"""
    if _DETAIL_LOCK.locked():
        return {"status": "busy", "processed": 0}
    async with _DETAIL_LOCK:
        async with AsyncSessionFactory() as db:
            # 进程中断可能留下 fetching 僵状态；超过 10 分钟自动回到 pending。
            await db.execute(
                update(AmzProductDetail)
                .where(
                    AmzProductDetail.status == "fetching",
                    AmzProductDetail.updated_at < datetime.now() - timedelta(minutes=10),
                )
                .values(status="pending", last_error="采集进程中断，已重新排队")
            )
            # 到期刷新：ready 只是"这一轮拿完了"，next_refresh_at 到了必须重新入队，
            # 否则详情永远停在首次采集、K 线（detail 快照）再也不会新增一天的曲线。
            refreshed = await db.execute(
                update(AmzProductDetail)
                .where(
                    AmzProductDetail.status == "ready",
                    AmzProductDetail.next_refresh_at.is_not(None),
                    AmzProductDetail.next_refresh_at <= datetime.now(),
                    AmzProductDetail.attempts < 3,
                )
                .values(
                    status="pending",
                    queue_source="refresh",
                    queued_at=datetime.now(),
                    attempts=0,
                    last_error="",
                )
            )
            await db.commit()
            due_refresh = refreshed.rowcount or 0
            rows = (
                await db.execute(
                    select(AmzProductDetail)
                    .where(
                        AmzProductDetail.status == "pending",
                        AmzProductDetail.attempts < 3,
                        AmzProductDetail.queued_at <= datetime.now(),
                    )
                    .order_by(AmzProductDetail.queued_at.asc(), AmzProductDetail.id.asc())
                    .limit(limit)
                )
            ).scalars().all()
            ids = [row.id for row in rows]
        results = []
        for detail_id in ids:
            # 与采集器同一契约：面板停止服务后不再开新的详情请求，避免拖住优雅停机。
            if runtime_stop_state.is_system_stopped:
                logger.info("[amz] 系统正在停止，结束本轮详情队列")
                break
            results.append(await enrich_detail(detail_id))
            # 串行 + 间隔抖动：连续打开详情页太快容易触发风控。
            await asyncio.sleep(6 + random.random() * 4)
        return {
            "status": "ok",
            "processed": len(results),
            "due_refresh": due_refresh,
            "results": results,
        }


async def queue_detail(
    db: Any,
    *,
    site_id: int,
    asin: str,
    source: str = "manual",
    force: bool = False,
) -> AmzProductDetail:
    """将 ASIN 放入详情队列；已 ready 且不足 24 小时则不重复抓。"""
    detail = (
        await db.execute(
            select(AmzProductDetail).where(
                AmzProductDetail.site_id == site_id,
                AmzProductDetail.asin == asin,
            )
        )
    ).scalars().first()
    now = datetime.now()
    if detail is None:
        detail = AmzProductDetail(
            site_id=site_id,
            asin=asin,
            status="pending",
            queue_source=source,
            queued_at=now,
        )
        db.add(detail)
    else:
        fresh = (
            detail.status == "ready"
            and detail.fetched_at is not None
            and now - detail.fetched_at < timedelta(hours=24)
        )
        if force or not fresh:
            detail.status = "pending"
            detail.queue_source = source
            detail.queued_at = now
            detail.attempts = 0
            detail.last_error = ""
    await db.flush()
    return detail


async def queue_library_asin(site_id: int, asin: str, source: str = "manual", force: bool = False) -> bool:
    """供 API 在事务提交前/后调用：只写队列，不等 Amazon。"""
    async with AsyncSessionFactory() as db:
        await queue_detail(db, site_id=site_id, asin=asin, source=source, force=force)
        await db.commit()
    return True


async def refresh_library_details() -> dict[str, Any]:
    """每日把三个商品库的 ASIN 重新排队。"""
    async with AsyncSessionFactory() as db:
        rows = (
            await db.execute(
                select(AmzLibraryItem.site_id, AmzLibraryItem.asin)
                .distinct()
            )
        ).all()
        queued = 0
        for site_id, asin in rows:
            await queue_detail(
                db,
                site_id=int(site_id),
                asin=asin,
                source="daily",
                force=True,
            )
            queued += 1
        await db.commit()
    logger.info(f"[amz-detail] 每日刷新入队 {queued} 个商品库 ASIN")
    return {"queued": queued}


async def refresh_library_details_for_site(
    site_id: int,
    *,
    kinds: Optional[list[str]] = None,
    force: bool = False,
) -> dict[str, Any]:
    """把某个站点指定商品库的 ASIN 重新排队。

    前端切换国家时调用：只采当前国家的三库，不触碰其他站点，
    因此不会打断后台对美国站的持续采集。
    ``force=False`` 时沿用 24 小时内的完整详情，只补采缺的。
    """
    wanted = kinds or ["selection", "watchlist", "competitor"]
    async with AsyncSessionFactory() as db:
        rows = (
            await db.execute(
                select(AmzLibraryItem.asin)
                .where(
                    AmzLibraryItem.site_id == site_id,
                    AmzLibraryItem.library_kind.in_(wanted),
                )
                .distinct()
            )
        ).all()
        asins = [str(row[0]).strip().upper() for row in rows if row and row[0]]
        queued = 0
        for asin in asins:
            await queue_detail(
                db,
                site_id=site_id,
                asin=asin,
                source="switch",
                force=force,
            )
            queued += 1
        await db.commit()
    logger.info(f"[amz-detail] 站点 {site_id} 切换国家入队 {queued} 个 ASIN（force={force}）")
    return {"site_id": site_id, "kinds": wanted, "total": len(asins), "queued": queued, "force": force}
