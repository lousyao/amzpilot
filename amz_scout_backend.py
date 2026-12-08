#!/usr/bin/env python
"""AMZ 选品库 —— 后端服务入口（运行时包内）。

瘦壳下载的后端程序包里，这个文件是入口。
目录结构（exe 同级）：
    AMZScout.exe
    runtime\\backend\\amz_scout_backend.py   ← 本文件
    runtime\\backend\\app\\  web\\  run.py
    runtime\\python\\                          便携版 Python
    data\\   logs\\                            ← 数据与日志【必须在 exe 同级】

🔴 关键：数据目录锚定到 exe 同级，而不是本文件所在目录。
   否则升级后端包时会把数据库一起换掉，用户数据全丢。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 本文件所在目录（runtime/backend/）
BACKEND_DIR = Path(__file__).resolve().parent

# 程序根目录：向上两级 = exe 所在目录
#   runtime/backend/amz_scout_backend.py → runtime/backend → runtime → <exe 同级>
PROGRAM_DIR = BACKEND_DIR.parent.parent

# 把后端包目录放进 sys.path（app/ 与 run.py 都在这里）
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# 告知 config 模块：程序根目录在这里（数据/日志都放 exe 同级）
os.environ["AMZ_SCOUT_PROGRAM_DIR"] = str(PROGRAM_DIR)
os.environ.setdefault("AMZ_SCOUT_ENV", "prod")

from run import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
