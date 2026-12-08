#!/usr/bin/env python
"""AMZ 选品库 —— 后端服务入口（运行时包内）。

瘦壳下载的后端程序包里，这个文件是入口。
它与源码运行时的 ``run.py`` 行为一致，但路径基准是运行时目录。

用法::

    python amz_scout_backend.py                 # 启动服务
    python amz_scout_backend.py --no-browser    # 不弹浏览器
"""

from __future__ import annotations

import sys
from pathlib import Path

# 运行时包根目录（含 app/ 与 web/）
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 数据目录：exe 同级（后端在 runtime/backend 里，但数据要留在 exe 同级）
import os  # noqa: E402

os.environ.setdefault("AMZ_SCOUT_ENV", "prod")

from run import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
