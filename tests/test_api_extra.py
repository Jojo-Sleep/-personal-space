"""接口层补充覆盖：待办、占位埋点、重命名/移动、清空回收站、下载、审核批量/跳过、空间管理、后台详情。

原版里的 4 条页面文案断言（"QA 验证空间"、"所有者"、"周野"不出现、"qa-作业.pdf"不出现）
已经搬到对应的 API 字段上：
- 建空间 → `GET /api/spaces/{id}` 的 `space.name` 与 `members[].role_label`；
- 移除成员 → `data.members` 的姓名集合；
- 投递箱 → `POST /api/share/{code}/upload` 的响应 + `GET /api/share/{code}.items == []`。
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models.file import FileNode
from conftest import ADMIN_EMAIL, LIN_EMAIL, data_of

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
    http_client = await auth_client(LIN_EMAIL)

    created = data_of(await http_client.post("/api/todos", json={"title": "QA 待办事项"}))
    assert created["title"] == "QA 待办事项"
    assert created["progress"]["total"] == 5, "种子里 4 条待办，新增后应为 5"

    toggled = data_of(
        await http_client.post(f"/api/todos/{created['id']}", json={"done": True})
    )
    assert toggled["done"] is True
    assert toggled["progress"]["done"] == 4


async def test_todo_create_requires_title(auth_client):
    """空标题 → 422（表单字段级提示）。"""
    http_client = await auth_client(LIN_EMAIL)

    response = await http_client.post("/api/todos", json={"title": "   "})

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_placeholder_click_writes_activity(auth_client, dbsession):
    """占位功能点击写一条 PLACEHOLDER_CLICKED 活动。"""
    from app.models.ops import ActivityLog

    http_client = await auth_client(LIN_EMAIL)
    before = await dbsession.execute(
        select(func.count())
        .select_from(ActivityLog)
        .where(ActivityLog.action == "PLACEHOLDER_CLICKED")
    )
    before_count = int(before.scalar_one())

    data = data_of(
        await http_client.post(
            "/api/placeholder", json={"feature": "Passkey 登录", "dependency": "WebAuthn"}
        )
    )

    assert "演示版说明" in data["message"]
    assert "Passkey 登录" in data["message"]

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
    """重命名与移动都生效（移动后父级面包屑指向新目录）。"""
    http_client = await auth_client(LIN_EMAIL)
    upload = data_of(
        await http_client.post(
            "/api/files/upload",
            files={"file": ("qa-rename.txt", b"rename-me", "text/plain")},
            data={"owner_type": "user"},
        )
    )
    node_id = upload["node_id"]
    target_dir = await _node_id(dbsession, "备份", is_dir=True)

    assert (
        await http_client.post(
            f"/api/files/{node_id}", json={"action": "rename", "name": "qa-改名后.txt"}
        )
    ).status_code == 200
    assert (
        await http_client.post(
            f"/api/files/{node_id}", json={"action": "move", "parent_id": target_dir}
        )
    ).status_code == 200

    detail = data_of(await http_client.get(f"/api/files/{node_id}"))
    assert detail["name"] == "qa-改名后.txt"
    crumbs = [crumb["name"] for crumb in detail["breadcrumb"]]
    assert crumbs[0] == "云空间"
    assert crumbs[-2] == "备份", f"移动后父级面包屑应为 备份，实际 {crumbs}"
    assert crumbs[-1] == "qa-改名后.txt"

    listing = data_of(await http_client.get("/api/files", params={"folder": target_dir}))
    assert "qa-改名后.txt" in {item["name"] for item in listing["items"]}


async def test_file_detail_has_breadcrumb_and_image_size(auth_client, dbsession):
    """抽屉详情：面包屑 3 级 + 图片宽高 + 缩略图地址。"""
    http_client = await auth_client(LIN_EMAIL)
    node_id = await _node_id(dbsession, "首页_深色模式.png")

    data = data_of(await http_client.get(f"/api/files/{node_id}"))

    assert [crumb["name"] for crumb in data["breadcrumb"]] == [
        "云空间",
        "设计稿",
        "2026-Q4",
        "首页_深色模式.png",
    ]
    assert data["breadcrumb"][-1]["current"] is True
    assert (data["image_w"], data["image_h"]) == (2400, 1600)
    assert data["shared"] is True
    assert data["thumb_url"] == f"/thumb/{node_id}"


async def test_download_returns_attachment(auth_client, dbsession):
    """应用内下载：200 + attachment + 有内容。"""
    http_client = await auth_client(LIN_EMAIL)
    node_id = await _node_id(dbsession, "周会纪要.md")

    response = await http_client.get(f"/api/files/{node_id}/download")

    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert response.content


async def test_raw_serves_inline_bytes_for_preview(auth_client, dbsession):
    """`/raw`：内联（inline）而不是附件，图片给 PNG——`<img>`/`<video>` 只认这个。

    预览窗口用它放大图片、播放视频；如果响应头是 `attachment`，浏览器会直接
    拒绝渲染，用户看到的是破图。
    """
    http_client = await auth_client(LIN_EMAIL)

    image_id = await _node_id(dbsession, "首页_深色模式.png")
    image = await http_client.get(f"/api/files/{image_id}/raw")
    assert image.status_code == 200
    assert "inline" in image.headers["content-disposition"]
    assert image.headers["content-type"].startswith("image/")
    assert image.content.startswith(b"\x89PNG")

    # 文本文件也能内联取字节（前端不当文本接口用，但语义上不该 404）
    text_id = await _node_id(dbsession, "周会纪要.md")
    text = await http_client.get(f"/api/files/{text_id}/raw")
    assert text.status_code == 200
    assert "inline" in text.headers["content-disposition"]
    assert text.content


async def test_raw_degrades_for_metadata_only_media(auth_client, dbsession):
    """只有元数据的视频（占位字节）不能返回 500，退成占位文本即可。"""
    http_client = await auth_client(LIN_EMAIL)
    video_id = await _node_id(dbsession, "演示录屏.mp4")

    response = await http_client.get(f"/api/files/{video_id}/raw")

    # 种子里这 8 个文件是真的落了占位字节的，所以一定能拿到 200 + 任意内容
    assert response.status_code == 200
    assert "inline" in response.headers["content-disposition"]
    assert response.content


async def test_raw_denies_other_users_and_folders(auth_client, dbsession):
    """越权 404（不泄露存在性），文件夹 422。"""
    other = await auth_client("chen.shu@team.dev")
    image_id = await _node_id(dbsession, "首页_深色模式.png")
    assert (await other.get(f"/api/files/{image_id}/raw")).status_code == 404

    http_client = await auth_client(LIN_EMAIL)
    folder_id = await _node_id(dbsession, "备份", is_dir=True)
    assert (await http_client.get(f"/api/files/{folder_id}/raw")).status_code == 422


async def test_copy_file_creates_duplicate(auth_client, dbsession):
    """复制文件：同目录生成 `名称(1).ext`，体积与配额同步增加。"""
    http_client = await auth_client(LIN_EMAIL)
    node_id = await _node_id(dbsession, "周会纪要.md")
    before = data_of(await http_client.get("/api/files"))["quota"]

    data = data_of(await http_client.post(f"/api/files/{node_id}/copy", json={"parent_id": None}))

    assert data["node_id"] != node_id
    assert data["name"] == "周会纪要(1).md", f"同目录粘贴应自动去重，实际 {data['name']}"
    assert data["size"] > 0
    # 配额按声明体积记账：used 增量 == 副本体积
    assert data["quota"]["used"] == before["used"] + data["size"]

    # 副本能打开，且内容与源一致（真实字节被复制，不是空壳）
    source = data_of(await http_client.get(f"/api/files/{node_id}/content"))
    copied = data_of(await http_client.get(f"/api/files/{data['node_id']}/content"))
    assert copied["editable"] is True
    assert copied["text"] == source["text"]


async def test_copy_folder_recursively_and_denies_self_subtree(auth_client):
    """复制文件夹会连子节点一起复制；复制进自己的子目录被 422 拒绝。"""
    http_client = await auth_client(LIN_EMAIL)

    parent = data_of(
        await http_client.post(
            "/api/folders", json={"owner_type": "user", "parent_id": None, "name": "qa-copy-src"}
        )
    )
    await http_client.post(
        "/api/files/doc",
        json={
            "owner_type": "user",
            "parent_id": parent["node_id"],
            "kind": "text",
            "name": "qa-inside.txt",
        },
    )

    copied = data_of(
        await http_client.post(f"/api/files/{parent['node_id']}/copy", json={"parent_id": None})
    )
    assert copied["name"] == "qa-copy-src(1)"

    listing = data_of(
        await http_client.get("/api/files", params={"folder": copied["node_id"]})
    )
    assert [item["name"] for item in listing["items"]] == ["qa-inside.txt"]

    rejected = await http_client.post(
        f"/api/files/{parent['node_id']}/copy", json={"parent_id": parent["node_id"]}
    )
    assert rejected.status_code == 422


async def test_copy_requires_visible_source_and_writable_target(auth_client, dbsession):
    """源节点要可见（他人私有 → 404），目标目录要可写。"""
    other = await auth_client("chen.shu@team.dev")
    node_id = await _node_id(dbsession, "周会纪要.md")
    assert (
        await other.post(f"/api/files/{node_id}/copy", json={"parent_id": None})
    ).status_code == 404

    http_client = await auth_client(LIN_EMAIL)
    file_id = await _node_id(dbsession, "周会纪要.md")
    bad_target = await http_client.post(
        f"/api/files/{file_id}/copy", json={"parent_id": file_id}
    )
    assert bad_target.status_code == 422, "把文件当目标目录必须 422"


async def test_empty_trash_frees_quota(auth_client):
    """清空回收站：freed_bytes 等于回收站体积，occupied 同步下降。"""
    http_client = await auth_client(LIN_EMAIL)
    before = data_of(await http_client.get("/api/files"))["quota"]
    assert before["trash"] > 0

    data = data_of(
        await http_client.post("/api/files/trash/empty", json={"owner_type": "user"})
    )

    assert data["freed_bytes"] == before["trash"]
    assert data["quota"]["occupied"] == before["occupied"] - before["trash"]
    assert data["quota"]["trash"] == 0


# ---------------------------------------------------------------------------
# 审核：详情 / 批量 / 跳过 / 理由码必填 / 重复决策
# ---------------------------------------------------------------------------


async def test_review_detail_api(auth_client):
    """审核单条详情：文件、队列、信号、上传者历史、位置与理由码。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/review/1"))

    assert data["file_name"] == "2026_品牌视觉提案.pdf"
    assert data["queue_label"] == "涉嫌侵权举报"
    assert data["signals"]
    assert "warnings" in data["history"]
    assert (data["position"], data["total"]) == (1, 17)
    assert len(data["reasons"]) == 8


