"""共享空间与公开链接：成员角色、Owner 保护、viewer 越权、gate / 投递箱。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.space import SpaceMember

pytestmark = pytest.mark.asyncio

SPACE_ID = 1  # 设计共建
OWNER_USER_ID = 1  # 林知远
CHEN_USER_ID = 2  # 陈舒（editor）
ZHOU_USER_ID = 3  # 周野


async def _role_of(db_session, user_id: int) -> str:
    """查空间成员角色。"""
    result = await db_session.execute(
        select(SpaceMember.role).where(
            SpaceMember.space_id == SPACE_ID, SpaceMember.user_id == user_id
        )
    )
    return str(result.scalar_one())


async def test_owner_can_change_member_role(auth_client, dbsession):
    """Owner 把陈舒从 editor 改成 viewer，接口与页面都生效。"""
    owner = await auth_client("lin@zhiyuan.dev")
    assert await _role_of(dbsession, CHEN_USER_ID) == "editor"

    response = await owner.post(
        f"/api/spaces/{SPACE_ID}/members/{CHEN_USER_ID}", json={"role": "viewer"}
    )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["badge"]["role"] == "viewer"
    assert payload["badge"]["label"] == "只读"

    dbsession.expire_all()
    assert await _role_of(dbsession, CHEN_USER_ID) == "viewer"

    page = await owner.get(f"/spaces/{SPACE_ID}")
    assert page.status_code == 200
    assert "陈舒" in page.text


async def test_owner_cannot_be_downgraded(auth_client):
    """把 Owner 降级 → 4xx（403 空间所有者不可降级）。"""
    owner = await auth_client("lin@zhiyuan.dev")

    response = await owner.post(
        f"/api/spaces/{SPACE_ID}/members/{OWNER_USER_ID}", json={"role": "viewer"}
    )

    assert 400 <= response.status_code < 500
    assert response.status_code == 403
    assert "所有者不可降级" in response.json()["message"]


async def test_viewer_cannot_manage_members(auth_client):
    """李潇（viewer）改他人角色 → 403。"""
    viewer = await auth_client("li.yang@team.dev")

    response = await viewer.post(
        f"/api/spaces/{SPACE_ID}/members/{ZHOU_USER_ID}", json={"role": "admin"}
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


async def test_share_gate_without_access_code(client):
    """需要提取码的链接：无授权时是 gate 态，且不泄露任何文件名。"""
    response = await client.get("/s/design-a7f3")

    assert response.status_code == 200
    body = response.text
    assert "提取码" in body
    assert "首页_深色模式.png" not in body, "gate 态不应列出文件"
    assert 'name="access_code"' in body


async def test_share_wrong_access_code_shows_error(client):
    """错误提取码 → 同页提示「提取码不正确」。"""
    response = await client.post(
        "/s/design-a7f3", data={"access_code": "0000"}
    )

    assert response.status_code == 200
    assert "提取码不正确" in response.text
    assert "首页_深色模式.png" not in response.text


async def test_share_correct_access_code_opens_browse(client):
    """正确提取码（4826）→ 303 回浏览态，能看到设计共建的文件。"""
    response = await client.post(
        "/s/design-a7f3", data={"access_code": "4826"}
    )

    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/s/design-a7f3?granted=")

    browse = await client.get(location)
    assert browse.status_code == 200
    assert "设计稿" in browse.text


async def test_upload_dropbox_lists_no_file_names(client):
    """投递箱 /s/hw-3k9d：只有上传入口，不列出任何文件名（含空间本身与其它链接）。"""
    response = await client.get("/s/hw-3k9d")

    assert response.status_code == 200
    body = response.text
    assert 'type="file"' in body or "upload" in body
    for name in (
        "首页_深色模式.png",
        "首页_浅色模式.png",
        "交互说明.docx",
        "演示录屏.mp4",
        "theme.css",
        "切图资源.zip",
        "2026-Q4",
        "组件库",
    ):
        assert name not in body, f"投递箱泄露了文件名：{name}"


async def test_space_page_lists_members_and_links(auth_client):
    """D4：成员表 4 行 + 两张核心链接卡（只读分享 / 作业投递箱）。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get(f"/spaces/{SPACE_ID}")

    assert response.status_code == 200
    body = response.text
    assert "陈舒" in body and "李潇" in body
    assert "design-a7f3" in body
    assert "hw-3k9d" in body
