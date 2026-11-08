"""审计哈希链：相邻行衔接、首行 prev_hash 全 0、决策后追加带 reason_code 的记录。"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from app.models.admin import AuditLog
from app.services import audit as audit_service

pytestmark = pytest.mark.asyncio

ZERO_HASH = "0" * 64


async def _count(dbsession) -> int:
    """审计总条数。"""
    result = await dbsession.execute(select(func.count()).select_from(AuditLog))
    return int(result.scalar_one())


async def test_chain_has_no_break(dbsession):
    """相邻两行 a.hash == b.prev_hash，无断裂。"""
    result = await dbsession.execute(
        text(
            "SELECT COUNT(*) FROM audit_log a JOIN audit_log b ON b.seq = a.seq + 1 "
            "WHERE a.hash <> b.prev_hash"
        )
    )
    broken = int(result.scalar() or 0)

    assert broken == 0, f"哈希链断裂 {broken} 处"


async def test_first_row_prev_hash_is_zero(dbsession):
    """seq=1 的 prev_hash 是 64 个 0。"""
    result = await dbsession.execute(text("SELECT prev_hash FROM audit_log WHERE seq = 1"))
    first = result.scalar_one()

    assert first == ZERO_HASH
    assert len(first) == 64


async def test_chain_verifies_end_to_end(dbsession):
    """整链重算通过，且条数 1,284。"""
    verified = await audit_service.verify_chain(dbsession)

    assert verified.ok is True
    assert verified.broken_seq is None
    assert verified.count == 1284
    assert await _count(dbsession) == 1284


async def test_decision_appends_reason_coded_entry(auth_client, dbsession):
    """审核决策后新增一条带 reason_code 的审计，且链仍闭合。"""
    admin = await auth_client("admin@zhiyuan.dev")
    before_count = await _count(dbsession)
    tail = await dbsession.execute(
        text("SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1")
    )
    last_seq, last_hash = tail.one()

    response = await admin.post(
        "/api/review/1/decide", json={"action": "restrict", "reason_code": "IP.3"}
    )
    assert response.status_code == 200

    dbsession.expire_all()
    after_count = await _count(dbsession)
    assert after_count == before_count + 1

    newest = (
        await dbsession.execute(select(AuditLog).order_by(AuditLog.seq.desc()).limit(1))
    ).scalar_one()
    assert newest.seq == last_seq + 1
    assert newest.prev_hash == last_hash
    assert newest.reason_code == "IP.3"
    assert newest.action == audit_service.ACT_DECISION_APPLIED
    assert newest.target_id == 1

    verified = await audit_service.verify_chain(dbsession)
    assert verified.ok is True, f"追加后哈希链断裂于 seq={verified.broken_seq}"
    assert verified.count == after_count
