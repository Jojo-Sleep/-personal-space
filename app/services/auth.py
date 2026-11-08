"""认证服务：登录/登出、失败计数与渐进延迟、会话生命周期、踢下线。

设计要点（架构 §1.4 / §7.1）：
- 会话 **不存内存**：签名 Cookie 携带 `sid`，`sid` 落 `user_session` 表，
  因此支持"记住 30 天"与"踢下线"。
- 失败计数权威来源是 `login_log` 表（近 15 分钟窗口），进程内 TTL 缓存只做加速。
- 登录失败不抛异常，返回 `LoginResult` 由页面渲染错误条。
- 所有时间走 `app_time()`，与签发/过期判定使用同一演示时钟。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import app_time
from app.models.admin import AdminUser
from app.models.ops import Outbox
from app.models.user import LoginLog, User, UserSession
from app.security import new_session_id, verify_password

FAIL_WINDOW_MINUTES = 15
FAIL_LIMIT = 5
LOCK_SECONDS = 3

ERROR_INVALID = "邮箱或密码不正确"
ERROR_DISABLED = "该账号已被禁用，请联系管理员"
ERROR_CAPTCHA = "请完成人机验证后重试"


@dataclass(slots=True)
class LoginResult:
    """登录结果（页面据此渲染错误条与剩余次数）。"""

    ok: bool = False
    remaining: int = FAIL_LIMIT
    user: User | None = None
    sid: str | None = None
    remember: bool = False
    delayed_ms: int = 0
    error: str = ""
    requires_captcha: bool = False

    @property
    def message(self) -> str:
        """错误条的完整文案。"""
        if self.ok or not self.error:
            return ""
        if self.requires_captcha:
            return ERROR_CAPTCHA
        if self.error == ERROR_INVALID:
            return f"{ERROR_INVALID}，还可尝试 {self.remaining} 次"
        return self.error


def progressive_delay_ms(failures: int) -> int:
    """渐进延迟：第 1–2 次立即，第 3 次 +1s，第 4 次 +2s，第 5 次转人机验证。"""
    if failures <= 2:
        return 0
    return min(1000 * (failures - 2), 2000)


async def failure_count(
    db: AsyncSession, email: str, window_minutes: int = FAIL_WINDOW_MINUTES
) -> int:
    """近 N 分钟内该输入邮箱的失败次数（权威口径）。"""
    since = app_time() - timedelta(minutes=window_minutes)
    total = await db.execute(
        select(func.count())
        .select_from(LoginLog)
        .where(
            LoginLog.email_input == email,
            LoginLog.success.is_(False),
            LoginLog.created_at >= since,
        )
    )
    return int(total.scalar_one() or 0)


async def _find_user(db: AsyncSession, identifier: str) -> User | None:
    """邮箱或用户名查账号（都做小写化）。"""
    key = (identifier or "").strip()
    if not key:
        return None
    lowered = key.lower()
    result = await db.execute(
        select(User).where(
            (func.lower(User.email) == lowered) | (func.lower(User.username) == lowered)
        )
    )
    return result.scalar_one_or_none()


async def is_admin(db: AsyncSession, user: User | None) -> bool:
    """是否拥有后台身份。"""
    if user is None:
        return False
    result = await db.execute(select(AdminUser.id).where(AdminUser.user_id == user.id))
    return result.scalar_one_or_none() is not None


def _client_meta(request) -> tuple[str, str]:
    """取客户端 IP 与 UA（容错处理，测试可能无 client）。"""
    client = getattr(request, "client", None)
    ip = getattr(client, "host", "") or ""
    user_agent = request.headers.get("user-agent", "") if request is not None else ""
    return ip[:45], user_agent[:255]


async def authenticate(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    request=None,
    remember: bool = False,
) -> LoginResult:
    """校验账号密码并建立会话。

    Args:
        email: 邮箱或用户名（登录框允许两者）。
        password: 明文密码。
        remember: 记住这台设备 30 天。
    """
    identifier = (email or "").strip()
    fails = await failure_count(db, identifier)

    if fails >= FAIL_LIMIT:
        return LoginResult(
            ok=False,
            remaining=0,
            delayed_ms=LOCK_SECONDS * 1000,
            error=ERROR_CAPTCHA,
            requires_captcha=True,
        )

    delay = progressive_delay_ms(fails)
    if delay:
        await asyncio.sleep(delay / 1000)

    user = await _find_user(db, identifier)
    password_ok = bool(user) and verify_password(password, user.password_hash)
    ip, user_agent = _client_meta(request)

    # ---- 失败：写 login_log 后返回剩余次数 ----
    if not password_ok:
        db.add(
            LoginLog(
                user_id=user.id if user else None,
                email_input=identifier[:160],
                success=False,
                ip=ip,
                user_agent=user_agent,
                created_at=app_time(),
            )
        )
        await db.commit()
        remaining = max(0, FAIL_LIMIT - (fails + 1))
        return LoginResult(
            ok=False,
            remaining=remaining,
            delayed_ms=delay,
            error=ERROR_INVALID,
            requires_captcha=remaining == 0,
        )

    # ---- 账号被禁用 ----
    if user is None or user.status != "active":
        db.add(
            LoginLog(
                user_id=user.id if user else None,
                email_input=identifier[:160],
                success=False,
                ip=ip,
                user_agent=user_agent,
                created_at=app_time(),
            )
        )
        await db.commit()
        return LoginResult(ok=False, remaining=FAIL_LIMIT, error=ERROR_DISABLED)

    # ---- 成功：写日志、更新最后登录、建会话 ----
    db.add(
        LoginLog(
            user_id=user.id,
            email_input=identifier[:160],
            success=True,
            ip=ip,
            user_agent=user_agent,
            created_at=app_time(),
        )
    )
    previous_login = user.last_login_at
    user.last_login_at = app_time()

    days = settings.SESSION_REMEMBER_DAYS if remember else settings.SESSION_MAX_AGE_DAYS
    sid = new_session_id()
    db.add(
        UserSession(
            id=sid,
            user_id=user.id,
            remember=remember,
            expires_at=app_time() + timedelta(days=days),
            revoked_at=None,
            ip=ip,
            user_agent=user_agent,
            created_at=app_time(),
        )
    )

    # 新设备登录通知：距上次登录超过 7 天或首次登录才写入发件箱
    is_new_device = previous_login is None or (app_time() - previous_login) > timedelta(days=7)
    if is_new_device:
        db.add(
            Outbox(
                channel="email",
                to_addr=user.email,
                subject="新设备登录通知",
                body="你的账号在一台新设备上登录，若非本人操作请立即修改密码。",
                status="queued",
                created_at=app_time(),
            )
        )

    await db.commit()
    return LoginResult(ok=True, remaining=FAIL_LIMIT, user=user, sid=sid, remember=remember)


async def resolve_session(db: AsyncSession, sid: str) -> UserSession | None:
    """按 sid 取会话（不判有效性）。"""
    if not sid:
        return None
    return await db.get(UserSession, sid)


async def logout(db: AsyncSession, sid: str) -> bool:
    """撤销当前会话（幂等）。"""
    row = await resolve_session(db, sid)
    if row is None:
        return False
    if row.revoked_at is None:
        row.revoked_at = app_time()
        await db.commit()
    return True


async def kick_user(db: AsyncSession, user_id: int) -> int:
    """踢下线：撤销该用户全部未撤销会话，返回撤销条数。"""
    result = await db.execute(
        select(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
        )
    )
    rows = list(result.scalars().all())
    for row in rows:
        row.revoked_at = app_time()
    if rows:
        await db.commit()
    return len(rows)


async def active_sessions(db: AsyncSession, user_id: int) -> list[UserSession]:
    """列出该用户当前有效会话（G2 用户详情用）。"""
    result = await db.execute(
        select(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .order_by(UserSession.created_at.desc())
    )
    return [row for row in result.scalars().all() if row.is_valid]


async def recent_logins(db: AsyncSession, user_id: int, limit: int = 5) -> list[LoginLog]:
    """最近登录记录（G2 抽屉用）。"""
    result = await db.execute(
        select(LoginLog)
        .where(LoginLog.user_id == user_id)
        .order_by(LoginLog.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


def session_max_age(remember: bool) -> int | None:
    """Cookie 存活秒数：记住 30 天，否则浏览器会话级。"""
    if remember:
        return settings.SESSION_REMEMBER_DAYS * 86400
    return None


__all__ = [
    "LoginResult",
    "FAIL_LIMIT",
    "LOCK_SECONDS",
    "ERROR_INVALID",
    "ERROR_DISABLED",
    "ERROR_CAPTCHA",
    "progressive_delay_ms",
    "failure_count",
    "authenticate",
    "resolve_session",
    "logout",
    "kick_user",
    "is_admin",
    "active_sessions",
    "recent_logins",
    "session_max_age",
]
