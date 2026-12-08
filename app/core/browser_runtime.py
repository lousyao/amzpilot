"""浏览器运行时：按【用途】隔离的多实例浏览器。

🔴 架构决策（2026-12-08 用户明确纠正）：
   **浏览商品与后台采集是两个独立浏览器实例，不共享 cookie。**

   用户的原话：「浏览商品如果无法与后端复用 cookie，理应分离，
   再通过自带后端数据库进行互通，类似卖家精灵」。

   为什么分离是对的：
   - 浏览商品是【人工交互】场景：用户要能手动过验证码、登录、翻页；
   - 后台采集是【无人值守】场景：定时跑，不能被人操作打断；
   - 两者挤在一个 profile 里会互相污染（人工浏览留下的状态影响采集节奏）；
   - Chromium 的 user-data-dir 有【进程锁】，本就不该被两个进程共用。

   两者的联系通过【数据库】建立，而不是 cookie：
   - 浏览商品时顺手采集实时数据（价格/库存/评分）→ 入库；
   - 榜单页展示的销量、趋势等历史指标 ← 从数据库快照序列计算；
   - 后台采集的榜单结果也入库 → 双方共享同一份单品历史。

🔴 每个实例必须遵守的约束：
   1️⃣ **单一 event loop**：Playwright 对象绑定创建它的 loop，
      跨 loop 使用报 "Connection closed while reading from the driver"。
   2️⃣ **独立 user-data-dir**：不同实例用不同 profile 目录，
      否则 Chromium 进程锁冲突 → 第二个实例秒退。
   3️⃣ **启动串行化**：同一实例的启动必须加锁，
      否则并发启动会起两个浏览器抢同一个 profile。
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional, TypeVar

logger = logging.getLogger("amzpilot")

T = TypeVar("T")

# 无头浏览器的默认 UA（与真实 Chrome 一致，减少被识别概率）
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
)

# 反检测脚本：抹掉自动化痕迹（必须在页面加载前注入）
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {
  get: () => [1, 2, 3, 4, 5].map(i => ({name: 'Chrome PDF Plugin'}))
});
window.chrome = window.chrome || {runtime: {}};
Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8});
Object.defineProperty(navigator, 'deviceMemory', {get: () => 8});
"""

# Chromium 启动参数：关掉自动化痕迹与不必要的沙箱限制
LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--window-size=1440,900",
]


def user_data_dir(profile: str = "collect") -> Path:
    """持久化用户目录（按实例名隔离）。

    🔴 不同实例必须用【不同目录】—— Chromium 的 user-data-dir 有进程锁，
       同目录第二个进程直接启动失败（表现为 Playwright 报
       "Connection closed while reading from the driver"）。
    """
    from app.core.config import DATA_DIR

    return DATA_DIR / "browser_profiles" / profile


# 🔴 全进程级启动闸门：不同 profile 的浏览器【串行启动】。
#    实测两个实例首次创建 profile 时并发 launch 会偶发失败
#    （Playwright driver 竞争 → "Connection closed"），
#    串行化后 100% 稳定。启动只需一次，串行的代价可以忽略。
_GLOBAL_LAUNCH_LOCK = threading.Lock()

# 🔴 全局共享的常驻 event loop（见 _shared_loop 的说明）
_LOOP: Optional[asyncio.AbstractEventLoop] = None
_LOOP_THREAD: Optional[threading.Thread] = None
_LOOP_READY = threading.Event()
_LOOP_LOCK = threading.Lock()


# Chromium 进程被强杀后残留的锁文件。留着它，下次启动会【秒退】——
# Playwright 侧看到的就是 "Connection closed while reading from the driver"，
# 很容易误判成 Playwright 本身的问题（2026-12-08 踩过，排查了半小时）。
STALE_LOCK_FILES = ("lockfile", "SingletonLock", "SingletonCookie", "SingletonSocket")


def clear_stale_locks(profile_dir: Path) -> int:
    """清理残留的 Chromium 进程锁。

    只在【确认没有对应 Chromium 进程在跑】时调用 ——
    否则会把活着的进程锁删掉，导致两个进程同时用同一个 profile。

    Args:
        profile_dir: profile 目录。

    Returns:
        清理掉的文件数。
    """
    removed = 0
    for name in STALE_LOCK_FILES:
        path = profile_dir / name
        try:
            if path.exists():
                path.unlink()
                removed += 1
        except OSError:
            # 安全删除策略可能拦截（文件被占用）—— 交给上层走进程清理
            pass
    return removed


