#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""同步各环境的 admin 密码为当前配置值。

改默认密码后跑一次，把 dev/test/prod 三个环境的用户密码统一。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))


def sync(env: str) -> None:
    os.environ["AMZ_SCOUT_ENV"] = env

    # 清掉已导入的模块，确保 config 按新环境重新解析路径
    for name in [m for m in list(sys.modules) if m.startswith("app.")]:
        del sys.modules[name]

    from app.core.auth import get_password_hash, DEFAULT_USERNAME, resolve_initial_password
    from app.core.database import init_db, session_scope
    from app.models import User

    init_db()
    password = resolve_initial_password()
    with session_scope() as session:
        user = session.query(User).filter_by(name=DEFAULT_USERNAME).first()
        if user is None:
            user = User(
                name=DEFAULT_USERNAME,
                is_active=True,
                is_superuser=True,
                is_default_password=True,
                permissions={"admin": True, "manage": True},
            )
            session.add(user)
        user.hashed_password = get_password_hash(password)
        user.is_default_password = True
    print(f"{env:5s} → admin / {password}")


if __name__ == "__main__":
    for e in ("dev", "test", "prod"):
        try:
            sync(e)
        except Exception as exc:
            print(f"{e:5s} 跳过：{exc}")
