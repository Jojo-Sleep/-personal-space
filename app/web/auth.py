"""登录 / 登出路由：L1 桌面与 L2 移动共用 `auth/login.html`。

只做参数读取 → 调 `services/auth.py` → 渲染或 302，业务规则全在服务层。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import security
from app.config import settings
from app.db import seed_content as seedtext
from app.deps import ctx, current_user, get_db, render
from app.models.user import User
from app.security import clear_cookie, set_cookie, sign_token, unsign_token
from app.services import auth

router = APIRouter()

SAFE_PREFIX = "/"
DISALLOWED_PREFIXES = ("//", "/\\")


def _safe_next(value: str | None) -> str:
    """只允许站内相对路径，防开放重定向。"""
    target = (value or "").strip()
    if not target.startswith(SAFE_PREFIX):
        return ""
    if target.startswith(DISALLOWED_PREFIXES):
        return ""
    if target.startswith("/login"):
        return ""
    return target


def _login_context(
    request: Request,
    *,
    error: str = "",
    email_value: str = "",
    remaining: int = auth.FAIL_LIMIT,
    requires_captcha: bool = False,
    lock_seconds: int = 0,
    notice: str = "",
    next_url: str = "",
    remember_checked: bool = False,
) -> dict:
    """登录页上下文（错误条、剩余次数、人机验证锁）。"""
    return ctx(
        request,
        page_title="登录",
        error=error,
        email_value=email_value,
        remaining=remaining,
        requires_captcha=requires_captcha,
        lock_seconds=lock_seconds,
        notice=notice,
        next_url=next_url,
        remember_checked=remember_checked,
        demo_password=seedtext.DEMO_PASSWORD,
    )


@router.get("/login", name="login")
async def login_page(
    request: Request,
    user: User | None = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    """已登录直接回首页/后台；未登录渲染表单。"""
    next_url = _safe_next(request.query_params.get("next"))
    if user is not None:
        if next_url:
            return RedirectResponse(url=next_url, status_code=302)
        target = "/admin" if await auth.is_admin(db, user) else "/space"
        return RedirectResponse(url=target, status_code=302)

    notice = ""
    if request.query_params.get("logout"):
        notice = "已安全退出，可以重新登录"
    return render(
        request,
        "auth/login.html",
        _login_context(request, next_url=next_url, notice=notice),
    )


@router.post("/login", name="login_submit")
async def login_submit(request: Request, db: AsyncSession = Depends(get_db)):
    """校验账号密码；失败渲染错误条（不抛异常），成功写会话 Cookie 并 302。"""
    if not security.same_origin(request):
        return render(
            request,
            "auth/login.html",
            _login_context(request, error="请求来源校验失败，请重新提交"),
            status_code=403,
        )

    form = await request.form()
    email = str(form.get("email", "")).strip()
    password = str(form.get("password", ""))
    remember = bool(form.get("remember"))
    next_url = _safe_next(str(form.get("next", "")) or request.query_params.get("next"))

    if not email or not password:
        return render(
            request,
            "auth/login.html",
            _login_context(request, error="请填写邮箱与密码", email_value=email, next_url=next_url),
            status_code=422,
        )

    result = await auth.authenticate(
        db, email=email, password=password, request=request, remember=remember
    )

    if not result.ok:
        return render(
            request,
            "auth/login.html",
            _login_context(
                request,
                error=result.message,
                email_value=email,
                remaining=result.remaining,
                requires_captcha=result.requires_captcha,
                lock_seconds=auth.LOCK_SECONDS if result.requires_captcha else 0,
                next_url=next_url,
                remember_checked=remember,
            ),
            status_code=200,
        )

    target = next_url
    if not target:
        is_admin = await auth.is_admin(db, result.user)
        target = "/admin" if is_admin else "/space"

    response = RedirectResponse(url=target, status_code=303)
    if result.sid:
        set_cookie(
            response,
            settings.SESSION_COOKIE,
            sign_token(result.sid),
            max_age=auth.session_max_age(result.remember),
            http_only=True,
        )
    return response


@router.post("/logout", name="logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    """撤销会话、清 Cookie、回登录页。"""
    token = request.cookies.get(settings.SESSION_COOKIE)
    if token:
        sid = unsign_token(token)
        if sid:
            await auth.logout(db, sid)
    response = RedirectResponse(url="/login?logout=1", status_code=303)
    clear_cookie(response, settings.SESSION_COOKIE)
    return response


__all__ = ["router"]
