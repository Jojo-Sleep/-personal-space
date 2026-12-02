"""单文件「凭链接在线编辑」：创建 → 读取 → 带版本保存 → 冲突 → 边界。

与 `test_spaces_share.py` 的分工：
- 那边测四态（gate/browse/deliver）、提取码、成员侧链接卡；
- 这里只测新增的 `edit` 模式：`GET/PUT /api/share/{code}/files/{node_id}/content`。

并发策略是**版本校验 + 冲突提示**（不做实时协同），所以核心断言是
「拿旧 version 保存 → 409，且新 version 随错误一起返回」。
"""

from __future__ import annotations

import pytest

from conftest import LIN_EMAIL, data_of, err_of

pytestmark = pytest.mark.asyncio

SPACE_ID = 1  # 设计共建
EDIT_MODE_TEXT = "凭链接可在线编辑，保存即覆盖原文件"


async def _upload(owner, files=None, data=None) -> dict:
    """上传一个文件，返回接口载荷。"""
    payload = files or {"file": ("qa-edit.txt", "第一版内容\n".encode(), "text/plain")}
    return data_of(await owner.post("/api/files/upload", files=payload, data=data or {}))


async def _create_share(owner, *, node_id=None, space_id=None, **extra) -> dict:
    """创建分享链接（默认 edit 模式、不限期）。"""
    body = {
        "title": "一起编辑",
        "mode": "edit",
        "expires_in": 0,
        "need_code": False,
        **extra,
    }
    if node_id is not None:
        body["node_id"] = node_id
    if space_id is not None:
        body["space_id"] = space_id
    return data_of(await owner.post("/api/shares", json=body))["share"]


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


async def test_edit_link_browse_and_roundtrip(auth_client, client):
    """单文件 edit 链接：browse 态带 can_edit；读取带 version；保存后版本变化。"""
    owner = await auth_client(LIN_EMAIL)
    node_id = (await _upload(owner))["node_id"]
    share = await _create_share(owner, node_id=node_id)
    code = share["code"]
    assert share["mode"] == "edit"

    state = data_of(await client.get(f"/api/share/{code}"))
    assert state["state"] == "browse"
    assert state["can_edit"] is True
    assert state["can_download"] is False
    assert state["link"]["mode_text"] == EDIT_MODE_TEXT
    assert [item["id"] for item in state["items"]] == [node_id]

    first = data_of(await client.get(f"/api/share/{code}/files/{node_id}/content"))
    assert first["kind"] == "text"
    assert first["editable"] is True
    assert "第一版内容" in first["text"]
    assert first["version"]

    saved = data_of(
        await client.put(
            f"/api/share/{code}/files/{node_id}/content",
            json={"text": "第二版内容\n", "version": first["version"]},
        )
    )
    assert saved["ok"] is True
    assert saved["kind"] == "text"
    assert saved["version"] != first["version"], "内容变了，版本令牌必须变"

    second = data_of(await client.get(f"/api/share/{code}/files/{node_id}/content"))
    assert second["text"].strip() == "第二版内容"
    assert second["version"] == saved["version"], "保存返回的版本应等于再次读取的版本"


async def test_stale_version_returns_conflict(auth_client, client):
    """用旧 version 保存 → 409 CONFLICT，并带回最新 version；内容不被覆盖。"""
    owner = await auth_client(LIN_EMAIL)
    node_id = (await _upload(owner))["node_id"]
    code = (await _create_share(owner, node_id=node_id))["code"]

    current = data_of(await client.get(f"/api/share/{code}/files/{node_id}/content"))
    old_version = current["version"]

    data_of(
        await client.put(
            f"/api/share/{code}/files/{node_id}/content",
            json={"text": "别人的改动\n", "version": old_version},
        )
    )

    response = await client.put(
        f"/api/share/{code}/files/{node_id}/content",
        json={"text": "我的改动\n", "version": old_version},
    )
    assert response.status_code == 409
    body = err_of(response)
    assert body["code"] == "CONFLICT"
    assert "被别人改过" in body["message"]
    latest_version = body["data"]["version"]
    assert latest_version != old_version

    after = data_of(await client.get(f"/api/share/{code}/files/{node_id}/content"))
    assert after["text"].strip() == "别人的改动", "冲突的保存不得落盘"
    assert after["version"] == latest_version

    # 带着最新版本再保存一次即可（覆盖别人的改动）
    data_of(
        await client.put(
            f"/api/share/{code}/files/{node_id}/content",
            json={"text": "我的改动\n", "version": latest_version},
        )
    )


async def test_word_edit_keeps_version_consistent(auth_client, client):
    """Word 富文本保存：返回的 version 必须与再读一次一致（docx 往返不漂移）。"""
    owner = await auth_client(LIN_EMAIL)
    node_id = data_of(
        await owner.post(
            "/api/files/doc", json={"kind": "word", "name": "qa-share-edit.docx"}
        )
    )["node_id"]
    code = (await _create_share(owner, node_id=node_id))["code"]

    first = data_of(await client.get(f"/api/share/{code}/files/{node_id}/content"))
    assert first["kind"] == "word"
    assert first["editable"] is True

    saved = data_of(
        await client.put(
            f"/api/share/{code}/files/{node_id}/content",
            json={
                "html": '<p><span style="font-weight: 700">加粗</span> 共享文档</p>',
                "version": first["version"],
            },
        )
    )
    assert saved["kind"] == "word"

    second = data_of(await client.get(f"/api/share/{code}/files/{node_id}/content"))
    assert "共享文档" in second["text"]
    assert second["version"] == saved["version"], "保存返回的版本应等于再次读取的版本"


