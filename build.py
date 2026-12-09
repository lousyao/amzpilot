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
# 瘦壳发行版输出目录
SHELL_DIR = BASE_DIR / "dist_shell"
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


def _has_dotnet_sdk(dotnet: str) -> bool:
    """检查该 dotnet 是否真的装了 SDK（只有运行时的不算）。

    `dotnet --list-sdks` 无输出 = 只有运行时，无法编译。
    """
    try:
        result = subprocess.run(
            [dotnet, "--list-sdks"],
            capture_output=True, text=True, timeout=60,
        )
        return bool((result.stdout or "").strip())
    except (OSError, subprocess.SubprocessError):
        return False


def build_dotnet_shell(dotnet: str = "") -> Optional[Path]:
    """用 .NET SDK 编译瘦壳（net48 → 几十 KB 的 exe）。

    .NET Framework 4.8 是 Windows 10/11 自带的，编译产物不含运行时，
    因此 exe 极小、目标机零依赖。

    Args:
        dotnet: dotnet.exe 路径；空则从环境变量/PATH 查找。

    Returns:
        生成的 exe 路径；未找到 SDK 时返回 None。
    """
    if not dotnet:
        found = shutil.which("dotnet")
        if not found:
            return None
        dotnet = found

    if not Path(dotnet).exists():
        return None

    project = BASE_DIR / "dotnet_shell" / "AmzPilot.csproj"
    if not project.exists():
        return None

    out_dir = SHELL_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"编译 .NET 瘦壳（net48）…")
    env = dict(os.environ)
    env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    env["DOTNET_NOLOGO"] = "1"
    # 🔴 便携版 SDK 必须告知 DOTNET_ROOT，否则 dotnet 找不到自身运行时而失败
    env["DOTNET_ROOT"] = str(Path(dotnet).resolve().parent)
    result = subprocess.run(
        [dotnet, "publish", str(project), "-c", "Release", "-o", str(out_dir)],
        capture_output=True, text=True, env=env, timeout=1800, cwd=str(BASE_DIR),
    )
    if result.returncode != 0:
        errs = [
            line for line in ((result.stdout or "") + (result.stderr or "")).splitlines()
            if "error" in line.lower()
        ]
        for line in errs[:8]:
            print("  ", line[:180])
        return None

    exe = out_dir / "AmzPilot.exe"
    if exe.exists():
        print(f"[完成] .NET 瘦壳 {exe.name}（{exe.stat().st_size // 1024} KB）")
        return exe
    return None


def build_shell(args: argparse.Namespace) -> None:
    """打包【瘦壳】发行版：只有面板 + 下载器。

    与完整版的区别：
    - 瘦壳**不含** Python 运行时与业务依赖（体积几百 KB）
    - 首次运行「启动服务」时，瘦壳从 GitHub Releases 下载：
      便携版 Python + 后端程序包 + 浏览器内核，落到 exe 同级的 runtime/
    - 升级只需替换后端程序包，瘦壳不用重新分发

    实现方式：把业务代码与依赖排除在打包之外，只保留面板相关模块。
    """
    ensure_pyinstaller()

    for d in (DIST_DIR, BUILD_DIR):
        if d.exists():
            try:
                shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    SHELL_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--name", "AmzPilot",
        "--distpath", str(SHELL_DIR),
        "--workpath", str(BUILD_DIR),
        "--specpath", str(BUILD_DIR),
        # 单文件分发：用户只需要一个 exe（与参考项目一致）
        "--onefile",
        "--windowed",  # GUI 程序：不显示命令行窗口
        "--hidden-import", "PySide6.QtCore",
        "--hidden-import", "PySide6.QtGui",
        "--hidden-import", "PySide6.QtWidgets",
        # 只收 QtWidgets/QtGui/QtCore 必需部分 —— --collect-all PySide6
        # 会把 WebEngine / QML / 3D / Multimedia 全带上（几百 MB）
        "--collect-submodules", "PySide6.QtCore",
        "--collect-submodules", "PySide6.QtGui",
        "--collect-submodules", "PySide6.QtWidgets",
    ]

    # 排除 PySide6 里用不到的大模块
    for mod in (
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick", "PySide6.QtQml", "PySide6.QtQuick3D",
        "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets", "PySide6.QtCharts", "PySide6.QtDataVisualization",
        "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning",
        "PySide6.QtSerialPort", "PySide6.QtSensors", "PySide6.QtSql",
        "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
        "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSpatialAudio",
        "PySide6.QtTextToSpeech", "PySide6.QtWebChannel", "PySide6.QtWebSockets",
        "PySide6.QtNetworkAuth", "PySide6.QtRemoteObjects", "PySide6.QtScxml",
        "PySide6.QtStateMachine", "PySide6.QtUiTools", "PySide6.QtSvgWidgets",
        "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D",
        "PySide6.QtQuickWidgets", "PySide6.QtQmlModels",
        "PySide6.QtNetwork", "PySide6.QtQmlNetwork",
        "shiboken6.QtQml", "shiboken6.QtQuick",
    ):
        cmd += ["--exclude-module", mod]

    # 🔴 瘦壳只含面板 + 下载器，必须排除全部业务依赖，
    #    否则 exe 会被 FastAPI/SQLAlchemy/Playwright 撑到几百 MB。
    #    业务代码在运行时从 GitHub 下载的后端包里。
    for mod in (
        "fastapi", "starlette", "uvicorn", "sqlalchemy", "apscheduler",
        "playwright", "bcrypt", "pydantic", "httpx", "jinja2",
        "websocket", "yaml", "multipart", "openssl", "cryptography",
    ):
        cmd += ["--exclude-module", mod]
    if ICON.exists():
        cmd += ["--icon", str(ICON)]
    cmd.append(str(BASE_DIR / "shell_entry.py"))

    run(cmd)
    print("\n[完成] 瘦壳发行版已生成（首次运行会自动下载运行环境）")


