"""AMZPilot v2 发行版打包脚本。

产出两个 GitHub Release 资产（exe 只构建一次，后续更新只换这两个包）：

    AmzPilot-backend.zip   后端代码 + 前端 dist + VERSION / DEPS_VERSION（几十 MB）
    AmzPilot-deps.zip      第三方依赖（几百 MB，只有 pyproject/uv.lock 变了才需要重发）

用法::

    python build.py --backend-package     # 生成后端程序包
    python build.py --deps-package        # 生成依赖包（从已安装依赖的 venv 复制）
    python build.py --all

约定：
    - 后端包解压后目录结构 = ``runtime/backend``，入口 ``amzpilot_backend.py``，
      前端在 ``frontend/`` 子目录，供 exe 的 HttpListener 直接托管。
    - 依赖包解压到 ``runtime/python``，内部结构固定为 ``Lib/site-packages/...``。
"""

from __future__ import annotations

import argparse
import hashlib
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

    for name in INCLUDE_FILES:
        src = BACKEND / name
        if src.is_file():
            shutil.copy2(src, tmp / name)
            copied += 1

    shutil.copytree(FRONTEND_DIST, tmp / "frontend")
    (tmp / "VERSION").write_text(version, encoding="utf-8")
    (tmp / "DEPS_VERSION").write_text(deps, encoding="utf-8")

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


def build_shell(version: str) -> Path:
    """编译 .NET 外壳（几十 KB，内置自更新，只需要构建一次）。"""
    out = ROOT / "dist_shell"
    cmd = [
        "dotnet", "publish", str(ROOT / "dotnet_shell" / "AmzPilot.csproj"),
        "-c", "Release", "-o", str(out), f"-p:Version={version.lstrip('vV')}",
    ]
    print("$ " + " ".join(cmd))
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit("dotnet publish 失败")
    exe = out / "AmzPilot.exe"
    print(f"完成 {exe}（{exe.stat().st_size / 1024:.0f} KB）")
    return exe


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-package", action="store_true")
    parser.add_argument("--deps-package", action="store_true")
    parser.add_argument("--shell", action="store_true")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()

    if not any([args.backend_package, args.deps_package, args.shell, args.all]):
        parser.print_help()
        return

    if args.all or args.backend_package:
        build_backend_package()
    if args.all or args.deps_package:
        build_deps_package()
    if args.all or args.shell:
        build_shell(app_version())


if __name__ == "__main__":
    main()
