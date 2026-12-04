"""统计服务：D1 概览聚合、KPI 快照读取、进程内 TTL 缓存（Redis 替身）。

约定：
- 模板零查询，页面所需的一切都由本模块一次聚合返回（`overview()`）。
- 「现在」一律走 `app_time()`，日期行与问候语才不会漂移。
- `cache_get/incr/delete` 是架构 §1.3 里 Redis 的替身（dict + 到期时间戳 + LRU）。
"""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time, smart_time, to_local
from app.models.note import Note, Todo
from app.models.ops import ActivityLog, StatSnapshot
from app.models.space import SPACE_STATUS_ACTIVE, Space, SpaceMember
from app.models.user import User
from app.services import file as filesvc
from app.services import note as notesvc
from app.services import quota as quotasvc
from app.services.quota import QuotaView
from app.security import humanize_bytes

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
CACHE_MAXSIZE = 2048


# ---------------------------------------------------------------------------
# 进程内 TTL 缓存（Redis 替身）
# ---------------------------------------------------------------------------


class TTLCache:
    """容量上限 2048 的 LRU + TTL 缓存，单进程使用。"""

    def __init__(self, maxsize: int = CACHE_MAXSIZE) -> None:
        self.maxsize = maxsize
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str, default: Any = None) -> Any:
        """取缓存（过期视为不存在）。"""
        item = self._data.get(key)
        if item is None:
            return default
        expires_at, value = item
        if expires_at < time.monotonic():
            self._data.pop(key, None)
            return default
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: Any, ttl: int = 60) -> None:
        """写入缓存并淘汰最久未使用项。"""
        self._data[key] = (time.monotonic() + max(1, ttl), value)
        self._data.move_to_end(key)
        while len(self._data) > self.maxsize:
            self._data.popitem(last=False)

    def delete(self, key: str) -> None:
        """删除单个键。"""
        self._data.pop(key, None)

    def incr(self, key: str, ttl: int = 900) -> int:
        """自增计数（登录失败、提取码尝试用）。"""
        current = int(self.get(key, 0) or 0) + 1
        self.set(key, current, ttl)
        return current

    def clear(self) -> None:
        """清空（测试用）。"""
        self._data.clear()

    def __len__(self) -> int:  # pragma: no cover - 调试用
        return len(self._data)


cache = TTLCache()


def cache_get(key: str, default: Any = None) -> Any:
    """读缓存。"""
    return cache.get(key, default)


def cache_incr(key: str, ttl: int = 900) -> int:
    """计数自增。"""
    return cache.incr(key, ttl)


def cache_delete(key: str) -> None:
    """删除缓存键。"""
    cache.delete(key)


# ---------------------------------------------------------------------------
# 上下文
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class StatCard:
    """D1 四张统计卡之一。"""

    key: str
    label: str
    value: str
    suffix: str
    icon: str
    href: str


@dataclass(slots=True)
class ActivityItem:
    """共享动态一行。"""

    actor: str
    text: str
    time_text: str
    icon: str = "upload"


@dataclass(slots=True)
class NoteItem:
    """最近笔记一行。"""

    note: Note
    tags: list[str]
    time_text: str


@dataclass(slots=True)
class RecentItem:
    """最近文件一行（模板零判断，全部字段预算好）。"""

    node: Any
    icon: str
    status_label: str
    shared: bool
    size_text: str
    time_text: str


@dataclass(slots=True)
class DashboardTodo:
    """首页待办（手动新增）。"""

    id: int
    title: str
    done: bool
    routine: bool = False


@dataclass(slots=True)
class Dashboard:
    """D1 首页全量上下文。"""

    greeting: str = "你好"
    display_name: str = ""
    date_line: str = ""
    stats: list[StatCard] = field(default_factory=list)
    recent_files: list[RecentItem] = field(default_factory=list)
    todos: list[DashboardTodo] = field(default_factory=list)
    todo_done: int = 0
    todo_total: int = 0
    recent_notes: list[NoteItem] = field(default_factory=list)
    activities: list[ActivityItem] = field(default_factory=list)
    quota: QuotaView = field(default_factory=QuotaView)
    spaces: list[Space] = field(default_factory=list)
    file_total: int = 0


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def greeting_for(hour: int | None = None) -> str:
    """按**本地时区**小时给问候语（演示锚点 17:00 → 下午好）。"""
    value = to_local(app_time()).hour if hour is None else hour
    if value < 6:
        return "凌晨好"
    if value < 11:
        return "早上好"
    if value < 13:
        return "中午好"
    if value < 18:
        return "下午好"
    return "晚上好"


