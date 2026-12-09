"""数据备份端点（本地 SQLite 快照）。

只备份业务数据库，不打包 ``config.json`` —— 配置里有 GitHub Token 等凭据，
备份文件会被下载到用户本机，避免把密钥一起带出去。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse

from app.api.dependencies import get_current_superuser
from app.api.response import Response as ApiResponse, ResponseAPIRouter
from app.core.config import DATA_DIR

router = ResponseAPIRouter()
BACKUP_DIR = Path(DATA_DIR) / "backups"
DB_FILE = Path(DATA_DIR) / "amzpilot.db"


def _safe_name(name: str) -> str:
    """只允许备份目录里的文件名，杜绝路径穿越。"""
    base = Path(name).name
    if not base or not base.endswith(".db"):
        raise HTTPException(status_code=400, detail="备份文件名不合法")
    return base


@router.get("/backups")
def list_backups(
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> List[Dict[str, Any]]:
    """列出本地备份。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    items: List[Dict[str, Any]] = []
    for path in sorted(BACKUP_DIR.glob("amzpilot-*.db"), reverse=True):
        stat = path.stat()
        items.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            }
        )
    return items


@router.post("/backups")
def create_backup(
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> Dict[str, Any]:
    """生成一份一致性 SQLite 备份（WAL 下不能直接复制主库文件）。"""
    if not DB_FILE.exists():
        raise HTTPException(status_code=404, detail="数据库文件不存在")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    name = f"amzpilot-{datetime.now():%Y%m%d-%H%M%S}.db"
    target = BACKUP_DIR / name
    source = sqlite3.connect(str(DB_FILE))
    dest = sqlite3.connect(str(target))
    try:
        source.backup(dest)
    finally:
        dest.close()
        source.close()
    # 只保留最近 20 份，避免磁盘无限增长
    for old in sorted(BACKUP_DIR.glob("amzpilot-*.db"), reverse=True)[20:]:
        try:
            old.unlink()
        except OSError:
            pass
    return {"name": name, "size": target.stat().st_size}


@router.get("/backups/{name}/download")
def download_backup(
    name: str,
    _: Dict[str, Any] = Depends(get_current_superuser),
):
    """下载备份文件。"""
    path = BACKUP_DIR / _safe_name(name)
    if not path.exists():
        raise HTTPException(status_code=404, detail="备份不存在")
    return FileResponse(
        path=str(path),
        media_type="application/octet-stream",
        filename=path.name,
    )


@router.delete("/backups/{name}")
def delete_backup(
    name: str,
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> ApiResponse[Dict[str, Any]]:
    """删除指定备份。"""
    path = BACKUP_DIR / _safe_name(name)
    if not path.exists():
        raise HTTPException(status_code=404, detail="备份不存在")
    path.unlink()
    return ApiResponse(success=True, message=f"已删除备份 {name}")


@router.get("/backups/status")
def backup_status(
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> Dict[str, Any]:
    """备份统计与数据库大小。"""
    count = len(list(BACKUP_DIR.glob("amzpilot-*.db"))) if BACKUP_DIR.exists() else 0
    db_size = DB_FILE.stat().st_size if DB_FILE.exists() else 0
    return {
        "count": count,
        "db_size": db_size,
        "dir": str(BACKUP_DIR),
        "data_dir": str(DATA_DIR),
        "backup_keep": 20,
    }
