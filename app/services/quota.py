"""配额服务：增量记账、回收站占用、水位档位、对账与容量校验。

口径约定（重要，与 PRD 规则 2 / 架构 §4.2.3 对齐）：
- `quota_usage.used_bytes` = **含回收站**的总占用（配额判定口径，软删不改变它）；
- `quota_usage.trash_bytes` = 其中回收站那部分；
- 展示用的"已用" = `used_bytes - trash_bytes`（未删除文件体积），
  这就是 D1「12.4 / 20 GB · 62%」与 G2 进度条的来源；
- 软删只做搬运：`used_bytes` 不变、`trash_bytes` 增加；彻底删除才减 `used_bytes`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time
from app.errors import AppError
from app.models.file import OWNER_SPACE, OWNER_USER, FileNode, QuotaUsage
from app.models.space import Space
from app.models.user import User
from app.security import humanize_bytes, pct

LEVEL_OK = "ok"
LEVEL_WARN = "warn"
LEVEL_FULL = "full"

WARN_THRESHOLD = 90


@dataclass(slots=True)
class QuotaView:
    """模板与 API 共用的配额视图。

    Attributes:
        occupied: 账本 `used_bytes` 原值，含回收站（容量判定用）。
        trash: 回收站占用。
    """

    owner_type: str = OWNER_USER
    owner_id: int = 0
    occupied: int = 0
    trash: int = 0
    capacity: int = 0
    file_count: int = 0
    folder_count: int = 0

    # ---- 派生口径 ----
    @property
    def used(self) -> int:
        """未删除文件体积（展示口径，不含回收站）。"""
        return max(0, self.occupied - self.trash)

    @property
    def total(self) -> int:
        """配额判定口径（= occupied，含回收站）。"""
        return self.occupied

    @property
    def percent(self) -> int:
        """展示用已用百分比（D1 / G2 进度条）。"""
        return pct(self.used, self.capacity)

    @property
    def occupied_percent(self) -> int:
        """含回收站的占用百分比（容量判定用）。"""
        return pct(self.occupied, self.capacity)

    @property
    def level(self) -> str:
        """水位档位：ok / warn / full（按展示口径）。"""
        return level(self.percent)

    @property
    def used_text(self) -> str:
        """`12.4 GB`（不含回收站）。"""
        return humanize_bytes(self.used)

    @property
    def occupied_text(self) -> str:
        """`14.2 GB`（实际占用，含回收站）。"""
        return humanize_bytes(self.occupied)

    @property
    def occupied_level(self) -> str:
        """含回收站口径的水位档位。"""
        return level(self.occupied_percent)

    @property
    def trash_text(self) -> str:
        """`1.8 GB`。"""
        return humanize_bytes(self.trash)

    @property
    def capacity_text(self) -> str:
        """`20 GB`。"""
        return humanize_bytes(self.capacity)

    @property
    def summary(self) -> str:
        """`12.4 / 20 GB · 62%`。"""
        return f"{self.used_text} / {self.capacity_text} · {self.percent}%"

    @property
    def trash_banner(self) -> str:
        """D2 回收站横幅文案。"""
        return f"回收站内文件仍占用配额 {self.trash_text}，清空后释放"

    def as_dict(self) -> dict[str, Any]:
        """序列化给岛屿脚本。"""
        return {
            "used": self.used,
            "trash": self.trash,
            "occupied": self.occupied,
            "cap": self.capacity,
            "pct": self.percent,
            "occupied_pct": self.occupied_percent,
            "level": self.level,
            "used_text": self.used_text,
            "cap_text": self.capacity_text,
            "trash_text": self.trash_text,
        }


def level(value: int) -> str:
    """按百分比返回水位档位（<90 苔绿 / 90–99 赭石 / 100 赭石实心）。"""
    if value >= 100:
        return LEVEL_FULL
    if value >= WARN_THRESHOLD:
        return LEVEL_WARN
    return LEVEL_OK


async def capacity_of(db: AsyncSession, owner_type: str, owner_id: int) -> int:
    """读取配额上限：个人取 user.quota_bytes，空间取 space.quota_bytes。"""
    if owner_type == OWNER_SPACE:
        space = await db.get(Space, owner_id)
        return int(space.quota_bytes) if space else 0
    user = await db.get(User, owner_id)
    return int(user.quota_bytes) if user else 0


async def _get_row(db: AsyncSession, owner_type: str, owner_id: int) -> QuotaUsage | None:
    """读取账本行。"""
    result = await db.execute(
        select(QuotaUsage).where(
            QuotaUsage.owner_type == owner_type, QuotaUsage.owner_id == owner_id
        )
    )
    return result.scalar_one_or_none()


def _to_view(row: QuotaUsage) -> QuotaView:
    """ORM → 视图。"""
    return QuotaView(
        owner_type=row.owner_type,
        owner_id=row.owner_id,
        occupied=int(row.used_bytes),
        trash=int(row.trash_bytes),
        capacity=int(row.capacity_bytes),
        file_count=int(row.file_count),
        folder_count=int(row.folder_count),
    )


def view_of(row: QuotaUsage) -> QuotaView:
    """把账本 ORM 行转成视图（公开别名，供 seed/后台复用）。"""
    return _to_view(row)


async def account(db: AsyncSession, owner_type: str, owner_id: int) -> QuotaView:
    """读取配额视图；账本缺失时按真实文件表对账一次后返回。"""
    row = await _get_row(db, owner_type, owner_id)
    if row is None:
        return await reconcile(db, owner_type, owner_id)
    return _to_view(row)


async def _ensure_row(db: AsyncSession, owner_type: str, owner_id: int) -> QuotaUsage:
    """取账本行，缺失则按当前真值建一行。"""
    row = await _get_row(db, owner_type, owner_id)
    if row is not None:
        return row
    row = QuotaUsage(
        owner_type=owner_type,
        owner_id=owner_id,
        used_bytes=0,
        trash_bytes=0,
        file_count=0,
        folder_count=0,
        capacity_bytes=await capacity_of(db, owner_type, owner_id),
        reconciled_at=app_time(),
    )
    db.add(row)
    await db.flush()
    return row


async def add(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    live_delta: int = 0,
    *,
    trash_delta: int = 0,
    file_delta: int = 0,
    folder_delta: int = 0,
    commit: bool = True,
) -> QuotaView:
    """增量记账（只 flush，默认由调用方在事务内使用）。

    Args:
        live_delta: 「未删除 / 回收站」之间搬移带来的展示口径变化；
            上传为正、软删为负、还原为正、彻底删除为 0。
        trash_delta: 回收站体积变化；软删为正、还原/清空为负。
        file_delta / folder_delta: 未删除文件数与文件夹数变化。

    Note:
        `used_bytes` 的变化 = live_delta + trash_delta。因此**软删**（live=-s, trash=+s）
        与**还原**（live=+s, trash=-s）都不会改变 `used_bytes`，只有彻底删除
        （trash=-s）才真正释放容量 —— 与 PRD 规则 2 一致。
    """
    row = await _ensure_row(db, owner_type, owner_id)
    row.used_bytes = max(0, int(row.used_bytes) + int(live_delta) + int(trash_delta))
    row.trash_bytes = max(0, int(row.trash_bytes) + int(trash_delta))
    row.file_count = max(0, int(row.file_count) + int(file_delta))
    row.folder_count = max(0, int(row.folder_count) + int(folder_delta))
    if not row.capacity_bytes:
        row.capacity_bytes = await capacity_of(db, owner_type, owner_id)
    row.reconciled_at = app_time()
    await db.flush()
    view = _to_view(row)
    if commit:
        try:
            await db.commit()
        except Exception:  # noqa: BLE001 - 记账失败向上抛，由业务事务回滚
            await db.rollback()
            raise
    return view


async def soft_delete(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    size: int,
    *,
    commit: bool = False,
) -> QuotaView:
    """软删除记账：总量不变，只在 used / trash 之间搬移（PRD 规则 2）。"""
    return await add(
        db,
        owner_type,
        owner_id,
        -abs(int(size)),
        trash_delta=abs(int(size)),
        file_delta=-1,
        commit=commit,
    )


async def restore(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    size: int,
    *,
    commit: bool = False,
) -> QuotaView:
    """从回收站还原：总量不变，trash 减少。"""
    return await add(
        db,
        owner_type,
        owner_id,
        abs(int(size)),
        trash_delta=-abs(int(size)),
        file_delta=1,
        commit=commit,
    )


async def purge(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    size: int,
    *,
    commit: bool = False,
) -> QuotaView:
    """彻底删除：真正释放容量。"""
    return await add(
        db,
        owner_type,
        owner_id,
        0,
        trash_delta=-abs(int(size)),
        commit=commit,
    )


async def ensure_capacity(
    db: AsyncSession, owner_type: str, owner_id: int, add_bytes: int
) -> QuotaView:
    """容量校验（含回收站口径）：不足时抛 ``QUOTA_EXCEEDED``（409）。"""
    view = await account(db, owner_type, owner_id)
    if view.capacity and view.total + add_bytes > view.capacity:
        raise AppError("QUOTA_EXCEEDED", "已满 · 已暂停上传", 409)
    return view


async def reconcile(db: AsyncSession, owner_type: str, owner_id: int) -> QuotaView:
    """与 file_node 真值对账，重写账本（幂等）。"""
    live_bytes = await db.execute(
        select(func.coalesce(func.sum(FileNode.size), 0)).where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_(None),
            FileNode.is_dir.is_(False),
        )
    )
    trash_bytes = await db.execute(
        select(func.coalesce(func.sum(FileNode.size), 0)).where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_not(None),
            FileNode.is_dir.is_(False),
        )
    )
    file_count = await db.execute(
        select(func.count()).select_from(FileNode).where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_(None),
            FileNode.is_dir.is_(False),
        )
    )
    folder_count = await db.execute(
        select(func.count()).select_from(FileNode).where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_(None),
            FileNode.is_dir.is_(True),
        )
    )

    row = await _ensure_row(db, owner_type, owner_id)
    live = int(live_bytes.scalar_one() or 0)
    trash = int(trash_bytes.scalar_one() or 0)
    row.used_bytes = live + trash  # 含回收站
    row.trash_bytes = trash
    row.file_count = int(file_count.scalar_one() or 0)
    row.folder_count = int(folder_count.scalar_one() or 0)
    row.capacity_bytes = await capacity_of(db, owner_type, owner_id)
    row.reconciled_at = app_time()
    await db.flush()
    return _to_view(row)


def bar(view: QuotaView) -> dict[str, Any]:
    """给模板的进度条数据结构。"""
    return {
        "used": view.used,
        "trash": view.trash,
        "occupied": view.occupied,
        "cap": view.capacity,
        "pct": view.percent,
        "level": view.level,
        "label": f"{view.used_text} / {view.capacity_text}",
        "summary": view.summary,
        "banner": view.trash_banner,
    }


__all__ = [
    "QuotaView",
    "level",
    "account",
    "add",
    "soft_delete",
    "restore",
    "purge",
    "ensure_capacity",
    "reconcile",
    "capacity_of",
    "bar",
    "view_of",
    "LEVEL_OK",
    "LEVEL_WARN",
    "LEVEL_FULL",
]