def date_line(todo_done: int, moment=None) -> str:
    """D1 副行：`2026-10-18 · 周日 · 今天有 3 项待办`。"""
    value = to_local(moment or app_time())
    return f"{value.strftime('%Y-%m-%d')} · {WEEKDAYS[value.weekday()]} · 今天有 {todo_done} 项待办"


def demo_badge() -> str:
    """演示数据标注文案（11px 铅灰）。"""
    return "演示数据"


def fmt_num(value: int) -> str:
    """千分位。"""
    return f"{int(value or 0):,}"


def local_now(moment=None):
    """当前本地时间（带时区），定时任务与跨天判断共用。"""
    return to_local(moment or app_time())


def local_today(moment=None) -> str:
    """当前本地日期 `YYYY-MM-DD`（UTC+8）。

    待办表里的 `day` 用这个口径落库；字符串比较即可判断是否跨天，
    与 `to_local()` 的展示时区严格一致。
    """
    return local_now(moment).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------


async def count_spaces(db: AsyncSession, user_id: int) -> int:
    """**我参与的空间数量**（D1 统计卡「共享空间 N 个」）。

    口径与 `spaces_of_user` **完全一致**：有 `space_member` 行才算（owner/admin/
    editor/viewer 都算），且空间处于活跃态。两者必须同步修改——首页统计卡、
    `/spaces` 页「共 N 个空间」、侧栏空间列表共用这一个口径，历史上这里漏了
    `user_id` 过滤（返回全库空间数），导致首页显示 4、列表显示 2。

    这里用 COUNT 聚合而非 `len(await spaces_of_user(...))`：只需要数字时不必把
    `Space` 实例整行取回。`space_member` 上有 `uq_space_member (space_id, user_id)`
    唯一约束，故无需 DISTINCT。
    """
    total = await db.execute(
        select(func.count())
        .select_from(Space)
        .join(SpaceMember, SpaceMember.space_id == Space.id)
        .where(SpaceMember.user_id == user_id, Space.status == SPACE_STATUS_ACTIVE)
    )
    return int(total.scalar_one() or 0)


async def spaces_of_user(db: AsyncSession, user_id: int) -> list[Space]:
    """**我参与的空间**：有 `space_member` 行才算（owner/admin/editor/viewer 都算）。

    改口径前这里是「全部活跃空间」，非成员也能在侧栏和列表里看到别人家的空间，
    点进去才提示"你还不是成员"——那是演示占位，不是产品行为。
    """
    result = await db.execute(
        select(Space)
        .join(SpaceMember, SpaceMember.space_id == Space.id)
        .where(SpaceMember.user_id == user_id, Space.status == SPACE_STATUS_ACTIVE)
        .order_by(Space.id)
    )
    return list(result.scalars().all())