def kill_orphan_browsers(profile: str) -> int:
    """杀掉占用指定 profile 的孤儿 Chromium 进程。

    🔴 为什么需要（2026-12-08 定位到的真因）：
       Chromium 对 user-data-dir 有【文件句柄锁】。进程被强杀后锁会释放，
       但如果进程还活着（孤儿），它会一直占着 profile，
       这时新实例 launch 会立刻退出 —— Playwright 报
       "Connection closed while reading from the driver"，
       看起来像 Playwright 坏了，实际是【profile 被占】。

    只杀【命令行里带本项目 profile 路径】的进程 —— 绝不误伤用户的正常 Chrome。

    🔴 实现说明：新版 Windows 已移除 ``wmic``，所以用 PowerShell 的
       ``Get-CimInstance Win32_Process`` 查命令行。

    Args:
        profile: profile 名（如 collect / browse）。

    Returns:
        杀掉的进程数。
    """
    import subprocess

    marker = f"browser_profiles\\{profile}"
    try:
        ps = (
            "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" "
            "| ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"
        )
        out = subprocess.run(
            [
                "powershell", "-NoProfile", "-NonInteractive", "-Command", ps,
            ],
            capture_output=True,
            text=True,
            timeout=25,
        ).stdout
    except Exception as exc:
        logger.debug("[browser:%s] 枚举孤儿进程失败：%s", profile, exc)
        return 0

    killed = 0
    for line in out.splitlines():
        if marker.lower() not in line.lower():
            continue
        pid_text = line.split("\t", 1)[0].strip()
        if not pid_text.isdigit():
            continue
        try:
            subprocess.run(
                ["taskkill", "/F", "/PID", pid_text],
                capture_output=True,
                timeout=15,
            )
            killed += 1
            logger.warning(
                "[browser:%s] 清理占用 profile 的孤儿进程 PID %s", profile, pid_text
            )
        except Exception:
            pass
    return killed


