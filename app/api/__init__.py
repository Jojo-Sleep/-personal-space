"""接口层：统一 `{code, data, message}` 响应与 JSON 错误，供 SPA 调用。

约定（见 docs/04-VUE-MIGRATION.md §2.1 / §6.4）：
- 成功 → HTTP 200 + `code="OK"`；
- 未登录 → **401** `code="UNAUTHORIZED"`（不是 302，前端据此跳登录页）；
- 已登录但无后台身份 → **403** `code="FORBIDDEN"`（不是 302，前端据此跳 /space）；
- 所有路由只做参数读取 + 调服务层，不写 SQL。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import current_user, get_db
from app.models.admin import AdminUser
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


def quota_payload(view: Any) -> dict[str, Any]:
    """配额视图 → 前端字典（§2.3 `nav.quota` 的字段集合）。

    只在 API 层做 dataclass → dict，**不重新计算任何口径**：展示口径
    （`used` 不含回收站）与容量口径（`occupied` 含回收站）都取自服务层属性。
    """
    return {
        "occupied": int(view.occupied),
        "used": int(view.used),
        "trash": int(view.trash),
        "capacity": int(view.capacity),
        "percent": int(view.percent),
        "occupied_percent": int(view.occupied_percent),
        "level": str(view.level),
        "used_text": str(view.used_text),
        "occupied_text": str(view.occupied_text),
        "occupied_level": str(view.occupied_level),
        "capacity_text": str(view.capacity_text),
        "trash_text": str(view.trash_text),
        "summary": str(view.summary),
        "file_count": int(view.file_count),
        "folder_count": int(view.folder_count),
    }


async def api_user(user: User | None = Depends(current_user)) -> User:
    """接口层的登录校验：未登录返回 401（不是 307 跳转）。"""
    if user is None:
        raise ApiUnauthorized()
    return user


class ApiUnauthorized(Exception):
    """内部异常，由 `main.py` 的处理器转成 401 JSON。"""


class ApiForbidden(Exception):
    """内部异常，由 `main.py` 的处理器转成 403 JSON。"""


async def api_admin(
    user: User = Depends(api_user), db: AsyncSession = Depends(get_db)
) -> AdminUser:
    """接口层后台身份：没有 `admin_user` 行 → 403（不是 302 跳 `/space`）。

    这是**唯一**的后台身份依赖：页面已由 SPA 渲染，后端不再有 302 依赖，
    SPA 据此按 `code` 区分「未登录」(401) 与「无权限」(403)。
    """
    result = await db.execute(select(AdminUser).where(AdminUser.user_id == user.id))
    admin = result.scalar_one_or_none()
    if admin is None:
        raise ApiForbidden()
    return admin


# 延迟导入避免循环依赖（子模块需要 json_ok / api_user / quota_payload）
from app.api import admin as admin_api  # noqa: E402
from app.api import auth as auth_api  # noqa: E402
from app.api import file as file_api  # noqa: E402
from app.api import misc  # noqa: E402
from app.api import note as note_api  # noqa: E402
from app.api import share as share_api  # noqa: E402
from app.api import space as space_api  # noqa: E402

router.include_router(auth_api.router)
router.include_router(misc.router)
router.include_router(file_api.router)
router.include_router(note_api.router)
router.include_router(space_api.router)
router.include_router(admin_api.router)
router.include_router(share_api.router)

__all__ = [
    "router",
    "json_ok",
    "json_err",
    "quota_payload",
    "api_user",
    "api_admin",
    "ApiUnauthorized",
    "ApiForbidden",
]
