#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""开发 / 测试环境管理脚本。

三个环境的数据与日志完全隔离，互不污染：

| 环境 | 数据目录 | 日志目录 | 用途 |
|---|---|---|---|
| dev | `data/` | `logs/` | 日常开发调试 |
| test | `data_test/` | `logs_test/` | 验收测试，破坏性操作随便做 |
| prod | `data/` | `logs/` | 打包分发（exe 同级） |

用法::

    python scripts/env.py info              # 查看各环境状态
    python scripts/env.py use test           # 切换当前 shell 的默认环境
    python scripts/env.py reset test         # 清空测试环境数据
    python scripts/env.py run test <命令>     # 在指定环境运行命令
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

ENV_DIRS = {
    "dev": ("data", "logs"),
    "test": ("data_test", "logs_test"),
    # 打包后用 exe 同级 data/logs；源码运行时独立目录
    "prod": ("data_prod", "logs_prod"),
}


def _env_data_dir(env: str) -> Path:
    return BASE_DIR / ENV_DIRS[env][0]


def _env_log_dir(env: str) -> Path:
    return BASE_DIR / ENV_DIRS[env][1]


def cmd_info(_args: argparse.Namespace) -> int:
    """打印各环境状态。"""
    import sqlite3

    print("=" * 62)
    print("AmzPilot 选品库 —— 环境状态")
    print("=" * 62)
    current = os.environ.get("AMZ_SCOUT_ENV", "dev")
    print(f"当前环境（AMZ_SCOUT_ENV）：{current}\n")

    for env in ("dev", "test", "prod"):
        data_dir = _env_data_dir(env)
        log_dir = _env_log_dir(env)
        db = data_dir / "amzpilot.db"
        marker = " ← 当前" if env == current else ""

        print(f"[{env}]{marker}")
        print(f"  数据目录: {data_dir}")
        print(f"  日志目录: {log_dir}")

        if db.exists():
            try:
                conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
                counts = {}
                for table in ("products", "snapshots", "runs", "selections", "users"):
                    try:
                        counts[table] = conn.execute(
                            f"SELECT COUNT(*) FROM {table}"
                        ).fetchone()[0]
                    except sqlite3.Error:
                        counts[table] = "-"
                conn.close()
                print(f"  数据库: {db.name}")
                print(
                    "  数据量: "
                    + "  ".join(f"{k}={v}" for k, v in counts.items())
                )
            except sqlite3.Error as exc:
                print(f"  数据库读取失败: {exc}")
        else:
            print("  数据库: 尚未创建")

        cfg = data_dir / "config.json"
        if cfg.exists():
            print(f"  配置文件: 存在 ({cfg.stat().st_size} 字节)")
        print()

    return 0


def cmd_use(args: argparse.Namespace) -> int:
    """切换默认环境（写入 .env 文件供 IDE / 脚本读取）。"""
    env_file = BASE_DIR / ".env"
    lines = []
    if env_file.exists():
        lines = [
            line
            for line in env_file.read_text(encoding="utf-8").splitlines()
            if not line.startswith("AMZ_SCOUT_ENV=")
        ]
    lines.append(f"AMZ_SCOUT_ENV={args.env}")
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已设置默认环境为 {args.env}（写入 {env_file.name}）")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    """清空指定环境的数据（破坏性操作，需确认）。"""
    env = args.env
    if env == "prod":
        print("拒绝清空 prod 环境（生产数据请手工处理）")
        return 1

    data_dir = _env_data_dir(env)
    log_dir = _env_log_dir(env)

    if not args.yes:
        answer = input(f"确认清空 {env} 环境数据？{data_dir} 将被删除 [y/N]: ")
        if answer.strip().lower() not in ("y", "yes"):
            print("已取消")
            return 1

    for path in (data_dir, log_dir):
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
            print(f"已删除 {path}")
    print(f"{env} 环境已重置")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """在指定环境运行一条命令。"""
    env = dict(os.environ)
    env["AMZ_SCOUT_ENV"] = args.env
    env["PYTHONPATH"] = str(BASE_DIR)
    result = subprocess.run(args.command, cwd=str(BASE_DIR), env=env)
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="AmzPilot 选品库 环境管理")
    sub = parser.add_subparsers(dest="command", required=True)

    p_info = sub.add_parser("info", help="查看各环境状态")
    p_info.set_defaults(func=cmd_info)

    p_use = sub.add_parser("use", help="切换默认环境")
    p_use.add_argument("env", choices=["dev", "test", "prod"])
    p_use.set_defaults(func=cmd_use)

    p_reset = sub.add_parser("reset", help="清空环境数据")
    p_reset.add_argument("env", choices=["dev", "test", "prod"])
    p_reset.add_argument("--yes", action="store_true", help="跳过确认")
    p_reset.set_defaults(func=cmd_reset)

    p_run = sub.add_parser("run", help="在指定环境运行命令")
    p_run.add_argument("env", choices=["dev", "test", "prod"])
    p_run.add_argument("command", nargs=argparse.REMAINDER)
    p_run.set_defaults(func=cmd_run)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
