"""运行时环境准备：首次运行时自动下载并部署后端与浏览器内核。

架构对标成熟的便携式发行方案：
- 发行 exe 只是一个**瘦壳**（面板 + 下载器，体积很小）
- 首次运行「启动服务」时，自动从 GitHub Releases 下载：
  - 便携版 Python 运行时
  - 后端程序包（本项目自身的 zip）
  - 浏览器内核（Chromium）
- 全部落到 exe 同级的 ``runtime/`` 目录，之后一直本地复用
- 用户不需要手动下载、解压、配置任何东西

好处：
- exe 体积小（几百 KB vs 几百 MB），分发快
- 升级只需换一个 zip，瘦壳不用重新打包
- 版本升级与运行时解耦

便携版 Python 采用独立构建（standalone build），无需目标机安装 Python。
"""

from __future__ import annotations

import json
import os
import shutil
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from app.core.config import BASE_DIR

# 运行时目录
RUNTIME_DIR = BASE_DIR / "runtime"
PYTHON_DIR = RUNTIME_DIR / "python"
BACKEND_DIR = RUNTIME_DIR / "backend"
BROWSER_DIR = RUNTIME_DIR / "browsers"
STATE_FILE = RUNTIME_DIR / "state.json"

# 便携版 Python（独立构建，解压即用，不污染系统）
PYTHON_STANDALONE = (
    # 便携版 Python（python-build-standalone 官方发行版）。
    # ⚠️ 地址含具体版本号：换版本后需同步更新（用 GitHub API 查
    #    releases/latest 的资产名可拿到新地址）。格式是 tar.gz，不是 zip。
    "https://github.com/astral-sh/python-build-standalone/releases/download/"
    "20261201/cpython-3.12.16+20261201-x86_64-pc-windows-msvc-install_only.tar.gz"
)

# 本项目后端程序包（GitHub Release 资产）
BACKEND_ASSET = "AmzPilot-backend.zip"
BROWSER_ASSET = "browsers.zip"


def asset_url(asset: str, version: str = "latest", repo_slug: str = "") -> str:
    """Release 资产下载地址。

    🔴 GitHub 的最新版别名是 ``releases/latest/download/<资产>``；
       ``releases/download/latest/<资产>`` 会把 latest 当 tag → 404。
    """
    from app.services.updater import REPO_SLUG as default_slug

    slug = repo_slug or default_slug
    tag = (version or "latest").strip()
    if tag.lower() == "latest":
        return f"https://github.com/{slug}/releases/latest/download/{asset}"
    return f"https://github.com/{slug}/releases/download/{tag}/{asset}"


@dataclass
class PrepareResult:
    """环境准备结果。"""

    ok: bool
    message: str
    steps: List[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.steps is None:
            self.steps = []


def _state() -> Dict[str, object]:
    """读取运行时状态。"""
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


def _save_state(data: Dict[str, object]) -> None:
    """保存运行时状态。"""
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def is_ready() -> bool:
    """运行环境是否已就绪（后端 + Python 都在）。"""
    return bool(_python_exe()) and (BACKEND_DIR / "amzpilot_backend.py").exists()


def _python_exe() -> Optional[Path]:
    """定位便携版 Python。"""
    if not PYTHON_DIR.exists():
        return None
    for name in ("python.exe", "python3.exe"):
        candidate = PYTHON_DIR / name
        if candidate.exists():
            return candidate
    # 解压结构可能是 python/python.exe
    for candidate in PYTHON_DIR.rglob("python.exe"):
        return candidate
    return None


def python_exe() -> Optional[Path]:
    """对外暴露：便携版 Python 路径。"""
    return _python_exe()


def backend_entry() -> Optional[Path]:
    """后端入口脚本路径。"""
    entry = BACKEND_DIR / "amzpilot_backend.py"
    return entry if entry.exists() else None


def _download(
    url: str,
    dest: Path,
    progress: Optional[Callable[[int, int], None]] = None,
    timeout: int = 300,
) -> None:
    """下载文件到 dest（带进度回调）。"""
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")

    with httpx.stream(
        "GET", url, timeout=timeout, follow_redirects=True, headers={"User-Agent": "amzpilot"}
    ) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0) or 0)
        done = 0
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    tmp.replace(dest)


