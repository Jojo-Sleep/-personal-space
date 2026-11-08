"""接口层补充覆盖：待办、重命名/移动、回收站清空、下载、审核批量/跳过、链接状态、空间管理、后台详情。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.file import FileNode

pytestmark = pytest.mark.asyncio

LIN_ID = 1


async def _node_id(db_session, name: str, *, is_dir: bool = False) -> int:
    result = await db_session.execute(
        select(FileNode.id).where(
            FileNode.owner_type == "user",
            FileNode.owner_id == LIN_ID,
            FileNode.name == name,
            FileNode.is_dir.is_(is_dir),
        )
    )
    return int(result.scalars().first())


# ---------------------------------------------------------------------------
# 待办 / 占位埋点
# ---------------------------------------------------------------------------


async def test_todo_create_and_toggle(auth_client):
    """新增待办 → 勾选 → 进度接口返回真实 done/total。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    created = await http_client.post("/api/todos", json={"title": "QA 待办事项"})
    assert created.status_code == 200
    payload = created.json()["data"]
    assert payload["title"] == "QA 待办事项"
    total_before = payload["progress"]["total"]
    assert total_before == 5, "种子里 4 条待办，新增后应为 5"

    toggled = await http_client.post(f"/api/todos/{payload['id']}", json={"done": True})
    assert toggled.status_code == 200
    assert toggled.json()["data"]["done"] is True
    assert toggled.json()["data"]["progress"]["done"] == 4


async def test_placeholder_click_writes_activity(auth_client, dbsession):
    """占位功能点击写一条 PLACEHOLDER_CLICKED 活动。"""
    from sqlalchemy import func

    from app.models.ops import ActivityLog

    http_client = await auth_client("lin@zhiyuan.dev")
    before = await dbsession.execute(
        select(func.count())
        .select_from(ActivityLog)
        .where(ActivityLog.action == "PLACEHOLDER_CLICKED")
    )
    before_count = int(before.scalar_one())

    response = await http_client.post(
        "/api/placeholder", json={"feature": "Passkey 登录", "dependency": "WebAuthn"}
    )

    assert response.status_code == 200
    body = response.json()["data"]
    assert "演示版说明" in body["message"]
    assert "Passkey 登录" in body["message"]

    dbsession.expire_all()
    after = await dbsession.execute(
        select(func.count())
        .select_from(ActivityLog)
        .where(ActivityLog.action == "PLACEHOLDER_CLICKED")
    )
    assert int(after.scalar_one()) == before_count + 1


# ---------------------------------------------------------------------------
# 文件的改名 / 移动 / 详情 / 下载 / 清空回收站
# ---------------------------------------------------------------------------


async def test_rename_and_move_file(auth_client, dbsession):
    """重命名与移动都生效（移动后 parent_id 指向新目录）。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    upload = await http_client.post(
        "/api/files/upload",
        files={"file": ("qa-rename.txt", b"rename-me", "text/plain")},
        data={"owner_type": "user"},
    )
    node_id = upload.json()["data"]["node_id"]
    target_dir = await _node_id(dbsession, "备份", is_dir=True)

    renamed = await http_client.post(
        f"/api/files/{node_id}", json={"action": "rename", "name": "qa-改名后.txt"}
    )
    assert renamed.status_code == 200

    moved = await http_client.post(
        f"/api/files/{node_id}", json={"action": "move", "parent_id": target_dir}
    )
    assert moved.status_code == 200

    detail = await http_client.get(f"/api/files/{node_id}")
    body = detail.json()["data"]
    assert body["name"] == "qa-改名后.txt"
    crumbs = [crumb["name"] for crumb in body["breadcrumb"]]
    assert crumbs[0] == "云空间"
    assert crumbs[-2] == "备份", f"移动后父级面包屑应为 备份，实际 {crumbs}"
    assert crumbs[-1] == "qa-改名后.txt"

    listing = await http_client.get(f"/api/files?folder={target_dir}")
    assert "qa-改名后.txt" in {item["name"] for item in listing.json()["data"]["items"]}


async def test_file_detail_has_breadcrumb_and_image_size(auth_client, dbsession):
    """抽屉详情：面包屑 3 级 + 图片宽高。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    node_id = await _node_id(dbsession, "首页_深色模式.png")

    response = await http_client.get(f"/api/files/{node_id}")

    assert response.status_code == 200
    data = response.json()["data"]
    # 面包屑 = 云空间 / 设计稿 / 2026-Q4 / 文件自身
    assert [crumb["name"] for crumb in data["breadcrumb"]] == [
        "云空间",
        "设计稿",
        "2026-Q4",
        "首页_深色模式.png",
    ]
    assert data["breadcrumb"][-1]["current"] is True
    assert (data["image_w"], data["image_h"]) == (2400, 1600)
    assert data["shared"] is True


