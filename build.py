"""AMZPilot v2 发行版打包脚本。

产出两个 GitHub Release 资产（exe 只构建一次，后续更新只换这两个包）：

    AmzPilot-backend.zip   后端代码 + 前端 dist + VERSION / DEPS_VERSION（几十 MB）
    AmzPilot-deps.zip      第三方依赖（几百 MB，只有 pyproject/uv.lock 变了才需要重发）

用法::

    python build.py --backend-package     # 生成后端程序包
    python build.py --deps-package        # 生成依赖包（从已安装依赖的 venv 复制）
    python build.py --all

约定（对齐 Windows-MoviePilot 原版布局）：
    - 运行时：``runtime/Python<版本>/`` 便携解释器（干净，不装依赖）
      + ``runtime/venv/`` 虚拟环境 + ``runtime/backend/`` 后端代码 + ``runtime/nginx/``
    - 后端包解压后目录结构 = ``runtime/backend``，入口 ``amzpilot_backend.py``，
      前端在 ``frontend/`` 子目录，由 nginx 托管。
    - 依赖包解压到 ``runtime/venv``，内部结构固定为 ``Lib/site-packages/...``，
      启动器用 ``runtime/venv/Scripts/python.exe`` 跑后端。
"""

from __future__ import annotations

import argparse
import hashlib
import re
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND_DIST = ROOT / "frontend" / "dist"
OUT_BACKEND = ROOT / "AmzPilot-backend.zip"
OUT_DEPS = ROOT / "AmzPilot-deps.zip"
OUT_BROWSER = ROOT / "browsers.zip"
OUT_NGINX = ROOT / "AmzPilot-nginx.zip"

# 后端包里只放运行必需的东西；config 目录里有用户数据库（840 MB），绝不能打进去
INCLUDE_DIRS = ["app", "database", "native", "public", "skills"]
INCLUDE_FILES = ["amzpilot_backend.py", "version.py", "app.ico", "pyproject.toml"]
SKIP_DIR_NAMES = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git",
    "tests", "docs", "docker", ".github", ".runtime", "data", "logs",
    "frontend-dist", "moviepilot.egg-info",
}
# 注意：.pyd 是 MP 里用 mypyc 编译的模块（如 app/application/site/sites.*.pyd），
# 源码里没有对应 .py，漏掉它后端会直接 ModuleNotFoundError，所以不能过滤。
SKIP_SUFFIX = {".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".log", ".sqlite", ".sqlite3"}
# 用户数据类文件（站点自定义列表等）不进包，运行时自己生成
SKIP_NAMES = {"user.sites.v3.bin"}


def app_version() -> str:
    text = (BACKEND / "version.py").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("APP_VERSION"):
            return line.split("=", 1)[1].strip().strip("'\"")
    return "v0.0.0"


def deps_version() -> str:
    """依赖包版本 = pyproject + uv.lock 的短哈希，只有依赖真变了才需要重发。"""
    digest = hashlib.sha256()
    for name in ("pyproject.toml", "uv.lock"):
        path = BACKEND / name
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def _skip(path: Path) -> bool:
    if path.name in SKIP_NAMES:
        return True
    if any(part in SKIP_DIR_NAMES for part in path.parts):
        return True
    if path.suffix.lower() in SKIP_SUFFIX:
        return True
    return False


def bump_version() -> str:
    """把 APP_VERSION / FRONTEND_VERSION / csproj Version 一起 +1 个 patch。

    每次修复都必须推进版本号，否则用户那边无法判断拿到的到底是哪一版
    （前端 PWA 有 service worker 缓存，版本号不变很容易看起来像“回滚”）。
    """
    version_file = BACKEND / "version.py"
    text = version_file.read_text(encoding="utf-8")
    current = app_version()  # 形如 v2.0.0
    raw = current.lstrip("vV")
    parts = [int(x) for x in raw.split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    parts[2] += 1
    new = "v" + ".".join(str(p) for p in parts)

    text = re.sub(r"APP_VERSION\s*=\s*'[^']*'", f"APP_VERSION = '{new}'", text)
    text = re.sub(r"FRONTEND_VERSION\s*=\s*'[^']*'", f"FRONTEND_VERSION = '{new}'", text)
    version_file.write_text(text, encoding="utf-8")

    csproj = ROOT / "launcher" / "AmzPilot.csproj"
    if csproj.is_file():
        c = csproj.read_text(encoding="utf-8")
        c = re.sub(r"<Version>[^<]*</Version>", f"<Version>{new.lstrip('vV')}</Version>", c)
        c = re.sub(r"<FileVersion>[^<]*</FileVersion>", f"<FileVersion>{new.lstrip('vV')}.0</FileVersion>", c)
        csproj.write_text(c, encoding="utf-8")

    print(f"版本 {current} -> {new}")
    return new


def build_backend_package() -> Path:
    if not (FRONTEND_DIST / "index.html").is_file():
        raise SystemExit("frontend/dist 不存在，请先在 frontend 目录执行构建")

    version = app_version()
    deps = deps_version()
    print(f"版本 {version} / 依赖包 {deps}")

    tmp = ROOT / ".build_backend"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    copied = 0
    for name in INCLUDE_DIRS:
        src = BACKEND / name
        if not src.is_dir():
            continue
        for path in src.rglob("*"):
            if path.is_dir() or _skip(path.relative_to(BACKEND)):
                continue
            dest = tmp / path.relative_to(BACKEND)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest)
            copied += 1

    # 配置文件只带模板：category.yaml 是类目树，属于代码资产
    config_src = BACKEND / "config"
    config_dst = tmp / "config"
    config_dst.mkdir(exist_ok=True)
    for pattern in ("*.yaml", "*.yml", "*.json", "*.example", "*.template"):
        for path in config_src.glob(pattern):
            if path.is_file():
                shutil.copy2(path, config_dst / path.name)
                copied += 1

    # nginx 配置模板也随后端包下发一份：面板 config\ 缺失（换 exe / 手删 / 权限失败）时，
    # 启动器会从这里补齐，避免 nginx 因缺 nginx.conf 直接不起
    for name in ("nginx.conf", "common.conf"):
        src = ROOT / "launcher" / "assets" / name
        if src.is_file():
            shutil.copy2(src, config_dst / name)
            copied += 1

    for name in INCLUDE_FILES:
        src = BACKEND / name
        if src.is_file():
            shutil.copy2(src, tmp / name)
            copied += 1

    shutil.copytree(FRONTEND_DIST, tmp / "frontend")
    (tmp / "VERSION").write_text(version, encoding="utf-8")
    (tmp / "DEPS_VERSION").write_text(deps, encoding="utf-8")

    # 自检：mypyc 产物 *.pyd 在源码里没有同名 .py，漏掉后端就 ModuleNotFoundError。
    pyd_count = sum(1 for _ in tmp.rglob("*.pyd"))
    if pyd_count == 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SystemExit("拒绝出包：没有收集到任何 *.pyd（app\\application\\site\\sites.*.pyd 等编译扩展）")
    print(f"自检：{pyd_count} 个 .pyd，共 {copied} 个源文件")

    if OUT_BACKEND.exists():
        OUT_BACKEND.unlink()
    print(f"打包 {copied} 个文件 -> {OUT_BACKEND.name} …")
    started = time.time()
    with zipfile.ZipFile(OUT_BACKEND, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in tmp.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(tmp).as_posix())
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"完成 {OUT_BACKEND.name}: {OUT_BACKEND.stat().st_size / 1024 / 1024:.1f} MB / {time.time() - started:.0f}s")
    return OUT_BACKEND


