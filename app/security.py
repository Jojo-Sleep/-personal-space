"""横切安全工具：argon2 密码哈希、会话令牌签名/验签、Cookie 读写、同源校验与限流计数。"""

from __future__ import annotations

import hmac
import math
import secrets
import time
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from starlette.requests import Request
from starlette.responses import Response

from app.config import settings

# argon2id，默认参数（PRD 要求强哈希）
_hasher = PasswordHasher()
_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="zhispace.session")

# 进程内失败计数（权威计数仍在 login_log 表，这里只做快速判断）
_attempts: dict[str, list[float]] = {}


def hash_password(raw: str) -> str:
    """生成 argon2id 哈希。"""
    return _hasher.hash(raw)


def verify_password(raw: str, hashed: str) -> bool:
    """校验密码；哈希损坏时返回 False 而不是抛异常。"""
    if not raw or not hashed:
        return False
    try:
        return _hasher.verify(hashed, raw)
    except (VerifyMismatchError, InvalidHashError, ValueError):
        return False


def password_needs_rehash(hashed: str) -> bool:
    """判断哈希参数是否需要升级。"""
    try:
        return _hasher.check_needs_rehash(hashed)
    except (InvalidHashError, ValueError):
        return True


def new_session_id() -> str:
    """生成不可猜的会话 ID（32 字符）。"""
    return secrets.token_urlsafe(24)


def sign_token(value: str) -> str:
    """对会话 ID 或一次性令牌签名。"""
    return _serializer.dumps(value)


def unsign_token(token: str, max_age_seconds: int | None = None) -> str | None:
    """验签并返回原值；签名无效或过期返回 None。"""
    if not token:
        return None
    try:
        if max_age_seconds is None:
            return str(_serializer.loads(token))
        return str(_serializer.loads(token, max_age=max_age_seconds))
    except (BadSignature, SignatureExpired, ValueError):
        return None


def read_cookie(request: Request, name: str) -> str | None:
    """读取请求 Cookie。"""
    return request.cookies.get(name)


def set_cookie(
    response: Response,
    name: str,
    value: str,
    max_age: int | None = None,
    http_only: bool = True,
) -> None:
    """写入 Cookie（默认 HttpOnly + SameSite=Lax）。"""
    response.set_cookie(
        key=name,
        value=value,
        max_age=max_age,
        httponly=http_only,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
        path="/",
    )


def clear_cookie(response: Response, name: str) -> None:
    """删除 Cookie。"""
    response.delete_cookie(key=name, path="/")


def same_origin(request: Request) -> bool:
    """校验写操作的同源来源（架构 §11.5）。

    规则：
    - 优先看 `Origin`；缺失时回落 `Referer`（部分表单提交与旧客户端只带 Referer）；
    - 两者都没有 → 放行（curl / 无头客户端 / 站内 form 的兼容路径）；
    - 有值则比较 host[:port]，与请求的 `Host` 不一致即判为跨源。
    """
    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    if not origin:
        return True
    host = request.headers.get("host", "")
    if not host:
        return True
    return origin.split("://")[-1].split("/")[0] == host


def safe_compare(left: str, right: str) -> bool:
    """常量时间字符串比较（提取码校验用）。"""
    return hmac.compare_digest((left or "").encode(), (right or "").encode())


def failure_delay_ms(failures: int) -> int:
    """渐进延迟：每次失败 +200ms，上限 1500ms。"""
    return int(min(200 * max(failures, 0), 1500))


def retry_after_seconds(failures: int, cap: int = 5) -> int:
    """达到失败上限后的冷却秒数（PRD 要求按钮置灰 3 秒）。"""
    return 3 if failures >= cap else 0


def attempt_key(*parts: str) -> str:
    """拼装限流键。"""
    return ":".join(part or "-" for part in parts)


def attempts_count(key: str, window_seconds: int = 900) -> int:
    """统计窗口内尝试次数。"""
    now = time.monotonic()
    bucket = [ts for ts in _attempts.get(key, []) if now - ts <= window_seconds]
    _attempts[key] = bucket
    return len(bucket)


def attempts_hit(key: str) -> int:
    """记一次尝试并返回窗口内累计次数。"""
    now = time.monotonic()
    bucket = [ts for ts in _attempts.get(key, []) if now - ts <= 900]
    bucket.append(now)
    _attempts[key] = bucket
    return len(bucket)


def attempts_reset(key: str) -> None:
    """清空某个键的尝试计数。"""
    _attempts.pop(key, None)


def humanize_bytes(num: int) -> str:
    """把字节数转成 1.2 GB / 480 KB 这类展示文本（元数据，等宽字体使用）。"""
    if num is None:
        return "—"
    size = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}".replace(".0 ", " ")
        size /= 1024
    return f"{size:.1f} TB"


def pct(used: int, total: int) -> int:
    """计算百分比（向上取整，0 容量返回 0）。"""
    if not total:
        return 0
    return int(math.ceil(used * 100 / total))


__all__ = [
    "hash_password",
    "verify_password",
    "password_needs_rehash",
    "new_session_id",
    "sign_token",
    "unsign_token",
    "read_cookie",
    "set_cookie",
    "clear_cookie",
    "same_origin",
    "safe_compare",
    "failure_delay_ms",
    "retry_after_seconds",
    "attempt_key",
    "attempts_count",
    "attempts_hit",
    "attempts_reset",
    "humanize_bytes",
    "pct",
]
