"""共享空间（D4/M4）与公开分享页（`/api/share/{code}` 四态）。

分享页从 SSR 表单改成了 Vue 页面 + JSON 接口（迁移设计 §6.3），
所以「提取码正确」这件事不再体现在 303 跳转上，而是：
`POST /api/share/{code}/verify` → `Set-Cookie zs_share_{code}` → 再取 `GET /api/share/{code}`
得到 `state=browse`。安全语义（resolve → need_code → grant → mode）完全没变。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.space import SpaceMember
from conftest import LIN_EMAIL, VIEWER_EMAIL, data_of

pytestmark = pytest.mark.asyncio

SPACE_ID = 1  # 设计共建
OWNER_USER_ID = 1  # 林知远
CHEN_USER_ID = 2  # 陈舒（editor）
ZHOU_USER_ID = 3  # 周野
SHARE_CODE = "design-a7f3"
DROPBOX_CODE = "hw-3k9d"


async def _role_of(db_session, user_id: int) -> str:
    """查空间成员角色。"""
    result = await db_session.execute(
        select(SpaceMember.role).where(
            SpaceMember.space_id == SPACE_ID, SpaceMember.user_id == user_id
        )
    )
    return str(result.scalar_one())


# ---------------------------------------------------------------------------
# 成员管理
# ---------------------------------------------------------------------------


async def test_owner_can_change_member_role(auth_client, dbsession):
    """Owner 把陈舒从 editor 改成 viewer：接口返回新徽章，详情与库都生效。"""
    owner = await auth_client(LIN_EMAIL)
    assert await _role_of(dbsession, CHEN_USER_ID) == "editor"

    data = data_of(
        await owner.post(
            f"/api/spaces/{SPACE_ID}/members/{CHEN_USER_ID}", json={"role": "viewer"}
        )
    )

    assert data["badge"] == {"role": "viewer", "label": "只读"}

    dbsession.expire_all()
    assert await _role_of(dbsession, CHEN_USER_ID) == "viewer"

    detail = data_of(await owner.get(f"/api/spaces/{SPACE_ID}"))
    roles = {row["display_name"]: row["role"] for row in detail["members"]}
    assert roles["陈舒"] == "viewer"


async def test_owner_cannot_be_downgraded(auth_client):
    """把 Owner 降级 → 403「所有者不可降级」。"""
    owner = await auth_client(LIN_EMAIL)

    response = await owner.post(
        f"/api/spaces/{SPACE_ID}/members/{OWNER_USER_ID}", json={"role": "viewer"}
    )

    assert response.status_code == 403
    assert "所有者不可降级" in response.json()["message"]


async def test_viewer_cannot_manage_members(auth_client):
    """李潇（viewer）改他人角色 → 403。"""
    viewer = await auth_client(VIEWER_EMAIL)

    response = await viewer.post(
        f"/api/spaces/{SPACE_ID}/members/{ZHOU_USER_ID}", json={"role": "admin"}
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


async def test_remove_member_updates_count_and_list(auth_client):
    """移除成员：member_count 减少，成员表不再出现该人。"""
    owner = await auth_client(LIN_EMAIL)

    removed = data_of(await owner.delete(f"/api/spaces/{SPACE_ID}/members/{ZHOU_USER_ID}"))

    assert removed["member_count"] == 6, "设计共建 7 人移除 1 人应为 6"

    detail = data_of(await owner.get(f"/api/spaces/{SPACE_ID}"))
    assert "周野" not in [row["display_name"] for row in detail["members"]]


async def test_space_detail_flags_permissions_per_role(auth_client):
    """同一张空间卡，Owner 可管理、viewer 只能看（`can_manage` / `can_reshare`）。"""
    owner = await auth_client(LIN_EMAIL)
    viewer = await auth_client(VIEWER_EMAIL)

    owner_card = data_of(await owner.get(f"/api/spaces/{SPACE_ID}"))["card"]
    viewer_card = data_of(await viewer.get(f"/api/spaces/{SPACE_ID}"))["card"]

    assert owner_card["can_manage"] is True and owner_card["can_reshare"] is True
    assert viewer_card["can_manage"] is False
    assert viewer_card["is_member"] is True, "viewer 仍是成员，应看到成员表"


# ---------------------------------------------------------------------------
# 公开分享页四态
# ---------------------------------------------------------------------------


async def test_share_gate_hides_file_names(client):
    """gate 态不泄露任何文件名（安全语义与 SSR 版一致）。"""
    data = data_of(await client.get(f"/api/share/{SHARE_CODE}"))

    assert data["state"] == "gate"
    assert data["items"] == []
    assert data["link"]["need_code"] is True


async def test_share_wrong_code_decrements_until_blocked(client):
    """连续错 5 次：`remaining` 递减到 0，之后 gate 态标记 `blocked`。"""
    remainings = []
    for _ in range(5):
        data = data_of(
            await client.post(f"/api/share/{SHARE_CODE}/verify", json={"access_code": "0000"})
        )
        remainings.append(data["remaining"])

    assert remainings == [4, 3, 2, 1, 0]

    state = data_of(await client.get(f"/api/share/{SHARE_CODE}"))
    assert state["attempts_left"] == 0
    assert state["blocked"] is True, "试错用尽后 gate 态要置灰提交按钮"


async def test_share_correct_code_opens_browse_without_download(client):
    """正确提取码（4826）→ browse 态，能看到文件但**没有下载**权限。"""
    verified = data_of(
        await client.post(f"/api/share/{SHARE_CODE}/verify", json={"access_code": "4826"})
    )
    assert verified["ok"] is True

    state = data_of(await client.get(f"/api/share/{SHARE_CODE}"))

    assert state["state"] == "browse"
    assert state["can_download"] is False, "仅预览模式不允许下载"
    items = state["items"]
    assert len(items) == 7, f"设计共建根目录应有 7 项，实际 {len(items)}"
    assert any(item["is_dir"] for item in items), "应能看到 2026-Q4 目录"
    assert all(item["size_text"] for item in items), "每项都要有体积文案（前端不格式化）"
    assert all(item["icon"] for item in items), "每项都要有图标名（Icon.vue 的枚举键）"


async def test_share_deliver_box_lists_no_file_names_and_accepts_upload(client, dbsession):
    """投递箱：`deliver` 态不列任何文件名；上传后仍不列（只回 ok + 文件名）。"""
    from app.models.file import FileNode

    state = data_of(await client.get(f"/api/share/{DROPBOX_CODE}"))
    assert state["state"] == "deliver"
    assert state["items"] == []

    uploaded = data_of(
        await client.post(
            f"/api/share/{DROPBOX_CODE}/upload",
            files={"file": ("qa-作业.pdf", b"%PDF-1.4 qa", "application/pdf")},
        )
    )
    assert uploaded == {"ok": True, "filename": "qa-作业.pdf"}

    after = data_of(await client.get(f"/api/share/{DROPBOX_CODE}"))
    assert after["items"] == [], "投递箱永远不列出文件（含刚上传的那份）"

    dbsession.expire_all()
    node = (
        await dbsession.execute(
            select(FileNode).where(
                FileNode.owner_type == "space",
                FileNode.owner_id == 2,
                FileNode.name == "qa-作业.pdf",
            )
        )
    ).scalars().first()
    assert node is not None, "投递的文件应落到空间根目录"


async def test_preview_link_download_is_404(client):
    """仅预览模式的链接，下载端点一律 404（不泄露节点是否存在）。"""
    response = await client.get(f"/api/share/{SHARE_CODE}/download/1")

    assert response.status_code == 404


async def test_disabled_link_becomes_invalid(client, auth_client):
    """停用链接后公开页立刻进入 `invalid` 态（HTTP 仍 200）。"""
    owner = await auth_client(LIN_EMAIL)

    disabled = data_of(
        await owner.post("/api/shares/1/status", json={"status": "disabled"})
    )
    assert disabled["status"] == "disabled"

    state = data_of(await client.get(f"/api/share/{SHARE_CODE}"))
    assert state["state"] == "invalid"
    assert state["link"] is None
