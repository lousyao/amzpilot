"""图形控制面板（Windows 桌面程序）。

对标同类成熟桌面控制面板的交互形态：
- 顶部：服务状态指示（运行中 / 已停止 / 异常），带状态灯
- 中部：实时运行日志（自动滚动、可复制、可清空）
- 底部：启动服务 / 停止服务 / 重启服务 / 打开站点 / 配置 / 关闭

与后端的关系：
- 面板本身**不持有服务进程**，它通过 HTTP 调用后端的管理接口
  （/api/v1/runtime、/api/v1/status、/api/v1/shutdown）来启停与查状态，
  因此面板崩了不会影响服务，服务独立常驻。
- 服务以独立进程运行（无控制台窗口），面板只是它的可视化控制器。
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger("amzpilot")

APP_TITLE = "AmzPilot 选品库 服务管理控制台"


class StatusDot(QWidget):
    """状态指示灯（绿=运行中 / 灰=已停止 / 红=异常）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._color = QColor("#666666")
        self.setFixedSize(14, 14)

    def set_status(self, running: bool, error: bool = False) -> None:
        if error:
            self._color = QColor("#f85149")
        elif running:
            self._color = QColor("#3fb950")
        else:
            self._color = QColor("#666666")
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(self._color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(1, 1, 12, 12)
        p.end()


class ControlPanel(QMainWindow):
    """服务管理控制台主窗口。"""

    log_signal = Signal(str)

    def __init__(self, api_port: int = 3556, proxy_port: int = 3555) -> None:
        super().__init__()
        self.api_port = api_port
        self.proxy_port = proxy_port
        self.api_base = f"http://127.0.0.1:{api_port}"
        self.site_url = f"http://127.0.0.1:{proxy_port}/"
        self._log_lines: List[str] = []
        self._preparing = False

        self.setWindowTitle(APP_TITLE)
        self.resize(680, 460)
        self._build_ui()

        self.log_signal.connect(self._append_log)
        # 定时刷新状态与日志
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(2000)
        QTimer.singleShot(300, self._refresh)

    # ---------------- UI 构建 ----------------

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        # 标题
        title = QLabel(APP_TITLE)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = QFont("Segoe UI", 13, QFont.Weight.Bold)
        title.setFont(f)
        layout.addWidget(title)

        # 服务状态
        status_box = QGroupBox("服务状态")
        status_layout = QHBoxLayout(status_box)
        status_layout.setContentsMargins(12, 8, 12, 8)

        self.dot = StatusDot()
        self.status_label = QLabel("检查中…")
        self.status_label.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        self.detail_label = QLabel("")
        self.detail_label.setStyleSheet("color: #888;")

        status_layout.addWidget(self.dot)
        status_layout.addWidget(self.status_label)
        status_layout.addSpacing(16)
        status_layout.addWidget(self.detail_label)
        status_layout.addStretch(1)
        layout.addWidget(status_box)

        # 运行日志
        log_box = QGroupBox("运行日志")
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(8, 8, 8, 8)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Consolas", 9, QFont.Weight.Normal))
        log_layout.addWidget(self.log_view)
        layout.addWidget(log_box, 1)

        # 底部按钮
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_start = QPushButton("启动服务")
        self.btn_stop = QPushButton("停止服务")
        self.btn_restart = QPushButton("重启服务")
        self.btn_site = QPushButton("打开站点")
        self.btn_config = QPushButton("配置")
        self.btn_version = QPushButton("检查更新")
        self.btn_close = QPushButton("关闭")

        for b in (self.btn_start, self.btn_stop, self.btn_restart,
                  self.btn_site, self.btn_config, self.btn_version, self.btn_close):
            b.setFixedHeight(30)
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        self.btn_start.clicked.connect(self._start_service)
        self.btn_stop.clicked.connect(self._stop_service)
        self.btn_restart.clicked.connect(self._restart_service)
        self.btn_site.clicked.connect(lambda: webbrowser.open(self.site_url))
        self.btn_config.clicked.connect(self._open_config)
        self.btn_version.clicked.connect(self._check_version)
        self.btn_close.clicked.connect(self._close_app)

    # ---------------- 后端交互 ----------------

    def _api(self, path: str, method: str = "GET", timeout: int = 5) -> Optional[Dict[str, Any]]:
        """调用后端接口。"""
        import httpx

        try:
            resp = httpx.request(
                method, self.api_base + path, timeout=timeout, follow_redirects=False
            )
            try:
                return resp.json()
            except Exception:
                return {"success": resp.status_code < 400, "status": resp.status_code}
        except Exception as exc:
            return {"success": False, "message": str(exc)}

    def _refresh(self) -> None:
        """刷新服务状态与日志。"""
        status = self._api("/api/v1/status")
        if status and status.get("success"):
            data = status.get("data") or {}
            running = bool(data.get("running"))
            err = data.get("last_error")
            self.dot.set_status(running, error=bool(err))
            self.status_label.setText("运行中" if running else "已停止")
            self.status_label.setStyleSheet(
                "color: #3fb950;" if running else "color: #999;"
            )
            guard = data.get("guard") or {}
            self.detail_label.setText(
                f"今日配额 {guard.get('daily_used', 0)}/{guard.get('daily_budget', 0)}"
                + (f"　风控冷却中" if guard.get("in_cooldown") else "")
            )
            if err:
                self._append_log(f"[异常] {err}")
            self.btn_start.setEnabled(not running)
            self.btn_stop.setEnabled(running)
            self.btn_restart.setEnabled(True)
        else:
            self.dot.set_status(False)
            self.status_label.setText("未连接")
            self.status_label.setStyleSheet("color: #999;")
            self.detail_label.setText("后端未启动")
            self.btn_start.setEnabled(True)
            self.btn_stop.setEnabled(False)

        self._pull_log()

    def _pull_log(self) -> None:
        """读取后端日志文件的尾部。"""
        try:
            from app.core.config import LOG_DIR

            log_file = LOG_DIR / "amzpilot.log"
            if not log_file.exists():
                return
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            # 过滤 httpx 的请求噪音，只留业务日志
            lines = [
                ln for ln in lines
                if "httpx:" not in ln and "HTTP Request:" not in ln
            ]
            tail = lines[-200:]
            if len(tail) != len(self._log_lines) or (
                tail and self._log_lines and tail[-1] != self._log_lines[-1]
            ):
                self._log_lines = tail
                self.log_view.setPlainText("\n".join(tail))
                self.log_view.verticalScrollBar().setValue(
                    self.log_view.verticalScrollBar().maximum()
                )
        except Exception:
            pass

    # ---------------- 操作 ----------------

    def _start_service(self) -> None:
        """启动后端服务。

        首次运行会先准备运行环境（下载便携版 Python / 后端包 / 浏览器内核），
        这一步在后台线程执行，界面保持响应并显示进度。
        """
        if self._preparing:
            self._append_log("[面板] 环境准备中，请稍候…")
            return

        self._append_log("[面板] 正在启动服务…")
        threading.Thread(target=self._start_worker, daemon=True).start()

    def _start_worker(self) -> None:
        """后台线程：准备环境 → 拉起后端。"""
        self._preparing = True
        try:
            # ---- 1. 运行环境准备（首次运行需下载）----
            from app.core.bootstrap import is_ready, prepare
            from app.services.updater import REPO_SLUG

            if not is_ready():
                self._append_log("[面板] 首次运行，正在准备运行环境（需要下载）…")

                def on_progress(stage: str, done: int, total: int) -> None:
                    pct = f"{done * 100 // total}%" if total else "…"
                    self.log_signal.emit(
                        f"[面板] 下载 {stage}: {pct} "
                        f"({done // 1024 // 1024}/{max(total,1) // 1024 // 1024} MB)"
                    )

                res = prepare(REPO_SLUG, progress=on_progress)
                for step in res.steps:
                    self.log_signal.emit(f"[面板] {step}")
                if not res.ok:
                    self.log_signal.emit(f"[面板] {res.message}")
                    return

            # ---- 2. 拉起后端 ----
            exe = self._find_backend()
            if exe is None:
                self.log_signal.emit("[面板] 找不到后端程序")
                return

            flags = 0
            if sys.platform == "win32":
                # CREATE_NO_WINDOW：后端进程不弹黑色命令行窗口
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

            from app.core.bootstrap import python_exe

            py = python_exe()
            entry = self._find_backend_entry()
            if py and entry:
                cmd = [str(py), str(entry)]
                cwd = entry.parent
            else:
                cmd = [sys.executable, str(exe), "--service"]
                cwd = exe.parent

            subprocess.Popen(
                cmd,
                cwd=str(cwd),
                creationflags=flags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.log_signal.emit("[面板] 服务已启动（后台运行，无命令行窗口）")
        except Exception as exc:
            self.log_signal.emit(f"[面板] 启动失败：{exc}")
        finally:
            self._preparing = False

    def _find_backend_entry(self):
        """定位后端入口脚本（运行时目录）。"""
        try:
            from app.core.bootstrap import backend_entry

            return backend_entry()
        except Exception:
            return None

    def _stop_service(self) -> None:
        """停止后端服务（走优雅关闭接口）。"""
        self._append_log("[面板] 正在停止服务…")
        res = self._api("/api/v1/shutdown", method="POST", timeout=10)
        if res and res.get("success"):
            self._append_log("[面板] 服务已优雅关闭")
        else:
            self._append_log(f"[面板] 停止失败：{(res or {}).get('message', '未知错误')}")

    def _restart_service(self) -> None:
        self._append_log("[面板] 正在重启…")
        self._stop_service()
        time.sleep(3)
        self._start_service()

    def _open_config(self) -> None:
        """打开配置对话框。"""
        try:
            from app.core.panel_config import ConfigDialog

            dlg = ConfigDialog(self)
            dlg.exec()
            self._append_log("[面板] 配置已打开")
        except Exception as exc:
            self._append_log(f"[面板] 打开配置失败：{exc}")

    def _check_version(self) -> None:
        """检查新版本（后台线程执行，避免卡界面）。"""
        def _worker() -> None:
            try:
                import httpx

                from app import __version__
                from app.services.updater import REPO_SLUG, _normalize_version

                resp = httpx.get(
                    f"https://api.github.com/repos/{REPO_SLUG}/releases/latest",
                    timeout=15,
                    follow_redirects=True,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "User-Agent": "amzpilot",
                    },
                )
                if resp.status_code != 200:
                    self.log_signal.emit(f"[面板] 检查更新失败：HTTP {resp.status_code}")
                    return
                data = resp.json()
                latest = (data.get("tag_name") or "").lstrip("vV")
                if _normalize_version(latest) > _normalize_version(__version__):
                    self.log_signal.emit(
                        f"[面板] 发现新版本 v{latest}（当前 v{__version__}）"
                        f" —— {data.get('html_url', '')}"
                    )
                else:
                    self.log_signal.emit(f"[面板] 已是最新版本 v{__version__}")
            except Exception as exc:
                self.log_signal.emit(f"[面板] 检查更新失败：{exc}")

        threading.Thread(target=_worker, daemon=True).start()

    def _close_app(self) -> None:
        """关闭面板（不停止服务）。"""
        self._append_log("[面板] 关闭控制台（服务继续在后台运行）")
        self.close()

    def _find_backend(self) -> Optional[Path]:
        """定位后端可执行文件。"""
        if getattr(sys, "frozen", False):
            return Path(sys.executable)
        return Path(__file__).resolve().parent.parent.parent / "run.py"

    def _append_log(self, line: str) -> None:
        """追加一行日志到面板。"""
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self.log_view.appendPlainText(f"[{stamp}] {line}")

    def closeEvent(self, event) -> None:  # noqa: N802
        """关闭时停掉定时器，服务不随之停止。"""
        self._timer.stop()
        super().closeEvent(event)


def run_panel(api_port: int = 3556, proxy_port: int = 3555) -> int:
    """启动图形控制面板。"""
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    window = ControlPanel(api_port=api_port, proxy_port=proxy_port)
    window.show()
    return app.exec()
