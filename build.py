"""PyInstaller 打包脚本 —— 生成可在其他设备直接运行的免安装 exe。

本项目用 PyInstaller 实现：

- 前端静态资源（index.html / css / js）打进 exe 内部，运行时释放到临时目录
- 数据库、配置、日志在 exe 同级的 ``data/`` / ``logs/`` 目录，
  这样用户升级 exe 不会丢数据
- 无头模式的 Chromium 内核单独打包（约 150MB），避免目标设备没装浏览器

用法::

    python build.py                 # 完整打包（含浏览器内核）
    python build.py --no-browser    # 跳过浏览器内核（体积小，需系统已装 Chrome）
    python build.py --onedir        # 目录模式（启动更快）
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import zipfile
from typing import Optional
import shutil
import subprocess
import sys
from pathlib import Path

# 🔴 Windows CI 控制台默认 cp1252，输出中文（exe 名含中文）会抛 UnicodeEncodeError。
#    强制 stdout/stderr 用 UTF-8，errors=replace 兜底。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BASE_DIR = Path(__file__).resolve().parent
DIST_DIR = BASE_DIR / "dist"
BUILD_DIR = BASE_DIR / "build"
ICON = BASE_DIR / "assets" / "app.ico"


def run(cmd: list[str]) -> None:
    """执行子进程，失败即中止（打包链路上任何一步失败都不该继续）。"""
    print(f"$ {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd, cwd=str(BASE_DIR))
    if result.returncode != 0:
        raise SystemExit(f"命令失败（退出码 {result.returncode}）：{' '.join(cmd)}")


def ensure_pyinstaller() -> None:
    """确保 PyInstaller 可用。"""
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("正在安装 PyInstaller ...")
        run([sys.executable, "-m", "pip", "install", "pyinstaller"])


def build(args: argparse.Namespace) -> None:
    """执行打包。"""
    if args.bundle_browser_only:
        # 只复制浏览器内核（CI 中先 --no-browser 打包，再单独复制内核）
        bundle_browser()
        return
    if args.make_zip_only:
        # 只打程序目录 zip（CI 中内核复制完成后调用）
        make_distribution_zip()
        return

    ensure_pyinstaller()

    # 清理旧产物
    # 🔴 Windows 上 exe 可能仍被占用，rmtree 会失败 —— 必须容错，
    #    否则「清理不掉的旧文件」会让打包流程整体挂掉。
    for d in (DIST_DIR, BUILD_DIR):
        if d.exists():
            try:
                shutil.rmtree(d, ignore_errors=True)
            except OSError as exc:
                print(f"[警告] 清理 {d.name} 失败（可能被占用）：{exc}")
        if d.exists():
            # 二次清理失败 → 改名归档，让新产物落在干净目录
            archive = d.with_name(f"{d.name}_old_{int(time.time())}")
            try:
                d.rename(archive)
                print(f"[警告] {d.name} 已改名为 {archive.name}")
            except OSError:
                pass

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        "AMZScout",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(BUILD_DIR),
    ]

    # 目录模式 / 单文件模式
    if not args.onedir:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")

    # 隐藏导入：这些模块被动态引用，打包器静态分析发现不了
    cmd += [
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.asyncio",
        "--hidden-import",
        "uvicorn.protocols.http.h11_impl",
        "--hidden-import",
        "uvicorn.protocols.websockets.websockets_impl",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "apscheduler.schedulers.background",
        "--hidden-import",
        "apscheduler.executors.pool",
        "--hidden-import",
        "sqlalchemy.dialects.sqlite",
        "--hidden-import",
        "playwright.sync_api",
    ]

    # 前端静态资源
    cmd += [
        "--add-data",
        f"{BASE_DIR / 'web'}{os.pathsep}web",
    ]

    if ICON.exists():
        cmd += ["--icon", str(ICON)]

    cmd.append(str(BASE_DIR / "amz_scout_entry.py"))

    run(cmd)

    # 附带浏览器内核（可选）
    if not args.no_browser:
        bundle_browser()

    # 打包成整个程序目录的 zip —— 用户解压一次全部就位
    make_distribution_zip()

    print("\n" + "=" * 62)
    print("打包完成！")
    print(f"输出目录: {DIST_DIR}")
    for item in sorted(DIST_DIR.iterdir()):
        if item.is_dir():
            print(f"  [目录] {item.name}/")
        else:
            size = item.stat().st_size / 1024 / 1024
            print(f"  [文件] {item.name}  ({size:.1f} MB)")
    zip_file = BASE_DIR / "AMZScout-Windows.zip"
    if zip_file.exists():
        print(f"  [分发包] {zip_file.name} ({zip_file.stat().st_size / 1024 / 1024:.0f} MB)")
    print("=" * 62)


def make_distribution_zip() -> Optional[Path]:
    """把整个程序目录打包成一个 zip，供用户一次性下载解压。

    🔴 这里的 zip 打包的是【整个程序目录】（exe + 浏览器内核 + 目录结构），
       用户解压一次就全部就位 —— 而不是让用户单独处理内核包。
       内核解压路径、版本目录名都由程序自己管理，用户不需要知道细节。

    Returns:
        zip 路径；失败返回 None。
    """
    if not DIST_DIR.exists():
        return None

    zip_path = BASE_DIR / "AMZScout-Windows.zip"
    if zip_path.exists():
        zip_path.unlink(missing_ok=True)

    print(f"打包程序目录 → {zip_path.name}")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(DIST_DIR.rglob("*")):
            if path.is_file():
                arcname = Path("AMZScout") / path.relative_to(DIST_DIR)
                zf.write(path, arcname)

    size_mb = zip_path.stat().st_size / 1024 / 1024
    print(f"程序包完成：{zip_path.name} ({size_mb:.0f} MB)")
    return zip_path


def bundle_browser() -> None:
    """把 Chromium 内核加入打包产物。

    🔴 关键设计决策：内核【不进 exe 内部】，而是作为 exe 同级的目录分发。

    为什么不塞进 exe：
    - PyInstaller onefile 会在每次启动时把资源解压到临时目录，
      450MB 的内核会导致每次启动都等几十秒。
    - exe 体积会膨胀到 500MB+，杀毒软件误报率大幅上升。

    正确形态：
        dist/AMZScout.exe
        dist/runtime/browsers/...    ← 内核目录
    用户解压整个目录后双击 exe 即可，不用再单独处理内核。
    """
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser_path = Path(p.chromium.executable_path)
    except Exception as exc:
        print(f"[警告] 无法定位 Chromium 内核，跳过打包：{exc}")
        return

    if not browser_path.exists():
        print(f"[警告] Chromium 内核不存在：{browser_path}")
        print("       请先执行： python -m playwright install chromium")
        return

    target_root = DIST_DIR / "runtime" / "browsers"
    # 结构：runtime/browsers/<版本目录>/chrome-win64/...
    target = target_root / browser_path.parent.parent.name / browser_path.parent.name
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)

    print(f"复制浏览器内核 → {target_root}")
    shutil.copytree(browser_path.parent, target, dirs_exist_ok=True)

    size_mb = sum(
        f.stat().st_size for f in target.rglob("*") if f.is_file()
    ) / 1024 / 1024
    print(f"内核部署完成（{size_mb:.0f} MB）")

    # 额外产出一份内核 zip：作为 Release 资产，供「精简版 exe」首启自动下载
    # （用户不需要手工解压 —— 程序自己下载并部署到 runtime/browsers/）
    make_browser_zip()


def make_browser_zip() -> Optional[Path]:
    """把浏览器内核单独打成 zip，作为 Release 资产。"""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser_path = Path(p.chromium.executable_path)
    except Exception:
        return None

    if not browser_path.exists():
        return None

    version_dir = browser_path.parent.parent.name
    zip_path = BASE_DIR / "browsers.zip"
    print(f"打包内核 zip → {zip_path.name}")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(browser_path.parent.rglob("*")):
            if path.is_file():
                # 统一结构：<版本目录>/chrome-win64/<相对路径>
                zf.write(
                    path,
                    Path(version_dir) / browser_path.parent.name / path.relative_to(browser_path.parent),
                )
    print(f"内核 zip 完成（{zip_path.stat().st_size / 1024 / 1024:.0f} MB）")
    return zip_path
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AMZ 选品库打包脚本")
    parser.add_argument(
        "--no-browser", action="store_true", help="不打包浏览器内核（需目标机已装 Chrome）"
    )
    parser.add_argument(
        "--bundle-browser-only",
        action="store_true",
        help="只复制浏览器内核到 dist（配合 --no-browser 分两步构建）",
    )
    parser.add_argument(
        "--make-zip-only",
        action="store_true",
        help="只把程序目录打成 zip（CI 中内核复制完成后调用）",
    )
    parser.add_argument("--onedir", action="store_true", help="目录模式（启动更快）")
    args = parser.parse_args()
    build(args)
