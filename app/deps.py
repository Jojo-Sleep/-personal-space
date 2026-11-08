"""依赖注入：数据库会话、当前用户、模板环境与统一页面上下文。

`ctx()` 是模板上下文的唯一入口：品牌常量、主题、flash、viewport 都从这里注入，
页面路由只负责往里塞业务数据。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.config import settings
from app.db.base import app_time
from app.db.session import get_session
from app.models.admin import AdminUser
from app.models.user import User, UserSession
from app.security import unsign_token

TEMPLATES_DIR: Path = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

FORCE_MOBILE_WIDTH = "390"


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


async def require_user(
    request: Request, user: User | None = Depends(current_user)
) -> User:
    """要求登录。

    **页面路由**：未登录 302 跳到 `/login`（带 next 保留原始路径），浏览器最终拿到 GET 登录页。
    **`/api/*` 路由**：绝不 302 —— 抛 401 JSON。原因见 §10 风险 4：`fetch` 会自动跟随 302，
    拿到的是 200 的 HTML，前端 `response.json()` 解析失败，表现为"登录后整站白屏"而网络面板全是 200。
    这层判断是**结构性保险**：即使将来有人误在 API 上挂了本依赖，也不会退化成 302。
    """
    if user is None:
        if request.url.path.startswith("/api/"):
            from app.api import ApiUnauthorized

            raise ApiUnauthorized()
        target = "/login"
        if request.url.path not in ("/", "/login"):
            target = f"/login?next={request.url.path}"
        raise HTTPException(status_code=302, headers={"Location": target})
    return user


async def current_admin(
    request: Request,
    user: User | None = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> AdminUser:
    """解析后台身份：有 `admin_user` 行才放行。

    **页面路由**：未登录 302 `/login`、非后台身份 302 `/space`（不泄露后台结构）。
    **`/api/*` 路由**：401（未登录）/ 403（无后台身份），不跳转 —— 与 `app.api.api_admin` 一致。
    """
    is_api = request.url.path.startswith("/api/")
    if user is None:
        if is_api:
            from app.api import ApiUnauthorized

            raise ApiUnauthorized()
        raise HTTPException(status_code=302, headers={"Location": "/login"})
    result = await db.execute(select(AdminUser).where(AdminUser.user_id == user.id))
    admin = result.scalar_one_or_none()
    if admin is None:
        if is_api:
            from app.api import ApiForbidden

            raise ApiForbidden()
        raise HTTPException(status_code=302, headers={"Location": "/space"})
    return admin


async def media_user(
    request: Request, user: User | None = Depends(current_user)
) -> User:
    """媒体资源（`/thumb/{id}`）的登录校验：**未登录一律 401 JSON**。

    不走 `require_user` 的 302：`<img src="/thumb/7">` 跟随 302 会拿到 HTML 登录页，
    浏览器只显示"破图"，网络面板里是 200，排查时几乎看不到线索；401 至少能在
    控制台/网络面板一眼看出是"没登录"。
    非成员/无权访问仍由 `permission.require_readable_node` 返回 **404**（不泄露存在性）。
    """
    if user is None:
        from app.api import ApiUnauthorized

        raise ApiUnauthorized()
    return user


def is_force_mobile(request: Request) -> bool:
    """`?viewport=390` 强制移动布局。"""
    return request.query_params.get("viewport") == FORCE_MOBILE_WIDTH
def resolve_theme(request: Request, user: User | None = None) -> str:
    """主题优先级：Cookie → 用户偏好 → light（不跟系统主题）。"""
    cookie_value = request.cookies.get(settings.THEME_COOKIE)
    if cookie_value in ("light", "dark"):
        return cookie_value
    if user is not None and user.theme in ("light", "dark"):
        return user.theme
    return "light"


def flash_of(request: Request) -> dict[str, str] | None:
    """从查询参数读取顶部提示条（`?flash=...&kind=warn|ok`）。"""
    message = request.query_params.get("flash")
    if not message:
        return None
    kind = request.query_params.get("kind", "ok")
    return {"message": message, "kind": kind if kind in ("ok", "warn", "error") else "ok"}


def ctx(request: Request, *, user: User | None = None, **extra: Any) -> dict[str, Any]:
    """构造页面上下文：品牌常量 + 主题 + flash + viewport，业务数据由 extra 传入。"""
    force_mobile = is_force_mobile(request)
    base: dict[str, Any] = {
        "request": request,
        "app_name": settings.APP_NAME,
        "app_name_login": settings.APP_NAME_LOGIN,
        "app_name_admin": settings.APP_NAME_ADMIN,
        "app_tagline": settings.APP_TAGLINE,
        "icp_text": settings.ICP_TEXT,
        "theme": resolve_theme(request, user),
        "theme_cookie": settings.THEME_COOKIE,
        "force_mobile": force_mobile,
        "viewport_width": FORCE_MOBILE_WIDTH if force_mobile else None,
        "flash": flash_of(request),
        "current_user": user,
        # 演示版统一标注：页头/页脚用 11px 铅灰展示，避免把种子数字误读为真实运营数据
        "demo_badge": "演示数据",
        "demo_mode": settings.DEMO_MODE,
        "demo_anchor": settings.demo_now.strftime("%Y-%m-%d %H:%M"),
        "upload_max_mb": settings.UPLOAD_MAX_MB,
        "app_version": __version__,
        "path": request.url.path,
    }
    base.update(extra)
    return base


def render(
    request: Request,
    name: str,
    context: dict[str, Any] | None = None,
    status_code: int = 200,
):
    """渲染模板（统一入口，保证 request 一定在上下文里）。"""
    payload: dict[str, Any] = {"request": request}
    payload.update(context or {})
    return templates.TemplateResponse(
        request=request, name=name, context=payload, status_code=status_code
    )


__all__ = [
    "templates",
    "get_db",
    "current_user",
    "current_admin",
    "require_user",
    "media_user",
    "is_force_mobile",
    "resolve_theme",
    "flash_of",
    "ctx",
    "render",
    "TEMPLATES_DIR",
    "FORCE_MOBILE_WIDTH",
]
