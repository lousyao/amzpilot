"""选品库用例层。

与规则优选（``app/analysis/rules.py``）的区别：
- 规则优选：系统按配置自动打分排序，输出「应该关注什么」
- 选品库：用户主动添加/标记的对象，需要**长期跟踪状态变化**

设计参考成熟项目的「订阅」模型：可追踪、有状态、有来源、可备注。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

# 状态流转：新建 → 跟踪中 → 已入选 / 已排除
STATUS_NEW = "new"
STATUS_TRACKING = "tracking"
STATUS_SHORTLISTED = "shortlisted"
STATUS_REJECTED = "rejected"

ALL_STATUSES = (STATUS_NEW, STATUS_TRACKING, STATUS_SHORTLISTED, STATUS_REJECTED)

STATUS_LABELS = {
    STATUS_NEW: "新建",
    STATUS_TRACKING: "跟踪中",
    STATUS_SHORTLISTED: "已入选",
    STATUS_REJECTED: "已排除",
}

SOURCE_LABELS = {
    "ranking": "榜单",
    "browser": "浏览器",
    "manual": "手动",
}


@dataclass
class WatchItemData:
    """选品库条目数据。"""

    id: int
    asin: Optional[str]
    title: str
    source: str
    source_url: str
    category_name: str
    category_id: Optional[str]
    status: str
    priority: int
    price: Optional[float]
    rating: Optional[float]
    image_url: str
    comment: str
    reject_reason: str
    created_at: str
    updated_at: str

    @classmethod
    def build(cls, row: Any) -> "WatchItemData":
        return cls(
            id=row.id,
            asin=row.asin,
            title=row.title,
            source=row.source,
            source_url=row.source_url,
            category_name=row.category_name,
            category_id=row.category_id,
            status=row.status,
            priority=row.priority,
            price=row.price,
            rating=row.rating,
            image_url=row.image_url,
            comment=row.comment,
            reject_reason=row.reject_reason,
            created_at=row.created_at.isoformat() if row.created_at else "",
            updated_at=row.updated_at.isoformat() if row.updated_at else "",
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "asin": self.asin or "",
            "title": self.title,
            "source": self.source,
            "source_label": SOURCE_LABELS.get(self.source, self.source),
            "source_url": self.source_url,
            "category_name": self.category_name,
            "category_id": self.category_id or "",
            "status": self.status,
            "status_label": STATUS_LABELS.get(self.status, self.status),
            "priority": self.priority,
            "price": self.price,
            "rating": self.rating,
            "image_url": self.image_url,
            "comment": self.comment,
            "reject_reason": self.reject_reason,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class WatchlistService:
    """选品库用例集合。"""

    # ---------- 读 ----------

    def list(
        self,
        status: Optional[str] = None,
        source: Optional[str] = None,
        keyword: str = "",
        limit: int = 200,
    ) -> List[WatchItemData]:
        """列出选品库条目（按优先级、时间排序）。"""
        from sqlalchemy import select

        from app.models import WatchItem

        with session_scope() as session:
            stmt = select(WatchItem)
            if status:
                stmt = stmt.where(WatchItem.status == status)
            if source:
                stmt = stmt.where(WatchItem.source == source)
            if keyword:
                like = f"%{keyword}%"
                stmt = stmt.where(
                    (WatchItem.title.like(like))
                    | (WatchItem.asin.like(like))
                    | (WatchItem.category_name.like(like))
                )
            rows = session.execute(
                stmt.order_by(
                    WatchItem.priority.asc(), WatchItem.created_at.desc()
                ).limit(limit)
            ).scalars()
            return [WatchItemData.build(r) for r in rows]

    def get(self, item_id: int) -> Optional[WatchItemData]:
        """按主键读取。"""
        from app.models import WatchItem

        with session_scope() as session:
            row = session.get(WatchItem, item_id)
            return WatchItemData.build(row) if row else None

    def exists_asin(self, asin: str) -> bool:
        """该 ASIN 是否已在库中（未排除的都算）。"""
        from sqlalchemy import select

        from app.models import WatchItem

        if not asin:
            return False
        with session_scope() as session:
            row = session.execute(
                select(WatchItem.id).where(
                    WatchItem.asin == asin, WatchItem.status != STATUS_REJECTED
                )
            ).first()
            return row is not None

    def stats(self) -> Dict[str, int]:
        """各状态数量统计。"""
        from sqlalchemy import func, select

        from app.models import WatchItem

        with session_scope() as session:
            total = session.query(WatchItem).count()
            counts = {s: 0 for s in ALL_STATUSES}
            rows = session.execute(
                select(WatchItem.status, func.count(WatchItem.id)).group_by(
                    WatchItem.status
                )
            ).all()
            for status, cnt in rows:
                counts[status] = cnt
            counts["total"] = total
            return counts

    # ---------- 写 ----------

    def add(
        self,
        asin: Optional[str] = None,
        title: str = "",
        source: str = "manual",
        source_url: str = "",
        category_name: str = "",
        category_id: Optional[str] = None,
        price: Optional[float] = None,
        rating: Optional[float] = None,
        image_url: str = "",
        comment: str = "",
        priority: int = 0,
    ) -> Dict[str, Any]:
        """添加到选品库。

        同一 ASIN 重复添加会被拒绝（已排除的除外，可重新捡回来）。
        """
        from app.models import WatchItem

        if asin and self.exists_asin(asin):
            return {"ok": False, "message": f"ASIN {asin} 已在选品库中"}

        with session_scope() as session:
            item = WatchItem(
                asin=(asin or None),
                title=title or "",
                source=source or "manual",
                source_url=source_url or "",
                category_name=category_name or "",
                category_id=category_id,
                status=STATUS_NEW,
                priority=int(priority or 0),
                price=price,
                rating=rating,
                image_url=image_url or "",
                comment=comment or "",
            )
            session.add(item)
            session.flush()
            data = WatchItemData.build(item)
        return {"ok": True, "message": "已加入选品库", "data": data.to_dict()}

    def update(self, item_id: int, **fields: Any) -> Dict[str, Any]:
        """更新条目（状态、优先级、备注等）。"""
        from app.models import WatchItem

        allowed = (
            "title", "status", "priority", "comment", "reject_reason",
            "category_name", "category_id", "price", "rating", "image_url",
        )
        with session_scope() as session:
            row = session.get(WatchItem, item_id)
            if row is None:
                return {"ok": False, "message": "条目不存在"}
            for key in allowed:
                if key in fields and fields[key] is not None:
                    setattr(row, key, fields[key])
            # 标记为已入选时清掉排除原因
            if fields.get("status") == STATUS_SHORTLISTED:
                row.reject_reason = ""
            session.flush()
            data = WatchItemData.build(row)
        return {"ok": True, "message": "已更新", "data": data.to_dict()}

    def set_status(self, item_id: int, status: str, reason: str = "") -> Dict[str, Any]:
        """流转状态。"""
        if status not in ALL_STATUSES:
            return {"ok": False, "message": f"未知状态：{status}"}
        payload = {"status": status}
        if status == STATUS_REJECTED:
            payload["reject_reason"] = reason
        return self.update(item_id, **payload)

    def remove(self, item_id: int) -> Dict[str, Any]:
        """删除条目。"""
        from app.models import WatchItem

        with session_scope() as session:
            row = session.get(WatchItem, item_id)
            if row is None:
                return {"ok": False, "message": "条目不存在"}
            session.delete(row)
        return {"ok": True, "message": "已删除"}

    def clear_rejected(self) -> Dict[str, Any]:
        """清空已排除的条目。"""
        from sqlalchemy import select

        from app.models import WatchItem

        with session_scope() as session:
            rows = session.execute(
                select(WatchItem).where(WatchItem.status == STATUS_REJECTED)
            ).scalars().all()
            for row in rows:
                session.delete(row)
            count = len(rows)
        return {"ok": True, "message": f"已清空 {count} 条已排除记录"}


from app.core.database import session_scope  # noqa: E402  （放在文件末尾避免循环导入）

# 全局服务实例
watchlist_service = WatchlistService()