async def test_download_returns_attachment(auth_client, dbsession):
    """应用内下载：200 + attachment + 有内容。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    node_id = await _node_id(dbsession, "周会纪要.md")

    response = await http_client.get(f"/api/files/{node_id}/download")

    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert response.content


async def test_empty_trash_frees_quota(auth_client):
    """清空回收站：freed_bytes 等于回收站体积，occupied 同步下降。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    before = (await http_client.get("/api/files")).json()["data"]["quota"]
    assert before["trash"] > 0

    response = await http_client.post("/api/files/trash/empty", json={"owner_type": "user"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["freed_bytes"] == before["trash"]
    assert data["quota"]["occupied"] == before["occupied"] - before["trash"]
    assert data["quota"]["trash"] == 0


# ---------------------------------------------------------------------------
# 审核：详情 / 批量 / 跳过
# ---------------------------------------------------------------------------


async def test_review_detail_api(auth_client):
    """审核单条详情接口返回队列、信号、上传者历史。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/api/review/1")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["file_name"] == "2026_品牌视觉提案.pdf"
    assert data["queue_label"] == "涉嫌侵权举报"
    assert data["signals"]
    assert "warnings" in data["history"]


async def test_review_batch_decide(auth_client):
    """批量决策：processed 计数正确，剩余条数同步减少。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.post(
        "/api/review/batch",
        json={"ids": [2, 3], "action": "restrict", "reason_code": "ABUSE.1"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["processed"] == 2
    assert data["remaining"] == 15


async def test_review_skip_does_not_change_status(auth_client, dbsession):
    """跳过只前进，不改动条目状态。"""
    from app.models.admin import ReviewItem

    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.post("/api/review/4/skip")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["position"] >= 1
    assert data["total"] == 17

    dbsession.expire_all()
    item = await dbsession.get(ReviewItem, 4)
    assert item.status == "pending"


async def test_review_decide_requires_reason_code(auth_client):
    """缺理由码 → 422（不允许无理由处置）。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.post(
        "/api/review/5/decide", json={"action": "approve", "reason_code": ""}
    )

    assert response.status_code == 422
    assert "理由码" in response.json()["message"]


async def test_decided_item_cannot_be_decided_twice(auth_client):
    """已处理条目再决策 → 409 CONFLICT。"""
    admin = await auth_client("admin@zhiyuan.dev")
    first = await admin.post(
        "/api/review/6/decide", json={"action": "escalate", "reason_code": "OPS.2"}
    )
    assert first.status_code == 200

    second = await admin.post(
        "/api/review/6/decide", json={"action": "delete", "reason_code": "IP.1"}
    )

    assert second.status_code == 409
    assert second.json()["code"] == "CONFLICT"


# ---------------------------------------------------------------------------
# 分享链接状态 / 空间管理 / 后台详情
# ---------------------------------------------------------------------------


async def test_disable_share_link_closes_public_page(auth_client):
    """停用链接后 /s/{code} 立即失效（404）。"""
    owner = await auth_client("lin@zhiyuan.dev")

    disabled = await owner.post("/api/shares/1/status", json={"status": "disabled"})
    assert disabled.status_code == 200
    assert disabled.json()["data"]["status"] == "disabled"

    public = await owner.get("/s/design-a7f3")
    assert public.status_code == 404


async def test_create_space_makes_creator_owner(auth_client):
    """新建空间：创建者成为 Owner，可访问详情页。"""
    user = await auth_client("lin@zhiyuan.dev")

    created = await user.post("/api/spaces", json={"name": "QA 验证空间", "description": "临时"})
    assert created.status_code == 200
    space_id = created.json()["data"]["space_id"]

    page = await user.get(f"/spaces/{space_id}")
    assert page.status_code == 200
    assert "QA 验证空间" in page.text
    assert "所有者" in page.text


async def test_invite_returns_placeholder_url(auth_client):
    """邀请成员是占位实现：返回可复制的邀请链接 + 演示说明。"""
    owner = await auth_client("lin@zhiyuan.dev")

    response = await owner.post("/api/spaces/1/invite")

    assert response.status_code == 200
    data = response.json()["data"]
    assert "/join/1-" in data["invite_url"]
    assert "演示版说明" in data["message"]


async def test_remove_member_updates_count(auth_client):
    """移除成员：member_count 减少，成员表不再出现。"""
    owner = await auth_client("lin@zhiyuan.dev")

    removed = await owner.delete("/api/spaces/1/members/3")

    assert removed.status_code == 200
    assert removed.json()["data"]["member_count"] == 6, "设计共建 7 人移除 1 人应为 6"

    page = await owner.get("/spaces/1")
    assert "周野" not in page.text


async def test_admin_stats_api(auth_client):
    """G1 聚合接口：4 张 KPI + 队列 + 风险。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/api/admin/stats")

    assert response.status_code == 200
    data = response.json()["data"]
    assert len(data["kpis"]) == 4
    assert {kpi["key"] for kpi in data["kpis"]} == {
        "active_users",
        "files_total",
        "storage",
        "pending",
    }
    assert len(data["queues"]) == 4


async def test_admin_user_detail_api(auth_client):
    """G2 抽屉：账号信息 + 最近登录 + 占用前 5 大文件。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/api/admin/users/1/detail")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["display_name"] == "林知远"
    assert data["quota_text"].startswith("12.4 GB / 20 GB")
    assert len(data["files"]) <= 5
    assert isinstance(data["logins"], list)


async def test_audit_verify_api(auth_client):
    """全链校验接口：1,284 条，无断裂。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.post("/api/admin/audit/verify")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["ok"] is True
    assert data["count"] == 1284
    assert data["broken_seq"] is None


async def test_dropbox_upload_delivers_without_leaking(client, dbsession):
    """投递箱上传：303 回 done 态，且页面仍不列出任何文件名。"""
    from sqlalchemy import func

    from app.models.file import FileNode

    before = await dbsession.execute(
        select(func.count()).select_from(FileNode).where(FileNode.owner_type == "space")
    )
    before_count = int(before.scalar_one())

    response = await client.post(
        "/s/hw-3k9d/upload",
        files={"file": ("qa-作业.pdf", b"%PDF-1.4 qa", "application/pdf")},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/s/hw-3k9d?done=1"

    done = await client.get("/s/hw-3k9d?done=1")
    assert done.status_code == 200
    assert "qa-作业.pdf" not in done.text

    dbsession.expire_all()
    after = await dbsession.execute(
        select(func.count()).select_from(FileNode).where(FileNode.owner_type == "space")
    )
    assert int(after.scalar_one()) == before_count + 1, "投递的文件应落到空间根目录"
