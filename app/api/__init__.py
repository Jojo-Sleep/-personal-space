"""接口层：统一 `{code, data, message}` 响应与 JSON 错误，供岛屿脚本调用。

`/api/*` 的 401 由前端跳 `/login`；所有路由只做参数读取 + 调服务层。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.deps import current_user
from app.models.user import User

router = APIRouter(prefix="/api")


def json_ok(data: Any = None, message: str = "", status_code: int = 200) -> JSONResponse:
    """成功响应。"""
    return JSONResponse(
        status_code=status_code,
        content={"code": "OK", "data": data, "message": message},
    )


def json_err(code: str, message: str, status_code: int = 400, data: Any = None) -> JSONResponse:
    """失败响应（code 为机器码，message 直接展示）。"""
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "data": data, "message": message},
    )


async def api_user(user: User | None = Depends(current_user)) -> User:
    """接口层的登录校验：未登录返回 401（不是 307 跳转）。"""
    if user is None:
        raise ApiUnauthorized()
    return user


class ApiUnauthorized(Exception):
    """内部异常，由本模块的处理器转成 401 JSON。"""


async def _unauthorized_handler(_request, _exc: ApiUnauthorized) -> JSONResponse:
    """401：前端据 code 跳登录页。"""
    return json_err("UNAUTHORIZED", "登录已失效，请重新登录", 401)


# 延迟导入避免循环依赖（misc 需要 json_ok / api_user）
from app.api import admin as admin_api  # noqa: E402
from app.api import file as file_api  # noqa: E402
from app.api import note as note_api  # noqa: E402
from app.api import space as space_api  # noqa: E402
from app.api import misc  # noqa: E402

router.include_router(misc.router)
router.include_router(file_api.router)
router.include_router(note_api.router)
router.include_router(space_api.router)
router.include_router(admin_api.router)

__all__ = ["router", "json_ok", "json_err", "api_user", "ApiUnauthorized"]
