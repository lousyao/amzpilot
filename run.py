#!/usr/bin/env python
"""AmzPilot 选品库 —— 本地启动入口。

用法::

    python run.py                     # 启动服务（默认 127.0.0.1:8760）
    python run.py --port 9000         # 指定端口
    python run.py --no-browser         # 不自动打开浏览器
    python run.py --crawl-now          # 启动后立即抓一次榜单
    python run.py -c start             # 命令行控制
    python run.py -c stop              # 停止已在运行的服务
    python run.py -c update            # 检查并下载新版本
    python run.py -c restart           # 重启服务

说明：
- 真实浏览器模式需 Chrome 以 ``--remote-debugging-port=9222`` 启动；
  无头模式自带 Chromium，不需要外部浏览器。
- 数据全部存放在 exe 同级的 ``data/``，日志在 ``logs/``。
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

# 🔴 Windows 控制台默认 cp1252，中文输出会抛 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# 端口约定：反代端口 = 用户访问入口，API 端口 = 后端
DEFAULT_PROXY_PORT = 3555
DEFAULT_API_PORT = 3556

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))


def _acquire_single_instance() -> bool:
    """单实例互斥锁：已有实例在跑时返回 False。

    避免双击多次启动多个后端（会重复打开亚马逊页面、争抢端口）。
    Windows 上用命名互斥体实现，跨进程有效。
    """
    import msvcrt

    lock_file = BASE_DIR / "data" / "amzpilot.lock"
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_file, "w")
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        # 保持句柄存活直到进程结束
        _LOCK_HANDLE = handle
        return True
    except OSError:
        return False


def _redirect_output_to_log() -> None:
    """无控制台模式（打包成 noconsole exe）下，把 stdout/stderr 写到日志文件。

    打包时用 ``--noconsole``（等价于 C# 的 WinExe），双击不会弹出黑色命令行窗口。
    但这样 print 的内容无处可去 —— 全部重定向到 logs/ 目录，用户可在托盘菜单里
    「打开日志目录」查看。
    """
    from app.core.config import LOG_DIR

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / "console.log"
    try:
        sys.stdout = open(log_file, "a", encoding="utf-8", buffering=1)
        sys.stderr = sys.stdout
    except OSError:
        pass


def _find_free_port(preferred: int) -> int:
    """端口被占用时自动往后找一个可用端口。"""
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return preferred


def _pid_file() -> Path:
    """PID 文件路径（用于 -c stop 定位运行中的实例）。"""
    from app.core.config import DATA_DIR

    return DATA_DIR / "amzpilot.pid"


def _write_pid(port: int = 0) -> None:
    """记录当前进程 PID 与监听端口（供 -c stop 定位）。"""
    try:
        _pid_file().write_text(str(os.getpid()), encoding="utf-8")
        _pid_file().with_suffix(".port").write_text(str(port), encoding="utf-8")
    except OSError:
        pass


def _clear_pid() -> None:
    """清除 PID 文件。"""
    try:
        _pid_file().unlink(missing_ok=True)
        _pid_file().with_suffix(".port").unlink(missing_ok=True)
    except OSError:
        pass


def _is_running() -> bool:
    """检查是否已有实例在运行。"""
    pid_file = _pid_file()
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        import psutil  # type: ignore
    except ImportError:
        # 没有 psutil 时用系统命令判断
        if os.name == "nt":
            result = os.system(f'tasklist /FI "PID eq {pid}" | findstr {pid}')
            return result == 0
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    return psutil.pid_exists(pid)


def _stop_running(timeout: int = 30) -> bool:
    """优雅停止运行中的实例。

    优先调服务自己的 ``/api/v1/shutdown`` 接口 —— 服务走 uvicorn 优雅退出，
    正在跑的采集任务有机会收尾；直接强杀可能留下半截数据库事务。
    接口不可用时才退回系统强杀。
    """
    pid_file = _pid_file()
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False

    # 1) 优先走优雅关闭接口
    try:
        import httpx

        resp = httpx.post(
            f"http://127.0.0.1:{_running_port()}/api/v1/shutdown", timeout=10
        )
        if resp.status_code == 200:
            print("已发送优雅关闭指令，等待服务收尾...")
            deadline = time.time() + timeout
            while time.time() < deadline:
                if not _is_running():
                    _clear_pid()
                    print("已停止")
                    return True
                time.sleep(1)
    except Exception:
        pass

    # 2) 接口不可用 → 系统强杀
    print(f"正在强制停止 PID {pid} ...")
    if os.name == "nt":
        os.system(f'taskkill /F /PID {pid} /T >NUL 2>&1')
    else:
        import signal

        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            return False
    _clear_pid()
    return True


def _running_port() -> int:
    """从 PID 文件旁的端口信息读取运行端口。"""
    port_file = _pid_file().with_suffix(".port")
    try:
        return int(port_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 8760


def _check_update_cli() -> int:
    """命令行检查更新。"""
    from app.services import updater

    info = updater.check_update()
    if not info.has_update:
        print(f"已是最新版本（v{info.current_version}）")
        return 0
    print(f"发现新版本 v{info.latest_version}")
    print(info.notes[:500])
    try:
        staged = updater.stage_update(info)
        print(f"已下载到 {staged['staged_path']}")
        print("重启程序后生效。")
        return 0
    except Exception as exc:
        print(f"下载失败：{exc}")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="AmzPilot 选品库本地服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument(
        "--api-port",
        type=int,
        default=DEFAULT_API_PORT,
        help=f"API 端口（后端，默认 {DEFAULT_API_PORT}）",
    )
    parser.add_argument(
        "--proxy-port",
        type=int,
        default=DEFAULT_PROXY_PORT,
        help=f"反代端口（用户访问入口，默认 {DEFAULT_PROXY_PORT}）",
    )
    parser.add_argument(
        "--no-proxy", action="store_true", help="不启动反代，只跑 API（调试用）"
    )
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--crawl-now", action="store_true", help="启动后立即抓取一次")
    parser.add_argument(
        "--tray", action="store_true", help="启用系统托盘（常驻后台时用）"
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="强制显示控制台输出（打包 exe 默认隐藏窗口，日志写 logs/console.log）",
    )
    parser.add_argument(
        "-c",
        "--command",
        choices=["start", "stop", "update", "restart"],
        help="命令行控制（start/stop/update/restart）",
    )
    args = parser.parse_args()

    # ---- 命令行模式 ----
    if args.command == "stop":
        return 0 if _stop_running() else 0
    if args.command == "update":
        return _check_update_cli()
    if args.command == "restart":
        _stop_running()
        time.sleep(2)
    if args.command == "start" and _is_running():
        print("服务已在运行中")
        return 0

    # ---- 单实例检查 ----
    # 已有实例在跑 → 直接打开网页并退出，避免重复启动（会重复抓取、争抢端口）
    if not _acquire_single_instance():
        if not args.no_browser:
            webbrowser.open(f"http://127.0.0.1:{args.proxy_port}/")
        return 0

    # ---- 无控制台模式（打包的 windowed exe）→ 输出重定向到日志文件 ----
    # GUI 程序没有控制台，print 无处可去 → 全部写 logs/console.log
    if getattr(sys, "frozen", False) and not args.console:
        _redirect_output_to_log()
        # 被面板启动的服务不再自动弹浏览器（避免打扰）
        args.no_browser = True

    import uvicorn  # noqa: F401  （保留依赖声明，实际用 uvicorn.Server）

    from app.core.config import WEB_DIR
    from app.core.proxy import setup_from_config

    proxy = setup_from_config()
    if proxy:
        print(f"已启用代理：{proxy}")

    api_port = _find_free_port(args.api_port)
    proxy_port = _find_free_port(args.proxy_port)

    # 配置里的端口优先（前端系统参数页可改，需重启生效）
    from app.core.config import config

    cfg_api = int(config.get("system", "listen_api_port", default=0) or 0)
    cfg_proxy = int(config.get("system", "listen_proxy_port", default=0) or 0)
    if cfg_api and not args.no_proxy:
        api_port = _find_free_port(cfg_api)
    if cfg_proxy and not args.no_proxy:
        proxy_port = _find_free_port(cfg_proxy)

    if args.crawl_now:
        from app.core.database import init_db
        from app.services.scheduler import scheduler

        init_db()

        def _crawl() -> None:
            time.sleep(3)
            result = scheduler.run_now("manual")
            print(f"[crawl] {result.get('message')}", flush=True)

        threading.Thread(target=_crawl, daemon=True).start()

    url = f"http://{args.host}:{proxy_port}/"
    print("=" * 62)
    print("  AmzPilot 选品库 —— Amazon New Releases 榜单实时采集与规则化选品")
    print(f"  访问地址: {url}            (反代端口 {proxy_port})")
    print(f"  API 端口: {api_port}                      (后端)")
    print("  真实浏览器模式：需 Chrome 以 --remote-debugging-port=9222 启动")
    print("  无头模式：自带 Chromium，无需外部浏览器")
    print("=" * 62)

    # ---- 反代线程（3555 → 3556）----
    # 双端口模型：前端入口与后端 API 分端口，
    # 用户只访问反代端口，API 端口只接受内部请求。
    if not args.no_proxy:
        def _run_proxy() -> None:
            try:
                from app.core.proxy_server import serve_proxy

                serve_proxy(
                    WEB_DIR,
                    proxy_port=proxy_port,
                    api_port=api_port,
                    host=args.host,
                )
            except Exception as exc:  # 反代失败不应拖垮 API
                print(f"[proxy] 反代启动失败：{exc}", flush=True)

        threading.Thread(target=_run_proxy, name="proxy-server", daemon=True).start()
        time.sleep(1.0)

    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    # 托盘：24h 常驻时关窗口不应停服务（可选增强，缺依赖自动跳过）
    if getattr(sys, "frozen", False) or args.tray:
        try:
            from app.core.tray import start_tray

            start_tray(url, proxy_port)
        except Exception:
            pass

    _write_pid(proxy_port)

    # 优雅退出：收到 Ctrl+C / SIGTERM 时先让采集任务收尾
    from app.core.shutdown import install_signal_handlers

    install_signal_handlers()

    try:
        # 🔴 用 uvicorn.Server 直接跑（而不是 uvicorn.run）：
        #    需要拿到 Server 实例放进 app.state，/api/v1/shutdown 才能优雅关闭它。
        #    另一个必须点：uvicorn.run 传 "app.main:app" 字符串在 PyInstaller
        #    打包后会走 importlib 动态导入，而打包产物里模块路径不是真实
        #    文件系统路径，导入必然失败（"Could not import module app.main"）。
        from uvicorn import Config, Server

        server = Server(
            Config(
                _load_app(),
                host=args.host,
                port=api_port,
                log_level="info",
                timeout_graceful_shutdown=30,
            )
        )
        try:
            from app.main import app as _app

            _app.state.server = server
        except Exception:
            pass

        server.run()
    finally:
        _clear_pid()
    return 0


def _load_app():
    """加载 FastAPI 应用对象（打包与源码环境通用）。"""
    from app.main import app

    return app


if __name__ == "__main__":
    raise SystemExit(main())
