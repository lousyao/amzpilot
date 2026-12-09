"""认证与用户管理端点。

本层只做 HTTP 编排：解析请求 → 调用服务层 → 组织响应。
业务规则全部在 ``app/services/user_service.py``。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response

from app.api.response import Response as ApiResponse, ResponseAPIRouter
from pydantic import BaseModel, Field

from app.api.dependencies import TOKEN_COOKIE, get_current_user, get_current_superuser
from app.core.auth import TOKEN_TTL, create_token, ensure_default_user
from app.services.user_service import user_service

router = ResponseAPIRouter()


class LoginRequest(BaseModel):
    """登录请求。"""

    name: str = Field(..., description="用户名")
    password: str = Field(..., description="密码")


class ChangePasswordRequest(BaseModel):
    """修改密码请求。"""

    old_password: str = Field(..., description="原密码")
    new_password: str = Field(..., description="新密码")


class UserCreateRequest(BaseModel):
    """创建用户请求。"""

    name: str = Field(..., description="用户名")
    password: str = Field(..., description="密码")
    email: Optional[str] = Field(None, description="邮箱")
    is_superuser: bool = Field(False, description="是否管理员")


class UserUpdateRequest(BaseModel):
    """更新用户请求。"""

    email: Optional[str] = None
    is_active: Optional[bool] = None
    is_superuser: Optional[bool] = None
    avatar: Optional[str] = None
    permissions: Optional[Dict[str, Any]] = None
    settings: Optional[Dict[str, Any]] = None


class SelfProfileRequest(BaseModel):
    """当前用户可修改的资料（不能提权）。"""

    email: Optional[str] = None
    avatar: Optional[str] = None
    settings: Optional[Dict[str, Any]] = None


class ResetPasswordRequest(BaseModel):
    """管理员重置密码。"""

    password: str = Field(..., description="新密码")


# ---------------------------------------------------------------- 登录

@router.post("/auth/login")
def login(payload: LoginRequest, response: Response) -> ApiResponse:
    """登录，成功后下发会话令牌（Cookie + 返回体各一份）。"""
    user = user_service.authenticate(payload.name, payload.password)
    if user is None:
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    token = create_token(user.name)
    response.set_cookie(
        TOKEN_COOKIE,
        token,
        max_age=TOKEN_TTL,
        httponly=True,
        samesite="lax",
        path="/",
    )
    user_service.record_login(user.name)

    return ApiResponse(success=True, message="登录成功", data={
            "token": token,
            "name": user.name,
            "is_superuser": user.is_superuser,
            "is_default_password": user.is_default_password,
        },)
@router.post("/auth/logout")
def logout(response: Response) -> ApiResponse:
    """登出（清除 Cookie）。"""
    response.delete_cookie(TOKEN_COOKIE, path="/")
    return ApiResponse(success=True, message="已退出登录")
@router.get("/auth/me")
def me(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """当前登录用户信息。"""
    snapshot = user_service.get_by_name(user["name"])
    return snapshot.to_dict() if snapshot else {}


@router.put("/auth/me")
def update_me(
    payload: SelfProfileRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """更新当前用户资料（仅邮箱/头像/偏好，不含权限）。"""
    result = user_service.update(
        user["name"], **payload.model_dump(exclude_none=True)
    )
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return result["data"].to_dict()
@router.post("/auth/password")
def update_password(
    payload: ChangePasswordRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> ApiResponse[Dict[str, Any]]:
    """修改当前用户密码。"""
    result = user_service.change_password(
        user["name"], payload.old_password, payload.new_password
    )
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return ApiResponse(success=True, message=result["message"])
@router.get("/auth/setup")
def setup_info() -> Dict[str, Any]:
    """首次启动的默认账号提示（未改密前显示）。"""
    result = ensure_default_user()
    snapshot = user_service.get_by_name(result["name"])
    return {
            "name": result["name"],
            "created": result["created"],
            "is_default_password": snapshot.is_default_password if snapshot else False,
        }
# ---------------------------------------------------------------- 用户管理

@router.get("/users")
def get_users(
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> List[Dict[str, Any]]:
    """用户列表（仅管理员）。"""
    return [u.to_dict() for u in user_service.list()]
@router.post("/users")
def add_user(
    payload: UserCreateRequest,
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> Dict[str, Any]:
    """创建用户（仅管理员）。"""
    result = user_service.create(
        payload.name, payload.password, payload.email, payload.is_superuser
    )
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return result["data"].to_dict()
@router.put("/users/{name}")
def edit_user(
    name: str,
    payload: UserUpdateRequest,
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> Dict[str, Any]:
    """更新用户资料（仅管理员）。"""
    result = user_service.update(name, **payload.model_dump(exclude_none=True))
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return result["data"].to_dict()
@router.delete("/users/{name}")
def remove_user(
    name: str,
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> ApiResponse[Dict[str, Any]]:
    """删除用户（仅管理员）。"""
    result = user_service.delete(name)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return ApiResponse(success=True, message=result["message"])


@router.post("/users/{name}/password")
def reset_user_password(
    name: str,
    payload: ResetPasswordRequest,
    _: Dict[str, Any] = Depends(get_current_superuser),
) -> ApiResponse[Dict[str, Any]]:
    """管理员重置用户密码（仅管理员）。"""
    result = user_service.reset_password(name, payload.password)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["message"])
    return ApiResponse(success=True, message=result["message"])