def build(args: argparse.Namespace) -> None:
    """执行打包。"""
    if args.backend_package:
        make_backend_package(with_deps=not args.no_deps)
        return
    if args.shell:
        # 优先 .NET 瘦壳（几十 KB）；没有 SDK 时退回 PyInstaller 版
        dotnet = os.environ.get("DOTNET_PATH", "")
        if not dotnet:
            # 🔴 查找顺序有讲究：
            #    项目内便携 SDK 优先 —— 系统里可能只有 dotnet 运行时（无 SDK），
            #    那个 dotnet.exe 跑 publish 会直接失败，然后错误地回退到 PyInstaller。
            #    所以每个候选都要用 `dotnet --list-sdks` 验证确实装了 SDK。
            candidates = [
                str(BASE_DIR / ".toolchain" / "dotnet-sdk" / "dotnet.exe"),
                "C:/Program Files/dotnet/dotnet.exe",
                "C:/Program Files (x86)/dotnet/dotnet.exe",
            ]
            for cand in candidates:
                if Path(cand).exists() and _has_dotnet_sdk(cand):
                    dotnet = cand
                    break
        if dotnet:
            exe = build_dotnet_shell(dotnet)
            if exe:
                return
            print("[警告] .NET 编译失败，回退到 PyInstaller 方案")
        build_shell(args)
        return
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
        "AmzPilot",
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

    # 🔴 打包模式说明（与 C# 的 WinExe 对齐）：
    #    Windows GUI 程序本身就【不显示】黑色命令行窗口 —— PyInstaller 要用
    #    --windowed（等价于 WinExe），而不是 --noconsole。
    #    区别很关键：
    #      --noconsole  = pythonw 风格，GUI 也无法创建（图形面板开不出来）
    #      --windowed  = WinExe 风格，GUI 正常显示，没有命令行窗口
    #    双击 exe → 弹出图形控制台窗口；点「启动服务」才跑后端。
    #    后端子进程用 CREATE_NO_WINDOW 启动，不额外弹窗。
    cmd.append("--windowed" if not args.console else "--console")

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
        "--hidden-import",
        "PySide6.QtCore",
        "--hidden-import",
        "PySide6.QtGui",
        "--hidden-import",
        "PySide6.QtWidgets",
    ]

    # GUI 依赖（图形控制面板）。没装 PySide6 时跳过 —— 打包仍能成功，
    # 只是双击 exe 会退回服务模式（无面板）。
    try:
        import PySide6  # noqa: F401

        cmd += ["--collect-all", "PySide6"]
    except ImportError:
        print("[警告] 未安装 PySide6，打包将不含图形控制面板（双击 exe 直接跑服务）")

    # 前端静态资源
    # 🔴 2026-12-09：前端是 Vue3 + Vuetify（移植自 MoviePilot），
    #    构建产物在 frontend/dist/。旧版 web/ 作为回退一并带上。
    frontend_dist = BASE_DIR / "frontend" / "dist"
    if frontend_dist.exists():
        cmd += [
            "--add-data",
            f"{frontend_dist}{os.pathsep}frontend/dist",
        ]
    if (BASE_DIR / "web").exists():
        cmd += [
            "--add-data",
            f"{BASE_DIR / 'web'}{os.pathsep}web",
        ]

    if ICON.exists():
        cmd += ["--icon", str(ICON)]

    cmd.append(str(BASE_DIR / "amzpilot_entry.py"))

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
    zip_file = BASE_DIR / "AmzPilot-Windows.zip"
    if zip_file.exists():
        print(f"  [分发包] {zip_file.name} ({zip_file.stat().st_size / 1024 / 1024:.0f} MB)")
    print("=" * 62)