def _site_packages() -> Path:
    for candidate in (
        ROOT / ".venv" / "Lib" / "site-packages",
        ROOT / ".deps_build",
        BACKEND / ".venv" / "Lib" / "site-packages",
    ):
        if candidate.is_dir():
            return candidate
    raise SystemExit("找不到已安装依赖的目录（.venv/Lib/site-packages）")


def build_deps_package() -> Path:
    site = _site_packages()
    total = sum(f.stat().st_size for f in site.rglob("*") if f.is_file())
    print(f"依赖源 {site}（{total / 1024 / 1024:.0f} MB）")

    if OUT_DEPS.exists():
        OUT_DEPS.unlink()
    skip_dirs = {"__pycache__", "tests", "test", "docs"}
    count = 0
    started = time.time()
    with zipfile.ZipFile(OUT_DEPS, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in site.rglob("*"):
            if path.is_dir():
                continue
            rel = path.relative_to(site)
            if any(part in skip_dirs for part in rel.parts):
                continue
            if path.suffix in {".pyc", ".pyo"}:
                continue
            zf.write(path, f"Lib/site-packages/{rel.as_posix()}")
            count += 1
    print(f"完成 {OUT_DEPS.name}: {count} 文件 / {OUT_DEPS.stat().st_size / 1024 / 1024:.1f} MB / {time.time() - started:.0f}s")
    return OUT_DEPS


def _playwright_chromium_dir(explicit: Path | None = None) -> Path:
    """定位要打进 browsers.zip 的 Chromium（默认取 ms-playwright 里最新的 chromium-*）。"""
    if explicit is not None:
        if not explicit.is_dir():
            raise SystemExit(f"指定的 Chromium 目录不存在：{explicit}")
        return explicit
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    if not base.is_dir():
        raise SystemExit(
            "找不到 ms-playwright 目录，请先执行 python -m playwright install chromium，"
            "或用 --browser-dir 指定 Chromium 目录"
        )
    candidates = [p for p in base.glob("chromium-*") if p.is_dir()]
    if not candidates:
        raise SystemExit("ms-playwright 下没有 chromium-* 目录，请先安装 Playwright Chromium")
    # 版本号最大的那个
    return max(candidates, key=lambda p: int(p.name.split("-")[-1]) if p.name.split("-")[-1].isdigit() else 0)


def build_browser_package(browser_dir: Path | None = None) -> Path:
    """打包浏览器内核：解压到 runtime\\browsers 后保留 <version>\\chrome-win64\\chrome.exe 结构。"""
    src = _playwright_chromium_dir(browser_dir)
    chrome = next((p for p in src.rglob("chrome.exe")), None)
    if chrome is None:
        raise SystemExit(f"{src} 里没有 chrome.exe，无法打包浏览器内核")
    total = sum(f.stat().st_size for f in src.rglob("*") if f.is_file())
    print(f"浏览器源 {src}（{total / 1024 / 1024:.0f} MB，chrome.exe={chrome}）")

    if OUT_BROWSER.exists():
        OUT_BROWSER.unlink()
    count = 0
    started = time.time()
    with zipfile.ZipFile(OUT_BROWSER, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in src.rglob("*"):
            if path.is_dir() or path.suffix in {".pyc", ".pyo"}:
                continue
            zf.write(path, path.relative_to(src.parent).as_posix())
            count += 1
    print(f"完成 {OUT_BROWSER.name}: {count} 文件 / {OUT_BROWSER.stat().st_size / 1024 / 1024:.1f} MB / {time.time() - started:.0f}s")
    return OUT_BROWSER


def build_shell(version: str) -> Path:
    """编译启动器（launcher，基于 Windows-MoviePilot 的服务管理面板）。

    目标框架 .NET Framework 4.8（Win10 1903+/Win11 自带），产物只有一个 exe，
    和 Windows-MoviePilot 的 485 KB 面板同级；不打包 .NET 运行时，所以不需要 publish。
    exe 只构建一次，后续版本迭代只换运行时后端包（AmzPilot-backend.zip）。
    """
    out = ROOT / "dist_shell"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        "dotnet", "build", str(ROOT / "launcher" / "AmzPilot.csproj"),
        "-c", "Release",
        f"-p:Version={version.lstrip('vV')}",
    ]
    print("$ " + " ".join(cmd))
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit("dotnet build 失败")
    built = ROOT / "launcher" / "bin" / "Release" / "net48" / "AmzPilot.exe"
    exe = out / "AmzPilot.exe"
    shutil.copy2(built, exe)
    print(f"完成 {exe}（{exe.stat().st_size / 1024:.0f} KB，.NET Framework 4.8）")
    return exe


def build_nginx_package(src_dir: Path) -> Path:
    """nginx 运行时包：nginx.exe + conf 基础文件（mime.types 等），作为 release 资产下发。

    exe 只做启动器，不把 6 MB 的 nginx.exe 塞进壳里；换 nginx 版本也不必重发 exe。
    """
    if not (src_dir / "nginx.exe").is_file():
        raise SystemExit(f"找不到 nginx.exe：{src_dir}")
    if OUT_NGINX.exists():
        OUT_NGINX.unlink()
    conf_aux = ["mime.types", "fastcgi_params", "scgi_params", "uwsgi_params", "koi-utf", "koi-win", "win-utf"]
    count = 0
    with zipfile.ZipFile(OUT_NGINX, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(src_dir / "nginx.exe", "nginx/nginx.exe")
        count += 1
        for name in conf_aux:
            path = src_dir / "conf" / name
            if path.is_file():
                zf.write(path, f"nginx/conf/{name}")
                count += 1
        html = src_dir / "html"
        if html.is_dir():
            for path in html.rglob("*"):
                if path.is_file():
                    zf.write(path, f"nginx/{path.relative_to(src_dir).as_posix()}")
                    count += 1
    print(f"完成 {OUT_NGINX.name}: {count} 个文件 / {OUT_NGINX.stat().st_size / 1024 / 1024:.1f} MB")
    return OUT_NGINX


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-package", action="store_true")
    parser.add_argument("--deps-package", action="store_true")
    parser.add_argument("--browser-package", action="store_true")
    parser.add_argument("--browser-dir", default=None, help="指定 Chromium 目录（默认取 ms-playwright 最新版）")
    parser.add_argument("--nginx-package", action="store_true", help="打 nginx 运行时包")
    parser.add_argument("--nginx-home", default=r"D:\doubao\AMZ\_exe_test_v230\runtime\nginx",
                        help="已安装的 nginx 目录（取 nginx.exe 与 conf 基础文件）")
    parser.add_argument("--shell", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--bump", action="store_true", help="先把版本号 +1 再打包")
    args = parser.parse_args()

    if args.bump:
        bump_version()

    if not any([args.backend_package, args.deps_package, args.browser_package, args.nginx_package, args.shell, args.all]):
        parser.print_help()
        return

    if args.all or args.backend_package:
        build_backend_package()
    if args.all or args.deps_package:
        build_deps_package()
    if args.all or args.browser_package:
        build_browser_package(Path(args.browser_dir) if args.browser_dir else None)
    if args.nginx_package:
        build_nginx_package(Path(args.nginx_home))
    if args.all or args.shell:
        build_shell(app_version())


if __name__ == "__main__":
    main()

