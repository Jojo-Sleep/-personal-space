"""会话与外壳接口：`/api/bootstrap`、`/api/auth/login`、`/api/auth/logout`。

设计依据：docs/04-VUE-MIGRATION.md §2.3（P0 会话与外壳）。
`bootstrap` 一次调用喂饱整个外壳（用户 / 后台身份 / 主题 / 品牌 / 导航 / 配额），
避免每个页面再各拉 4 个请求。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.config import settings
from app.db import seed_content as seedtext
from app.deps import current_user, get_db, resolve_theme
from app.models.admin import AdminUser
from app.models.user import User
from app.security import clear_cookie, set_cookie, sign_token, unsign_token
from app.services import admin as adminsvc
from app.services import audit as auditsvc
from app.services import auth as authsvc
from app.services import permission as permsvc
from app.services import quota as quotasvc
from app.services import review as reviewsvc
from app.services import stats

from app.api import api_user, json_err, json_ok, quota_payload  # noqa: E402

router = APIRouter()

# 防开放重定向：只允许站内相对路径（从 web/auth.py 的 `_safe_next` 逐行搬来）
SAFE_PREFIX = "/"
DISALLOWED_PREFIXES = ("//", "/\\")


def safe_next(value: str | None) -> str:
    """只允许站内相对路径，防开放重定向。"""
    target = (value or "").strip()
    if not target.startswith(SAFE_PREFIX):
        return ""
    if target.startswith(DISALLOWED_PREFIXES):
        return ""
    if target.startswith("/login"):
        return ""
    return target


async def _payload(request: Request) -> dict[str, Any]:
    """容错读取 JSON 体（空体 / 非 JSON 一律当空字典）。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - 空体/非 JSON 都按空处理
        return {}
    return body if isinstance(body, dict) else {}


def user_payload(user: User | None) -> dict[str, Any] | None:
    """前台身份（不含任何敏感字段）。"""
    if user is None:
        return None
    return {
        "id": user.id,
        "display_name": user.display_name,
        "email": user.email,
        "avatar_color": user.avatar_color,
        "theme": user.theme,
    }


async def admin_payload(db: AsyncSession, user: User | None) -> dict[str, Any] | None:
    """后台身份 + 派生能力（与 `web/admin.py:admin_ctx` 的派生字段一一对应）。"""
    if user is None:
        return None
    result = await db.execute(select(AdminUser).where(AdminUser.user_id == user.id))
    admin = result.scalar_one_or_none()
    if admin is None:
        return None
    caps = permsvc.admin_caps(admin)
    return {
        "role": admin.role,
        "role_label": permsvc.ADMIN_ROLE_LABELS.get(admin.role, admin.role),
        "caps": sorted(caps),
        "can_write": permsvc.can_write(caps),
        "can_settings": "settings:view" in caps,
        "can_export": "audit:export" in caps,
        "nav_review_count": await reviewsvc.pending_count(db),
        "pending_mail": await auditsvc.pending_outbox_count(db),
    }


def brand_payload() -> dict[str, Any]:
    """品牌常量 + 演示标注（登录页文案与页脚共用）。"""
    return {
        "app_name": settings.APP_NAME,
        "app_name_login": settings.APP_NAME_LOGIN,
        "app_name_admin": settings.APP_NAME_ADMIN,
        "app_tagline": settings.APP_TAGLINE,
        "icp_text": settings.ICP_TEXT,
        "version": __version__,
        "demo_badge": "演示数据",
        "demo_mode": bool(settings.DEMO_MODE),
        "demo_anchor": settings.demo_now.strftime("%Y-%m-%d %H:%M"),
        "upload_max_mb": int(settings.UPLOAD_MAX_MB),
        "demo_password": seedtext.DEMO_PASSWORD,
    }


