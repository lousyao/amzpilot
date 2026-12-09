#!/usr/bin/env python
"""AmzPilot 选品库 —— 后端服务入口（运行时包内）。

瘦壳下载的后端程序包里，这个文件是入口。
目录结构（exe 同级）：
    AmzPilot.exe
    runtime\\backend\\amzpilot_backend.py   ← 本文件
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


def _find_program_dir() -> Path:
    """定位 exe 所在目录（数据与日志的根）。

    🔴 不靠"向上几级"的硬编码 —— 目录结构一变就错。
       优先用环境变量（面板启动时显式传入），否则从当前目录逐级向上找
       含有 AmzPilot.exe 的目录；都找不到就退回 runtime 的上一级。
    """
    env_dir = os.environ.get("AMZ_SCOUT_PROGRAM_DIR")
    if env_dir:
        return Path(env_dir).resolve()

    # 逐级向上找 exe
    for candidate in [BACKEND_DIR, *BACKEND_DIR.parents]:
        try:
            for f in candidate.iterdir():
                if f.suffix.lower() == ".exe" and f.stem.lower().startswith("amz"):
                    return candidate.resolve()
        except OSError:
            continue

    # 兜底：runtime/backend → runtime → exe 同级
    return BACKEND_DIR.parent.parent.resolve()


PROGRAM_DIR = _find_program_dir()

# 依赖随包分发：后端程序包里的 vendor/ 是 pip install --target 的产物。
# 🔴 便携版 Python 是【干净】的 CPython，没有 fastapi 等第三方包。
#    不把 vendor 加进 sys.path，启动就会 ModuleNotFoundError。
_VENDOR = BACKEND_DIR / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

# 把后端包目录放进 sys.path（app/ 与 run.py 都在这里）
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# 告知 config 模块：程序根目录在这里（数据/日志都放 exe 同级）
os.environ["AMZ_SCOUT_PROGRAM_DIR"] = str(PROGRAM_DIR)
os.environ.setdefault("AMZ_SCOUT_ENV", "prod")

from run import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