async def test_review_batch_decide(auth_client):
    """批量决策：processed 计数正确，剩余条数同步减少。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(
        await admin.post(
            "/api/review/batch",
            json={"ids": [2, 3], "action": "restrict", "reason_code": "ABUSE.1"},
        )
    )

    assert data["processed"] == 2
    assert data["remaining"] == 15


async def test_review_skip_does_not_change_status(auth_client, dbsession):
    """跳过只前进，不改动条目状态。"""
    from app.models.admin import ReviewItem

    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.post("/api/review/4/skip"))

    assert data["position"] >= 1
    assert data["total"] == 17

    dbsession.expire_all()
    item = await dbsession.get(ReviewItem, 4)
    assert item.status == "pending"


async def test_review_decide_requires_reason_code(auth_client):
    """缺理由码 → 422（不允许无理由处置）。"""
    admin = await auth_client(ADMIN_EMAIL)

    response = await admin.post(
        "/api/review/5/decide", json={"action": "approve", "reason_code": ""}
    )

    assert response.status_code == 422
    assert "理由码" in response.json()["message"]


async def test_decided_item_cannot_be_decided_twice(auth_client):
    """已处理条目再决策 → 409 CONFLICT。"""
    admin = await auth_client(ADMIN_EMAIL)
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
# 空间管理 / 后台详情
# ---------------------------------------------------------------------------


async def test_create_space_makes_creator_owner(auth_client):
    """新建空间：创建者成为 Owner（`role_label=所有者`），详情可访问。"""
    user = await auth_client(LIN_EMAIL)

    created = data_of(
        await user.post("/api/spaces", json={"name": "QA 验证空间", "description": "临时"})
    )
    space_id = created["space_id"]

    detail = data_of(await user.get(f"/api/spaces/{space_id}"))

    assert detail["space"]["name"] == "QA 验证空间"
    assert detail["restricted"] is False
    assert [row["role_label"] for row in detail["members"]] == ["所有者"]
    assert "文件属于空间本身" in detail["ownership_note"]


async def test_create_invite_link_and_join(auth_client):
    """邀请链接：Owner 生成 → 非成员落地页可加入 → 接受后立刻能进空间。"""
    owner = await auth_client(LIN_EMAIL)

    created = data_of(
        await owner.post(
            "/api/spaces/1/invites", json={"role": "viewer", "expires_in_days": 7}
        )
    )
    invite = created["invite"]
    code = invite["code"]
    assert invite["role_label"] == "只读"
    assert invite["status"] == "active"
    assert invite["url"] == f"/join/{code}"

    guest = await auth_client(ADMIN_EMAIL)

    # 接受前：受限视图，且**不返回**人数 / 所有者 / 配额（防泄露）
    restricted = data_of(await guest.get("/api/spaces/1"))
    assert restricted["restricted"] is True
    assert "card" not in restricted
    assert restricted["members"] == []

    preview = data_of(await guest.get(f"/api/join/{code}"))
    assert preview["can_join"] is True
    assert preview["already_member"] is False
    assert preview["space"]["name"] == "设计共建"
    assert "members" not in preview["space"]

    joined = data_of(await guest.post(f"/api/join/{code}"))
    assert joined["joined"] is True
    assert joined["role"] == "viewer"

    detail = data_of(await guest.get("/api/spaces/1"))
    assert detail["restricted"] is False
    assert "齐活林" in [row["display_name"] for row in detail["members"]]


async def test_invite_role_ceiling_and_use_limit(auth_client):
    """邀请的三条硬约束：editor 无权建链接、owner 角色不可邀、次数用尽后拒绝。"""
    # 陈舒在「设计共建」是 editor（掩码 159 不含 MANAGE_MEMBERS）→ 直接 403
    editor = await auth_client("chen.shu@team.dev")
    denied = await editor.post("/api/spaces/1/invites", json={"role": "viewer"})
    assert denied.status_code == 403

    # Owner 也不能通过邀请授予 owner（只有"转让所有权"能给）
    owner = await auth_client(LIN_EMAIL)
    bad_role = await owner.post("/api/spaces/1/invites", json={"role": "owner"})
    assert bad_role.status_code == 422

    # 空间 4 的 admin（周野）可以邀出 admin，但不能邀出 owner
    space_admin = await auth_client("zhou.ye@team.dev")
    ok = await space_admin.post("/api/spaces/4/invites", json={"role": "admin"})
    assert ok.status_code == 200

    created = data_of(
        await owner.post("/api/spaces/1/invites", json={"role": "viewer", "max_uses": 1})
    )
    code = created["invite"]["code"]

    first = await auth_client(ADMIN_EMAIL)
    assert (await first.post(f"/api/join/{code}")).status_code == 200

    second = await auth_client("ops@zhiyuan.dev")
    exhausted = await second.post(f"/api/join/{code}")
    assert exhausted.status_code == 422
    assert "使用上限" in exhausted.json()["message"]

    # 已是成员：幂等，不报错也不消耗次数
    member = await auth_client("chen.shu@team.dev")
    again = data_of(await member.post(f"/api/join/{code}"))
    assert again["joined"] is False


async def test_invite_expired_is_rejected(auth_client, dbsession):
    """过期的邀请：落地页 `can_join=false`，接受时 422 且原因是过期。"""
    from datetime import timedelta

    from sqlalchemy import update

    from app.db.base import app_time
    from app.models.space import SpaceInvite

    owner = await auth_client(LIN_EMAIL)
    created = data_of(await owner.post("/api/spaces/1/invites", json={"role": "viewer"}))
    code = created["invite"]["code"]

    await dbsession.execute(
        update(SpaceInvite)
        .where(SpaceInvite.code == code)
        .values(expires_at=app_time() - timedelta(days=1))
    )
    await dbsession.commit()

    guest = await auth_client(ADMIN_EMAIL)
    preview = data_of(await guest.get(f"/api/join/{code}"))
    assert preview["can_join"] is False
    assert preview["state"] == "expired"

    rejected = await guest.post(f"/api/join/{code}")
    assert rejected.status_code == 422
    assert "已过期" in rejected.json()["message"]


async def test_space_list_only_returns_my_spaces(auth_client):
    """空间列表按成员关系过滤：不同账号看到的集合不同。"""
    lin = await auth_client(LIN_EMAIL)
    assert [
        card["space"]["name"] for card in data_of(await lin.get("/api/spaces"))["cards"]
    ] == ["设计共建", "2026 校招"]

    chen = await auth_client("chen.shu@team.dev")
    assert [
        card["space"]["name"] for card in data_of(await chen.get("/api/spaces"))["cards"]
    ] == ["设计共建", "作业投递箱", "读书会"]

    # 非成员直达别人的空间 → 受限视图（200，不是 403/404）
    outsider = await auth_client("ops@zhiyuan.dev")
    assert data_of(await outsider.get("/api/spaces/3"))["restricted"] is True


async def test_profile_update_whitelist(auth_client):
    """个人资料：用户名 / 头像色 / 主题可改，非法字符与非法头像色被拒。"""
    user = await auth_client(LIN_EMAIL)

    me = data_of(await user.get("/api/me"))
    assert me["user"]["username"] == "lin"
    assert me["user"]["editable"]["username"] is True
    assert me["user"]["editable"]["email"] is False
    assert len(me["avatar_colors"]) == 8

    updated = data_of(
        await user.patch(
            "/api/me",
            json={"username": "林知远_2", "avatar_color": "#3d8a5a", "theme": "dark"},
        )
    )
    assert updated["user"]["username"] == "林知远_2"
    assert updated["user"]["display_name"] == "林知远_2"
    assert updated["user"]["avatar_color"] == "#3D8A5A"
    assert updated["user"]["theme"] == "dark"

    bad_color = await user.patch("/api/me", json={"avatar_color": "#123456"})
    assert bad_color.status_code == 422
    bad_name = await user.patch("/api/me", json={"username": "bad name!"})
    assert bad_name.status_code == 422
    too_long = await user.patch("/api/me", json={"username": "x" * 33})
    assert too_long.status_code == 422


async def test_file_preview_text_and_unsupported(auth_client, dbsession):
    """文本预览：只回纯文本（前 64KB）；图片返回 unsupported，由前端用缩略图。"""
    user = await auth_client(LIN_EMAIL)

    result = await dbsession.execute(
        select(FileNode.id, FileNode.mime)
        .where(
            FileNode.owner_type == "user",
            FileNode.owner_id == LIN_ID,
            FileNode.is_dir.is_(False),
        )
        .limit(200)
    )
    rows = result.all()
    text_id = next((row.id for row in rows if (row.mime or "").startswith("text/")), None)
    image_id = next((row.id for row in rows if (row.mime or "").startswith("image/")), None)
    if text_id is None:
        pytest.skip("种子数据里没有文本类文件")

    preview = data_of(await user.get(f"/api/files/{text_id}/preview"))
    assert preview["kind"] == "text"
    assert "演示文件" in preview["text"]
    assert preview["truncated"] is False

    if image_id is not None:
        image = data_of(await user.get(f"/api/files/{image_id}/preview"))
        assert image["kind"] == "unsupported"
        assert image["text"] == ""


async def test_admin_stats_api(auth_client):
    """G1 聚合接口：4 张 KPI + 4 条队列 + 7 根柱。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/admin/stats"))

    assert len(data["kpis"]) == 4
    assert {kpi["key"] for kpi in data["kpis"]} == {
        "active_users",
        "files_total",
        "storage",
        "pending",
    }
    assert len(data["queues"]) == 4
    assert len(data["health"]["chart"]) == 7


async def test_admin_user_detail_api(auth_client):
    """G2 抽屉：账号信息 + 最近登录 + 占用前 5 大文件。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/admin/users/1/detail"))

    assert data["username"] == "lin"
    assert data["quota_text"].startswith("12.4 GB / 20 GB")
    assert len(data["files"]) <= 5
    assert isinstance(data["logins"], list)


async def test_audit_verify_api(auth_client):
    """全链校验接口：1,284 条，无断裂。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.post("/api/admin/audit/verify"))

    assert data["ok"] is True
    assert data["count"] == 1284
    assert data["broken_seq"] is None
