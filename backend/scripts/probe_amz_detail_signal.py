"""抽样探测 Amazon 详情页可解析的选品信号。

用途：为「设定 → 资源规则」商品化改造提供字段可得性证据。
输出：每个 ASIN 的属性键、Date First Available、销量文案、Ships from / Sold by。
用法：在 backend 目录下执行
    ..\.venv\Scripts\python.exe scripts\probe_amz_detail_signal.py B0XXXXXXX B0YYYYYYY
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.application.amz.collector import AmazonCollector, SiteConfig  # noqa: E402
from app.application.amz.enrich import parse_detail_html  # noqa: E402
from app.application.amz.site import DEFAULT_SETTINGS, DEFAULT_UA  # noqa: E402

MARKERS = (
    "Date First Available",
    "bought in past month",
    "social-proofing",
    "Ships from",
    "Sold by",
    "productDetails_detailBullets",
    "detailBullets_feature_div",
)


def build_site(interval: float = 6.0) -> SiteConfig:
    site = SimpleNamespace(
        id=1,
        name="美国",
        base_url="https://www.amazon.com",
        cookie="i18n-prefs=USD; lc-main=en_US",
        ua=DEFAULT_UA,
        currency="USD",
        language="en_US",
        timeout=30,
        request_interval=interval,
        proxy=0,
        settings=dict(DEFAULT_SETTINGS),
    )
    return SiteConfig.from_model(site)  # type: ignore[arg-type]


async def probe(asin: str, site: SiteConfig) -> None:
    collector = AmazonCollector(site, run_id=0)
    url = f"{site.base_url}/dp/{asin}?th=1&psc=1"
    async with await collector._client() as client:
        html = await collector._fetch(client, url)
    parsed = parse_detail_html(html, asin)
    attrs = parsed.get("attributes") or {}
    print(f"== {asin} html={len(html)}")
    print("  markers:", {m: html.count(m) for m in MARKERS})
    print("  attr keys:", list(attrs.keys()))
    print(
        "  listed_days:",
        parsed.get("listed_days"),
        "| date_first_available:",
        repr(parsed.get("date_first_available")),
        "| availability:",
        repr(parsed.get("availability")),
    )
    detail = parsed.get("detail_json") or {}
    print("  detail keys:", list(detail.keys()))
    print()


async def main() -> None:
    asins = sys.argv[1:]
    if not asins:
        print("usage: probe_amz_detail_signal.py ASIN [ASIN ...]")
        return
    site = build_site()
    for asin in asins:
        try:
            await probe(asin, site)
        except Exception as error:  # noqa: BLE001
            print(f"== {asin} failed: {error}")


if __name__ == "__main__":
    asyncio.run(main())
