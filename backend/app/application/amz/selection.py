"""商品选品规则引擎。

把 MP 的自定义过滤规则（CustomRule 六个字段）映射到 Amazon 商品字段上：

- ``include`` / ``exclude``：标题关键词，支持 ``#accessory`` / ``#category``
  两个内置词表，分别用于排除配件词和非目标品类词。
- ``size_range``：售价区间（USD），``10-30`` / ``>20`` / ``<15``。
- ``seeders``：评论数下限（不进详情页时最稳的可判定信号），``50`` 表示
  「评论数 ≥ 50 才通过」，``<=50`` 才是「超过 50 排除」。
- ``publish_time``：上架天数，``>90`` 表示老品；详情页拿不到时用首次采集日期兜底。

规则在「轻量阶段」只用标题/售价/评分/评论数，命中后写入待确认库；
详情补全后进入「详情阶段」，补上上架天数等条件重新判定，不合格的自动移出待确认。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Optional

from sqlalchemy import func, select

from app.application.configuration import get_configured_system_config
from app.db.models.amz import AmzLibraryItem, AmzProduct, AmzProductDetail, AmzSite
from app.runtime.log import logger
from app.schemas.rule import CustomRule
from app.schemas.types import SystemConfigKey

LIB_PENDING = "pending"
LIB_SELECTION = "selection"
LIB_REJECTED = "rejected"

# 内置词表：标题里命中即视为「不需要」的信号，供 exclude 直接引用。
#
# 刻意不提供「材质词表」：几乎每个商品标题都会写材质（plastic / metal /
# stainless steel），按材质排除等于把合格商品一起排除。材质只能做优先级参考，
# 不能做淘汰条件。
KEYWORD_GROUPS: dict[str, tuple[str, ...]] = {
    "#accessory": (
        "^for ",
        "^for the ",
        "compatible with",
        "replacement for",
        "replacement part",
        "replacement filter",
        "case for",
        "cover for",
        "skin for",
        "sleeve for",
        "stand for",
        "mount for",
        "holder for",
        "fits for",
        "only fits",
        "designed for",
        "not included",
        "keychain",
        "lanyard",
        "screen protector",
        "dust plug",
        "charging cable",
        "adapter for",
    ),
    "#category": (
        # 食品 / 保健品
        "candy",
        "snack",
        "chocolate",
        "coffee bean",
        "protein powder",
        "supplement",
        "vitamin",
        "seasoning",
        "hot sauce",
        "tea bag",
        # 化妆品 / 个护
        "makeup",
        "lipstick",
        "mascara",
        "eyeliner",
        "foundation makeup",
        "facial serum",
        "moisturizer",
        "shampoo",
        "conditioner",
        "body wash",
        "perfume",
        "nail polish",
        "sunscreen",
        # 药品 / 医疗
        "medicine",
        "pain relief",
        "antibiotic",
        "first aid",
        # 服装 / 鞋帽
        "t-shirt",
        "tshirt",
        "hoodie",
        "jacket",
        "socks",
        "underwear",
        "swimsuit",
        "costume",
        "apparel",
        # 印刷品 / 耗材
        "sticker",
        "wall decal",
        "poster",
        "coloring book",
        "greeting card",
        "wrapping paper",
        # 宠物玩具
        "pet toy",
    ),
}

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


@dataclass
class Verdict:
    """一条商品对一条规则的判定结果。"""

    hit: bool
    blockers: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def note(self) -> str:
        """拼成可直接写入商品库备注的文本。"""
        if self.hit:
            return "；".join(self.reasons) or "命中规则"
        return "；".join(self.blockers)


@dataclass
class _Range:
    """闭/开区间，None 表示该侧不限制。"""

    low: Optional[float] = None
    low_inclusive: bool = True
    high: Optional[float] = None
    high_inclusive: bool = True

    def contains(self, value: Optional[float]) -> Optional[bool]:
        """返回 None 表示取不到值、无法判定。"""
        if value is None:
            return None
        if self.low is not None:
            if self.low_inclusive and value < self.low:
                return False
            if not self.low_inclusive and value <= self.low:
                return False
        if self.high is not None:
            if self.high_inclusive and value > self.high:
                return False
            if not self.high_inclusive and value >= self.high:
                return False
        return True


# 中文别名，降低记忆负担：写 #配件 等价于 #accessory
GROUP_ALIASES: dict[str, str] = {
    "#配件": "#accessory",
    "#品类": "#category",
}


def split_words(text: Optional[str]) -> list[str]:
    """按常见分隔符拆分关键词，保留原始大小写语义（匹配时统一小写）。"""
    if not text:
        return []
    return [word.strip() for word in re.split(r"[,，、\n|;；]+", text) if word.strip()]


def expand_words(text: Optional[str]) -> list[str]:
    """把 ``#accessory`` 这类分组标记展开成具体关键词。

    同时接受中文别名 ``#配件`` / ``#品类``。认不出的 ``#`` 词表（例如已经下线的
    ``#material``）直接忽略：它是词表标记而不是商品词，留着会变成永远不命中的死词。
    """
    words: list[str] = []
    for word in split_words(text):
        lowered = word.lower()
        lowered = GROUP_ALIASES.get(lowered, lowered)
        if lowered in KEYWORD_GROUPS:
            words.extend(KEYWORD_GROUPS[lowered])
        elif lowered.startswith("#"):
            logger.debug(f"[amz-selection] 未知内置词表已忽略：{word}")
        else:
            words.append(word)
    return words


def parse_range(text: Optional[str]) -> Optional[_Range]:
    """解析 ``a-b`` / ``>a`` / ``<a`` / ``a`` 形式的数值范围。"""
    if not text or not str(text).strip():
        return None
    raw = str(text).strip().replace(" ", "")
    match = re.match(r"^(\d+(?:\.\d+)?)[-~至](\d+(?:\.\d+)?)$", raw)
    if match:
        return _Range(low=float(match.group(1)), high=float(match.group(2)))
    match = re.match(r"^(>=|>|<=|<)(\d+(?:\.\d+)?)$", raw)
    if match:
        operator, number = match.group(1), float(match.group(2))
        if operator == ">":
            return _Range(low=number, low_inclusive=False)
        if operator == ">=":
            return _Range(low=number)
        if operator == "<":
            return _Range(high=number, high_inclusive=False)
        return _Range(high=number)
    if _NUMBER_RE.fullmatch(raw):
        return _Range(low=float(raw))
    return None


def _keyword_hit(title: str, word: str) -> bool:
    """标题命中判断：``^`` 前缀表示句首正则，纯字母词按词边界，其余按子串。"""
    lowered = title.lower()
    word_lowered = word.lower().strip()
    if not word_lowered:
        return False
    if word_lowered.startswith("^"):
        return re.search(re.escape(word_lowered), lowered) is not None
    if re.fullmatch(r"[a-z0-9][a-z0-9 \-']*", word_lowered):
        pattern = rf"(?<![a-z0-9]){re.escape(word_lowered)}(?![a-z0-9])"
        return re.search(pattern, lowered) is not None
    return word_lowered in lowered


def _matched(title: str, words: Iterable[str]) -> list[str]:
    return [word for word in words if _keyword_hit(title, word)]


def evaluate(
    rule: CustomRule,
    product: dict[str, Any],
    *,
    stage: str = "light",
) -> Verdict:
    """按商品字段判定一条规则。

    ``stage="light"`` 只用标题/售价/评论数；``stage="detail"`` 补上上架天数。
    """
    title = str(product.get("title") or "")
    verdict = Verdict(hit=True)

    include_words = expand_words(rule.include)
    if include_words:
        hits = _matched(title, include_words)
        if not hits:
            verdict.hit = False
            verdict.blockers.append(f"标题未包含任一关键词（{', '.join(include_words[:6])}）")
        else:
            verdict.reasons.append(f"关键词 {', '.join(hits[:4])}")

    exclude_words = expand_words(rule.exclude)
    if exclude_words:
        hits = _matched(title, exclude_words)
        if hits:
            verdict.hit = False
            verdict.blockers.append(f"标题命中排除词 {', '.join(hits[:4])}")

    price_range = parse_range(rule.size_range)
    if price_range is not None:
        price = product.get("price")
        inside = price_range.contains(float(price) if price is not None else None)
        if inside is None:
            verdict.hit = False
            verdict.blockers.append("售价未知")
        elif not inside:
            verdict.hit = False
            verdict.blockers.append(f"售价 {price} 不在 {rule.size_range} 区间")
        else:
            verdict.reasons.append(f"售价 {price}")

    reviews_range = parse_range(rule.seeders)
    if reviews_range is not None:
        reviews = product.get("reviews")
        inside = reviews_range.contains(float(reviews) if reviews is not None else None)
        if inside is None:
            verdict.hit = False
            verdict.blockers.append("评论数未知")
        elif not inside:
            verdict.hit = False
            verdict.blockers.append(f"评论数 {reviews} 不满足 {rule.seeders}")
        else:
            verdict.reasons.append(f"评论数 {reviews}")

    days_range = parse_range(rule.publish_time)
    if days_range is not None:
        listed_days = product.get("listed_days")
        inside = days_range.contains(float(listed_days) if listed_days is not None else None)
        if inside is None:
            if stage == "detail":
                # 详情阶段仍拿不到上架时间：不淘汰，避免把数据缺失当成不合格。
                verdict.reasons.append("上架天数未知，未判定")
            else:
                verdict.reasons.append("上架天数待详情")
        elif not inside:
            verdict.hit = False
            verdict.blockers.append(f"上架 {listed_days} 天，不满足 {rule.publish_time}")
        else:
            verdict.reasons.append(f"上架 {listed_days} 天")

    return verdict


def load_rules() -> list[CustomRule]:
    """读取用户配置的自定义规则（与 MP 资源规则同一份存储）。"""
    raw = get_configured_system_config().get(SystemConfigKey.CustomFilterRules) or []
    rules: list[CustomRule] = []
    for item in raw:
        try:
            rule = CustomRule(**item)
        except Exception as error:  # noqa: BLE001
            logger.warning(f"[amz-selection] 规则解析失败：{error}")
            continue
        rules.append(rule)
    return rules


def _product_payload(product: AmzProduct, detail: Optional[AmzProductDetail] = None) -> dict[str, Any]:
    """把 ORM 商品（含详情）压成规则判定用的扁平字段。"""
    payload: dict[str, Any] = {
        "asin": product.asin,
        "title": product.title or "",
        "price": product.price,
        "rating": product.rating,
        "reviews": product.reviews,
        "category_name": product.category_name or "",
        "listed_days": product.listed_days,
        "sales_30d": product.sales_30d,
    }
    if detail is not None:
        payload["title"] = detail.title or payload["title"]
        payload["price"] = detail.price if detail.price is not None else payload["price"]
        payload["rating"] = detail.rating if detail.rating is not None else payload["rating"]
        payload["reviews"] = detail.reviews if detail.reviews is not None else payload["reviews"]
    return payload


async def _site_id_or_default(db: Any, site_id: Optional[int]) -> Optional[int]:
    if site_id:
        return site_id
    site = (
        await db.execute(
            select(AmzSite)
            .where(AmzSite.marketplace == "US", AmzSite.is_active.is_(True))
            .order_by(AmzSite.pri.asc(), AmzSite.id.asc())
        )
    ).scalars().first()
    return site.id if site else None


async def scan_rules(
    db: Any,
    *,
    site_id: Optional[int] = None,
    rule_ids: Optional[list[str]] = None,
    limit: int = 3000,
    queue_limit: int = 20,
    dry_run: bool = False,
) -> dict[str, Any]:
    """跑一遍选品规则：命中的商品写入待确认库，并按需排队抓详情。"""
    from app.application.amz.enrich import queue_detail

    resolved_site_id = await _site_id_or_default(db, site_id)
    if not resolved_site_id:
        return {"success": False, "message": "没有可用的 Amazon 站点"}

    rules = load_rules()
    wanted = set(rule_ids or [])
    if wanted:
        rules = [rule for rule in rules if rule.id in wanted]
    rules = [rule for rule in rules if rule.id]

    if not rules:
        return {"success": False, "message": "还没有可用的选品规则，请先在资源规则里新建"}

    rows = (
        await db.execute(
            select(AmzProduct)
            .where(AmzProduct.site_id == resolved_site_id)
            .order_by(AmzProduct.last_seen.desc(), AmzProduct.id.desc())
            .limit(limit)
        )
    ).scalars().all()

    existing = set(
        (
            await db.execute(
                select(AmzLibraryItem.asin).where(AmzLibraryItem.site_id == resolved_site_id)
            )
        ).scalars().all()
    )

    per_rule: dict[str, int] = {str(rule.id): 0 for rule in rules}
    samples: list[dict[str, Any]] = []
    # 只保留普通字段，避免 commit 之后访问已过期的 ORM 实例（异步会话会报 MissingGreenlet）。
    candidates: list[dict[str, Any]] = []

    known = 0
    for product in rows:
        already = product.asin in existing
        if already and not dry_run:
            continue
        payload = _product_payload(product)
        for rule in rules:
            verdict = evaluate(rule, payload, stage="light")
            if not verdict.hit:
                continue
            per_rule[str(rule.id)] += 1
            if already:
                # 试跑时把「已经进过库」的命中单列，避免用户以为规则没命中。
                known += 1
                if len(samples) < 12:
                    samples.append(
                        {
                            "asin": product.asin,
                            "title": (product.title or "")[:110],
                            "price": product.price,
                            "reviews": product.reviews,
                            "rule": rule.name or rule.id,
                            "reason": verdict.note(),
                            "known": True,
                        }
                    )
                break
            candidates.append(
                {
                    "asin": product.asin,
                    "title": product.title or "",
                    "image_url": product.image_url or "",
                    "product_url": product.product_url or f"https://www.amazon.com/dp/{product.asin}",
                    "price": product.price,
                    "rating": product.rating,
                    "reviews": product.reviews,
                    "category_name": product.category_name or "",
                    "rule_id": str(rule.id),
                    "note": verdict.note()[:500],
                }
            )
            if len(samples) < 12:
                samples.append(
                    {
                        "asin": product.asin,
                        "title": (product.title or "")[:110],
                        "price": product.price,
                        "reviews": product.reviews,
                        "rule": rule.name or rule.id,
                        "reason": verdict.note(),
                    }
                )
            break

    if dry_run:
        return {
            "success": True,
            "dry_run": True,
            "scanned": len(rows),
            "matched": len(candidates) + known,
            "new": len(candidates),
            "known": known,
            "per_rule": per_rule,
            "samples": samples,
        }

    now = datetime.now()
    for candidate in candidates:
        db.add(
            AmzLibraryItem(
                site_id=resolved_site_id,
                library_kind=LIB_PENDING,
                asin=candidate["asin"],
                title=candidate["title"],
                image_url=candidate["image_url"],
                product_url=candidate["product_url"],
                price=candidate["price"],
                rating=candidate["rating"],
                reviews=candidate["reviews"],
                category_name=candidate["category_name"],
                note=candidate["note"],
                source=f"rule:{candidate['rule_id']}",
                created_at=now,
                updated_at=now,
            )
        )
        existing.add(candidate["asin"])
    await db.commit()

    queued = 0
    queue_limit = max(0, queue_limit)
    queue_asins = [candidate["asin"] for candidate in candidates]
    if queue_limit and len(queue_asins) < queue_limit:
        # 待确认里已有但还没详情的条目也要继续排队，否则「跑规则」只会新增不补详情。
        backlog = (
            await db.execute(
                select(AmzLibraryItem.asin)
                .outerjoin(
                    AmzProductDetail,
                    (AmzProductDetail.site_id == AmzLibraryItem.site_id)
                    & (AmzProductDetail.asin == AmzLibraryItem.asin)
                    & (AmzProductDetail.status == "ready"),
                )
                .where(
                    AmzLibraryItem.site_id == resolved_site_id,
                    AmzLibraryItem.library_kind == LIB_PENDING,
                    AmzProductDetail.id.is_(None),
                )
                .order_by(AmzLibraryItem.updated_at.desc())
                .limit(queue_limit - len(queue_asins))
            )
        ).scalars().all()
        queue_asins.extend(backlog)

    for asin in queue_asins[:queue_limit]:
        detail = await queue_detail(
            db,
            site_id=resolved_site_id,
            asin=asin,
            source="selection",
            force=False,
        )
        if detail.status in {"pending", "fetching"}:
            queued += 1
    await db.commit()

    return {
        "success": True,
        "dry_run": False,
        "scanned": len(rows),
        "matched": len(candidates),
        "added": len(candidates),
        "queued": queued,
        "per_rule": per_rule,
        "samples": samples,
    }


async def recheck_pending(
    db: Any,
    *,
    site_id: int,
    asin: str,
    parsed: dict[str, Any],
) -> Optional[str]:
    """详情补全后复判待确认条目；不合格直接移出待确认。

    返回 ``"rejected"`` / ``"kept"`` / ``None``（该 ASIN 不在待确认库）。
    """
    item = (
        await db.execute(
            select(AmzLibraryItem).where(
                AmzLibraryItem.site_id == site_id,
                AmzLibraryItem.library_kind == LIB_PENDING,
                AmzLibraryItem.asin == asin,
            )
        )
    ).scalars().first()
    if item is None:
        return None

    rule_id = (item.source or "").removeprefix("rule:")
    rule = next((rule for rule in load_rules() if rule.id == rule_id), None)
    if rule is None:
        item.note = "原规则已删除，等待人工确认"
        item.updated_at = datetime.now()
        return "kept"

    payload = {
        "title": parsed.get("title") or item.title or "",
        "price": parsed.get("price") if parsed.get("price") is not None else item.price,
        "reviews": parsed.get("reviews") if parsed.get("reviews") is not None else item.reviews,
        "rating": parsed.get("rating"),
        "listed_days": parsed.get("listed_days"),
    }
    verdict = evaluate(rule, payload, stage="detail")
    item.updated_at = datetime.now()
    if verdict.hit:
        item.note = f"详情已复判通过：{verdict.note()}"[:500]
        return "kept"
    item.library_kind = LIB_REJECTED
    item.note = f"详情复判不合格：{verdict.note()}"[:500]
    logger.info(f"[amz-selection] {asin} 详情复判不合格：{verdict.note()}")
    return "rejected"


async def approve_pending(db: Any, *, site_id: int, asin: str) -> bool:
    """人工确认：待确认 → 选品库。"""
    item = (
        await db.execute(
            select(AmzLibraryItem).where(
                AmzLibraryItem.site_id == site_id,
                AmzLibraryItem.library_kind == LIB_PENDING,
                AmzLibraryItem.asin == asin,
            )
        )
    ).scalars().first()
    if item is None:
        return False
    exists = (
        await db.execute(
            select(AmzLibraryItem.id).where(
                AmzLibraryItem.site_id == site_id,
                AmzLibraryItem.library_kind == LIB_SELECTION,
                AmzLibraryItem.asin == asin,
            )
        )
    ).scalars().first()
    if exists:
        await db.delete(item)
        return True
    item.library_kind = LIB_SELECTION
    item.updated_at = datetime.now()
    return True


async def reject_pending(db: Any, *, site_id: int, asin: str) -> bool:
    """人工拒绝：待确认 → 拒绝标记，避免下一轮扫描又拉回来。"""
    item = (
        await db.execute(
            select(AmzLibraryItem).where(
                AmzLibraryItem.site_id == site_id,
                AmzLibraryItem.library_kind == LIB_PENDING,
                AmzLibraryItem.asin == asin,
            )
        )
    ).scalars().first()
    if item is None:
        return False
    item.library_kind = LIB_REJECTED
    item.updated_at = datetime.now()
    return True


def product_age_days(product: Optional[AmzProduct], *, now: Optional[datetime] = None) -> Optional[int]:
    """商品上架天数：详情页给了就用详情，否则用「首次采集日期」当下界兜底。

    首次采集日期一定晚于真实上架日期，所以 ``now - first_seen`` 是上架天数的
    保守下界：用它判定过期不会把新品误判成老品。
    """
    if product is None:
        return None
    if product.listed_days is not None:
        return int(product.listed_days)
    if product.first_seen is None:
        return None
    return max(0, ((now or datetime.now()) - product.first_seen).days)


async def purge_expired_selection(db: Any, *, site_id: int, max_days: int = 90) -> int:
    """选品库中上架超过 ``max_days`` 天的商品自动移出。

    上架天数优先取详情页的 ``Date First Available``；拿不到时用商品的
    「首次采集日期」兜底，保证 90 天规则最终会生效，同时不会误删新品。
    """
    items = (
        await db.execute(
            select(AmzLibraryItem).where(
                AmzLibraryItem.site_id == site_id,
                AmzLibraryItem.library_kind == LIB_SELECTION,
            )
        )
    ).scalars().all()
    removed = 0
    for item in items:
        product = (
            await db.execute(
                select(AmzProduct).where(
                    AmzProduct.site_id == site_id,
                    AmzProduct.asin == item.asin,
                )
            )
        ).scalars().first()
        age = product_age_days(product)
        if age is None:
            continue
        if age > max_days:
            await db.delete(item)
            removed += 1
    if removed:
        logger.info(f"[amz-selection] 选品库移出 {removed} 个上架超过 {max_days} 天的商品")
    return removed


async def selection_overview(db: Any, *, site_id: Optional[int] = None) -> dict[str, Any]:
    """待确认/选品/拒绝三个计数 + 规则列表。"""
    resolved = await _site_id_or_default(db, site_id)
    counts: dict[str, int] = {}
    if resolved:
        rows = (
            await db.execute(
                select(AmzLibraryItem.library_kind, func.count(AmzLibraryItem.id))
                .where(AmzLibraryItem.site_id == resolved)
                .group_by(AmzLibraryItem.library_kind)
            )
        ).all()
        counts = {kind: int(count) for kind, count in rows}
    return {
        "site_id": resolved,
        "pending": counts.get(LIB_PENDING, 0),
        "selection": counts.get(LIB_SELECTION, 0),
        "rejected": counts.get(LIB_REJECTED, 0),
        "rules": [
            {
                "id": rule.id,
                "name": rule.name,
                "include": rule.include or "",
                "exclude": rule.exclude or "",
                "size_range": rule.size_range or "",
                "seeders": rule.seeders or "",
                "publish_time": rule.publish_time or "",
            }
            for rule in load_rules()
        ],
        "groups": {name: list(words) for name, words in KEYWORD_GROUPS.items()},
        "generated_at": datetime.now().isoformat(),
    }
