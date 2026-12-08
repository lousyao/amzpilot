#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""无头模式登录态固化。

用途：无头浏览器是全新会话，没有登录态。某些场景（地区判定、验证码频发）
需要先人工登录一次，把 cookie / localStorage 存下来复用。

用法::

    python scripts/login.py          # 打开浏览器手动登录，Ctrl+C 结束
    python scripts/login.py --headless  # 强制有头（需要可见窗口，交互登录必备）

登录态保存到 data/storage_state.json，无头采集时自动加载。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from app.collectors.headless import HeadlessCollector  # noqa: E402
from app.core.config import DATA_DIR, config  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="固化亚马逊登录态")
    parser.add_argument(
        "--headless", action="store_true", help="无头运行（默认有头，需可见窗口交互）"
    )
    parser.add_argument("--url", default="https://www.amazon.com", help="登录页地址")
    args = parser.parse_args()

    zipcode = config.get("system", "us_zipcode", default="10001")

    print("=" * 62)
    print("亚马逊登录态固化")
    print("=" * 62)
    print(f"1. 浏览器即将打开：{args.url}")
    print(f"2. 手动完成登录（含验证码）；系统配送邮编已预设为 {zipcode}")
    print("3. 登录完成后回到本窗口按回车保存登录态")
    print("=" * 62)

    collector = HeadlessCollector(headless=args.headless)
    try:
        collector._ensure_browser()
        # 🔴 页面对象属于浏览器运行时的常驻 event loop，
        #    必须在那个 loop 内操作（不能在这里用 sync API 直接调）。
        from app.core.browser_runtime import browser_runtime

        async def _open() -> None:
            page = await browser_runtime._new_page()
            await page.goto(
                args.url, wait_until="domcontentloaded", timeout=60000
            )

        browser_runtime.submit(_open, timeout=120)
        time.sleep(2)

        try:
            input("登录完成后按回车保存…")
        except (EOFError, KeyboardInterrupt):
            print("\n收到中断，仍尝试保存当前状态…")

        collector.save_storage_state()
        state_file = DATA_DIR / "storage_state.json"
        print(f"\n登录态已保存：{state_file}")
        if state_file.exists():
            print(f"文件大小：{state_file.stat().st_size} 字节")
        return 0
    finally:
        collector.close()


if __name__ == "__main__":
    raise SystemExit(main())
