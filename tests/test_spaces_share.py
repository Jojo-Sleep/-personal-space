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
from conftest import LIN_EMAIL, VIEWER_EMAIL, data_of, err_of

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


# ---------------------------------------------------------------------------
# R8：成员侧链接卡给出提取码 / 归属；R9：PATCH 改设置
# ---------------------------------------------------------------------------


async def _links_of(auth_client, space_id: int = SPACE_ID) -> dict[str, dict]:
    """`GET /api/spaces/{id}` 的 `links`，按 `code` 索引。"""
    owner = await auth_client(LIN_EMAIL)
    data = data_of(await owner.get(f"/api/spaces/{space_id}"))
    return {link["code"]: link for link in data["links"]}


async def test_link_payload_exposes_access_code_and_owner(auth_client):
    """`design-a7f3`（需码）带 `access_code=4826`；`hw-3k9d`（无码）为 `None`。

    `space_id` 是"这条链接属于哪个空间"——`hw-3k9d` 属于空间 2 却挂在空间 1 的
    列表上，前端靠它把这卡置为「只能查看」。
    """
    links = await _links_of(auth_client)

    design = links[SHARE_CODE]
    assert design["need_code"] is True
    assert design["access_code"] == "4826", "成员侧必须能看到提取码，否则无法告知访客"
    assert design["space_id"] == SPACE_ID
    assert design["node_id"] is None

    dropbox = links[DROPBOX_CODE]
    assert dropbox["need_code"] is False
    assert dropbox["access_code"] is None, "不需提取码时恒为 None"
    assert dropbox["space_id"] == 2, "投递箱属于空间 2（演示数据跨空间挂载）"


async def test_public_share_payload_never_leaks_access_code(client):
    """公开路由响应里不得出现 `access_code` 字段，也不得出现码值本身。

    这是 R8 的安全边界：`_link_payload` 加了 `access_code` 之后，
    一旦有人把它复用到 `app/api/share.py`，提取码机制就整体作废。
    """
    for code in (SHARE_CODE, DROPBOX_CODE):
        gate = await client.get(f"/api/share/{code}")
        assert gate.status_code == 200
        assert "access_code" not in gate.text, f"{code} 的公开响应泄露了 access_code 字段"
        assert '"4826"' not in gate.text, f"{code} 的公开响应泄露了码值"

    # 验证后进入 browse 态，仍然不能出现
    data_of(await client.post(f"/api/share/{SHARE_CODE}/verify", json={"access_code": "4826"}))
    browsed = await client.get(f"/api/share/{SHARE_CODE}")
    assert browsed.status_code == 200
    assert "access_code" not in browsed.text
    assert '"4826"' not in browsed.text


async def test_patch_share_requires_reshare_privilege(auth_client):
    """只读成员（李潇）改设置 → 403；不存在的链接 → 404。"""
    viewer = await auth_client(VIEWER_EMAIL)

    forbidden = await viewer.patch("/api/shares/1", json={"title": "偷改"})

    assert forbidden.status_code == 403
    assert err_of(forbidden)["code"] == "FORBIDDEN"

    missing = await viewer.patch("/api/shares/9999", json={"title": "偷改"})
    assert missing.status_code == 404


async def test_patch_share_updates_mode_and_expiry(auth_client):
    """改 `mode` 后 `mode_text` 立刻变；`expires_in=0` → `expires_at is None`。"""
    owner = await auth_client(LIN_EMAIL)

    updated = data_of(
        await owner.patch("/api/shares/1", json={"mode": "download", "expires_in": 0})
    )
    share = updated["share"]

    assert share["mode"] == "download"
    assert share["mode_text"] == "可下载"
    assert share["mode_upload"] is False
    assert share["expires_at"] is None, "0 = 不限期"
    assert share["expiry_text"] == "不限期"
    assert share["access_code"] == "4826", "没动提取码就不该变"

    # 再拉一次空间详情，确认列表里也是新值（不是只在响应里改）
    links = await _links_of(auth_client)
    assert links[SHARE_CODE]["mode"] == "download"
    assert links[SHARE_CODE]["expiry_text"] == "不限期"


async def test_patch_share_turns_off_access_code(client, auth_client):
    """`need_code=false` → 提取码清空，公开页直接进 `browse` 态。"""
    owner = await auth_client(LIN_EMAIL)

    updated = data_of(await owner.patch("/api/shares/1", json={"need_code": False}))

    assert updated["share"]["need_code"] is False
    assert updated["share"]["access_code"] is None, "关掉提取码必须清空旧码"

    state = data_of(await client.get(f"/api/share/{SHARE_CODE}"))
    assert state["state"] == "browse", "不需要提取码时不该再进 gate 态"
    assert state["link"]["need_code"] is False


async def test_patch_share_reset_code_changes_it(client, auth_client):
    """`reset_code=true` → 换一个新码，旧码 verify 失败。"""
    owner = await auth_client(LIN_EMAIL)

    old_code = (await _links_of(auth_client))[SHARE_CODE]["access_code"]
    assert old_code == "4826"

    updated = data_of(await owner.patch("/api/shares/1", json={"reset_code": True}))
    new_code = updated["share"]["access_code"]

    assert new_code is not None
    assert new_code != old_code, "重置必须换一个码"
    assert len(new_code) == 4 and new_code.isdigit()

    stale = data_of(
        await client.post(f"/api/share/{SHARE_CODE}/verify", json={"access_code": old_code})
    )
    assert stale["ok"] is False, "旧码必须立刻失效"

    fresh = data_of(
        await client.post(f"/api/share/{SHARE_CODE}/verify", json={"access_code": new_code})
    )
    assert fresh["ok"] is True


async def test_patch_share_rejects_illegal_values(auth_client):
    """`mode` / `expires_in` / `title` 非法值一律 422 `VALIDATION_ERROR`。"""
    owner = await auth_client(LIN_EMAIL)

    bad_mode = await owner.patch("/api/shares/1", json={"mode": "admin"})
    assert bad_mode.status_code == 422
    assert err_of(bad_mode)["code"] == "VALIDATION_ERROR"

    bad_expiry = await owner.patch("/api/shares/1", json={"expires_in": 5})
    assert bad_expiry.status_code == 422

    empty_title = await owner.patch("/api/shares/1", json={"title": "   "})
    assert empty_title.status_code == 422

    long_title = await owner.patch("/api/shares/1", json={"title": "长" * 121})
    assert long_title.status_code == 422
