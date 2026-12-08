#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""项目改名：amzpilot → amzpilot。

统一替换代码与配置里的项目标识，避免遗漏。

注意：
- API 路径前缀 ``/api/v1`` 不变（改会破坏前端与已发布版本的兼容）
- 数据库文件名、配置目录名保持不变（避免升级后数据丢失）
"""
from __future__ import annotations

import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# 文本文件后缀
TEXT_SUFFIXES = {".py", ".cs", ".csproj", ".js", ".html", ".yml", ".yaml", ".md", ".txt"}

# 排除目录
SKIP_DIRS = {
    ".git", "dist", "build", "dist_shell", "node_modules",
    "__pycache__", ".toolchain", "data", "data_test", "data_prod",
    "logs", "logs_test", "logs_prod", "runtime", "update",
}

# 替换规则：按顺序执行，避免连锁替换
RULES = [
    # GitHub 仓库
    ("lousyao/amzpilot", "lousyao/amzpilot"),
    # 程序集 / 可执行文件名（先长后短，避免 .exe 被短规则吃掉）
    ("AmzPilot.exe", "AmzPilot.exe"),
    ("AmzPilot", "AmzPilot"),
    # 标识符
    ("amzpilot", "amzpilot"),
    ("amzpilot", "amzpilot"),
    # 中文显示名
    ("AmzPilot 选品库", "AmzPilot 选品库"),
    ("AmzPilot 选品库", "AmzPilot 选品库"),
    # 目录/模块名
    ("amzpilot_backend", "amzpilot_backend"),
    ("amzpilot_entry", "amzpilot_entry"),
]


def main() -> int:
    changed = []
    for path in BASE.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue

        try:
            original = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        text = original
        for old, new in RULES:
            text = text.replace(old, new)

        if text != original:
            path.write_text(text, encoding="utf-8")
            changed.append(str(path.relative_to(BASE)))

    print(f"已更新 {len(changed)} 个文件：")
    for c in changed:
        print("  ", c)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
