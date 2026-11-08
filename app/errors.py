"""统一业务异常定义：服务层抛 AppError，由 main.py 的处理器转成 HTML 或 JSON。"""

from __future__ import annotations


class AppError(Exception):
    """业务异常：携带机器码、面向用户的提示与 HTTP 状态码。

    Attributes:
        code: 机器码，如 ``QUOTA_EXCEEDED`` / ``VALIDATION_ERROR``。
        message: 直接展示给用户的中文提示（页面提示条或 JSON message）。
        status_code: 对应 HTTP 状态码。
        payload: 需要随 JSON 一起返回的附加数据。
    """

    def __init__(
        self,
        code: str,
        message: str = "",
        status_code: int = 400,
        payload: dict | None = None,
    ) -> None:
        super().__init__(message or code)
        self.code: str = code
        self.message: str = message or code
        self.status_code: int = status_code
        self.payload: dict = payload or {}

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"AppError(code={self.code!r}, status={self.status_code})"


class NotFoundError(AppError):
    """资源不存在或不可见（不泄露存在性时统一使用）。"""

    def __init__(self, message: str = "页面不存在或你无权访问") -> None:
        super().__init__("NOT_FOUND", message, 404)


class ForbiddenError(AppError):
    """已认证但权限不足。"""

    def __init__(self, message: str = "只读角色不可执行该操作") -> None:
        super().__init__("FORBIDDEN", message, 403)


class ValidationError(AppError):
    """入参校验失败。"""

    def __init__(self, message: str = "请检查填写内容") -> None:
        super().__init__("VALIDATION_ERROR", message, 422)


class ConflictError(AppError):
    """状态冲突（如重复提交）。"""

    def __init__(self, message: str = "该操作已被处理") -> None:
        super().__init__("CONFLICT", message, 409)


__all__ = [
    "AppError",
    "NotFoundError",
    "ForbiddenError",
    "ValidationError",
    "ConflictError",
]
