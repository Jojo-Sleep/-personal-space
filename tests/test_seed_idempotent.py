"""幂等种子：连跑两次 seed 行数不变，且核心数字与 PRD §7 一致。"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.db.base import Base
from app.db.seed import (
    TARGET_LIVE_BYTES,
    TARGET_TRASH_BYTES,
    TOTAL_AUDIT,
    TOTAL_FILE_NODES,
    TOTAL_NOTES,
    TOTAL_REVIEWS,
    TOTAL_SHARE_LINKS,
    TOTAL_USERS,
    ensure_seed,
)
from app.models import (
    AuditLog,
    FileNode,
    Note,
    ReviewItem,
    ShareLink,
    Space,
    User,
)

pytestmark = pytest.mark.asyncio

LIN_ID = 1


async def _counts(session: AsyncSession) -> dict[str, int]:
    """各表行数。"""
    models = {
        "user": User,
        "space": Space,
        "file_node": FileNode,
        "note": Note,
        "review_item": ReviewItem,
        "audit_log": AuditLog,
        "share_link": ShareLink,
    }
    result: dict[str, int] = {}
    for key, model in models.items():
        total = await session.execute(select(func.count()).select_from(model))
        result[key] = int(total.scalar_one())
    return result


async def test_seed_twice_keeps_row_counts(tmp_path, monkeypatch):
    """同一个库连跑两次 ensure_seed：第二次跳过，行数完全不变。"""
    monkeypatch.setattr(settings, "STORAGE_DIR", tmp_path / "files")
    monkeypatch.setattr(settings, "THUMB_DIR", tmp_path / "thumbs")
    db_path = tmp_path / "seed.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with maker() as session:
            first = await ensure_seed(session)
        first_counts = None
        async with maker() as session:
            first_counts = await _counts(session)

        async with maker() as session:
            second = await ensure_seed(session)
        async with maker() as session:
            second_counts = await _counts(session)
    finally:
        await engine.dispose()

    assert first.skipped is False
    assert second.skipped is True, "第二次 seed 应因版本一致而跳过"
    assert first_counts == second_counts


async def test_seed_matches_prd_numbers(tmp_path, monkeypatch):
    """核心行数与容量校准值（PRD §7.1–§7.7 / 架构 §4.1）。"""
    monkeypatch.setattr(settings, "STORAGE_DIR", tmp_path / "files")
    monkeypatch.setattr(settings, "THUMB_DIR", tmp_path / "thumbs")
    db_path = tmp_path / "seed.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with maker() as session:
            await ensure_seed(session)
        async with maker() as session:
            counts = await _counts(session)
            live = await session.execute(
                text(
                    "SELECT COALESCE(SUM(size),0) FROM file_node "
                    "WHERE owner_type='user' AND owner_id=:oid "
                    "AND deleted_at IS NULL AND is_dir=0"
                ),
                {"oid": LIN_ID},
            )
            trash = await session.execute(
                text(
                    "SELECT COALESCE(SUM(size),0) FROM file_node "
                    "WHERE owner_type='user' AND owner_id=:oid "
                    "AND deleted_at IS NOT NULL AND is_dir=0"
                ),
                {"oid": LIN_ID},
            )
            live_bytes = int(live.scalar() or 0)
            trash_bytes = int(trash.scalar() or 0)
    finally:
        await engine.dispose()

    assert counts["user"] == TOTAL_USERS == 36
    assert counts["space"] == 4
    assert counts["note"] == TOTAL_NOTES == 96
    assert counts["review_item"] == TOTAL_REVIEWS == 17
    assert counts["share_link"] == TOTAL_SHARE_LINKS == 8
    assert counts["file_node"] == TOTAL_FILE_NODES == 380
    assert counts["audit_log"] == TOTAL_AUDIT == 1284
    assert live_bytes == TARGET_LIVE_BYTES == 13_314_004_992
    assert trash_bytes == TARGET_TRASH_BYTES
