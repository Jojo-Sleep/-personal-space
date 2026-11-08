"""依赖注入：数据库会话、当前用户、后台身份、主题解析。

B7 之后不再有模板上下文（`ctx()` / `render()` / `templates` 已随 `app/templates/` 删除），
所以这里的每个依赖要么给 API 用，要么给 `app/web/media.py` 的两条二进制路由用。

B7 之后**没有任何 302 依赖**：页面由 SPA 渲染，后端只在 `/api/*` 上回答 JSON。
- 未登录访问 `/api/*` → 401 JSON（`ApiUnauthorized`）；
- 无后台身份 → 403 JSON（`ApiForbidden`，见 `app.api.api_admin`）；
- 媒体资源（`/thumb/*`）未登录同样 401（见 `media_user`）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import app_time
from app.db.session import get_session
from app.models.admin import AdminUser
from app.models.user import User, UserSession
from app.security import unsign_token


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：一请求一会话（转出 db.session.get_session 便于测试替换）。"""
    async for session in get_session():
        yield session


async def current_user(
    request: Request, db: AsyncSession = Depends(get_db)
) -> User | None:
    """解析登录态：Cookie 里的签名 sid → user_session → user；任一环节失效返回 None。"""
    token = request.cookies.get(settings.SESSION_COOKIE)
    if not token:
        return None
    sid = unsign_token(token)
    if not sid:
        return None
    row = await db.get(UserSession, sid)
    if row is None or row.revoked_at is not None or row.expires_at <= app_time():
        return None
    user = await db.get(User, row.user_id)
    if user is None or user.status != "active":
        return None
    return user


async def media_user(
    request: Request, user: User | None = Depends(current_user)
) -> User:
    """媒体资源（`/thumb/{id}`）的登录校验：**未登录一律 401 JSON**。

    不能返回 302：`<img src="/thumb/7">` 跟随 302 会拿到 HTML 登录页，
    浏览器只显示"破图"，网络面板里是 200，排查时几乎看不到线索。
    非成员/无权访问仍由 `permission.require_readable_node` 返回 **404**（不泄露存在性）。
    """
    if user is None:
        from app.api import ApiUnauthorized

        raise ApiUnauthorized()
    return user


def resolve_theme(request: Request, user: User | None = None) -> str:
    """主题优先级：Cookie → 用户偏好 → light（不跟系统主题）。

    SPA 首屏由 `frontend/index.html` 的内联脚本按同一个 Cookie 预设 `data-theme`，
    `GET /api/bootstrap` 再返回一次权威值，两边结果一致。
    """
    cookie_value = request.cookies.get(settings.THEME_COOKIE)
    if cookie_value in ("light", "dark"):
        return cookie_value
    if user is not None and user.theme in ("light", "dark"):
        return user.theme
    return "light"


__all__ = [
    "get_db",
    "current_user",
    "media_user",
    "resolve_theme",
]
