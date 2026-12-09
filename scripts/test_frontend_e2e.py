"""前端端到端真人操作测试（Playwright，模拟真实点击）。

🔴 2026-12-09 用户要求：每次发布前必须在测试环境用浏览器模拟真人操作，
   检查问题并修复，通过后才发布。

覆盖：登录（错误/正确密码）→ 导航菜单各页面 → dashboard 卡片 →
     退出登录 → 守卫同步。

用法：
    python scripts/test_frontend_e2e.py            # 默认 http://127.0.0.1:3555
    python scripts/test_frontend_e2e.py <base_url>
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any, Dict, List

sys.path.insert(0, ".")

from app.core.browser_runtime import get_runtime  # noqa: E402

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:3555"

# 要逐个点击验证的菜单
PAGES = [
    ("New Releases 榜单", "/rankings", "New Releases"),
    ("优选清单", "/shortlist", "优选清单"),
    ("走势分析", "/trends", "走势分析"),
    ("选品库", "/watchlist", "选品库"),
    ("浏览商品", "/browser", "浏览商品"),
    ("FBA 成本计算", "/fba", "FBA 配送费"),
    ("采购价匹配", "/procurement", "最优候选"),
    ("采购价匹配", "/procurement", "最优候选"),
    ("FBA 成本计算", "/fba", "FBA 配送费"),
    ("采集类目", "/categories", "采集类目"),
    ("筛选规则", "/rules", "筛选规则"),
    ("系统参数", "/system", "系统参数"),
    ("运行记录", "/runs", "运行记录"),
    ("运行日志", "/logs", "运行日志"),
    ("用户管理", "/users", "用户管理"),
    ("我的账户", "/account", "我的账户"),
]


class Results:
    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.items.append({"name": name, "ok": bool(ok), "detail": str(detail)[:120]})
        print(("  PASS " if ok else "  FAIL ") + name + (" — " + detail if detail else ""))

    @property
    def failed(self) -> int:
        return sum(1 for i in self.items if not i["ok"])


async def run(page, r: Results) -> None:
    errs: List[str] = []
    page.on("pageerror", lambda e: errs.append(str(e)))

    # ---------- 干净登录态 ----------
    await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
    await page.evaluate("localStorage.clear()")
    await page.context.clear_cookies()

    # ---------- 1. 登录页渲染 ----------
    await page.goto(f"{BASE_URL}/#/login", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(2)
    login_state = await page.evaluate(
        """(()=>({hash:location.hash, pwd:document.querySelectorAll('input[type=password]').length,
                  btn:[...document.querySelectorAll('button')].some(b=>b.innerText.includes('登录'))}))()"""
    )
    r.check("登录页渲染", login_state["hash"] == "#/login" and login_state["pwd"] == 1 and login_state["btn"], str(login_state))

    # ---------- 2. 错误密码 ----------
    ins = await page.locator("input").all()
    await ins[0].fill("admin")
    await ins[1].fill("definitely_wrong")
    await page.locator('button:has-text("登录")').click()
    await asyncio.sleep(2)
    bad = await page.evaluate(
        """(()=>({hash:location.hash, err:document.body.innerText.includes('用户名或密码错误'),
                 token:!!localStorage.getItem('amzpilot_token')}))()"""
    )
    r.check(
        "错误密码被拒绝且留在登录页",
        bad["hash"] == "#/login" and bad["err"] and not bad["token"],
        str(bad),
    )

    # ---------- 3. 正确密码 ----------
    await page.goto(f"{BASE_URL}/#/login", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(2)
    ins = await page.locator("input").all()
    await ins[0].fill("admin")
    await ins[1].fill("amzpilot")
    await page.locator('button:has-text("登录")').click()
    await asyncio.sleep(3)
    ok = await page.evaluate(
        """(()=>({hash:location.hash, token:!!localStorage.getItem('amzpilot_token'),
                 dashboard:document.body.innerText.includes('选品库总览')}))()"""
    )
    r.check("正确密码登录进 dashboard", ok["hash"] == "#/dashboard" and ok["token"] and ok["dashboard"], str(ok))

    # ---------- 4. dashboard 卡片（不能有 [object Promise]） ----------
    await asyncio.sleep(2)
    body = await page.evaluate("document.body.innerText")
    r.check("dashboard 卡片渲染无 Promise", "[object Promise]" not in body and "选品库总览" in body)

    # ---------- 5. 逐个菜单点击 ----------
    for label, path, marker in PAGES:
        # 从侧栏找链接（用 href 匹配，最稳）
        link = page.locator(f'a[href="#{path}"]').first
        if await link.count() == 0:
            # 退化：按文字找
            link = page.locator(f'a:has-text("{label}")').first
        if await link.count() == 0:
            r.check(f"菜单[{label}]存在", False, "侧栏找不到该链接")
            continue
        await link.click()
        await asyncio.sleep(1.5)
        state = await page.evaluate(
            """(()=>({hash:location.hash, text:document.body.innerText.slice(0,600)}))()"""
        )
        r.check(
            f"菜单[{label}]可打开",
            state["hash"] == "#" + path and marker in state["text"],
            state["hash"],
        )

    # ---------- 6. 退出登录 / 守卫同步 ----------
    await page.evaluate("localStorage.clear()")
    await page.goto(f"{BASE_URL}/#/dashboard", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(2)
    final_hash = await page.evaluate("location.hash")
    r.check("清 token 后守卫回登录页", final_hash == "#/login", final_hash)

    r.check("无 JS 运行时错误", not errs, "; ".join(errs[:3]))


def main() -> int:
    rt = get_runtime("browse")
    if not rt.ensure_browser():
        print("浏览器启动失败")
        return 2
    page = rt.submit(rt._new_page, timeout=60)
    r = Results()
    print(f"=== 前端端到端测试：{BASE_URL} ===")
    try:
        rt.submit(lambda: run(page, r), timeout=300)
    finally:
        try:
            rt.submit(lambda: page.close(), timeout=20)
        except Exception:
            pass
    print(f"\n结果：{len(r.items) - r.failed}/{len(r.items)} 通过")
    return 0 if r.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
