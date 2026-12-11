"""AmzPilot 发行版启动入口。

exe（.NET 外壳）会以 ``runtime/backend`` 为工作目录执行本文件：
    python amzpilot_backend.py

它与 ``python -m app.main`` 等价，只是额外兜底了本地开发时的目录约定，
保证「配置/数据库放在 exe 同级 data 目录」这条规则在发行版里成立。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# UTF-8：Windows 控制台默认 GBK，日志里的中文会乱码
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

# 发行版里数据目录由 exe 通过 CONFIG_DIR 指定（exe 同级 data/）；
# 直接双击本文件运行时退回包内 config/，方便排查。
os.environ.setdefault("CONFIG_DIR", str(HERE / "config"))
os.environ.setdefault("PORT", "3556")
os.environ.setdefault("NGINX_PORT", "3555")

from app.main import run_application  # noqa: E402  (必须在环境变量之后导入)

if __name__ == "__main__":
    run_application()
