"""AMZ 选品库 —— 打包入口脚本。

PyInstaller 以本文件为入口（见 build.py），保证：
- ``sys.frozen`` 为 True 时，数据目录指向 exe 同级
- 信号处理器与优雅退出正常注册
- 命令行参数（--port / -c start|stop|update）可用
"""

from __future__ import annotations

import sys
from pathlib import Path

# 打包后项目根目录 = exe 所在目录；源码运行时 = 本文件上级目录
if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from run import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
