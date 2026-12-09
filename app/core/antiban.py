"""防风控执行器 —— 把抓取纪律固化成代码，而不是靠人工自觉。

核心原则（针对亚马逊反爬）：
1. **复用真实浏览器**：通过 CDP 接管本机已登录的 Chrome，携带真实 Cookie、
   真实 TLS 指纹、真实 JS 环境。比无头指纹伪装安全得多。
2. **行为节奏优先于速度**：导航后硬等待 + 慢轮询，类目之间长间隔。
3. **不制造异常特征**：不新开大量标签页、不并发导航、不改 UA。
4. **熔断优先于重试**：一旦识别到验证码/机器人校验，立即熔断冷却，
   而不是继续加压 —— 这是最容易把账号搞挂的行为。
5. **预算硬上限**：单日和单类目都有请求预算，超出即停。
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, Optional

from app.core.config import DATA_DIR, config

# 每日请求计数持久化文件（进程重启后仍受预算约束）
BUDGET_FILE = DATA_DIR / "request_budget.json"


class CaptchaDetected(RuntimeError):
    """检测到验证码/机器人校验 —— 触发熔断。"""


class EmptyRanking(RuntimeError):
    """该类目在亚马逊侧没有 New Releases 榜单（页面返回空列表），不是抓取失败。"""


class BudgetExceeded(RuntimeError):
    """超出请求预算 —— 本轮任务终止。"""


@dataclass
class FetchStats:
    """一次任务内的防风控统计，用于前端展示与审计。"""

    requests_made: int = 0
    captcha_hits: int = 0
    cooldowns: int = 0
    started_at: datetime = field(default_factory=datetime.now)
    notes: list[str] = field(default_factory=list)

    def note(self, msg: str) -> None:
        self.notes.append(msg)


class AntiBotGuard:
    """防风控守卫：预算、冷却、节奏控制。

    单例使用（``guard = AntiBotGuard()``），因为预算和冷却状态必须跨调用共享。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._daily_requests: Dict[str, int] = {"date": "", "count": 0}
        self._cooldown_until: Optional[datetime] = None
        self._last_category_fetch: Dict[str, datetime] = {}
        self._load_budget()

    # ---------- 持久化的每日预算 ----------

    def _load_budget(self) -> None:
        if BUDGET_FILE.exists():
            try:
                import json

                self._daily_requests = json.loads(BUDGET_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._daily_requests = {"date": "", "count": 0}

    def _save_budget(self) -> None:
        try:
            import json

            BUDGET_FILE.parent.mkdir(parents=True, exist_ok=True)
            BUDGET_FILE.write_text(
                json.dumps(self._daily_requests, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    # ---------- 预算 ----------

    def check_budget(self) -> None:
        """检查每日预算，超限抛 :class:`BudgetExceeded`。"""
        with self._lock:
            today = date.today().isoformat()
            if self._daily_requests.get("date") != today:
                self._daily_requests = {"date": today, "count": 0}
                self._save_budget()
            budget = int(config.get("system", "daily_request_budget", default=120) or 120)
            if self._daily_requests["count"] >= budget:
                raise BudgetExceeded(
                    f"今日请求数已达上限 {budget}，本轮不再抓取（明��自动恢复）"
                )

    def consume(self, count: int = 1) -> None:
        """消耗一次请求配额。"""
        with self._lock:
            today = date.today().isoformat()
            if self._daily_requests.get("date") != today:
                self._daily_requests = {"date": today, "count": 0}
            self._daily_requests["count"] += count
            self._save_budget()

    @property
    def used_today(self) -> int:
        with self._lock:
            today = date.today().isoformat()
            if self._daily_requests.get("date") != today:
                return 0
            return int(self._daily_requests.get("count", 0))

    # ---------- 冷却 ----------

    @property
    def cooldown_until(self) -> Optional[datetime]:
        with self._lock:
            return self._cooldown_until

    def in_cooldown(self) -> bool:
        """是否处于验证码熔断冷却期。"""
        with self._lock:
            if self._cooldown_until is None:
                return False
            if datetime.now() >= self._cooldown_until:
                self._cooldown_until = None
                return False
            return True

    def trigger_cooldown(self, reason: str, minutes: Optional[int] = None) -> datetime:
        """触发熔断冷却。"""
        with self._lock:
            mins = minutes if minutes is not None else int(
                config.get("system", "captcha_cooldown_minutes", default=180) or 180
            )
            self._cooldown_until = datetime.now() + timedelta(minutes=mins)
            return self._cooldown_until

    def clear_cooldown(self) -> None:
        with self._lock:
            self._cooldown_until = None

    # ---------- 类目节奏 ----------

    def check_category_gap(self, category_id: str) -> Optional[int]:
        """检查该类目距上次抓取的间隔；不足则返回需等待的秒数。"""
        with self._lock:
            last = self._last_category_fetch.get(category_id)
            if last is None:
                return None
            gap_min = int(
                config.get("system", "min_same_category_gap_minutes", default=90) or 90
            )
            elapsed = (datetime.now() - last).total_seconds()
            need = gap_min * 60 - elapsed
            return int(need) if need > 0 else None

    def mark_category_fetched(self, category_id: str) -> None:
        with self._lock:
            self._last_category_fetch[category_id] = datetime.now()

    # ---------- 节奏控制 ----------

    @staticmethod
    def sleep_between_categories() -> None:
        """类目之间的等待：基准间隔 + 随机抖动，打散机器节奏。"""
        base = int(config.get("system", "category_gap_seconds", default=45) or 45)
        jitter = random.uniform(0.6, 1.5)
        total = base * jitter
        time.sleep(total)

    @staticmethod
    def sleep_hard_wait() -> None:
        """导航后的硬等待，附加少量随机抖动。"""
        base = int(config.get("system", "nav_hard_wait", default=22) or 22)
        time.sleep(base + random.uniform(0, 4))

    def status(self) -> Dict[str, object]:
        """返回防风控状态，供前端展示。"""
        with self._lock:
            return {
                "daily_used": self.used_today,
                "daily_budget": int(
                    config.get("system", "daily_request_budget", default=120) or 120
                ),
                "cooldown_until": (
                    self._cooldown_until.isoformat() if self._cooldown_until else None
                ),
                "in_cooldown": self.in_cooldown(),
                "last_fetches": {
                    k: v.isoformat() for k, v in self._last_category_fetch.items()
                },
            }


# 全局单例
guard = AntiBotGuard()
