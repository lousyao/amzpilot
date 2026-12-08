"""代理配置：读写 Windows 系统代理 / 手动 http 代理，并注入到运行时环境。

1. **git 不读 Windows 系统代理** —— 每次用 git 前必须把代理写进
   ``git config --global http.proxy``，否则国内环境 clone/pull 会失败。
2. **Python 网络库走代理靠环境变量** —— 启动时注入
   ``HTTP_PROXY`` / ``HTTPS_PROXY`` / ``ALL_PROXY``（大小写都注入），
   httpx / requests 自动识别。
3. **必须注入 NO_PROXY 排除内网** —— 否则访问本机 API 会被代理劫持，
   表现为「前端能打开但接口全部超时」。
4. **PAC 脚本不能直接用** —— 需解析出具体代理地址再注入。
"""

from __future__ import annotations

import os
import re
import subprocess
import winreg
from typing import Optional

# 本机与内网地址一律不走代理
NO_PROXY_HOSTS = [
    "localhost",
    "127.0.0.1",
    "::1",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
]


def read_system_proxy() -> Optional[str]:
    """读取 Windows 系统静态代理。

    Returns:
        形如 ``http://127.0.0.1:7890`` 的代理地址；没有则返回 None。
        只识别静态代理，PAC 脚本不在此处理（PAC 需联网解析，代价高）。
    """
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
        try:
            proxy_enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not proxy_enable:
                return None
            proxy_server, _ = winreg.QueryValueEx(key, "ProxyServer")
        finally:
            winreg.CloseKey(key)
    except (OSError, FileNotFoundError):
        return None

    if not proxy_server:
        return None

    # 支持 "host:port" 与 "http=host:port;https=host:port" 两种写法
    if "=" in proxy_server:
        for part in proxy_server.split(";"):
            if "=" not in part:
                continue
            proto, value = part.split("=", 1)
            if proto.strip().lower() in ("http", "https"):
                value = value.strip()
                if value and not value.startswith("http"):
                    return f"http://{value}"
                return value
        return None

    value = proxy_server.strip()
    if not value:
        return None
    if not value.startswith("http"):
        return f"http://{value}"
    return value


def build_proxy_url(proxy_type: str, host: str, port: int) -> Optional[str]:
    """按配置构造代理地址。

    Args:
        proxy_type: ``system`` / ``http`` / 空。
        host: 代理主机（不含协议头）。
        port: 代理端口。

    Returns:
        代理地址字符串；无代理返回 None。
    """
    if proxy_type == "system":
        return read_system_proxy()
    if proxy_type == "http":
        host = (host or "").strip()
        if not host:
            return None
        # 兼容用户误填协议头
        host = re.sub(r"^https?://", "", host)
        port = int(port or 0)
        return f"http://{host}:{port}" if port else f"http://{host}"
    return None


def apply_git_proxy(proxy_url: Optional[str]) -> None:
    """把代理写入 git 全局配置。

    🔴 git 不读 Windows 系统代理，不写这里国内环境 clone/pull 必失败。
    """
    try:
        if proxy_url:
            subprocess.run(
                ["git", "config", "--global", "http.proxy", proxy_url],
                check=False, capture_output=True, timeout=15,
            )
            subprocess.run(
                ["git", "config", "--global", "https.proxy", proxy_url],
                check=False, capture_output=True, timeout=15,
            )
        else:
            subprocess.run(
                ["git", "config", "--global", "--unset", "http.proxy"],
                check=False, capture_output=True, timeout=15,
            )
            subprocess.run(
                ["git", "config", "--global", "--unset", "https.proxy"],
                check=False, capture_output=True, timeout=15,
            )
    except (OSError, subprocess.SubprocessError):
        pass


def inject_env(proxy_url: Optional[str]) -> None:
    """把代理注入当前进程环境变量。

    httpx / requests / aiohttp 都会自动读取这些变量。
    同时注入 NO_PROXY 排除内网，避免本机 API 被代理劫持。
    """
    if proxy_url:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                    "http_proxy", "https_proxy", "all_proxy"):
            os.environ[key] = proxy_url
    else:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                    "http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(key, None)

    no_proxy = ",".join(NO_PROXY_HOSTS)
    os.environ["NO_PROXY"] = no_proxy
    os.environ["no_proxy"] = no_proxy


def setup_from_config() -> Optional[str]:
    """按系统配置应用代理（读配置 → 构造 → 注入环境 + git）。

    Returns:
        实际生效的代理地址；无代理返回 None。
    """
    from app.core.config import config

    system = config.get("system", default={}) or {}
    proxy_type = str(system.get("proxy_type") or "system").strip().lower()
    proxy_url = build_proxy_url(
        proxy_type,
        system.get("proxy_host", ""),
        int(system.get("proxy_port") or 0),
    )
    inject_env(proxy_url)
    apply_git_proxy(proxy_url)
    return proxy_url


def current_proxy() -> Optional[str]:
    """返回当前进程环境中的代理地址。"""
    return (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("http_proxy")
    )