def _extract_zip(zip_path: Path, target: Path, strip_root: bool = True) -> None:
    """解压 zip 到目标目录。

    Args:
        zip_path: 压缩包。
        target: 目标目录。
        strip_root: 是否剥掉压缩包的最外层目录。
    """
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        roots = {n.split("/", 1)[0] for n in names if "/" in n}
        strip = strip_root and len(roots) == 1
        for name in names:
            if strip and "/" in name:
                name = name.split("/", 1)[1]
            if not name:
                continue
            zf.extract(name, target)


def prepare(
    repo_slug: str,
    version: str = "latest",
    progress: Optional[Callable[[str, int, int], None]] = None,
    skip_browser: bool = False,
) -> PrepareResult:
    """准备运行环境（幂等，可重复执行）。

    Args:
        repo_slug: GitHub 仓库标识（owner/repo）。
        version: 版本标签；``latest`` 表示最新 Release。
        progress: 进度回调 ``fn(stage, done, total)``。
        skip_browser: 跳过浏览器内核下载。

    Returns:
        准备结果。
    """
    result = PrepareResult(True, "")
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

    try:
        # ---- 1. 便携版 Python ----
        if not _python_exe():
            result.steps.append("下载便携版 Python 运行时…")
            py_zip = RUNTIME_DIR / "python.zip"
            _download(
                PYTHON_STANDALONE,
                py_zip,
                progress=(lambda d, t: progress("python", d, t)) if progress else None,
            )
            _extract_zip(py_zip, PYTHON_DIR)
            py_zip.unlink(missing_ok=True)
            if not _python_exe():
                return PrepareResult(False, "便携版 Python 解压后未找到可执行文件", result.steps)
        result.steps.append("便携版 Python 就绪")

        # ---- 2. 后端程序包 ----
        if not backend_entry():
            result.steps.append("下载后端程序包…")
            url = asset_url(BACKEND_ASSET, version, repo_slug)
            be_zip = RUNTIME_DIR / BACKEND_ASSET
            _download(
                url,
                be_zip,
                progress=(lambda d, t: progress("backend", d, t)) if progress else None,
            )
            _extract_zip(be_zip, BACKEND_DIR)
            be_zip.unlink(missing_ok=True)
            if not backend_entry():
                return PrepareResult(False, "后端程序包解压后未找到入口脚本", result.steps)
        result.steps.append("后端程序包就绪")

        # ---- 3. 浏览器内核 ----
        if not skip_browser and not any(BROWSER_DIR.rglob("chrome.exe")):
            result.steps.append("下载浏览器内核…")
            url = asset_url(BROWSER_ASSET, version, repo_slug)
            br_zip = RUNTIME_DIR / BROWSER_ASSET
            try:
                _download(
                    url,
                    br_zip,
                    progress=(lambda d, t: progress("browser", d, t)) if progress else None,
                )
                _extract_zip(br_zip, BROWSER_DIR)
                br_zip.unlink(missing_ok=True)
                result.steps.append("浏览器内核就绪")
            except Exception as exc:
                # 内核失败不阻塞 —— 可用系统已装的 Chrome
                result.steps.append(f"浏览器内核下载失败（可改用系统 Chrome）：{exc}")

        _save_state({"prepared_at": _now(), "repo": repo_slug, "version": version})
        result.message = "运行环境准备完成"
        return result

    except Exception as exc:
        return PrepareResult(False, f"环境准备失败：{exc}", result.steps)


def _now() -> str:
    from datetime import datetime

    return datetime.now().isoformat(timespec="seconds")


def status() -> Dict[str, object]:
    """运行环境状态。"""
    py = _python_exe()
    be = backend_entry()
    browser = None
    if BROWSER_DIR.exists():
        for candidate in BROWSER_DIR.rglob("chrome.exe"):
            browser = str(candidate)
            break
    return {
        "ready": bool(py and be),
        "python": str(py) if py else "",
        "backend": str(be) if be else "",
        "browser": browser or "",
        "runtime_dir": str(RUNTIME_DIR),
        "state": _state(),
    }
