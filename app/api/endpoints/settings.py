"""筛选规则与系统参数端点。"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Response

from app.api.response import Response as ApiResponse, ResponseAPIRouter

from app.core.config import config
from app.schemas import RulesOut, RulesUpdate, SystemConfigOut, SystemConfigUpdate

router = ResponseAPIRouter()


# ---------------------------------------------------------------- 规则

@router.get("/rules", response_model=RulesOut)
def get_rules() -> RulesOut:
    """读取当前筛选与权重规则。"""
    return RulesOut(**(config.get("rules", default={}) or {}))


@router.put("/rules")
def update_rules(payload: RulesUpdate) -> ApiResponse:
    """更新规则配置（局部更新，未传字段保持不变）。"""
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    if patch:
        current = config.get("rules", default={}) or {}
        patch["version"] = int(current.get("version", 1)) + 1
    merged = config.update(patch, section="rules")
    return ApiResponse(success=True, message="规则已保存", data=merged)
# ---------------------------------------------------------------- 系统参数

@router.get("/system", response_model=SystemConfigOut)
def get_system_config() -> SystemConfigOut:
    """读取系统参数（附带当前实际生效的代理）。"""
    out = SystemConfigOut(**(config.get("system", default={}) or {}))
    try:
        from app.core.proxy import current_proxy

        out.proxy_active = current_proxy() or ""
    except Exception:  # noqa: BLE001
        out.proxy_active = ""
    return out


@router.put("/system")
def update_system_config(payload: SystemConfigUpdate) -> ApiResponse:
    """更新系统参数。"""
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    merged = config.update(patch, section="system")

    # 代理改动立即生效（保存即生效，无需重启）：
    # 重写环境变量 + git 全局配置
    if any(k in patch for k in ("proxy_type", "proxy_host", "proxy_port")):
        try:
            from app.core.proxy import setup_from_config

            proxy = setup_from_config()
            merged["proxy_active"] = proxy or ""
        except Exception as exc:
            merged["proxy_error"] = str(exc)

    return ApiResponse(success=True, message="系统参数已保存", data=merged)