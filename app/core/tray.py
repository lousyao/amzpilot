"""系统托盘：让 24h 常驻服务不随窗口关闭而停止。

- 托盘图标左键打开网页，右键菜单提供「打开 / 立即采集 / 退出」
- 仅在 Windows 且依赖可用时启用，缺 pystray/Pillow 时静默跳过

托盘是可选增强：没装 pystray 也不影响服务正常运行与打包分发。
"""

from __future__ import annotations

import logging
import os
import threading
import webbrowser
from typing import Optional

logger = logging.getLogger("amzpilot")

ICON_FILE = "assets/favicon.svg"


def _make_icon():
    """生成托盘图标。pystray 需要 PIL Image，SVG 需先转 PNG。"""
    from PIL import Image, ImageDraw

    # 直接画一个简单的橙色方块，避免依赖 SVG 转换器
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([2, 2, size - 2, size - 2], radius=12, fill=(255, 153, 0, 255))
    draw.text((size // 2, size // 2), "A", fill=(13, 17, 23, 255), anchor="mm")
    return img


def start_tray(url: str, port: int) -> Optional[object]:
    """启动托盘图标。

    Args:
        url: 前端地址。
        port: 服务端口（用于命令行控制）。

    Returns:
        托盘图标对象；不可用时返回 None。
    """
    if not hasattr(__import__("os"), "name") or __import__("os").name != "nt":
        return None

    try:
        import pystray
        from pystray import Menu, MenuItem
    except ImportError:
        logger.info("[tray] 未安装 pystray，跳过托盘（不影响服务运行）")
        return None

    # 🔴 新版 pystray 已移除 MenuItem.SEPARATOR（分隔线改用 pystray.Menu.SEPARATOR），
    #    老写法在 0.19+ 会直接抛 AttributeError。
    separator = getattr(Menu, "SEPARATOR", None)
    if separator is None:
        separator = getattr(MenuItem, "SEPARATOR", None)

    def open_web(*_args) -> None:
        webbrowser.open(url)

    def open_log_dir(*_args) -> None:
        """打开日志目录（无控制台模式下用户查看日志的入口）。"""
        try:
            from app.core.config import LOG_DIR

            LOG_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(LOG_DIR))  # type: ignore[attr-defined]
        except Exception:
            pass

    def trigger_crawl(*_args) -> None:
        try:
            from app.services.scheduler import scheduler

            scheduler.run_in_background("manual")
            logger.info("[tray] 已触发采集")
        except Exception as exc:
            logger.warning("[tray] 触发采集失败：%s", exc)

    def quit_app(icon, item) -> None:
        try:
            from app.core.shutdown import request_stop

            request_stop()
        except Exception:
            pass
        icon.stop()

    try:
        menu_items = [
            MenuItem("打开网页", open_web, default=True),
            MenuItem("立即采集", trigger_crawl),
        ]
        if separator is not None:
            menu_items.append(separator)
        menu_items.append(MenuItem("打开日志目录", open_log_dir))
        menu_items.append(MenuItem("退出", quit_app))

        icon = pystray.Icon(
            "amzpilot",
            _make_icon(),
            "AmzPilot 选品库",
            menu=Menu(*menu_items),
        )
        threading.Thread(target=icon.run, daemon=True).start()
        logger.info("[tray] 托盘已启动")
        return icon
    except Exception as exc:
        logger.warning("[tray] 托盘启动失败：%s", exc)
        return None
