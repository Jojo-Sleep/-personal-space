"""后台权限隔离：只读审计员对写接口全 403，超管同样操作成功。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio

REVIEW_ITEM_ID = 1
TARGET_USER_ID = 2  # 陈舒


async def test_auditor_blocked_on_review_decide(auth_client):
    """只读审计员提交审核决策 → 403，且不返回审计结果。"""
    auditor = await auth_client("auditor@zhiyuan.dev")

    response = await auditor.post(
        f"/api/review/{REVIEW_ITEM_ID}/decide",
        json={"action": "approve", "reason_code": "IP.3"},
    )

    assert response.status_code == 403
    payload = response.json()
    assert payload["code"] == "FORBIDDEN"
    assert payload["data"] is None
    assert "只读" in payload["message"]


async def test_auditor_blocked_on_user_write(auth_client):
    """只读审计员调整配额 / 禁用账号 → 403。"""
    auditor = await auth_client("auditor@zhiyuan.dev")

    quota = await auditor.post(f"/api/admin/users/{TARGET_USER_ID}", json={"quota_gb": 30})
    status = await auditor.post(f"/api/admin/users/{TARGET_USER_ID}", json={"status": "disabled"})

    assert quota.status_code == 403
    assert status.status_code == 403


async def test_auditor_blocked_on_export(auth_client):
    """只读审计员导出 CSV → 403（导出属 audit:export；JSON 与页面两条路径都要拦）。"""
    auditor = await auth_client("auditor@zhiyuan.dev")

    api = await auditor.get("/api/admin/audit/export.csv")
    page = await auditor.get("/admin/audit/export.csv")

    assert api.status_code == 403
    assert api.json()["code"] == "FORBIDDEN"
    assert page.status_code == 403


async def test_auditor_cannot_kick_or_reset_password(auth_client):
    """只读审计员踢下线 / 重置密码 → 403。"""
    auditor = await auth_client("auditor@zhiyuan.dev")

    kick = await auditor.post(f"/api/admin/users/{TARGET_USER_ID}/kick")
    reset = await auditor.post(f"/api/admin/users/{TARGET_USER_ID}/reset-password")

    assert kick.status_code == 403
    assert reset.status_code == 403


async def test_superadmin_can_decide(auth_client):
    """超管同样决策 → 200，剩余条数递减。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.post(
        f"/api/review/{REVIEW_ITEM_ID}/decide",
        json={"action": "approve", "reason_code": "IP.3"},
    )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["ok"] is True
    assert payload["remaining"] == 16
    assert payload["action_label"] == "通过并还原"


async def test_superadmin_can_write_user(auth_client):
    """超管调整配额 → 200，返回新的配额视图。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.post(f"/api/admin/users/{TARGET_USER_ID}", json={"quota_gb": 30})

    assert response.status_code == 200
    user = response.json()["data"]["user"]
    assert user["quota_gb"] == 30.0
    assert user["status"] == "active"


async def test_superadmin_can_export(auth_client):
    """超管导出 CSV → 200，Content-Type 为 CSV，表头为中文案件字段，并返回导出行数。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/admin/audit/export.csv")

    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    assert "audit_" in response.headers.get("content-disposition", "")
    header = response.text.lstrip("\ufeff").splitlines()[0]
    assert "序号" in header and "本行哈希" in header
    assert int(response.headers["X-Export-Rows"]) > 0

    as_json = await admin.get("/api/admin/audit/export.csv")
    assert as_json.status_code == 200
    assert as_json.json()["data"]["rows"] > 0


async def test_documented_api_export_path_contract(auth_client):
    """架构 §6.2 契约路径 `GET /api/audit/export.csv` 必须可用且返回 CSV 流。"""
    admin = await auth_client("admin@zhiyuan.dev")
    auditor = await auth_client("auditor@zhiyuan.dev")

    response = await admin.get("/api/audit/export.csv")

    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    header = response.text.lstrip("\ufeff").splitlines()[0]
    assert "序号" in header

    denied = await auditor.get("/api/audit/export.csv")
    assert denied.status_code == 403


async def test_export_writes_itself_to_audit_chain(auth_client, dbsession):
    """P1-12：导出动作本身要落一条 AUDIT_EXPORTED（自记日志）。"""
    from sqlalchemy import func, select

    from app.models.admin import AuditLog

    admin = await auth_client("admin@zhiyuan.dev")
    before = await dbsession.execute(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "AUDIT_EXPORTED")
    )
    before_count = int(before.scalar_one())

    assert (await admin.get("/admin/audit/export.csv")).status_code == 200

    dbsession.expire_all()
    after = await dbsession.execute(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "AUDIT_EXPORTED")
    )
    assert int(after.scalar_one()) == before_count + 1


async def test_audit_page_hidden_from_group_admin_settings(auth_client):
    """组管理员没有 settings:view：/admin/settings → 403。"""
    ops = await auth_client("ops@zhiyuan.dev")

    response = await ops.get("/admin/settings")

    assert response.status_code == 403
