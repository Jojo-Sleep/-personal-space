"""会话与外壳接口：`/api/bootstrap`、`/api/auth/login`、`/api/auth/register`、`/api/auth/logout`。

设计依据：docs/04-VUE-MIGRATION.md §2.3（P0 会话与外壳）。
`bootstrap` 一次调用喂饱整个外壳（用户 / 后台身份 / 主题 / 品牌 / 导航 / 配额），
避免每个页面再各拉 4 个请求。
"""

from __future__ import annotations

import re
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
    email = str(body.get("email", "")).strip()
    password = str(body.get("password", ""))
    remember = bool(body.get("remember"))
    next_url = safe_next(str(body.get("next") or ""))

    if not email or not password:
        return json_err("VALIDATION_ERROR", "请填写邮箱与密码", 422)

    result = await authsvc.authenticate(
        db, email=email, password=password, request=request, remember=remember
    )

    if not result.ok:
        failed = {
            "ok": False,
            "next": next_url,
            "user": None,
            "admin": None,
            # 前端 http.js 解包后只拿得到 `data`，信封顶层 message 会被丢掉；
            # 这里冗余一份**错误原因**：非 INVALID 的错误（如账号禁用）才不会被
            # 前端兜底成笼统的「邮箱或密码不正确」。次数刻意不塞进来 —— 由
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


def _username_from_email(email: str) -> str:
    """由邮箱本地部分造一个合法登录名（3–32 位字母/数字/下划线）。

    邮箱的 `.` `-` `+` 在用户名规则里非法，统一折成 `_`；太短的补 `user`，
    太长的截断。真正的唯一性由 `_unique_username` 再查一次库。
    """
    local = (email.split("@", 1)[0] or "").lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", local).strip("_")
    if len(cleaned) < 3:
        cleaned = f"{cleaned}user" if cleaned else "user"
    return cleaned[:32]


async def _unique_username(db: AsyncSession, email: str) -> str:
    """撞名时追加 `_2` / `_3`…（后缀计入 32 位上限）。"""
    base = _username_from_email(email)
    for index in range(1, 51):
        candidate = base if index == 1 else f"{base[:29]}_{index}"
        hit = await db.execute(
            select(User.id).where(func.lower(User.username) == candidate.lower())
        )
        if hit.scalar_one_or_none() is None:
            return candidate
    raise RuntimeError("无法为注册账号分配唯一用户名")


@router.post("/auth/register")
async def register(request: Request, db: AsyncSession = Depends(get_db)):
    """邮箱 + 密码直接开通账号，**不发送/校验任何验证码**，注册完自动登录。

    复用 `adminsvc.create_user`（邮箱格式、密码长度、唯一性、argon2id 哈希、
    配额账本一行全在里面），再用 `authsvc.authenticate` 建会话写 Cookie。
    `create_user(commit=False)` + `authenticate` 内部的 commit 保证「账号 +
    账本 + 会话」在同一事务里落库，不会出现「账号建好了却没登录」。

    返回体与 `/api/auth/login` 同构，前端可以共用一套跳转逻辑。
    """
    body = await _payload(request)
    email = str(body.get("email", "")).strip()
    password = str(body.get("password", ""))
    display_name = str(body.get("display_name", "")).strip()
    next_url = safe_next(str(body.get("next") or ""))

    if not email or not password:
        return json_err("VALIDATION_ERROR", "请填写邮箱与密码", 422)

    username = await _unique_username(db, email)
    await adminsvc.create_user(
        db,
        username=username,
        email=email,
        display_name=display_name or username,
        password=password,
        commit=False,
    )

    result = await authsvc.authenticate(
        db, email=email, password=password, request=request, remember=False
    )
    if not result.ok or result.user is None:
        return json_err("INTERNAL_ERROR", "账号已开通，自动登录未完成，请直接用邮箱密码登录", 500)

    user = result.user
    admin = await admin_payload(db, user)
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="USER_REGISTERED",
        target_type="user",
        target_id=user.id,
        title=f"新用户注册 {user.email}",
    )

    data = {
        "ok": True,
        "next": next_url or ("/admin" if admin else "/space"),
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
            max_age=authsvc.session_max_age(False),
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
            "display_name": True,
            "avatar_color": True,
            "theme": True,
            "email": False,
            "username": False,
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
    """更新个人资料（字段白名单：显示名 / 头像色 / 主题）。

    邮箱与用户名**刻意不可改**：邮箱变更需要重新验证归属；
    用户名是 ACL 的 `subject_key`，改了会让历史权限记录对不上。
    """
    body = await _payload(request)

    if "display_name" in body:
        name = str(body.get("display_name") or "").strip()
        if not 1 <= len(name) <= 32:
            return json_err("VALIDATION_ERROR", "显示名需为 1–32 个字符", 422)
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
