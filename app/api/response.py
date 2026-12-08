"""统一 REST 响应包装、错误模型与分页契约。

- ``Response[T]`` 泛型响应体：``{success, message, data}``
- 标准错误响应模型（400/401/403/404/409/422/500）
- 集合类接口统一带 ``X-Total-Count`` 头（对应 MP 的 COLLECTION_TOTAL_HEADER）

MP 的关键点：
    仅允许业务数据类型随接口变化 —— 成功/消息/数据三个字段恒定，
    前端才能用同一套解析逻辑消费所有接口。
"""

from __future__ import annotations

from typing import Any, Dict, Generic, List, Optional, TypeVar

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

DataT = TypeVar("DataT")

COLLECTION_TOTAL_HEADER = "X-Total-Count"


class Response(BaseModel, Generic[DataT]):
    """统一接口响应结构。

    仅业务数据类型随接口变化；``success`` / ``message`` / ``data``
    三个字段恒定，前端可用同一套逻辑解析所有接口。
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"required": ["success", "message", "data"]},
    )

    success: bool = Field(description="状态")
    message: str = Field(default="", description="消息文本")
    data: Optional[DataT] = Field(default=None, description="数据")


class ValidationIssue(BaseModel):
    """请求参数校验失败的单项错误。"""

    location: List[str] = Field(default_factory=list, description="参数位置")
    message: str = Field(default="", description="错误说明")
    error_type: str = Field(default="", description="错误类型")


# 标准错误响应声明（用于 OpenAPI 文档）
ERROR_RESPONSES: Dict[int | str, Dict[str, Any]] = {
    400: {"model": Response[None], "description": "请求错误"},
    404: {"model": Response[None], "description": "资源不存在"},
    409: {"model": Response[None], "description": "资源冲突"},
    422: {"model": Response[List[ValidationIssue]], "description": "请求参数校验失败"},
    500: {"model": Response[None], "description": "服务器内部错误"},
}


def ok(data: Any = None, message: str = "") -> Dict[str, Any]:
    """构造成功响应。"""
    return {"success": True, "message": message, "data": data}


def fail(message: str, code: int = 400, data: Any = None) -> Dict[str, Any]:
    """构造失败响应（配合状态码使用）。"""
    return {"success": False, "message": message, "data": data}


def install_exception_handlers(app: FastAPI) -> None:
    """注册统一异常处理器。

    所有异常都转成 ``Response`` 结构，前端不必为不同错误形态写不同解析。
    """

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception(request: Request, exc: StarletteHTTPException):
        message = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return JSONResponse(
            status_code=exc.status_code,
            content=fail(message, exc.status_code),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        issues = [
            ValidationIssue(
                location=[str(x) for x in err.get("loc", [])],
                message=str(err.get("msg", "")),
                error_type=str(err.get("type", "")),
            )
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "success": False,
                "message": "请求参数校验失败",
                "data": [i.model_dump() for i in issues],
            },
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        # 内部异常不把细节暴露给客户端，但要在日志里留痕
        import logging

        logging.getLogger("amz_scout").exception("未处理异常: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=fail("服务器内部错误", 500),
        )