def make_backend_package(with_deps: bool = True) -> Optional[Path]:
    """打包后端程序包（瘦壳运行时下载的对象）。

    内容：app/ + web/ + frontend/dist + run.py + amzpilot_backend.py
          + vendor/（``pip install --target`` 的依赖）

    🔴 为什么要把依赖一起打进包：
       便携版 Python 是干净 CPython，目标机没有 fastapi / sqlalchemy / playwright。
       只发源码的话，exe 下载完后端包一启动就是 ModuleNotFoundError，
       「自动更新链路」等于没通。依赖随包发 → 用户机器零联网安装。
    """
    out = BASE_DIR / "AmzPilot-backend.zip"
    if out.exists():
        out.unlink(missing_ok=True)

    include_dirs = ["app", "web", "frontend/dist"]
    include_files = [
        "run.py",
        "amzpilot_backend.py",
        "requirements.txt",
    ]

    staging = BUILD_DIR / "backend_pkg"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    print(f"打包后端程序包 → {out.name}")

    # 1) 依赖：装进 staging/vendor
    #    用 requirements-backend.txt —— 不含 PySide6（面板专用，后端不需要）
    if with_deps:
        req = BASE_DIR / "requirements-backend.txt"
        if not req.exists():
            raise SystemExit("缺少 requirements-backend.txt，无法打包运行依赖")
        vendor = staging / "vendor"
        print(f"安装后端运行依赖 → vendor/（{req.name}）")
        run([
            sys.executable, "-m", "pip", "install",
            "-r", str(req),
            "--target", str(vendor),
            "--upgrade",
            "--no-warn-script-location",
            "--disable-pip-version-check",
        ])

    # 2) 源码
    for d in include_dirs:
        base = BASE_DIR / d
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            if any(x in path.parts for x in ("__pycache__", ".git")):
                continue
            rel = path.relative_to(base)
            dst = staging / d / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
    for f in include_files:
        p = BASE_DIR / f
        if p.exists():
            shutil.copy2(p, staging / f)

    # 3) 打 zip（以 staging 为根，保持 app/ vendor/ 等顶层结构）
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(staging))

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"后端程序包完成（{size_mb:.1f} MB）")
    return out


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

    zip_path = BASE_DIR / "AmzPilot-Windows.zip"
    if zip_path.exists():
        zip_path.unlink(missing_ok=True)

    print(f"打包程序目录 → {zip_path.name}")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(DIST_DIR.rglob("*")):
            if path.is_file():
                arcname = Path("AmzPilot") / path.relative_to(DIST_DIR)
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
        dist/AmzPilot.exe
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
    parser = argparse.ArgumentParser(description="AmzPilot 选品库打包脚本")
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
    parser.add_argument(
        "--console",
        action="store_true",
        help="保留黑色控制台窗口（默认只显示图形控制台，与 WinExe 一致）",
    )
    parser.add_argument(
        "--shell",
        action="store_true",
        help="打瘦壳发行版（几百 KB，运行时自动下载运行环境）",
    )
    parser.add_argument(
        "--backend-package",
        action="store_true",
        help="只打后端程序包（瘦壳运行时下载的对象）",
    )
    parser.add_argument(
        "--no-deps",
        action="store_true",
        help="打后端包时不安装 vendor/ 依赖（体积小，但目标机必须已有依赖）",
    )
    parser.add_argument("--onedir", action="store_true", help="目录模式（启动更快）")
    args = parser.parse_args()
    build(args)
