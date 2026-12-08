"""发布前检查（Preflight）—— 🔴 用户铁律：必须通过才能发布。

检查项：
1. 后端 95 项验收（scripts/verify.py，需要服务在跑）
2. 前端端到端真人操作（scripts/test_frontend_e2e.py，需要服务在跑）
3. git 工作区干净（无未提交改动）
4. 无 token 泄露（扫描暂存区）

用法：
    python scripts/preflight.py            # 服务需在 127.0.0.1:3555 运行
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

# token 模式（GitHub PAT / JWT），检查是否误提交
TOKEN_PATTERNS = [
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"), "GitHub PAT"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{40,}"), "GitHub PAT (classic)"),
]


def run(name: str, cmd: list[str], timeout: int = 400) -> bool:
    print(f"\n=== {name} ===")
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
        out = proc.stdout + proc.stderr
        # 只打印尾部关键行
        lines = [x for x in out.splitlines() if x.strip()]
        print("\n".join(lines[-12:]))
        ok = proc.returncode == 0
        print(f"[{name}] {'PASS' if ok else 'FAIL'}")
        return ok
    except subprocess.TimeoutExpired:
        print(f"[{name}] FAIL — 超时")
        return False


def check_git_clean() -> bool:
    print("\n=== git 工作区干净 ===")
    proc = subprocess.run(["git", "status", "--short"], cwd=str(ROOT), capture_output=True, text=True)
    status = proc.stdout.strip()
    if status:
        print("未提交改动：")
        print(status[:2000])
        print("[git] FAIL")
        return False
    print("[git] PASS — 工作区干净")
    return True


def check_no_token() -> bool:
    print("\n=== token 泄露扫描 ===")
    # 扫描已跟踪文件（不含 .git）
    proc = subprocess.run(
        ["git", "ls-files", "-z"], cwd=str(ROOT), capture_output=True, text=True
    )
    bad = []
    for rel in proc.stdout.split("\0"):
        if not rel:
            continue
        path = ROOT / rel
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for pattern, label in TOKEN_PATTERNS:
            if pattern.search(text):
                bad.append(f"{rel} — {label}")
    if bad:
        print("发现疑似 token：")
        for x in bad[:10]:
            print("  ", x)
        print("[token] FAIL")
        return False
    print("[token] PASS — 无泄露")
    return True


def main() -> int:
    print("=" * 60)
    print("发布前检查（Preflight）")
    print("=" * 60)
    results = {
        "后端验收": run("后端验收 verify.py", [PY, "scripts/verify.py"], timeout=400),
        "前端E2E": run("前端端到端 test_frontend_e2e.py", [PY, "scripts/test_frontend_e2e.py"], timeout=400),
        "git干净": check_git_clean(),
        "无token": check_no_token(),
    }
    print("\n" + "=" * 60)
    for k, v in results.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    ok = all(results.values())
    print("=" * 60)
    print("✅ 可以发布" if ok else "❌ 禁止发布，先修复失败项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
