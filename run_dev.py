#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""开发环境启动脚本（强制使用 dev 环境数据）。

生产/打包环境的 exe 走 prod 环境（exe 同级 data/），
测试用 `python scripts/env.py run test <命令>`。

用法::

    python run_dev.py                  # 启动开发服务
    python run_dev.py --port 8760
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 🔴 必须在 import app 之前设置，保证数据目录指向 dev
os.environ["AMZ_SCOUT_ENV"] = "dev"

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

if __name__ == "__main__":
    from run import main

    raise SystemExit(main())