# ---------------------------------------------------------------------------
# 边界：模式 / 归属 / 提取码 / 停用
# ---------------------------------------------------------------------------


async def test_preview_link_has_no_content_endpoint(auth_client, client):
    """非 edit 模式：浏览页 can_edit=false，内容端点一律 404。"""
    owner = await auth_client(LIN_EMAIL)
    node_id = (await _upload(owner))["node_id"]
    share = await _create_share(owner, node_id=node_id, mode="preview")
    code = share["code"]

    state = data_of(await client.get(f"/api/share/{code}"))
    assert state["state"] == "browse"
    assert state["can_edit"] is False

    response = await client.get(f"/api/share/{code}/files/{node_id}/content")
    assert response.status_code == 404
    assert err_of(response)["code"] == "NOT_FOUND"


async def test_node_link_cannot_touch_other_file(auth_client, client):
    """单文件链接只能编辑它自己指向的节点；同空间的其他文件一律 404。"""
    owner = await auth_client(LIN_EMAIL)
    node_id = (await _upload(owner))["node_id"]
    other_id = (
        await _upload(owner, {"file": ("qa-other.txt", b"other", "text/plain")})
    )["node_id"]
    code = (await _create_share(owner, node_id=node_id))["code"]

    response = await client.get(f"/api/share/{code}/files/{other_id}/content")
    assert response.status_code == 404


async def test_space_edit_link_covers_space_nodes_only(auth_client, client):
    """空间级 edit 链接：能编辑该空间的文件，碰不到链接创建者的个人文件。"""
    owner = await auth_client(LIN_EMAIL)
    space_node = (
        await _upload(
            owner,
            {"file": ("qa-space.txt", b"space content", "text/plain")},
            {"owner_type": "space", "owner_id": str(SPACE_ID)},
        )
    )["node_id"]
    personal_node = (await _upload(owner))["node_id"]
    code = (await _create_share(owner, space_id=SPACE_ID))["code"]

    space_content = data_of(
        await client.get(f"/api/share/{code}/files/{space_node}/content")
    )
    assert "space content" in space_content["text"]

    denied = await client.get(f"/api/share/{code}/files/{personal_node}/content")
    assert denied.status_code == 404


async def test_need_code_blocks_content_until_verified(auth_client, client):
    """需要提取码：未通过前内容端点 403（而不是泄露内容）；通过后可读。"""
    owner = await auth_client(LIN_EMAIL)
    node_id = (await _upload(owner))["node_id"]
    share = await _create_share(owner, node_id=node_id, need_code=True)
    code = share["code"]
    assert share["access_code"]

    denied = await client.get(f"/api/share/{code}/files/{node_id}/content")
    assert denied.status_code == 403
    assert err_of(denied)["code"] == "FORBIDDEN"

    gate = data_of(await client.get(f"/api/share/{code}"))
    assert gate["state"] == "gate"
    assert gate["can_edit"] is False

    verified = data_of(
        await client.post(
            f"/api/share/{code}/verify", json={"access_code": share["access_code"]}
        )
    )
    assert verified["ok"] is True

    allowed = data_of(await client.get(f"/api/share/{code}/files/{node_id}/content"))
    assert allowed["editable"] is True


async def test_disabled_edit_link_loses_content(auth_client, client):
    """停用后：四态变 invalid，内容端点 404。"""
    owner = await auth_client(LIN_EMAIL)
    node_id = (await _upload(owner))["node_id"]
    share = await _create_share(owner, node_id=node_id)
    code = share["code"]

    data_of(await owner.post(f"/api/shares/{share['id']}/status", json={"status": "disabled"}))

    state = data_of(await client.get(f"/api/share/{code}"))
    assert state["state"] == "invalid"

    response = await client.get(f"/api/share/{code}/files/{node_id}/content")
    assert response.status_code == 404


async def test_space_link_rejects_node_from_other_owner(auth_client):
    """同时带 space_id 与 node_id 时，节点必须属于该空间（防借壳分享）。"""
    owner = await auth_client(LIN_EMAIL)
    personal_node = (await _upload(owner))["node_id"]

    response = await owner.post(
        "/api/shares",
        json={
            "space_id": SPACE_ID,
            "node_id": personal_node,
            "title": "借壳",
            "mode": "edit",
        },
    )

    assert response.status_code == 404


async def test_edit_link_rejects_folder(auth_client):
    """文件夹不能生成编辑链接（否则访客看到的每个文件都会 404）。"""
    owner = await auth_client(LIN_EMAIL)
    folder_id = data_of(
        await owner.post("/api/folders", json={"name": "qa-share-folder"})
    )["node_id"]

    response = await owner.post(
        "/api/shares", json={"node_id": folder_id, "title": "文件夹", "mode": "edit"}
    )

    assert response.status_code == 422
    assert err_of(response)["code"] == "VALIDATION_ERROR"