async def list_todos(db: AsyncSession, user_id: int, limit: int = 8) -> list[Todo]:
    """今日待办（按 sort_order）。"""
    result = await db.execute(
        select(Todo)
        .where(Todo.user_id == user_id)
        .order_by(Todo.sort_order.asc(), Todo.id.asc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def refresh_todos(db: AsyncSession, user_id: int | None = None) -> tuple[int, int]:
    """每日刷新：清理昨日普通待办，重置日常待办的完成状态。

    - 普通待办 `day < 今天` → 直接删除；
    - 日常待办 `day < 今天` → 保留并重置为未完成，归属日期推进到今天；
    - `day` 为空的历史数据（本次升级前的行）先补成今天，给一天宽限，避免一上线就误删。

    返回 `(删除条数, 重置条数)`。函数幂等：同一天重复调用不会误删。
    """
    today = local_today()
    stmt = select(Todo)
    if user_id is not None:
        stmt = stmt.where(Todo.user_id == user_id)
    rows = list((await db.execute(stmt)).scalars().all())

    removed = 0
    reset = 0
    touched = False
    for row in rows:
        if not row.day:
            row.day = today
            touched = True
            continue
        if row.day >= today:
            continue
        if row.routine:
            row.day = today
            # 来源默认待办跨天重置时，笔记里的待办也要一起恢复未勾选，否则两边状态不一致
            if row.done and row.source_note_id is not None:
                await notesvc.set_task_done(
                    db,
                    row.user_id,
                    row.source_note_id,
                    line=row.source_line,
                    text=row.source_text or row.title,
                    done=False,
                    commit=False,
                )
            row.done = False
            row.completed_at = None
            reset += 1
        else:
            await db.delete(row)
            removed += 1
        touched = True

    if touched:
        await db.commit()
    return removed, reset


async def set_todo_routine(
    db: AsyncSession, user_id: int, todo_id: int, routine: bool
) -> Todo | None:
    """切换「日常」标记：立即生效，并把归属日期锚定到今天。"""
    row = await db.get(Todo, todo_id)
    if row is None or row.user_id != user_id:
        return None
    row.routine = bool(routine)
    row.day = local_today()
    await db.commit()
    return row


async def todo_progress(db: AsyncSession, user_id: int) -> tuple[int, int]:
    """(已完成, 总数)。"""
    rows = await db.execute(
        select(Todo.done, func.count()).where(Todo.user_id == user_id).group_by(Todo.done)
    )
    done = 0
    total = 0
    for flag, count in rows.all():
        total += int(count)
        if flag:
            done = int(count)
    return done, total


async def todos_with_progress(
    db: AsyncSession, user_id: int, limit: int = 8
) -> tuple[list[Todo], int, int]:
    """一次查询同时拿到首页待办切片与进度 `(前 N 条, 已完成, 总数)`。

    首页原来跑两条查询（列表 + 分组计数），待办量级很小，取回全量在内存里
    算进度更快也更省一次往返。
    """
    result = await db.execute(
        select(Todo)
        .where(Todo.user_id == user_id)
        .order_by(Todo.sort_order.asc(), Todo.id.asc())
    )
    rows = list(result.scalars().all())
    done = sum(1 for item in rows if item.done)
    return rows[:limit], done, len(rows)


async def recent_activities(db: AsyncSession, limit: int = 3) -> list[ActivityItem]:
    """共享动态（D1 右栏 3 条）。"""
    result = await db.execute(
        select(ActivityLog)
        .where(ActivityLog.space_id.is_not(None))
        .order_by(ActivityLog.created_at.desc())
        .limit(limit)
    )
    items: list[ActivityItem] = []
    for row in result.scalars().all():
        items.append(
            ActivityItem(
                actor=row.actor_name,
                text=row.title,
                time_text=_relative(row.created_at),
                icon=_activity_icon(row.action),
            )
        )
    return items


def _relative(value) -> str:
    """活动流时间：设计稿口径（12 分钟前 / 1 小时前 / 今天 09:12）。"""
    return smart_time(value)


def _activity_icon(action: str) -> str:
    """动作 → 图标名。"""
    return {
        "FILE_UPLOAD": "upload",
        "FILE_DELETE": "trash",
        "COMMENT_ADDED": "mail",
        "SHARE_CREATED": "link",
        "MEMBER_ROLE_CHANGED": "users",
        "NOTE_UPDATE": "doc",
    }.get(action, "clock")


async def snapshot(db: AsyncSession, key: str) -> StatSnapshot | None:
    """读单条统计快照。"""
    return await db.get(StatSnapshot, key)


async def snapshots(db: AsyncSession) -> dict[str, StatSnapshot]:
    """读全部统计快照（G1 用）。"""
    result = await db.execute(select(StatSnapshot))
    return {row.key: row for row in result.scalars().all()}


def snapshot_value(rows: dict[str, StatSnapshot], key: str, default: Any = None) -> Any:
    """取快照数值或文本（数值优先）。"""
    row = rows.get(key)
    if row is None:
        return default
    if row.value_num is not None:
        return row.value_num
    return row.value_text if row.value_text is not None else default


async def overview(db: AsyncSession, user: User) -> Dashboard:
    """一次聚合 D1 全部数据（模板零查询）。"""
    owner_type = "user"
    file_counts = await filesvc.counts(db, owner_type, user.id)
    note_count = await notesvc.count_notes(db, user.id)
    space_count = await count_spaces(db, user.id)
    quota_view = await quotasvc.account(db, owner_type, user.id)

    recent_nodes = await filesvc.recent_nodes(db, owner_type, user.id, limit=7)
    dir_ids = [node.id for node in recent_nodes if node.is_dir]
    counts_map = await filesvc.child_counts(db, dir_ids) if dir_ids else {}
    recent_items: list[RecentItem] = []
    for node in recent_nodes:
        is_dir = bool(node.is_dir)
        recent_items.append(
            RecentItem(
                node=node,
                icon=filesvc.icon_of(node),
                status_label=node.status_label,
                shared=bool(node.is_shared),
                size_text=f"{counts_map.get(node.id, 0)} 项" if is_dir else humanize_bytes(node.size),
                time_text=smart_time(node.updated_at),
            )
        )

    # 懒刷新兜底：即使 00:00 的定时任务错过（进程重启/宕机），打开首页也会立即跨天
    await refresh_todos(db, user.id)
    manual_todos, done, total = await todos_with_progress(db, user.id)
    todos = [
        DashboardTodo(
            id=row.id,
            title=row.title,
            done=bool(row.done),
            routine=bool(row.routine),
        )
        for row in manual_todos
    ]

    notes = await notesvc.recent_notes(db, user.id, limit=3)
    tags_map = await notesvc.tags_for_notes(db, [item.id for item in notes])
    notes_items = [
        NoteItem(note=item, tags=tags_map.get(item.id, []), time_text=smart_time(item.updated_at))
        for item in notes
    ]

    activities = await recent_activities(db, 3)
    spaces = await spaces_of_user(db, user.id)

    stats = [
        StatCard(
            key="files",
            label="文件",
            value=fmt_num(file_counts["total"]),
            suffix="个",
            icon="file",
            href="/drive",
        ),
        StatCard(
            key="notes",
            label="笔记",
            value=fmt_num(note_count),
            suffix="篇",
            icon="doc",
            href="/notes",
        ),
        StatCard(
            key="spaces",
            label="共享空间",
            value=fmt_num(space_count),
            suffix="个",
            icon="users",
            href="/spaces",
        ),
        StatCard(
            key="storage",
            label="已用容量",
            value=quota_view.used_text,
            suffix="",
            icon="pie",
            href="/drive",
        ),
    ]

    return Dashboard(
        greeting=greeting_for(),
        display_name=user.display_name,
        date_line=date_line(total),
        stats=stats,
        recent_files=recent_items,
        todos=todos,
        todo_done=done,
        todo_total=total,
        recent_notes=notes_items,
        activities=activities,
        quota=quota_view,
        spaces=spaces,
        file_total=file_counts["total"],
    )


__all__ = [
    "TTLCache",
    "cache",
    "cache_get",
    "cache_incr",
    "cache_delete",
    "StatCard",
    "ActivityItem",
    "NoteItem",
    "RecentItem",
    "Dashboard",
    "greeting_for",
    "date_line",
    "demo_badge",
    "fmt_num",
    "count_spaces",
    "spaces_of_user",
    "list_todos",
    "todo_progress",
    "todos_with_progress",
    "recent_activities",
    "snapshot",
    "snapshots",
    "snapshot_value",
    "overview",
]


# ---------------------------------------------------------------------------
# 后台 G1：运营总览聚合（模板零查询，单次调用返回全量上下文）
# ---------------------------------------------------------------------------

CHART_DAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


@dataclass(slots=True)
class KpiCard:
    """G1 的 4 张 KPI 卡。"""

    key: str
    label: str
    value: str
    sub: str
    delta: str
    tone: str
    href: str


@dataclass(slots=True)
class QueueRow:
    """「各队列待处理」一行。"""

    key: str
    name: str
    count: int
    slo_text: str
    urgent: bool
    width: int


@dataclass(slots=True)
class RiskRow:
    """「近期风险事件」一行。"""

    level: str
    level_label: str
    title: str
    detail: str
    suggestion: str
    actor_text: str
    time_text: str
    related_url: str


@dataclass(slots=True)
class AdminDashboard:
    """G1 全量上下文。"""

    kpis: list[KpiCard] = field(default_factory=list)
    health: dict[str, Any] = field(default_factory=dict)
    queues: list[QueueRow] = field(default_factory=list)
    risks: list[RiskRow] = field(default_factory=list)
    captured_at: str = ""
    period: str = "近 7 天"


QUEUE_DEFS = (
    ("ip", "涉嫌侵权举报", "queue_depth_ip", "queue_sla_ip"),
    ("report", "用户举报", "queue_depth_report", "queue_sla_report"),
    ("machine", "机器疑似违规", "queue_depth_machine", "queue_sla_machine"),
    ("appeal", "外链安全体检", "queue_depth_appeal", "queue_sla_appeal"),
)

URGENT_MINUTES = 120


def _sla_to_minutes(text: str) -> int:
    """把 `1h12m` / `1h 12m` 解析成分钟，用于「<2h 赭石」判断。"""
    value = (text or "").strip().replace(" ", "")
    hours = 0
    minutes = 0
    if "h" in value:
        head, _, tail = value.partition("h")
        hours = int(head or 0)
        value = tail
    if value.endswith("m"):
        minutes = int(value[:-1] or 0)
    return hours * 60 + minutes


async def admin_dashboard(db: AsyncSession, period: str = "近 7 天") -> AdminDashboard:
    """G1：KPI（来自 stat_snapshot）+ 队列健康度 + 7 天柱状 + 风险事件。"""
    from app.models.ops import RiskEvent

    rows = await snapshots(db)
    num = lambda key, default=0: int(snapshot_value(rows, key, default) or 0)  # noqa: E731
    text = lambda key, default="": str(snapshot_value(rows, key, default) or "")  # noqa: E731

    kpis = [
        KpiCard(
            key="active_users",
            label="活跃用户",
            value=fmt_num(num("active_users")),
            sub="",
            delta=text("active_users_delta"),
            tone="ok",
            href="/admin/users",
        ),
        KpiCard(
            key="files_total",
            label="文件总数",
            value=fmt_num(num("files_total")),
            sub="",
            delta=text("files_total_delta"),
            tone="ok",
            href="/admin/users",
        ),
        KpiCard(
            key="storage",
            label="已用存储",
            value=text("storage_used_text"),
            sub=f"占配额 {num('storage_pct')}%",
            delta=text("storage_delta"),
            tone="warn",
            href="/admin/users",
        ),
        KpiCard(
            key="pending",
            label="待审举报",
            value=fmt_num(num("pending_reports")),
            sub="",
            delta=text("pending_delta"),
            tone="ok",
            href="/admin/review",
        ),
    ]

    chart_raw = text("chart_7d")
    try:
        values = [int(part) for part in chart_raw.split(",") if part.strip()]
    except ValueError:
        values = []
    peak = max(values) if values else 1
    chart = [
        {
            "value": value,
            "height": max(6, round(value * 100 / peak)) if peak else 6,
            "label": CHART_DAYS[index % len(CHART_DAYS)],
            "today": index == len(values) - 1,
        }
        for index, value in enumerate(values)
    ]

    queues: list[QueueRow] = []
    total_depth = sum(num(depth_key) for _q, _n, depth_key, _s in QUEUE_DEFS)
    widest = max([num(depth_key) for _q, _n, depth_key, _s in QUEUE_DEFS] + [1])
    for queue_key, name, depth_key, sla_key in QUEUE_DEFS:
        count = num(depth_key)
        sla_text = text(sla_key)
        queues.append(
            QueueRow(
                key=queue_key,
                name=name,
                count=count,
                slo_text=sla_text,
                urgent=_sla_to_minutes(sla_text) < URGENT_MINUTES,
                width=max(6, round(count * 100 / widest)) if count else 4,
            )
        )

    risk_rows = await db.execute(select(RiskEvent).order_by(RiskEvent.occurred_at.desc()))
    risks = [
        RiskRow(
            level=item.level,
            level_label=getattr(item, "level_label", item.level),
            title=item.title,
            detail=item.detail,
            suggestion=item.suggestion or "",
            actor_text=getattr(item, "actor_text", "自动标记") or "自动标记",
            # 落库是 naive UTC，展示必须走 to_local（UTC+8），否则 17:02 会显示成 09:02
            time_text=to_local(item.occurred_at).strftime("%H:%M") if item.occurred_at else "",
            related_url=item.related_url or "/admin",
        )
        for item in risk_rows.scalars().all()
    ]

    health = {
        "depth": total_depth or num("pending_reports"),
        "avg_minutes": num("avg_first_review_min"),
        "sla_risk": num("sla_risk_count"),
        "sla_rate": text("sla_rate"),
        "processed_today": num("processed_today"),
        "chart": chart,
    }
    return AdminDashboard(
        kpis=kpis,
        health=health,
        queues=queues,
        risks=risks,
        captured_at=text("snapshot_at"),
        period=period,
    )


__all__ += [
    "KpiCard",
    "QueueRow",
    "RiskRow",
    "AdminDashboard",
    "admin_dashboard",
    "QUEUE_DEFS",
    "URGENT_MINUTES",
    "create_todo",
    "toggle_todo",
    "delete_todo",
    "refresh_todos",
    "set_todo_routine",
]


async def create_todo(
    db: AsyncSession,
    user_id: int,
    title: str,
    routine: bool = False,
    *,
    source_note_id: int | None = None,
    source_line: int | None = None,
) -> Todo:
    """新增一条待办（顺位取当前最大值 +1）。

    API 层只做参数校验与调用，ORM 操作收在服务层（架构 §1.3 分层约定）。
    `routine=True` 表示日常任务，跨天刷新时保留。
    `source_note_id`/`source_line` 表示这条待办是从笔记正文里选出来的：
    来源有效时记下笔记 id、行号与文本快照，之后与笔记待办双向同步状态。
    """
    from app.db.base import app_time as _now

    note_id: int | None = None
    line: int | None = None
    source_text: str | None = None
    if source_note_id is not None:
        note = await notesvc.get_note(db, user_id, source_note_id)
        if note is not None:
            located = notesvc.locate_task(
                note.content_md or "", line=source_line, text=title
            )
            if located is not None:
                note_id = note.id
                line, source_text = located

    result = await db.execute(
        select(func.coalesce(func.max(Todo.sort_order), 0)).where(Todo.user_id == user_id)
    )
    order = int(result.scalar_one() or 0) + 1
    now = _now()
    row = Todo(
        user_id=user_id,
        title=title[:200],
        done=False,
        sort_order=order,
        due_date=now,
        created_at=now,
        routine=bool(routine),
        day=local_today(now),
        source_note_id=note_id,
        source_line=line,
        source_text=source_text,
    )
    db.add(row)
    await db.commit()
    return row


async def toggle_todo(db: AsyncSession, user_id: int, todo_id: int, done: bool | None) -> Todo | None:
    """勾选 / 取消待办；不存在或不属于该用户时返回 None（调用方转 404）。

    来源待办（从备忘录选出）会先把笔记正文里的 `- [ ]` / `- [x]` 改成一致状态。
    """
    from app.db.base import app_time as _now

    row = await db.get(Todo, todo_id)
    if row is None or row.user_id != user_id:
        return None
    row.done = bool(row.done if done is None else done)
    row.completed_at = _now() if row.done else None
    if row.source_note_id is not None:
        await notesvc.set_task_done(
            db,
            user_id,
            row.source_note_id,
            line=row.source_line,
            text=row.source_text or row.title,
            done=bool(row.done),
            commit=False,
        )
    await db.commit()
    return row


async def delete_todo(db: AsyncSession, user_id: int, todo_id: int) -> bool:
    """删除一条待办；不存在或不属于该用户时返回 False（调用方转 404）。"""
    row = await db.get(Todo, todo_id)
    if row is None or row.user_id != user_id:
        return False
    await db.delete(row)
    await db.commit()
    return True
