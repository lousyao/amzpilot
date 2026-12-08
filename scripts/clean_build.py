#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""清理构建缓存与旧产物。

用途：目标框架变更后（如 net8 → net48），MSBuild 的增量缓存会沿用旧配置，
产出体积错误的产物。构建前必须清掉 obj/bin。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# 只清与编译缓存相关的目录；dist/ 含运行时（450MB 内核），按需手动清
TARGETS = [
    "dist_shell",
    "dotnet_shell/obj",
    "dotnet_shell/bin",
]


def main() -> int:
    for rel in TARGETS:
        path = BASE / rel
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
            print(f"已清理 {rel}")
        else:
            print(f"跳过 {rel}（不存在）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
