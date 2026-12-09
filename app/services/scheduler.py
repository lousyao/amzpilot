"""采集编排：定时任务、手动触发、运行记录。

调度策略（防风控优先）：
- 每次运行最多抓 ``max_categories_per_run`` 个类目（默认 3），不全量扫。
- 类目之间强制长间隔（默认 45 秒 + 抖动）。
- 同一类目两次抓取间隔不足则跳过，标记为 ``skipped`` 而不是硬等。
- 命中验证码立即熔断，本轮剩余类目全部跳过。
- 单日请求预算用尽则整轮终止。
"""

from __future__ import annotations

import json
import logging
import threading
import traceback
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.collectors.factory import UnifiedCollector
from app.core.antiban import BudgetExceeded, CaptchaDetected, EmptyRanking, guard
from app.core.config import config
from app.core.database import session_scope
from app.core.shutdown import is_stopping
from app.models import Run
from app.services import scout

logger = logging.getLogger("amzpilot")

# 运行锁：保证同一时刻只有一个采集任务在跑（并发导航极易触发风控）
_run_lock = threading.Lock()


class SchedulerService:
    """采集任务调度器。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._last_error: Optional[str] = None
        self._last_run_at: Optional[datetime] = None
        self._next_run_at: Optional[datetime] = None
        # 最近一次采集撞到人机验证的信息（供前端引导用户去浏览商品页处理）
        self._challenge: Dict[str, Any] = {}

    # ---------- 状态 ----------

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def status(self) -> Dict[str, Any]:
        """返回调度状态，供前端展示。"""
        return {
            "running": self.is_running,
            "enabled": bool(config.get("system", "enabled", default=True)),
            "interval_minutes": int(
                config.get("system", "schedule_interval_minutes", default=90) or 90
            ),
            "last_run_at": self._last_run_at.isoformat() if self._last_run_at else None,
            "next_run_at": self._next_run_at.isoformat() if self._next_run_at else None,
            "last_error": self._last_error,
            "guard": guard.status(),
        }

    def set_next_run(self, when: Optional[datetime]) -> None:
        with self._lock:
            self._next_run_at = when

    def last_challenge(self) -> Dict[str, Any]:
        """最近一次人机验证挑战信息。

        返回 ``{"pending": bool, "url": str, "category": str, "message": str}``。
        浏览商品页与后台采集共用同一个浏览器会话，人工在浏览商品页过完验证后，
        后台采集即可继续（cookie 已共享）。
        """
        with self._lock:
            data = dict(self._challenge)
        data.setdefault("pending", False)
        data.setdefault("url", "")
        data.setdefault("category", "")
        data.setdefault("message", "")
        return data

    def clear_challenge(self) -> None:
        """清除挑战标记（用户已处理）。"""
        with self._lock:
            self._challenge = {}

    # ---------- 执行 ----------

    def run_now(self, trigger: str = "manual", category_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        """立即执行一轮采集（同步阻塞）。

        Args:
            trigger: 触发来源（manual/schedule）。
            category_ids: 限定类目；None 表示按配置顺序取。

        Returns:
            运行结果摘要。
        """
        if not _run_lock.acquire(blocking=False):
            return {
                "success": False,
                "message": "已有采集任务在运行中，请稍候",
                "running": True,
            }
        try:
            return self._execute(trigger, category_ids)
        finally:
            _run_lock.release()

    def run_in_background(
        self, trigger: str = "manual", category_ids: Optional[List[str]] = None
    ) -> None:
        """在后台线程执行采集，供 API 立即返回。

        Args:
            category_ids: 指定只采这些类目（None = 按队列取本轮名额）。
        """

        def _target() -> None:
            try:
                self.run_now(trigger, category_ids)
            except Exception:
                logger.exception("[scheduler] 后台采集线程异常")

        threading.Thread(target=_target, name="scout-run", daemon=True).start()

    def _execute(
        self, trigger: str, category_ids: Optional[List[str]]
    ) -> Dict[str, Any]:
        """实际执行一轮采集。"""
        with self._lock:
            self._running = True
            self._last_error = None

        with session_scope() as session:
            run = Run(status="running", trigger=trigger)
            session.add(run)
            session.flush()
            run_id = run.id

        collector = UnifiedCollector()
        cats = self._pick_categories(category_ids)
        stats: Dict[str, Any] = {"captcha": False, "notes": []}
        ok_count = 0
        items_total = 0
        message = ""

        logger.info(
            "[scheduler] 开始采集（%s），本轮 %d 个类目：%s",
            trigger,
            len(cats),
            "、".join(f"{c.get('name', c['id'])}#{c.get('node_id') or c['id']}" for c in cats) or "（空）",
        )

        try:
            if not collector.available():
                message = (
                    "无可用浏览器：CDP 端口未开启且无头模式不可用"
                    "（请用 --remote-debugging-port=9222 启动 Chrome，或检查 Playwright 内核）"
                )
            else:
                stats["mode"] = collector.active_mode()
                for idx, cat in enumerate(cats):
                    # 🔴 收到停止信号就放弃剩余类目 —— 协作停止，
                    #    避免正在导航时被强杀，留下半截事务或不完整快照。
                    if is_stopping():
                        stats["notes"].append("收到停止信号，中止本轮剩余类目")
                        break

                    if idx > 0:
                        guard.sleep_between_categories()

                    # 显示名带父级路径：不同大类下同名子类目（Accessories）不再混淆
                    label = cat.get("name", cat["id"])
                    try:
                        from app.services import catalog

                        with session_scope() as session:
                            path = catalog.node_path(session, cat.get("node_id") or cat["id"])
                        names = [p.get("name") for p in reversed(path) if p.get("name")]
                        if names:
                            label = " › ".join(names)
                    except Exception:  # noqa: BLE001
                        pass

                    need = guard.check_category_gap(cat["id"])
                    if need is not None:
                        stats["notes"].append(
                            f"{label} 间隔不足，跳过（还需 {need // 60} 分钟）"
                        )
                        logger.info(
                            "[scheduler] 跳过 %s：距上次采集不足间隔（还需 %d 分钟）",
                            label,
                            need // 60,
                        )
                        continue

                    logger.info(
                        "[scheduler] 抓取 %s（%s）",
                        label,
                        cat.get("url", ""),
                    )
                    try:
                        # 🔴 用 fetch_sync 而不是 asyncio.run(collector.fetch(...))：
                        #    Playwright 的页面对象绑定创建它的 event loop，
                        #    在这里 asyncio.run 会新建一个 loop →
                        #    报 "Connection closed while reading from the driver"。
                        #    fetch_sync 把整个抓取流程投递到浏览器运行时的
                        #    常驻 loop 里执行，页面与 loop 始终一致。
                        result = collector.fetch_sync(cat)
                    except CaptchaDetected as exc:
                        stats["captcha"] = True
                        stats["notes"].append(str(exc))
                        # 记录被拦的网址：前端可一键跳到「浏览商品」页人工过验证。
                        # 🔴 浏览商品与后台采集是两个独立浏览器实例（不共享 cookie），
                        #    人工过完验证后要点「同步登录态」把 cookie 同步给采集实例，
                        #    否则采集会反复撞同一个墙。
                        stats["challenge_url"] = cat.get("url", "")
                        stats["challenge_category"] = cat.get("name", "")
                        message = str(exc)
                        break  # 熔断：不再继续抓取
                    except BudgetExceeded as exc:
                        stats["notes"].append(str(exc))
                        message = str(exc)
                        break
                    except EmptyRanking as exc:
                        # 亚马逊该节点没有 New Releases 榜单：算「采过了」排到队尾，
                        # 不计入成功，也不当失败一直重试。
                        stats.setdefault("empty", []).append(str(exc))
                        logger.info("[scheduler] %s 跳过：该类目在亚马逊侧无 New Releases 榜单", label)
                        try:
                            from app.services import category_tree as tree_service

                            with session_scope() as session:
                                tree_service.mark_collected(
                                    session, cat.get("node_id") or cat["id"], success=True
                                )
                        except Exception:  # noqa: BLE001
                            pass
                        continue
                    except Exception as exc:
                        stats["notes"].append(f"{label} 抓取失败: {exc}")
                        logger.warning(
                            "[scheduler] %s 抓取失败：%s",
                            label,
                            exc,
                        )
                        # 失败也记「尝试时间」，把这个类目排到队尾，别卡住整条队列
                        try:
                            from app.services import category_tree as tree_service

                            with session_scope() as session:
                                tree_service.mark_collected(
                                    session, cat.get("node_id") or cat["id"], success=False
                                )
                        except Exception:  # noqa: BLE001
                            pass
                        continue

                    with session_scope() as session:
                        created, updated = scout.persist_scrape(session, result, run_id)
                        # 记录采集时间 + 消耗一次性置顶，保证下一轮轮转到别的类目
                        from app.services import category_tree as tree_service

                        tree_service.mark_collected(
                            session, cat.get("node_id") or cat["id"]
                        )
                        items_total += result.count
                    ok_count += 1
                    logger.info(
                        "[scheduler] %s 完成：%d 条（新增 %d / 更新 %d）",
                        label,
                        result.count,
                        created,
                        updated,
                    )
                    stats.setdefault("results", []).append(
                        {
                            "category": label,
                            "count": result.count,
                            "created": created,
                            "updated": updated,
                        }
                    )
        except Exception as exc:  # 兜底：任何未预期异常都要留痕
            message = f"任务异常: {exc}"
            stats["traceback"] = traceback.format_exc()[-2000:]
        finally:
            with session_scope() as session:
                run = session.get(Run, run_id)
                if run is not None:
                    run.finished_at = datetime.now()
                    run.status = (
                        "success"
                        if ok_count > 0
                        else ("failed" if message else "skipped")
                    )
                    run.categories_total = len(cats)
                    run.categories_ok = ok_count
                    run.items_total = items_total
                    run.message = message or f"成功抓取 {ok_count} 个类目 / {items_total} 条"
                    run.stats_json = json.dumps(stats, ensure_ascii=False)

            with self._lock:
                self._running = False
                self._last_run_at = datetime.now()
                if message:
                    self._last_error = message
                # 记录/清除人机验证挑战状态
                if stats.get("captcha"):
                    self._challenge = {
                        "pending": True,
                        "url": stats.get("challenge_url", ""),
                        "category": stats.get("challenge_category", ""),
                        "message": message,
                    }
                else:
                    self._challenge = {}

            logger.info(
                "[scheduler] 本轮结束：成功 %d/%d 个类目，商品 %d 条，跳过空榜单 %d 个%s",
                ok_count,
                len(cats),
                items_total,
                len(stats.get("empty") or []),
                f"（{message}）" if message else "",
            )

        return {
            "success": ok_count > 0,
            "message": message or f"成功抓取 {ok_count} 个类目 / {items_total} 条商品",
            "run_id": run_id,
            "categories_ok": ok_count,
            "categories_total": len(cats),
            "items_total": items_total,
            "stats": stats,
        }

    def _pick_categories(self, category_ids: Optional[List[str]]) -> List[Dict[str, Any]]:
        """按配置选取本轮要抓的类目。

        🔴 2026-12-09 起采集目标来自【类目树】：enabled=采集、prio=优先级。
           不再读用户手填的类目表（那张表逐步废弃），只有在树还没采集时
           才回退到旧配置，保证首次运行也有东西可抓。
        """
        limit = int(config.get("system", "max_categories_per_run", default=3) or 3)

        targets: List[Dict[str, Any]] = []
        try:
            from app.services import category_tree as tree_service

            with session_scope() as session:
                targets = tree_service.collection_targets(session)
        except Exception as exc:  # noqa: BLE001
            targets = []
            logger.warning("[scheduler] 读取类目树采集目标失败：%s", exc)

        if targets:
            if category_ids:
                wanted = set(category_ids)
                targets = [
                    c for c in targets
                    if c["id"] in wanted or c.get("node_id") in wanted
                ]
            return targets[:limit]

        # 兜底：类目树还没采集过 → 用旧配置
        cats = config.enabled_categories()
        if category_ids:
            wanted = set(category_ids)
            cats = [c for c in cats if c["id"] in wanted]
        return cats[:limit]


# 全局单例
scheduler = SchedulerService()
