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

logger = logging.getLogger("amzpilot")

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

    我们的目录结构：``runtime/browsers/<版本目录>/chrome-win64/chrome.exe``
    → 搜索根必须是 ``runtime/browsers``（版本目录的上一级）。

    🔴 层级必须数准：exe → chrome-win64 → <版本目录> → browsers
       少上溯一级就会指向版本目录本身，Playwright 找不到内核而回退到
       自带缓存，表现为「驱动连接被关闭」。
    """
    exe = browser_executable()
    if exe is None:
        return None

    # chrome-win64/chrome.exe → chrome-win64 → <版本目录> → <搜索根>
    # 特征判断：版本目录里必然有 chrome-win64 子目录。
    root = exe.parent
    if root.name == "chrome-win64":
        root = root.parent            # 现在是版本目录
        if (root / "chrome-win64").is_dir():
            root = root.parent        # 再上一级才是搜索根（含版本目录的那个）
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(root)
    logger.info("[runtime] 浏览器内核就绪：%s（搜索根 %s）", exe, root)
    return exe


def bundle_browser_zip() -> Optional[Path]:
    """把浏览器内核单独压成 zip（供「精简版 exe」首启自动下载用）。

    这个 zip 只作为 Release 资产存在，**不是**用户手动处理的包 ——
    用户下载的是整个程序目录的 zip，内核已包含在内。
    精简版用户不需要手工解压，程序首启会自动下载并部署这个内核包。
    """
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser_path = Path(p.chromium.executable_path)
    except Exception:
        return None

    if not browser_path.exists():
        return None

    version_dir = browser_path.parent.parent.name  # 如 chromium-1255
    from app.core.config import BASE_DIR

    zip_path = BASE_DIR / BROWSER_ASSET_NAME
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(browser_path.parent.rglob("*")):
            if path.is_file():
                # 保留版本目录层级，解压后 Playwright 能直接识别
                arcname = (
                    Path(version_dir)
                    / browser_path.parent.name
                    / path.relative_to(browser_path.parent)
                )
                zf.write(path, arcname)
    return zip_path


def _normalize_browser_layout(target_dir: Path) -> None:
    """把解压后的内核目录规整成统一布局。

    实测 zip 内有两种结构（取决于打包时的相对路径基准）：
    - ``<版本目录>/chrome-win64/chrome.exe``
    - ``<版本目录>/chrome.exe``（以 chrome-win64 为基准打包时）

    目标布局：``<target_dir>/<版本目录>/chrome-win64/chrome.exe``

    Playwright 的 ``PLAYWRIGHT_BROWSERS_PATH`` 需要指向【包含版本目录的父目录】，
    即 ``<target_dir>``，所以只要保证 chrome.exe 可被定位即可。
    """
    if not target_dir.exists():
        return

    for exe in target_dir.rglob("chrome.exe"):
        # 已是标准布局：<版本>/chrome-win64/chrome.exe
        if exe.parent.name == "chrome-win64":
            return

        # 结构不标准 → 规范成 <版本>/chrome-win64/chrome.exe
        version_dir = exe.parent          # <版本目录> 或直接是内核根
        if version_dir.parent == target_dir:
            # 已经是 <target>/<版本>/chrome.exe，只缺 chrome-win64 这层
            wrapper = version_dir / "chrome-win64"
            if not wrapper.exists():
                try:
                    wrapper.mkdir()
                    for item in list(version_dir.iterdir()):
                        if item == wrapper:
                            continue
                        shutil.move(str(item), str(wrapper / item.name))
                    return
                except OSError:
                    pass
        return

    logger.warning("[runtime] 解压后未找到 chrome.exe")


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

    # 🔴 内核包内是「<版本目录>/chrome-win64/...」结构。
    #    但不同 Playwright 版本布局可能不同（有的直接是 chrome-win64/），
    #    所以解压后统一规整成 runtime/browsers/<版本>/chrome-win64/...
    _normalize_browser_layout(target_dir)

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