@router.get("/bootstrap")
async def bootstrap(
    request: Request,
    user: User | None = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    """外壳一次性上下文：匿名也返回 200（`authenticated:false`）。"""
    spaces = await stats.spaces_of_user(db, user.id) if user else []
    quota_view = await quotasvc.account(db, "user", user.id) if user else quotasvc.QuotaView()
    return json_ok(
        {
            "authenticated": user is not None,
            "user": user_payload(user),
            "admin": await admin_payload(db, user),
            "theme": resolve_theme(request, user),
            "brand": brand_payload(),
            "nav": {
                "spaces": [
                    {"id": space.id, "name": space.name, "member_count": int(space.member_count or 0)}
                    for space in spaces
                ],
                "quota": quota_payload(quota_view),
            },
        }
    )


@router.post("/auth/login")
async def login(request: Request, db: AsyncSession = Depends(get_db)):
    """登录：成功写会话 Cookie；**密码错返回 HTTP 200 + `ok:false`**（不是 401）。

    401 留给「会话失效」，否则前端拦截器会把"密码错"当成"被踢下线"再跳一次登录页。
    达到失败上限时返回 429 `RATE_LIMITED`（带 `lock_seconds` 供按钮倒计时）。
    """
    body = await _payload(request)
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    remember = bool(body.get("remember"))
    next_url = safe_next(str(body.get("next") or ""))

    if not username or not password:
        return json_err("VALIDATION_ERROR", "请填写用户名与密码", 422)

    result = await authsvc.authenticate(
        db, username=username, password=password, request=request, remember=remember
    )

    if not result.ok:
        failed = {
            "ok": False,
            "next": next_url,
            "user": None,
            "admin": None,
            # 前端 http.js 解包后只拿得到 `data`，信封顶层 message 会被丢掉；
            # 这里冗余一份**错误原因**：非 INVALID 的错误（如账号禁用）才不会被
            # 前端兜底成笼统的「用户名或密码不正确」。次数刻意不塞进来 —— 由
            # `remaining` 单独给，登录页自己渲染「还可尝试 N 次」，避免两行重复。
            "message": result.error or result.message,
            "remaining": int(result.remaining),
            "requires_captcha": bool(result.requires_captcha),
            "lock_seconds": authsvc.LOCK_SECONDS if result.requires_captcha else 0,
        }
        if result.requires_captcha:
            return json_err("RATE_LIMITED", result.message, 429, failed)
        return json_ok(failed, result.message)

    user = result.user
    admin = await admin_payload(db, user)
    target = next_url or ("/admin" if admin else "/space")
    data = {
        "ok": True,
        "next": target,
        "user": user_payload(user),
        "admin": admin,
        "remaining": int(result.remaining),
        "requires_captcha": False,
        "lock_seconds": 0,
    }
    response = json_ok(data)
    if result.sid:
        set_cookie(
            response,
            settings.SESSION_COOKIE,
            sign_token(result.sid),
            max_age=authsvc.session_max_age(remember),
            http_only=True,
        )
    return response


@router.post("/auth/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    """登出：撤销会话 + 清 Cookie，幂等（无会话也返回 200）。"""
    token = request.cookies.get(settings.SESSION_COOKIE)
    if token:
        sid = unsign_token(token)
        if sid:
            await authsvc.logout(db, sid)
    response = json_ok({"ok": True})
    clear_cookie(response, settings.SESSION_COOKIE)
    return response


def me_payload(user: User) -> dict[str, Any]:
    """个人资料（比 `user_payload` 多几个"可编辑性"标记）。"""
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "avatar_color": user.avatar_color,
        "theme": user.theme,
        "group_name": user.group_name or "",
        # 只读字段的说明，前端据此渲染"为什么不能改"
        "editable": {
            "username": True,
            "avatar_color": True,
            "theme": True,
            "display_name": False,
            "email": False,
            "group_name": False,
        },
    }


@router.get("/me")
async def get_me(user: User = Depends(api_user)):
    """当前账号的个人资料 + 可选头像色。"""
    return json_ok(
        {"user": me_payload(user), "avatar_colors": list(seedtext.AVATAR_COLORS)}
    )


@router.patch("/me")
async def update_me(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """更新个人资料（字段白名单：用户名 / 头像色 / 主题）。

    用户名是唯一的身份字段，允许本人修改；权限记录用 `user.id` 做 subject，
    改名不会影响历史授权。展示名不再单独维护，改名时与用户名保持一致。
    """
    body = await _payload(request)

    if "username" in body:
        name = str(body.get("username") or "").strip()
        if not adminsvc.USERNAME_PATTERN.match(name):
            return json_err("VALIDATION_ERROR", adminsvc.USERNAME_HINT, 422)
        taken = await db.execute(
            select(User.id).where(
                func.lower(User.username) == name.lower(), User.id != user.id
            )
        )
        if taken.scalar_one_or_none() is not None:
            return json_err("USERNAME_TAKEN", f"用户名「{name}」已被占用", 409)
        user.username = name
        user.display_name = name

    if "avatar_color" in body:
        color = str(body.get("avatar_color") or "").strip().upper()
        if color not in {item.upper() for item in seedtext.AVATAR_COLORS}:
            return json_err("VALIDATION_ERROR", "头像色不在可选范围内", 422)
        user.avatar_color = color

    if "theme" in body:
        theme = str(body.get("theme") or "").strip().lower()
        if theme not in ("light", "dark"):
            return json_err("VALIDATION_ERROR", "主题取值不合法", 422)
        user.theme = theme

    await db.commit()
    return json_ok({"user": me_payload(user)})


__all__ = [
    "router",
    "safe_next",
    "user_payload",
    "admin_payload",
    "brand_payload",
    "me_payload",
]
