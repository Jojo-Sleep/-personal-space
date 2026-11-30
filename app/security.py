"""横切安全工具：argon2 密码哈希、会话令牌签名/验签、Cookie 写入/清除、同源校验。"""

from __future__ import annotations

import hmac
import math
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from starlette.requests import Request
from starlette.responses import Response

from app.config import settings

# argon2id，默认参数（PRD 要求强哈希）
_hasher = PasswordHasher()
_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="zhispace.session")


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
    "new_session_id",
    "sign_token",
    "unsign_token",
    "set_cookie",
    "clear_cookie",
    "same_origin",
    "safe_compare",
    "humanize_bytes",
    "pct",
]
