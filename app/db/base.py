"""数据层基础：声明基类、时间/JSON 通用能力、演示时钟与时间格式化工具。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import DateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import settings

# 存储约定：所有时间列存 **naive UTC**，展示统一转 UTC+8。
_UTC = timezone.utc


def utcnow() -> datetime:
    """当前 UTC 时间（naive，用于列默认值）。"""
    return datetime.now(_UTC).replace(tzinfo=None)


def app_time() -> datetime:
    """应用"现在"：演示模式下返回固定锚点（2026-10-18 17:00 +08:00 的 UTC 值）。

    所有"等待时长 / 相对时间 / 过期判定"必须走这个函数，否则截图对不上。
    """
    if settings.DEMO_MODE:
        return settings.demo_now.astimezone(_UTC).replace(tzinfo=None)
    return utcnow()


def to_local(value: datetime | None) -> datetime | None:
    """naive UTC → 本地时区（UTC+8）aware datetime。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=_UTC)
    return value.astimezone(settings.tz)


def fmt_dt(value: datetime | None, pattern: str = "%Y-%m-%d %H:%M") -> str:
    """格式化为本地时间字符串。"""
    local = to_local(value)
    return local.strftime(pattern) if local else "—"


def fmt_clock(value: datetime | None) -> str:
    """格式化为 `17:04:12`。"""
    return fmt_dt(value, "%H:%M:%S")


def fmt_date(value: datetime | None) -> str:
    """格式化为 `2026-10-18`。"""
    return fmt_dt(value, "%Y-%m-%d")


def relative_time(value: datetime | None, base: datetime | None = None) -> str:
    """相对时间文案：刚刚 / 12 分钟前 / 3 小时前 / 2 天前。"""
    if value is None:
        return "—"
    anchor = base or app_time()
    delta = anchor - value
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    if seconds < 86400:
        return f"{seconds // 3600} 小时前"
    days = seconds // 86400
    if days < 30:
        return f"{days} 天前"
    return fmt_date(value)


def days_between(later: datetime, earlier: datetime) -> int:
    """整数天数差（用于回收站剩余天数）。"""
    return max(0, (later - earlier).days)


def file_time(value: datetime | None, base: datetime | None = None) -> str:
    """文件列表的时间列：`今天 15:40` / `昨天 18:20` / `09-28 11:05`。

    D2 的「修改时间」列固定用这一口径（不用「12 分钟前」这种相对时间）。
    """
    if value is None:
        return "—"
    anchor = base or app_time()
    local_value = to_local(value)
    local_anchor = to_local(anchor)
    delta_days = (local_anchor.date() - local_value.date()).days
    if delta_days <= 0:
        return f"今天 {local_value.strftime('%H:%M')}"
    if delta_days == 1:
        return f"昨天 {local_value.strftime('%H:%M')}"
    return local_value.strftime("%m-%d %H:%M")


def smart_time(value: datetime | None, base: datetime | None = None) -> str:
    """设计稿口径的时间文案。

    <1 分钟「刚刚」→ <1 小时「N 分钟前」→ <6 小时「N 小时前」→
    当天「今天 09:12」→ 昨天「昨天 15:40」→ <30 天「N 天前」→ 具体日期。
    """
    if value is None:
        return "—"
    anchor = base or app_time()
    seconds = int((anchor - value).total_seconds())
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    if seconds < 6 * 3600:
        return f"{seconds // 3600} 小时前"
    local_value = to_local(value)
    local_anchor = to_local(anchor)
    delta_days = (local_anchor.date() - local_value.date()).days
    if delta_days <= 0:
        return f"今天 {local_value.strftime('%H:%M')}"
    if delta_days == 1:
        return f"昨天 {local_value.strftime('%H:%M')}"
    if delta_days < 30:
        return f"{delta_days} 天前"
    return local_value.strftime("%Y-%m-%d")


def dump_json(value: Any) -> str:
    """确定性 JSON 序列化（审计哈希链依赖其稳定性）。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def load_json(text: str | None, default: Any = None) -> Any:
    """安全反序列化，坏数据返回 default。"""
    if not text:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


class Base(DeclarativeBase):
    """所有 ORM 模型的声明基类。"""


class TimestampMixin:
    """带 created_at / updated_at 的混入。

    默认值统一走 `app_time()`（演示模式下即固定锚点），保证任何新写入的行
    都落在演示时间线上，"刚刚 / 12 分钟前"这类文案不会漂移。
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=app_time
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=app_time, onupdate=app_time
    )


class CreatedMixin:
    """只有 created_at 的混入（会话、日志类表使用），同样走演示时钟。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=app_time
    )


# 演示锚点常用的时间偏移工具
def minutes_ago(minutes: int, base: datetime | None = None) -> datetime:
    """相对基准时间向前推 N 分钟。"""
    return (base or app_time()) - timedelta(minutes=minutes)


def hours_ago(hours: int, base: datetime | None = None) -> datetime:
    """相对基准时间向前推 N 小时。"""
    return (base or app_time()) - timedelta(hours=hours)


def days_ago(days: int, base: datetime | None = None) -> datetime:
    """相对基准时间向前推 N 天。"""
    return (base or app_time()) - timedelta(days=days)


__all__ = [
    "Base",
    "TimestampMixin",
    "CreatedMixin",
    "utcnow",
    "app_time",
    "to_local",
    "fmt_dt",
    "fmt_clock",
    "fmt_date",
    "relative_time",
    "days_between",
    "smart_time",
    "file_time",
    "dump_json",
    "load_json",
    "minutes_ago",
    "hours_ago",
    "days_ago",
]
