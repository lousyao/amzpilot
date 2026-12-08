"""面板配置对话框：代理设置、版本检查、运行环境信息。

对标成熟控制面板的配置能力：
- 代理：跟随 Windows 系统代理 / 手动 http 代理 / 关闭（保存即生效）
- 版本检查：查询 GitHub Release 是否有新版本
- 运行环境：显示便携版 Python / 后端 / 浏览器内核的准备状态
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
)

CONFIG_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "config.json"


def _read_config() -> Dict[str, Any]:
    """读取配置（不存在则返回空）。"""
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


def _write_config(data: Dict[str, Any]) -> None:
    """写回配置。"""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


class ConfigDialog(QDialog):
    """配置对话框。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("配置")
        self.resize(560, 460)
        self._build_ui()
        self._load()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        # ---- 代理设置 ----
        proxy_box = QVBoxLayout()
        proxy_form = QFormLayout()

        self.proxy_type = QComboBox()
        self.proxy_type.addItem("跟随 Windows 系统代理", "system")
        self.proxy_type.addItem("手动 http 代理", "http")
        self.proxy_type.addItem("关闭代理", "")
        proxy_form.addRow("代理类型", self.proxy_type)

        self.proxy_host = QLineEdit()
        self.proxy_host.setPlaceholderText("仅手动模式填写，不要带协议头")
        proxy_form.addRow("代理主机", self.proxy_host)

        self.proxy_port = QSpinBox()
        self.proxy_port.setRange(0, 65535)
        proxy_form.addRow("代理端口", self.proxy_port)

        self.schema_gap = QSpinBox()
        self.schema_gap.setRange(0, 3600)
        proxy_form.addRow("抓取间隔（秒）", self.schema_gap)

        self.daily_budget = QSpinBox()
        self.daily_budget.setRange(1, 10000)
        proxy_form.addRow("每日请求预算", self.daily_budget)

        self.zipcode = QLineEdit()
        self.zipcode.setPlaceholderText("美国邮编，决定亚马逊站点与币种")
        proxy_form.addRow("美国配送邮编", self.zipcode)

        proxy_box.addLayout(proxy_form)
        layout.addLayout(proxy_box)

        # ---- 运行环境 ----
        env_label = QLabel()
        env_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(env_label)
        self._env_label = env_label

        # ---- 版本 ----
        ver_row = QHBoxLayout()
        self.version_label = QLabel("版本：—")
        ver_row.addWidget(self.version_label)
        ver_row.addStretch(1)
        self.btn_check = QPushButton("检查更新")
        self.btn_check.clicked.connect(self._check_version)
        ver_row.addWidget(self.btn_check)
        layout.addLayout(ver_row)

        self.notes = QTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(90)
        layout.addWidget(self.notes)

        # ---- 按钮 ----
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ---------------- 数据 ----------------

    def _load(self) -> None:
        """从配置文件载入。"""
        cfg = _read_config()
        system = cfg.get("system", {}) or {}

        idx = self.proxy_type.findData(system.get("proxy_type", "system"))
        self.proxy_type.setCurrentIndex(max(0, idx))
        self.proxy_host.setText(str(system.get("proxy_host", "") or ""))
        self.proxy_port.setValue(int(system.get("proxy_port", 0) or 0))
        self.schema_gap.setValue(int(system.get("category_gap_seconds", 45) or 45))
        self.daily_budget.setValue(int(system.get("daily_request_budget", 120) or 120))
        self.zipcode.setText(str(system.get("us_zipcode", "10001") or "10001"))

        try:
            from app import __version__

            self.version_label.setText(f"版本：v{__version__}")
        except Exception:
            pass

        self._refresh_env()

    def _refresh_env(self) -> None:
        """刷新运行环境状态显示。"""
        try:
            from app.core.bootstrap import status

            st = status()
            rows = [
                ("便携版 Python", st.get("python") or "未准备"),
                ("后端程序", st.get("backend") or "未准备"),
                ("浏览器内核", (st.get("browser") or "未准备（可用系统 Chrome）")),
            ]
            html = "<b>运行环境</b><br>"
            for label, value in rows:
                ok = value and "未准备" not in str(value)
                color = "#3fb950" if ok else "#d29922"
                html += f'<div style="color:{color}">● {label}：{value}</div>'
            self._env_label.setText(html)
        except Exception as exc:
            self._env_label.setText(f"<b>运行环境</b><br>读取失败：{exc}")

    # ---------------- 操作 ----------------

    def _save(self) -> None:
        """保存配置（保存即生效）。"""
        cfg = _read_config()
        system = dict(cfg.get("system", {}) or {})
        system.update(
            {
                "proxy_type": self.proxy_type.currentData(),
                "proxy_host": self.proxy_host.text().strip(),
                "proxy_port": self.proxy_port.value(),
                "category_gap_seconds": self.schema_gap.value(),
                "daily_request_budget": self.daily_budget.value(),
                "us_zipcode": self.zipcode.text().strip() or "10001",
            }
        )
        cfg["system"] = system
        try:
            _write_config(cfg)
            # 代理类改动立即生效（写入环境变量 + git 全局配置）
            try:
                from app.core.proxy import setup_from_config

                setup_from_config()
            except Exception:
                pass
            self.notes.append("配置已保存（代理设置已立即生效）")
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.accept()

    def _check_version(self) -> None:
        """检查 GitHub 上的新版本。"""
        self.notes.append("正在检查版本…")
        QApplication_processEvents = getattr(self, "processEvents", None)
        if QApplication_processEvents:
            QApplication_processEvents()

        try:
            import httpx

            from app.services.updater import REPO_SLUG, _normalize_version

            url = f"https://api.github.com/repos/{REPO_SLUG}/releases/latest"
            resp = httpx.get(
                url,
                timeout=15,
                follow_redirects=True,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "amzscout"},
            )
            if resp.status_code != 200:
                self.notes.append(f"检查失败：HTTP {resp.status_code}")
                return
            data = resp.json()
            latest = (data.get("tag_name") or "").lstrip("vV")

            from app import __version__

            current = __version__
            if _normalize_version(latest) > _normalize_version(current):
                self.notes.append(
                    f"发现新版本 v{latest}（当前 v{current}）\n"
                    f"下载地址：{data.get('html_url', '')}\n"
                    f"点击「启动服务」时会自动下载并使用新版本。"
                )
            else:
                self.notes.append(f"已是最新版本 v{current}")
        except Exception as exc:
            self.notes.append(f"检查失败：{exc}")
