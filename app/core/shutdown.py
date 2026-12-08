"""优雅退出：收到停止信号时先让业务任务收尾，再退出进程。

Uvicorn 在开始优雅退出前发布「协作停止标志」，让定时任务、
正在跑的采集任务有机会收尾，而不是被直接杀死。

对本项目尤其重要：采集任务正在导航/解析时被杀，
可能留下半截的数据库事务或写入不完整的快照。
"""

from __future__ import annotations

import logging
import signal
import threading
from typing import Callable, Optional

logger = logging.getLogger("amz_scout")

# 停止标志：置位后，业务代码应主动放弃长任务
_stop_requested = threading.Event()


def request_stop() -> None:
    """发布协作停止标志。"""
    _stop_requested.set()


def is_stopping() -> bool:
    """是否已收到停止请求。"""
    return _stop_requested.is_set()


def reset_stop() -> None:
    """清除停止标志（重启时用）。"""
    _stop_requested.clear()


def install_signal_handlers(on_exit: Optional[Callable[[], None]] = None) -> None:
    """注册 SIGINT / SIGTERM 处理器。

    Args:
        on_exit: 停止前执行的收尾回调（如关闭浏览器）。
    """

    def _handler(signum, _frame):
        logger.info("[shutdown] 收到信号 %s，开始优雅收尾", signum)
        request_stop()
        if on_exit is not None:
            try:
                on_exit()
            except Exception as exc:
                logger.warning("[shutdown] 收尾回调异常：%s", exc)
        # 交还默认处理，由 uvicorn 完成优雅关闭
        signal.signal(signum, signal.SIG_DFL)
        signal.raise_signal(signum)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            # 非主线程无法注册，忽略
            pass
