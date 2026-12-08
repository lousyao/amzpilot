"""便携运行环境自部署：首次运行时自动下载并部署 Chromium 内核。

设计目标：首次运行时自动准备运行环境，用户无需手工部署任何组件。

本项目的实现：
- 目标设备已装 Chrome → 直接复用，不下载任何东西
- 没装 Chrome → 首次运行自动从 GitHub Release 下载浏览器内核包，
  解压到 exe 同级的 ``runtime/browsers/``，之后一直复用
- 用户只需要下载一个 exe，双击运行，不用手工解压任何东西

为什么不让用户手动解压内核包：
那等于把分发难题转嫁给用户 —— 下载、解压、放对位置，任何一步做错
都会导致「程序启动但抓不到数据」，而且报错现场很难复现。
自动部署只需要一次网络等待，之后完全离线可用。
"""

from __future__ import annotations

import logging
import os
import shutil
import zipfile
from pathlib import Path
from typing import Callable, Dict, Optional

logger = logging.getLogger("amz_scout")

# 浏览器内核的本地部署目录（exe 同级）
RUNTIME_DIR_NAME = "browsers"
# Release 里内核包的资产名
BROWSER_ASSET_NAME = "browsers.zip"

DOWNLOAD_TIMEOUT = 180


def runtime_dir() -> Path:
    """浏览器内核部署目录（exe 同级的 runtime/browsers）。"""
    from app.core.config import BASE_DIR

    return BASE_DIR / "runtime" / RUNTIME_DIR_NAME


def browser_executable() -> Optional[Path]:
    """定位已部署的 Chromium 可执行文件。

    查找顺序：
    1. 随包部署（exe 同级 runtime/browsers/，或 PyInstaller onedir 的 _internal）
    2. 本地 runtime 目录（首次运行自动下载解压到这里）
    3. 系统已安装的 Chrome / Edge

    Returns:
        chrome.exe 路径；找不到返回 None。
    """
    from app.core.config import BASE_DIR, IS_FROZEN

    # 1) 随包部署
    if IS_FROZEN:
        meipass = Path(getattr(__import__("sys"), "_MEIPASS", BASE_DIR))
        for candidate in meipass.rglob("chrome.exe"):
            return candidate

    # 2) 本地 runtime 目录（exe 同级）
    for candidate in runtime_dir().rglob("chrome.exe"):
        return candidate

    # 3) 系统浏览器
    for path in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if Path(path).exists():
            return Path(path)

    return None


def is_deployed() -> bool:
    """内核是否已部署到本地 runtime 目录。"""
    return runtime_dir().exists() and any(runtime_dir().rglob("chrome.exe"))


def setup_playwright_path() -> Optional[Path]:
    """配置 Playwright 的内核路径并返回内核位置。

    Playwright 通过 ``PLAYWRIGHT_BROWSERS_PATH`` 定位内核，
    该变量要指向「包含版本目录的父目录」。

    我们的目录结构：``runtime/browsers/<版本>/chrome-win64/chrome.exe``
    → 搜索根应为 ``runtime/browsers/<版本>`` 的上一级，即 ``runtime/browsers``。
    """
    exe = browser_executable()
    if exe is None:
        return None

    # chrome-win64/chrome.exe → 上溯到版本目录 → 再上溯到搜索根
    root = exe.parent
    if root.name == "chrome-win64":
        root = root.parent
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(root)
    logger.info("[runtime] 浏览器内核就绪：%s", exe)
    return exe


def _asset_url(repo_slug: str) -> str:
    """内核包下载地址（GitHub Release 资产）。"""
    return (
        f"https://github.com/{repo_slug}/releases/latest/download/{BROWSER_ASSET_NAME}"
    )


def deploy_browser(
    repo_slug: str,
    progress: Optional[Callable[[int, int], None]] = None,
    force: bool = False,
) -> Dict[str, object]:
    """下载并部署浏览器内核（幂等）。

    Args:
        repo_slug: GitHub 仓库标识（owner/repo）。
        progress: 进度回调 ``fn(downloaded, total)``。
        force: 为 True 时即使已部署也重新下载。

    Returns:
        含 ``ok`` / ``message`` / ``path`` 的结果字典。
    """
    if is_deployed() and not force:
        exe = browser_executable()
        return {"ok": True, "message": "浏览器内核已部署", "path": str(exe or "")}

    import httpx

    url = _asset_url(repo_slug)
    target_dir = runtime_dir()
    target_dir.parent.mkdir(parents=True, exist_ok=True)

    tmp_zip = target_dir.parent / "browsers.zip.tmp"
    logger.info("[runtime] 正在下载浏览器内核：%s", url)

    try:
        with httpx.stream(
            "GET", url, timeout=DOWNLOAD_TIMEOUT, follow_redirects=True
        ) as resp:
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "message": f"下载失败（HTTP {resp.status_code}）",
                    "path": "",
                }
            total = int(resp.headers.get("content-length", 0) or 0)
            downloaded = 0
            with open(tmp_zip, "wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress:
                        progress(downloaded, total)
    except Exception as exc:
        return {"ok": False, "message": f"下载失败：{exc}", "path": ""}

    logger.info("[runtime] 内核下载完成，开始解压…")
    try:
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        target_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(tmp_zip) as zf:
            zf.extractall(target_dir)
    except Exception as exc:
        return {"ok": False, "message": f"解压失败：{exc}", "path": ""}
    finally:
        tmp_zip.unlink(missing_ok=True)

    exe = browser_executable()
    if exe is None:
        return {"ok": False, "message": "解压后未找到 chrome.exe", "path": ""}

    setup_playwright_path()
    logger.info("[runtime] 浏览器内核部署完成：%s", exe)
    return {"ok": True, "message": "浏览器内核部署完成", "path": str(exe)}


def status() -> Dict[str, object]:
    """运行环境状态，供前端展示。"""
    exe = browser_executable()
    deployed = is_deployed()
    return {
        "browser_deployed": deployed,
        "browser_path": str(exe) if exe else "",
        "runtime_dir": str(runtime_dir()),
        "usable": exe is not None,
    }
