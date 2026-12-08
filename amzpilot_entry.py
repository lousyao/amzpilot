"""AmzPilot 选品库 —— 打包入口。

**双击 exe 的行为**（与同类桌面控制面板一致）：
1. 弹出图形控制面板（无控制台窗口）
2. 面板里点「启动服务」→ 后端以独立无窗口进程运行
3. 面板可查看实时日志、打开站点、重启、停止

命令行用法（无面板，直接跑服务）::

    AmzPilot.exe --service              # 直接以服务模式运行（无窗口）
    AmzPilot.exe --service --console    # 同上，但保留控制台输出
    AmzPilot.exe -c start|stop|restart|update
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


def main() -> int:
    """入口分发。"""
    args = sys.argv[1:]

    # ---- 服务模式：直接跑后端（不弹面板）----
    if "--service" in args:
        from run import main as service_main

        # 过滤掉 --service 参数
        sys.argv = [sys.argv[0]] + [a for a in args if a != "--service"]
        return service_main()

    # ---- 命令行控制模式 ----
    if "-c" in args:
        from run import main as service_main

        return service_main()

    # ---- 默认：图形控制面板 ----
    try:
        from app.core.config import config
        from app.core.panel import run_panel

        system = config.get("system", default={}) or {}
        api_port = int(system.get("listen_api_port", 3556) or 3556)
        proxy_port = int(system.get("listen_proxy_port", 3555) or 3555)
        return run_panel(api_port=api_port, proxy_port=proxy_port)
    except ImportError:
        # 没装 GUI 依赖 → 退回服务模式，至少能跑起来
        from run import main as service_main

        sys.argv = [sys.argv[0], "--service"]
        return service_main()


if __name__ == "__main__":
    raise SystemExit(main())
