#!/usr/bin/env python
"""AmzPilot 选品库 —— 瘦壳发行版入口。

这个文件是【瘦壳 exe】的唯一入口，打包时只包含它和它依赖的模块：
- 面板 UI（PySide6）
- 运行环境下载器（纯标准库 urllib）
- 不含 FastAPI / SQLAlchemy / Playwright 等业务依赖

因此 exe 体积只有几百 KB —— 与同类便携式发行方案一致：
运行时（便携版 Python + 后端程序包 + 浏览器内核）在首次「启动服务」时
自动从 GitHub Releases 下载，落到 exe 同级的 runtime/ 目录。

之后升级只需替换 runtime/backend 里的后端程序包，瘦壳本身不用重新分发。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import tarfile
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# exe 同级目录（数据与运行时都放这里）
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

RUNTIME_DIR = BASE_DIR / "runtime"
PYTHON_DIR = RUNTIME_DIR / "python"
BACKEND_DIR = RUNTIME_DIR / "backend"
BROWSER_DIR = RUNTIME_DIR / "browsers"
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"

# GitHub 仓库（后端程序包与浏览器内核的来源）
REPO_SLUG = "lousyao/amzpilot"
BACKEND_ASSET = "AmzPilot-backend.zip"
BROWSER_ASSET = "browsers.zip"


def _asset_url(asset: str, version: str = "latest") -> str:
    """Release 资产下载地址。

    🔴 GitHub 的「最新版」别名是 ``releases/latest/download/<资产>``。
       ``releases/download/latest/<资产>`` 会把 latest 当成 tag，
       仓库没有这个 tag 时直接 404（2026-12-09 首次运行失败的原因）。
    """
    tag = (version or "latest").strip()
    if tag.lower() == "latest":
        return f"https://github.com/{REPO_SLUG}/releases/latest/download/{asset}"
    return f"https://github.com/{REPO_SLUG}/releases/download/{tag}/{asset}"


def _download_asset(asset: str, dest: Path, version: str = "latest", progress=None) -> None:
    """下载资产；latest 404 时用 GitHub API 兜底定位真实地址。"""
    try:
        _download(_asset_url(asset, version), dest, progress=progress)
    except Exception as exc:
        if "404" not in str(exc) or version.lower() != "latest":
            raise
        url = _resolve_asset_url_from_api(asset)
        if not url:
            raise
        _download(url, dest, progress=progress)


def _resolve_asset_url_from_api(asset: str) -> str:
    """用 GitHub API 查 releases/latest 里该资产的下载地址。"""
    import json as _json
    import urllib.request

    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO_SLUG}/releases/latest",
            headers={"User-Agent": "amzpilot", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = _json.loads(resp.read().decode())
        for item in data.get("assets") or []:
            if item.get("name") == asset:
                return item.get("browser_download_url", "")
    except Exception:
        return ""
    return ""

# 便携版 Python（独立构建，解压即用）
PYTHON_STANDALONE = (
    # 便携版 Python（python-build-standalone 官方发行版）。
    # ⚠️ 地址含具体版本号：换版本后需同步更新（用 GitHub API 查
    #    releases/latest 的资产名可拿到新地址）。格式是 tar.gz，不是 zip。
    "https://github.com/astral-sh/python-build-standalone/releases/download/"
    "20261201/cpython-3.12.16+20261201-x86_64-pc-windows-msvc-install_only.tar.gz"
)

API_PORT = 3556
PROXY_PORT = 3555


# ============================================================ 运行环境

def _download(
    url: str,
    dest: Path,
    progress: Optional[Callable[[int, int], None]] = None,
    timeout: int = 600,
) -> None:
    """下载文件（带进度回调）。

    用标准库 urllib 而非 httpx —— 瘦壳要尽量小，httpx 会拖进 OpenSSL。
    """
    import urllib.request

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "amzpilot"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length", 0) or 0)
        done = 0
        with open(tmp, "wb") as fh:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    tmp.replace(dest)


def _extract_zip(zip_path: Path, target: Path, strip_root: bool = True) -> None:
    """解压 zip（可选剥掉最外层目录）。"""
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
            if name:
                zf.extract(name, target)


def _python_exe() -> Optional[Path]:
    """定位便携版 Python。"""
    if not PYTHON_DIR.exists():
        return None
    for candidate in PYTHON_DIR.rglob("python.exe"):
        return candidate
    return None


def _backend_entry() -> Optional[Path]:
    """后端入口。"""
    entry = BACKEND_DIR / "amzpilot_backend.py"
    return entry if entry.exists() else None


def _browser_exe() -> Optional[str]:
    """浏览器内核路径。"""
    if not BROWSER_DIR.exists():
        return ""
    for candidate in BROWSER_DIR.rglob("chrome.exe"):
        return str(candidate)
    return ""


def runtime_status() -> Dict[str, Any]:
    """运行环境状态。"""
    py = _python_exe()
    be = _backend_entry()
    return {
        "ready": bool(py and be),
        "python": str(py) if py else "",
        "backend": str(be) if be else "",
        "browser": _browser_exe(),
    }


def prepare_runtime(
    progress: Optional[Callable[[str, int, int], None]] = None,
    version: str = "latest",
    force_backend: bool = False,
) -> List[str]:
    """准备运行环境（幂等）。

    Args:
        progress: 进度回调 ``fn(stage, done, total)``。
        version: Release 标签；latest 表示最新版。
        force_backend: 强制重下后端程序包（升级用，不动 Python 与内核）。

    Returns:
        执行步骤日志列表；出错时最后一条是错误信息。
    """
    steps: List[str] = []
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

    try:
        # 1) 便携版 Python
        if not _python_exe():
            steps.append("下载便携版 Python 运行时…")
            py_zip = RUNTIME_DIR / "python.zip"
            _download(
                PYTHON_STANDALONE,
                py_zip,
                progress=(lambda d, t: progress("python", d, t)) if progress else None,
            )
            _extract_zip(py_zip, PYTHON_DIR)
            py_zip.unlink(missing_ok=True)
            if not _python_exe():
                steps.append("便携版 Python 解压失败")
                return steps
        steps.append("便携版 Python 就绪")

        # 2) 后端程序包
        if force_backend or not _backend_entry():
            steps.append("更新后端程序包…" if force_backend else "下载后端程序包…")
            be_zip = RUNTIME_DIR / BACKEND_ASSET
            _download_asset(
                BACKEND_ASSET,
                be_zip,
                version,
                progress=(lambda d, t: progress("backend", d, t)) if progress else None,
            )
            _extract_zip(be_zip, BACKEND_DIR)
            be_zip.unlink(missing_ok=True)
            if not _backend_entry():
                steps.append("后端程序包解压失败")
                return steps
        steps.append("后端程序包就绪")

        # 3) 浏览器内核（失败不阻塞，可用系统 Chrome）
        if not _browser_exe():
            steps.append("下载浏览器内核…")
            br_zip = RUNTIME_DIR / BROWSER_ASSET
            try:
                _download_asset(
                    BROWSER_ASSET,
                    br_zip,
                    version,
                    progress=(lambda d, t: progress("browser", d, t)) if progress else None,
                )
                # 🔴 内核不能剥外层目录：Playwright 按 <版本目录>/chrome-win64 定位
                _extract_zip(br_zip, BROWSER_DIR, strip_root=False)
                br_zip.unlink(missing_ok=True)
                steps.append("浏览器内核就绪")
            except Exception as exc:
                steps.append(f"浏览器内核下载失败（可改用系统 Chrome）：{exc}")
    except Exception as exc:
        steps.append(f"环境准备失败：{exc}")
    return steps


# ============================================================ 面板

def run_panel() -> int:
    """启动图形控制面板。"""
    from PySide6.QtCore import Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QPainter
    from PySide6.QtWidgets import (
        QApplication,
        QDialog,
        QDialogButtonBox,
        QFormLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    APP_TITLE = "AmzPilot 选品库 服务管理控制台"

    class StatusDot(QWidget):
        """状态指示灯。"""

        def __init__(self, parent=None) -> None:
            super().__init__(parent)
            self._color = QColor("#666666")
            self.setFixedSize(14, 14)

        def set_status(self, running: bool, error: bool = False) -> None:
            self._color = (
                QColor("#f85149") if error
                else QColor("#3fb950") if running
                else QColor("#666666")
            )
            self.update()

        def paintEvent(self, event) -> None:  # noqa: N802
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(self._color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(1, 1, 12, 12)
            p.end()

    class ConfigDialog(QDialog):
        """配置对话框：代理 / 抓取节奏 / 邮编。"""

        def __init__(self, parent=None) -> None:
            super().__init__(parent)
            self.setWindowTitle("配置")
            self.resize(520, 340)
            layout = QVBoxLayout(self)
            form = QFormLayout()

            self.proxy_type = QLineEdit()
            self.proxy_type.setPlaceholderText("system / http / 留空=关闭")
            form.addRow("代理类型", self.proxy_type)
            self.proxy_host = QLineEdit()
            self.proxy_host.setPlaceholderText("仅手动模式填写，不要带协议头")
            form.addRow("代理主机", self.proxy_host)
            self.proxy_port = QLineEdit()
            form.addRow("代理端口", self.proxy_port)
            self.schema_gap = QLineEdit()
            form.addRow("抓取间隔（秒）", self.schema_gap)
            self.daily_budget = QLineEdit()
            form.addRow("每日请求预算", self.daily_budget)
            self.zipcode = QLineEdit()
            self.zipcode.setPlaceholderText("美国邮编，决定亚马逊站点与币种")
            form.addRow("美国配送邮编", self.zipcode)
            layout.addLayout(form)

            self.env = QLabel()
            self.env.setTextFormat(Qt.TextFormat.RichText)
            layout.addWidget(self.env)

            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok
                | QDialogButtonBox.StandardButton.Cancel
            )
            buttons.accepted.connect(self._save)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)
            self._load()

        def _cfg_path(self) -> Path:
            return DATA_DIR / "config.json"

        def _read(self) -> Dict[str, Any]:
            p = self._cfg_path()
            if p.exists():
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return {}
            return {}

        def _load(self) -> None:
            system = (self._read().get("system") or {})
            self.proxy_type.setText(str(system.get("proxy_type", "system") or "system"))
            self.proxy_host.setText(str(system.get("proxy_host", "") or ""))
            self.proxy_port.setText(str(system.get("proxy_port", 0) or ""))
            self.schema_gap.setText(str(system.get("category_gap_seconds", 45) or 45))
            self.daily_budget.setText(str(system.get("daily_request_budget", 120) or 120))
            self.zipcode.setText(str(system.get("us_zipcode", "10001") or "10001"))
            st = runtime_status()
            html = "<b>运行环境</b><br>"
            for label, value in (
                ("便携版 Python", st["python"] or "未准备"),
                ("后端程序包", st["backend"] or "未准备"),
                ("浏览器内核", st["browser"] or "未准备（可用系统 Chrome）"),
            ):
                ok = "未准备" not in str(value)
                color = "#3fb450" if ok else "#d29922"
                html += f'<div style="color:{color}">● {label}：{value}</div>'
            self.env.setText(html)

        def _save(self) -> None:
            cfg = self._read()
            system = dict(cfg.get("system") or {})
            try:
                system.update(
                    {
                        "proxy_type": self.proxy_type.text().strip() or "system",
                        "proxy_host": self.proxy_host.text().strip(),
                        "proxy_port": int(self.proxy_port.text().strip() or 0),
                        "category_gap_seconds": int(self.schema_gap.text().strip() or 45),
                        "daily_request_budget": int(self.daily_budget.text().strip() or 120),
                        "us_zipcode": self.zipcode.text().strip() or "10001",
                    }
                )
            except ValueError:
                system.setdefault("proxy_type", "system")
            cfg["system"] = system
            p = self._cfg_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self.accept()

    class Panel(QMainWindow):
        """服务管理控制台。"""

        log_signal = Signal(str)

        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(APP_TITLE)
            self.resize(680, 470)
            self._preparing = False
            self._build()
            self.log_signal.connect(self._append)
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._refresh)
            self._timer.start(2000)
            QTimer.singleShot(300, self._refresh)

        def _build(self) -> None:
            root = QWidget()
            self.setCentralWidget(root)
            layout = QVBoxLayout(root)
            layout.setContentsMargins(10, 8, 10, 8)
            layout.setSpacing(8)

            title = QLabel(APP_TITLE)
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
            layout.addWidget(title)

            box = QGroupBox("服务状态")
            row = QHBoxLayout(box)
            row.setContentsMargins(12, 8, 12, 8)
            self.dot = StatusDot()
            self.status = QLabel("检查中…")
            self.status.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            self.detail = QLabel("")
            self.detail.setStyleSheet("color: #888;")
            row.addWidget(self.dot)
            row.addWidget(self.status)
            row.addSpacing(16)
            row.addWidget(self.detail)
            row.addStretch(1)
            layout.addWidget(box)

            log_box = QGroupBox("运行日志")
            log_layout = QVBoxLayout(log_box)
            log_layout.setContentsMargins(8, 8, 8, 8)
            self.log = QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setFont(QFont("Consolas", 9, QFont.Weight.Normal))
            log_layout.addWidget(self.log)
            layout.addWidget(log_box, 1)

            btns = QHBoxLayout()
            btns.setSpacing(8)
            self.b_start = QPushButton("启动服务")
            self.b_stop = QPushButton("停止服务")
            self.b_restart = QPushButton("重启服务")
            self.b_site = QPushButton("打开站点")
            self.b_config = QPushButton("配置")
            self.b_version = QPushButton("检查更新")
            self.b_close = QPushButton("关闭")
            for b in (self.b_start, self.b_stop, self.b_restart, self.b_site,
                      self.b_config, self.b_version, self.b_close):
                b.setFixedHeight(30)
                btns.addWidget(b)
            btns.addStretch(1)
            layout.addLayout(btns)

            self.b_start.clicked.connect(self._start)
            self.b_stop.clicked.connect(self._stop)
            self.b_restart.clicked.connect(self._restart)
            self.b_site.clicked.connect(
                lambda: webbrowser.open(f"http://127.0.0.1:{PROXY_PORT}/")
            )
            self.b_config.clicked.connect(self._config)
            self.b_version.clicked.connect(self._version)
            self.b_close.clicked.connect(self.close)

        # ---- 后端通信 ----

        def _api(self, path: str, method: str = "GET", timeout: int = 5):
            try:
                import urllib.error
                import urllib.request

                req = urllib.request.Request(
                    f"http://127.0.0.1:{API_PORT}{path}", method=method
                )
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        return json.loads(resp.read().decode())
                except urllib.error.HTTPError as exc:
                    try:
                        return json.loads(exc.read().decode())
                    except Exception:
                        return {"success": False, "status": exc.code}
            except Exception as exc:
                return {"success": False, "message": str(exc)}

        def _refresh(self) -> None:
            st = self._api("/api/v1/status")
            if st and st.get("success"):
                data = st.get("data") or {}
                running = bool(data.get("running"))
                err = data.get("last_error")
                self.dot.set_status(running, error=bool(err))
                self.status.setText("运行中" if running else "已停止")
                self.status.setStyleSheet(
                    "color: #3fb450;" if running else "color: #999;"
                )
                guard = data.get("guard") or {}
                self.detail.setText(
                    f"今日配额 {guard.get('daily_used', 0)}/{guard.get('daily_budget', 0)}"
                )
                self.b_start.setEnabled(not running)
                self.b_stop.setEnabled(running)
            else:
                self.dot.set_status(False)
                self.status.setText("未连接")
                self.status.setStyleSheet("color: #999;")
                self.detail.setText("后端未启动")
                self.b_start.setEnabled(True)
                self.b_stop.setEnabled(False)
            self._pull_log()

        def _pull_log(self) -> None:
            f = LOG_DIR / "amzpilot.log"
            if not f.exists():
                return
            try:
                lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
                lines = [
                    x for x in lines
                    if "httpx:" not in x and "HTTP Request:" not in x
                ][-200:]
                if lines:
                    self.log.setPlainText("\n".join(lines))
                    bar = self.log.verticalScrollBar()
                    bar.setValue(bar.maximum())
            except Exception:
                pass

        # ---- 操作 ----

        def _start(self) -> None:
            if self._preparing:
                self._append("[面板] 环境准备中，请稍候…")
                return
            self._append("[面板] 正在启动服务…")
            threading.Thread(target=self._start_worker, daemon=True).start()

        def _start_worker(self) -> None:
            self._preparing = True
            try:
                st = runtime_status()
                if not st["ready"]:
                    self._append("[面板] 首次运行，正在准备运行环境（需要下载）…")

                    def on_progress(stage: str, done: int, total: int) -> None:
                        pct = f"{done * 100 // total}%" if total else "…"
                        self.log_signal.emit(
                            f"[面板] 下载 {stage}: {pct} "
                            f"({done // 1048576}/{max(total,1) // 1048576} MB)"
                        )

                    for step in prepare_runtime(progress=on_progress):
                        self.log_signal.emit(f"[面板] {step}")

                py = _python_exe()
                entry = _backend_entry()
                if not py or not entry:
                    self.log_signal.emit("[面板] 运行环境未就绪，无法启动")
                    return

                flags = 0
                if os.name == "nt":
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

                env = dict(os.environ)
                # 数据与日志放 exe 同级，不靠目录层级猜
                env["AMZ_SCOUT_PROGRAM_DIR"] = str(BASE_DIR)
                env.setdefault("AMZ_SCOUT_ENV", "prod")
                subprocess.Popen(
                    [str(py), str(entry)],
                    cwd=str(entry.parent),
                    creationflags=flags,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                )
                self.log_signal.emit("[面板] 服务已启动（后台运行，无命令行窗口）")
            except Exception as exc:
                self.log_signal.emit(f"[面板] 启动失败：{exc}")
            finally:
                self._preparing = False

        def _stop(self) -> None:
            self._append("[面板] 正在停止服务…")
            res = self._api("/api/v1/shutdown", method="POST", timeout=10)
            self._append(
                "[面板] 服务已优雅关闭"
                if (res or {}).get("success")
                else f"[面板] 停止失败：{(res or {}).get('message', '未知错误')}"
            )

        def _restart(self) -> None:
            self._append("[面板] 正在重启…")
            self._stop()
            time.sleep(3)
            self._start()

        def _config(self) -> None:
            try:
                ConfigDialog(self).exec()
                self._append("[面板] 配置已保存")
            except Exception as exc:
                self._append(f"[面板] 打开配置失败：{exc}")

        def _version(self) -> None:
            def worker() -> None:
                try:
                    import urllib.request

                    req = urllib.request.Request(
                        f"https://api.github.com/repos/{REPO_SLUG}/releases/latest",
                        headers={
                            "Accept": "application/vnd.github+json",
                            "User-Agent": "amzpilot",
                        },
                    )
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        data = json.loads(resp.read().decode())
                    tag = (data.get("tag_name") or "").lstrip("vV")
                    self.log_signal.emit(
                        f"[面板] 最新版本 v{tag} —— {data.get('html_url', '')}"
                    )
                except Exception as exc:
                    self.log_signal.emit(f"[面板] 检查更新失败：{exc}")

            threading.Thread(target=worker, daemon=True).start()

        def _append(self, line: str) -> None:
            self.log.appendPlainText(
                f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {line}"
            )

    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    win = Panel()
    win.show()
    return app.exec()


def main() -> int:
    """入口。"""
    args = sys.argv[1:]
    if "-c" in args:
        # 命令行控制：由运行时准备与后端自己处理
        return _command_mode(args)
    return run_panel()


def _command_mode(args: List[str]) -> int:
    """命令行控制模式（start / stop / update）。"""
    import urllib.request

    cmd = args[args.index("-c") + 1].lower() if "-c" in args and len(args) > args.index("-c") + 1 else ""

    if cmd == "stop":
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{API_PORT}/api/v1/shutdown",
                data=b"", method="POST",
            )
            urllib.request.urlopen(req, timeout=10)
            print("服务已优雅关闭")
        except Exception as exc:
            print(f"停止失败：{exc}")
        return 0

    if cmd == "update":
        for step in prepare_runtime():
            print(step)
        return 0

    if cmd == "start":
        steps = prepare_runtime()
        for step in steps:
            print(step)
        py = _python_exe()
        entry = _backend_entry()
        if py and entry:
            import subprocess

            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            env = dict(os.environ)
            env["AMZ_SCOUT_PROGRAM_DIR"] = str(BASE_DIR)
            env.setdefault("AMZ_SCOUT_ENV", "prod")
            subprocess.Popen(
                [str(py), str(entry)], cwd=str(entry.parent),
                creationflags=flags,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=env,
            )
            print("服务已启动")
            return 0
        print("运行环境未就绪")
        return 1

    print("用法: AmzPilot.exe -c start|stop|update")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