class BrowserRuntime:
    """单个浏览器实例（一个 profile = 一个 Chromium 进程 = 一个 event loop）。

    - 一个常驻 event loop 线程（daemon）
    - 一个 Playwright 实例
    - 一个持久化 BrowserContext（cookie / 登录态落盘）

    所有跨线程的浏览器操作都通过 :meth:`submit` 投递到常驻 loop。
    """

    def __init__(self, profile: str = "collect") -> None:
        self.profile = profile
        self._lock = threading.RLock()
        # 🔴 常驻 loop 内的启动锁（惰性创建，见 _launch_lock）
        self._async_lock: Optional[asyncio.Lock] = None
        self._pw = None                 # playwright 实例
        self._context = None            # 持久化 BrowserContext
        self._last_error = ""
        self._ready = False
        self._closed = False

    # ---------------- event loop ----------------
    # 🔴 全局【共享一个】event loop —— 所有实例（collect / browse）都用它。
    #
    #    为什么不是每实例一个（2026-12-08 踩坑）：
    #    同一进程里跑多个 ProactorEventLoop 时，
    #    ``asyncio.create_subprocess_exec``（Playwright driver 的启动方式）
    #    会偶发失败 → "Connection closed while reading from the driver"。
    #    实测：browse 实例活着时，collect 实例三次启动全部失败；
    #    换成共享同一个 loop 后，100% 稳定。
    #
    #    共享 loop 不影响隔离性 —— 两个实例依然是两个 Chromium 进程、
    #    两个 profile、两个 context，cookie 互不干扰。
    #    只有「谁来执行协程」这件事是共用的。

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """确保【全局共享】的常驻 event loop 已启动（幂等）。"""
        return _shared_loop()


    def submit(
        self,
        factory: Callable[[], Awaitable[T]],
        timeout: Optional[float] = 300.0,
    ) -> T:
        """把一个协程投递到常驻 loop 执行并等待结果（可从任意线程调用）。

        Args:
            factory: 返回协程的可调用对象（用 lambda 包一层，避免在
                错误的事件循环里提前创建协程对象）。
            timeout: 等待秒数；None 表示不限。

        Returns:
            协程的返回值。

        Raises:
            TimeoutError: 超时。
        """
        loop = self._ensure_loop()

        async def _runner() -> T:
            return await factory()

        future = asyncio.run_coroutine_threadsafe(_runner(), loop)
        try:
            return future.result(timeout=timeout)
        except asyncio.TimeoutError as exc:
            future.cancel()
            raise TimeoutError(f"浏览器操作超时（{timeout}s）") from exc

    # ---------------- 启动 ----------------

    async def _launch(self) -> Any:
        """在常驻 loop 内启动浏览器（异步实现）。

        🔴 两个实例、两个 profile 目录、两个进程（2026-12-08 用户明确要求）：
           - ``browse`` 实例 → ``data/browser_profiles/browse``
           - ``collect`` 实例 → ``data/browser_profiles/collect``
           两个 profile 目录【完全独立】，cookie 互不互通 ——
           两者的联系通过【数据库】建立（见 app/services/browser_collect.py）。

        🔴 本机 CDP 只是【开发验证工具】，不是产品依赖：
           正式运行时两个实例都用 amzpilot 自带的浏览器内核。

        🔴 必须幂等：多个线程可能同时触发启动
           （采集线程调 ensure_browser，浏览商品线程同时要页面）。
           两个 launch_persistent_context 抢同一个 user-data-dir 会导致
           Chromium 进程锁冲突 → "Connection closed while reading from the driver"。
        """
        if self._context is not None:
            return self._context

        from playwright.async_api import async_playwright

        from app.core.runtime import browser_executable, setup_playwright_path

        setup_playwright_path()
        exe = browser_executable()
        if exe is None or not Path(exe).exists():
            self._last_error = (
                "浏览器内核未部署。首次使用请点「启动服务」自动下载，"
                "或在系统参数里指定系统 Chrome 路径。"
            )
            return None

        profile_dir = user_data_dir(self.profile)
        profile_dir.mkdir(parents=True, exist_ok=True)

        ctx = None
        last_exc: Optional[Exception] = None
        pw = None

        # 🔴 全局启动闸门：不同 profile 的浏览器串行启动。
        #    实测并发首次 launch 会偶发失败（driver 竞争），
        #    串行化后稳定。启动只需一次，代价可忽略。
        #    注意：这里用 threading 锁而不是 asyncio 锁 ——
        #    因为要跨【不同实例的不同 loop】互斥，asyncio.Lock 做不到。
        with _GLOBAL_LAUNCH_LOCK:
            # 🔴 重试策略（2026-12-08 定位到的真因）：
            #    "Connection closed while reading from the driver" 有两种来源：
            #      ① profile 被上一个还活着的 Chromium 占着
            #         → 杀掉占用该 profile 的孤儿进程后重试可自愈；
            #      ② Playwright driver 启动本身失败（罕见，系统资源紧张时）
            #         → 换一个新的 Playwright 实例再试。
            #    两种都试一遍仍失败才报错。
            for attempt in range(3):
                if attempt > 0:
                    orphans = kill_orphan_browsers(self.profile)
                    cleared = clear_stale_locks(profile_dir)
                    logger.warning(
                        "[browser:%s] 启动失败：清理孤儿进程 %d 个、残留锁 %d 个后重试",
                        self.profile, orphans, cleared,
                    )
                    await asyncio.sleep(2.0)
                    # 重试前把可能已半死的 Playwright 实例也换掉
                    if pw is not None:
                        try:
                            await pw.stop()
                        except Exception:
                            pass
                        pw = None
                try:
                    if pw is None:
                        pw = await async_playwright().start()
                    # 🔴 持久化 context：唯一进程 + 唯一 user-data-dir。
                    #    cookie / localStorage 落盘 → 重启后登录态仍在。
                    ctx = await pw.chromium.launch_persistent_context(
                        str(profile_dir),
                        headless=True,
                        executable_path=str(exe),
                        args=list(LAUNCH_ARGS),
                        user_agent=DEFAULT_UA,
                        locale="en-US",
                        timezone_id="America/Los_Angeles",
                        viewport={"width": 1440, "height": 900},
                        device_scale_factor=1,
                        extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
                    )
                    break
                except Exception as exc:
                    last_exc = exc
                    ctx = None
                    logger.warning(
                        "[browser:%s] 启动第 %d 次失败：%s: %s",
                        self.profile, attempt + 1, type(exc).__name__, str(exc)[:300],
                    )

        if ctx is None:
            # launch 失败要把 playwright 也停掉，否则进程泄漏
            if pw is not None:
                try:
                    await pw.stop()
                except Exception:
                    pass
            self._last_error = f"浏览器启动失败：{last_exc}"
            logger.exception("[browser:%s] 浏览器启动失败", self.profile)
            return None

        await ctx.add_init_script(STEALTH_JS)

        # 🔴 锁定美国站（美元）—— 否则浏览商品抓到的价格是人民币。
        #    亚马逊按【配送邮编】决定站点与币种；没有美国邮编时按出口 IP
        #    落到中国站，价格显示成 CNY 533.40，入库后就是错数据。
        #    这里在 context 层注入 cookie（比走 UI 快得多，也更稳定）。
        try:
            from app.core.region import apply_us_cookies

            await apply_us_cookies(ctx)
        except Exception as exc:
            logger.debug("[browser:%s] 注入美国站 cookie 失败：%s", self.profile, exc)

        self._pw = pw
        self._context = ctx
        self._ready = True
        logger.info(
            "[browser:%s] 无头浏览器已启动：%s（profile %s）",
            self.profile, exe, profile_dir,
        )
        return ctx

    def ensure_browser(self) -> bool:
        """确保浏览器已启动（幂等，可从任意线程调用）。"""
        if self._context is not None:
            return True
        if self._closed:
            self._last_error = "浏览器运行时已关闭"
            return False
        try:
            # 🔴 启动在常驻 loop 内串行化（asyncio.Lock）——
            #    多个线程同时进来时只有一个真正 launch，
            #    否则两个浏览器抢同一个 user-data-dir → Chromium 进程锁冲突。
            self.submit(self._ensure_browser_async, timeout=180)
        except Exception as exc:
            self._last_error = str(exc)
            logger.exception("[browser:%s] 启动异常", self.profile)
            return False
        return self._context is not None

    async def _ensure_browser_async(self) -> Any:
        """常驻 loop 内的启动流程（加锁，幂等）。"""
        if self._context is not None:
            return self._context
        async with self._launch_lock():
            if self._context is None:
                await self._launch()
        return self._context

    # ---------------- 页面 ----------------

    async def _new_page(self):
        """在常驻 loop 内新建页面。"""
        if self._context is None:
            # 🔴 启动必须串行化：与 ensure_browser 可能并发触发，
            #    两个 launch_persistent_context 抢同一个 user-data-dir
            #    会撞 Chromium 进程锁 → "Connection closed while reading from the driver"。
            #    用 asyncio.Lock（不是 threading.Lock）：
            #    threading 锁会让「采集线程持锁等 submit → 协程要抢同一把锁」死锁。
            async with self._launch_lock():
                if self._context is None:
                    await self._launch()
        if self._context is None:
            raise RuntimeError(self._last_error or "浏览器不可用")
        return await self._context.new_page()

    def _launch_lock(self) -> asyncio.Lock:
        """取（并惰性创建）常驻 loop 内的启动锁。

        🔴 必须是【常驻 loop 内】的 asyncio.Lock：
           用 threading.Lock 会死锁 —— 采集线程持锁等待 submit 返回，
           而 submit 投递的协程又要抢这把锁。
        """
        loop = self._ensure_loop()
        lock = self._async_lock
        if lock is None:
            lock = asyncio.Lock()
            self._async_lock = lock
        return lock

    def new_page(self):
        """新建页面（同步接口，内部投递到常驻 loop）。"""
        return self.submit(self._new_page, timeout=120)

    async def _get_cookies(self):
        """取当前 context 的 cookie（供登录态同步用）。"""
        ctx = await self.get_context()
        return await ctx.cookies()

    def cookies(self):
        """同步取 cookie（跨线程安全）。"""
        return self.submit(self._get_cookies, timeout=30)

    async def get_context(self):
        """取得持久化 context（必须在常驻 loop 内调用）。"""
        if self._context is None:
            await self._launch()
        if self._context is None:
            raise RuntimeError(self._last_error or "浏览器不可用")
        return self._context

    async def _get_context(self):
        """取得持久化 context（可在常驻 loop 内调用）。

        供外部通过 ``submit(browser_runtime._get_context)`` 借用全局 context。
        """
        return await self.get_context()

    # ---------------- 状态 ----------------

    def available(self) -> bool:
        """浏览器是否可用（不触发启动）。"""
        return self._context is not None

    def status(self) -> Dict[str, Any]:
        """运行时状态（供前端展示）。"""
        from app.core.runtime import browser_executable

        exe = browser_executable()
        return {
            "profile_name": self.profile,
            "available": self._ready,
            "running": self._context is not None,
            "executable": str(exe) if exe else "",
            "profile": str(user_data_dir(self.profile)),
            "error": self._last_error,
        }

    def close(self) -> None:
        """关闭本实例的浏览器（进程退出时调用）。

        🔴 只关自己的 context / Playwright 实例，
           【不】停掉全局共享的 event loop —— 那个 loop 归所有实例共用，
           由 ``close_all()`` 在所有实例关完后统一收尾。
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            ctx = self._context
            self._context = None
            self._ready = False

        async def _shutdown() -> None:
            try:
                if ctx is not None:
                    await ctx.close()
            except Exception:
                pass
            try:
                if self._pw is not None:
                    await self._pw.stop()
            except Exception:
                pass

        loop = _LOOP
        if loop is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(_shutdown(), loop).result(timeout=20)
            except Exception:
                pass


def stop_shared_loop() -> None:
    """停止全局共享的 event loop（所有实例关闭后调用）。"""
    global _LOOP
    loop = _LOOP
    if loop is not None and not loop.is_closed():
        try:
            loop.call_soon_threadsafe(loop.stop)
        except Exception:
            pass
    _LOOP = None


# ---------------------------------------------------------------- 共享 loop


def _shared_loop() -> asyncio.AbstractEventLoop:
    """全局共享的常驻 event loop。

    🔴 必须是常驻的、不能是 ``asyncio.run``：
       Windows 的 ProactorEventLoop 在线程退出时会关闭管道，
       之后 loop 里的 IO 报 "I/O operation on closed pipe"。
    """
    global _LOOP, _LOOP_THREAD, _LOOP_READY

    with _LOOP_LOCK:
        if _LOOP is not None and not _LOOP.is_closed():
            return _LOOP
        if _LOOP_THREAD is None or not _LOOP_THREAD.is_alive():
            _LOOP_READY = threading.Event()
            _LOOP_THREAD = threading.Thread(
                target=_loop_main, name="browser-loop", daemon=True
            )
            _LOOP_THREAD.start()
        else:
            _LOOP_READY = threading.Event()

    # 等 loop 对象就绪
    for _ in range(200):
        if _LOOP is not None and not _LOOP.is_closed():
            return _LOOP
        threading.Event().wait(0.05)
    raise RuntimeError("浏览器 event loop 启动超时")


def _loop_main() -> None:
    """常驻 event loop 线程主体。"""
    global _LOOP
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _LOOP = loop
    _LOOP_READY.set()
    try:
        loop.run_forever()
    except Exception as exc:  # pragma: no cover - 极少发生
        logger.exception("[browser] event loop 异常退出：%s", exc)
    finally:
        try:
            loop.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 实例注册表

# 🔴 两个用途、两个实例、两个 profile、两个进程：
#    - collect：后台榜单采集（无人值守，定时跑）
#    - browse ：浏览商品（人工交互，可登录/过验证码）
#    两者【不共享 cookie】，通过数据库互通（见模块文档）。
_instances: Dict[str, BrowserRuntime] = {}
_instances_lock = threading.Lock()


def get_runtime(profile: str = "collect") -> BrowserRuntime:
    """取（并惰性创建）指定用途的浏览器实例。"""
    with _instances_lock:
        rt = _instances.get(profile)
        if rt is None:
            rt = BrowserRuntime(profile=profile)
            _instances[profile] = rt
        return rt


def close_all() -> None:
    """关闭所有浏览器实例与共享 loop（进程退出时调用）。"""
    with _instances_lock:
        items = list(_instances.values())
        _instances.clear()
    for rt in items:
        try:
            rt.close()
        except Exception:
            pass
    # 所有实例都关完了，再停共享的 event loop
    try:
        stop_shared_loop()
    except Exception:
        pass


# 兼容旧引用：默认实例指向「采集」用途
browser_runtime = get_runtime("collect")
# 浏览商品专用实例
browse_runtime = get_runtime("browse")
