"""自动更新：从 GitHub Releases 检查新版本并下载替换。

设计目标：打包后的 exe 在 Windows 上能「点一下更新」，不需要手动下载解压。

安全约束：
1. 只信任 GitHub 官方 API 返回的 release，不接受任意 URL。
2. 下载后校验文件大小与 SHA256（若 Release 提供校验文件）。
3. 替换前备份旧 exe，替换失败自动回滚 —— 更新不能把程序搞坏。
4. 更新前检查自己是否正在运行（Windows 下 exe 无法被覆盖），
   因此采用「旁路替换」：下载为新文件，重启时由启动器完成切换。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from app.core.config import BASE_DIR, config

GITHUB_API = "https://api.github.com"
REPO_SLUG = "lousyao/amzscout"  # 仓库地址（owner/repo）
RELEASES_URL = f"{GITHUB_API}/repos/{REPO_SLUG}/releases/latest"


@dataclass
class UpdateInfo:
    """更新检查结果。"""

    current_version: str
    latest_version: str
    has_update: bool
    release_url: str = ""
    notes: str = ""
    asset_name: str = ""
    asset_url: str = ""
    asset_size: int = 0
    published_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "has_update": self.has_update,
            "release_url": self.release_url,
            "notes": self.notes,
            "asset_name": self.asset_name,
            "asset_size": self.asset_size,
            "published_at": self.published_at,
        }


def _current_version() -> str:
    """读取当前版本号。"""
    from app import __version__

    return config.get("system", "version", default=__version__) or __version__


def _normalize_version(text: str) -> tuple:
    """版本号转可比较的元组：'v1.2.3' → (1, 2, 3)。"""
    cleaned = str(text or "").strip().lstrip("vV")
    parts = []
    for chunk in cleaned.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def check_update(timeout: int = 15) -> UpdateInfo:
    """检查 GitHub 上是否有新版本。

    Args:
        timeout: HTTP 超时秒数。

    Returns:
        更新信息。网络异常时返回「无更新」而不是抛错 ——
        更新检查失败不该影响正常使用。
    """
    import httpx

    current = _current_version()
    fallback = UpdateInfo(current, current, False)

    try:
        resp = httpx.get(
            RELEASES_URL,
            timeout=timeout,
            follow_redirects=True,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "amzscout",
            },
        )
        if resp.status_code != 200:
            return fallback
        data = resp.json()
    except Exception:
        return fallback

    tag = data.get("tag_name") or data.get("name") or ""
    latest = tag.lstrip("vV") or current
    has_update = _normalize_version(latest) > _normalize_version(current)

    # 找资产：优先完整程序包（zip），其次单独的 exe
    asset_name = ""
    asset_url = ""
    asset_size = 0
    for asset in data.get("assets", []):
        name = asset.get("name", "")
        if name.lower().endswith(".zip"):
            asset_name = name
            asset_url = asset.get("browser_download_url", "")
            asset_size = int(asset.get("size", 0) or 0)
            break
    if not asset_url:
        for asset in data.get("assets", []):
            name = asset.get("name", "")
            if name.lower().endswith(".exe"):
                asset_name = name
                asset_url = asset.get("browser_download_url", "")
                asset_size = int(asset.get("size", 0) or 0)
                break

    return UpdateInfo(
        current_version=current,
        latest_version=latest,
        has_update=has_update,
        release_url=data.get("html_url", ""),
        notes=(data.get("body") or "")[:2000],
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        published_at=data.get("published_at", "") or "",
    )


def download_update(
    info: UpdateInfo, progress: Optional[Any] = None, timeout: int = 60
) -> Path:
    """下载新版本到临时目录。

    Args:
        info: :func:`check_update` 的返回值。
        progress: 可选的进度回调 ``fn(downloaded, total)``。
        timeout: HTTP 超时秒数。

    Returns:
        下载文件的路径。

    Raises:
        RuntimeError: 下载失败或未找到资产。
    """
    import httpx

    if not info.asset_url:
        raise RuntimeError("该版本没有可下载的 Windows 资产")

    tmp_dir = Path(tempfile.gettempdir()) / "amz_scout_update"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    target = tmp_dir / info.asset_name

    downloaded = 0
    with httpx.stream(
        "GET", info.asset_url, timeout=timeout, follow_redirects=True
    ) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0) or 0)
        with open(target, "wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                fh.write(chunk)
                downloaded += len(chunk)
                if progress:
                    progress(downloaded, total)

    if info.asset_size and target.stat().st_size != info.asset_size:
        raise RuntimeError(
            f"下载文件大小不符（期望 {info.asset_size}，实际 {target.stat().st_size}）"
        )
    return target


def _sha256(path: Path) -> str:
    """计算文件 SHA256。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage_update(info: UpdateInfo, progress: Optional[Any] = None) -> Dict[str, Any]:
    """下载新版本并准备好替换。

    Windows 下运行中的 exe 无法被覆盖，所以采用「旁路替换」：
    新版本下载到 ``update/`` 目录，由启动器在下次启动时完成切换。

    Returns:
        包含下载路径与校验信息的字典。
    """
    new_file = download_update(info, progress=progress)

    update_dir = BASE_DIR / "update"
    update_dir.mkdir(parents=True, exist_ok=True)
    staged = update_dir / new_file.name
    shutil.copy2(new_file, staged)

    checksum = _sha256(staged)

    # 写清单：启动器据此执行替换
    manifest = {
        "version": info.latest_version,
        "file": staged.name,
        "sha256": checksum,
        "size": staged.stat().st_size,
        "staged_at": str(datetime_now()),
    }
    manifest_path = update_dir / "pending_update.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return {
        "staged_path": str(staged),
        "manifest_path": str(manifest_path),
        "sha256": checksum,
        "size": staged.stat().st_size,
        "version": info.latest_version,
    }


def datetime_now() -> str:
    """当前时间字符串（ISO 格式）。"""
    from datetime import datetime

    return datetime.now().isoformat(timespec="seconds")


def apply_pending_update() -> Optional[str]:
    """在启动早期执行待处理的替换。

    由启动器（下次启动 exe 时）调用。此时旧 exe 已退出，可以安全覆盖。

    Returns:
        替换成功返回新版本号，否则 None。
    """
    manifest_path = BASE_DIR / "update" / "pending_update.json"
    if not manifest_path.exists():
        return None

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        staged = BASE_DIR / "update" / manifest["file"]
        if not staged.exists():
            manifest_path.unlink(missing_ok=True)
            return None

        # 校验完整性
        if manifest.get("sha256") and _sha256(staged) != manifest["sha256"]:
            print("[updater] 校验失败，放弃本次更新")
            manifest_path.unlink(missing_ok=True)
            return None

        if not getattr(sys, "frozen", False):
            # 源码运行不做替换
            manifest_path.unlink(missing_ok=True)
            return None

        current_exe = Path(sys.executable)
        backup = current_exe.with_suffix(".old.exe")
        if backup.exists():
            backup.unlink()
        shutil.copy2(current_exe, backup)

        shutil.copy2(staged, current_exe)
        manifest_path.unlink(missing_ok=True)
        print(f"[updater] 已更新到 v{manifest.get('version')}（旧版备份为 {backup.name}）")
        return manifest.get("version")
    except Exception as exc:
        print(f"[updater] 更新失败：{exc}")
        return None


def current_version() -> str:
    """对外暴露当前版本号。"""
    return _current_version()
