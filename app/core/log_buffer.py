"""运行时日志：内存环形缓冲 + SSE 实时推送。

设计参考成熟项目的实时日志方案：
- 后端用 SSE（``text/event-stream``）推送，前端用 EventSource 订阅
- 日志级别分档（INFO / WARN / ERROR / DEBUG），前端按级别着色
- 内存保留最近 N 条（长期运行不增长）
- 支持「历史回放」：前端接入时先拉最近若干条，再接实时流

为什么用 SSE 而不是 WebSocket：
- 日志是单向的，SSE 更简单，且浏览器原生支持 EventSource（自动重连）
- 经过反代时只需 ``proxy_buffering off``（本项目的反代已对
  ``text/event-stream`` 特殊处理）
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from datetime import datetime
from typing import Deque, Dict, Iterator, List, Optional

# 日志级别（与前端配色对应）
LEVEL_INFO = "INFO"
LEVEL_WARN = "WARN"
LEVEL_ERROR = "ERROR"
LEVEL_DEBUG = "DEBUG"

# 内存保留条数
MAX_ENTRIES = 2000


class LogEntry:
    """一条日志。"""

    __slots__ = ("ts", "level", "message", "source")

    def __init__(
        self, message: str, level: str = LEVEL_INFO, source: str = "app"
    ) -> None:
        self.ts = datetime.now()
        self.level = level
        self.message = message
        self.source = source

    def to_dict(self) -> Dict[str, object]:
        return {
            "ts": self.ts.isoformat(timespec="seconds"),
            "time": self.ts.strftime("%H:%M:%S"),
            "level": self.level,
            "message": self.message,
            "source": self.source,
        }

    def to_sse(self) -> str:
        """编码成 SSE 事件。"""
        import json

        return f"data: {json.dumps(self.to_dict(), ensure_ascii=False)}\n\n"


class LogBuffer:
    """日志环形缓冲 + 订阅者广播。"""

    def __init__(self, max_entries: int = MAX_ENTRIES) -> None:
        self._lock = threading.RLock()
        self._entries: Deque[LogEntry] = deque(maxlen=max_entries)
        self._subscribers: List[threading.Event] = []
        self._counter = 0

    # ---------- 写入 ----------

    def add(
        self, message: str, level: str = LEVEL_INFO, source: str = "app"
    ) -> None:
        """写入一条日志并通知订阅者。"""
        entry = LogEntry(message, level, source)
        with self._lock:
            self._entries.append(entry)
            self._counter += 1
            subscribers = list(self._subscribers)
        for ev in subscribers:
            ev.set()

    def info(self, message: str, source: str = "app") -> None:
        self.add(message, LEVEL_INFO, source)

    def warn(self, message: str, source: str = "app") -> None:
        self.add(message, LEVEL_WARN, source)

    def error(self, message: str, source: str = "app") -> None:
        self.add(message, LEVEL_ERROR, source)

    def debug(self, message: str, source: str = "app") -> None:
        self.add(message, LEVEL_DEBUG, source)

    # ---------- 读取 ----------

    def recent(self, limit: int = 200) -> List[LogEntry]:
        """取最近若干条。"""
        with self._lock:
            items = list(self._entries)
        return items[-limit:] if limit > 0 else items

    def clear(self) -> None:
        """清空缓冲。"""
        with self._lock:
            self._entries.clear()

    @property
    def counter(self) -> int:
        """递增计数（供订阅者判断是否有新日志）。"""
        with self._lock:
            return self._counter

    # ---------- 订阅 ----------

    def subscribe(self) -> "Iterator[LogEntry]":
        """订阅日志流（生成器）。

        首次 yield 最近的日志（回放），之后推送增量。
        """
        event = threading.Event()
        with self._lock:
            self._subscribers.append(event)
            last = len(self._entries)

        try:
            # 回放已有日志
            for entry in self.recent(100):
                yield entry

            while True:
                event.wait(timeout=5.0)
                event.clear()
                with self._lock:
                    if len(self._entries) > last:
                        new_items = list(self._entries)[last:]
                        last = len(self._entries)
                    else:
                        new_items = []
                for entry in new_items:
                    yield entry
        finally:
            with self._lock:
                if event in self._subscribers:
                    self._subscribers.remove(event)


# 全局日志缓冲
log_buffer = LogBuffer()


class RuntimeLogHandler(logging.Handler):
    """把标准 logging 的记录转发到日志缓冲（供前端显示）。"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = {
                logging.DEBUG: LEVEL_DEBUG,
                logging.INFO: LEVEL_INFO,
                logging.WARNING: LEVEL_WARN,
                logging.ERROR: LEVEL_ERROR,
                logging.CRITICAL: LEVEL_ERROR,
            }.get(record.levelno, LEVEL_INFO)
            message = record.getMessage()
            if record.exc_info:
                message = f"{message} | {record.exc_info[1]}"
            log_buffer.add(message, level, record.name)
        except Exception:
            pass  # 日志系统自身不能抛异常


def install_log_bridge() -> None:
    """把根 logger 的记录接入日志缓冲（只装一次）。"""
    root = logging.getLogger()
    if any(isinstance(h, RuntimeLogHandler) for h in root.handlers):
        return
    handler = RuntimeLogHandler()
    handler.setLevel(logging.INFO)
    root.addHandler(handler)
