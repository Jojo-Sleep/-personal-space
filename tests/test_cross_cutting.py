"""横切能力：接口鉴权、配额上限、彻底删除释放容量、主题、搜索、分享下载、登录锁定、CSRF。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.file import FileNode

pytestmark = pytest.mark.asyncio

LIN_ID = 1


async def test_api_requires_login_returns_401(client):
    """未登录调 `/api/*` 返回 401 JSON（不是 302 跳转），前端据此跳登录页。"""
    response = await client.get("/api/files")

    assert response.status_code == 401
    payload = response.json()
    assert payload["code"] == "UNAUTHORIZED"
    assert payload["data"] is None


async def test_quota_exceeded_blocks_upload(auth_client):
    """配额已满的账号（王骁 20/20）上传 → 409 QUOTA_EXCEEDED。"""
    full_user = await auth_client("wang.xiao@team.dev")

    response = await full_user.post(
        "/api/files/upload",
        files={"file": ("overflow.txt", b"abc", "text/plain")},
        data={"owner_type": "user"},
    )

    assert response.status_code == 409
    payload = response.json()
    assert payload["code"] == "QUOTA_EXCEEDED"
    assert "已满" in payload["message"]


async def test_purge_releases_quota(auth_client):
    """彻底删除才真正释放配额（软删不释放，purge 释放）。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    upload = await http_client.post(
        "/api/files/upload",
        files={"file": ("qa-purge.txt", b"x" * 512, "text/plain")},
        data={"owner_type": "user"},
    )
    node_id = upload.json()["data"]["node_id"]
    occupied_before = upload.json()["data"]["quota"]["occupied"]

    await http_client.delete(f"/api/files/{node_id}")
    after_trash = (await http_client.get("/api/files")).json()["data"]["quota"]
    assert after_trash["occupied"] == occupied_before

    purged = await http_client.delete(f"/api/files/{node_id}/purge")

    assert purged.status_code == 200
    data = purged.json()["data"]
    assert data["freed_bytes"] == 512
    assert data["quota"]["occupied"] == occupied_before - 512


async def test_theme_preference_persists_to_cookie_and_page(auth_client):
    """主题偏好写入 Cookie，页面 <html data-theme> 同步。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    saved = await http_client.post("/api/prefs/theme", json={"theme": "dark"})

    assert saved.status_code == 200
    assert http_client.cookies.get("zs_theme") == "dark"
    page = await http_client.get("/space")
    assert 'data-theme="dark"' in page.text


async def test_global_search_groups_results(auth_client):
    """全局搜索按 文件 / 笔记 / 标签 三组返回，各 ≤5。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get("/api/search", params={"q": "周会"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert set(data) >= {"files", "notes", "tags"}
    assert all(len(data[key]) <= 5 for key in ("files", "notes", "tags"))
    assert data["files"] or data["notes"], "「周会」应有命中"


async def test_preview_link_download_is_404(client):
    """仅预览模式的链接一律不允许下载（404，不泄露节点是否存在）。"""
    response = await client.get("/s/design-a7f3/download/1")

    assert response.status_code == 404


async def test_download_link_streams_file(auth_client, dbsession):
    """可下载模式的链接能真正下到文件（Content-Disposition: attachment）。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    node = (
        await dbsession.execute(
            select(FileNode).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == LIN_ID,
                FileNode.name == "首页_深色模式.png",
                FileNode.is_dir.is_(False),
            )
        )
    ).scalars().first()
    assert node is not None

    created = await http_client.post(
        "/api/shares",
        json={
            "node_id": node.id,
            "title": "QA 下载验证",
            "mode": "download",
            "expires_in": 7,
            "need_code": False,
        },
    )
    assert created.status_code == 200
    code = created.json()["data"]["share"]["code"]

    browse = await http_client.get(f"/s/{code}")
    assert browse.status_code == 200
    assert "首页_深色模式.png" in browse.text

    download = await http_client.get(f"/s/{code}/download/{node.id}")
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]
    assert download.content, "下载内容为空"


async def test_login_lockout_after_five_failures(client):
    """连续 5 次失败后转人机验证（不再提示剩余次数）。"""
    for _ in range(5):
        response = await client.post(
            "/login", data={"email": "chen.shu@team.dev", "password": "bad-password"}
        )
        assert response.status_code == 200

    assert "人机验证" in response.text
    assert "还可尝试" not in response.text


async def test_cross_origin_write_requests_are_rejected(auth_client):
    """架构 §11.5：所有非 GET 请求校验 Origin（缺失回落 Referer），跨源写操作必须 403。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.post(
        "/api/notes",
        json={"title": "csrf-should-not-exist"},
        headers={"Origin": "http://evil.example"},
    )

    assert response.status_code == 403, (
        "跨源写入未被拦截：/api/* 未校验 Origin（架构 §11.5）"
    )
    payload = response.json()
    assert payload["code"] == "FORBIDDEN"
    assert payload["data"] is None

    # 被拒的写入不能落库
    listed = await http_client.get("/api/notes", params={"q": "csrf-should-not-exist"})
    assert listed.json()["data"]["items"] == []


async def test_cross_origin_referer_only_is_rejected(auth_client):
    """无 Origin、只有跨源 Referer → 也必须 403（§11.5 的回落规则）。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.post(
        "/api/notes",
        json={"title": "referer-should-not-exist"},
        headers={"Referer": "http://evil.example/attack.html"},
    )

    assert response.status_code == 403


async def test_same_origin_and_no_origin_writes_still_allowed(auth_client):
    """同源 Origin 与完全无 Origin（curl / 无头客户端）不得被误杀。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    same_origin = await http_client.post(
        "/api/notes",
        json={"title": "qa-same-origin"},
        headers={"Origin": "http://testserver"},
    )
    no_origin = await http_client.post("/api/notes", json={"title": "qa-no-origin"})

    assert same_origin.status_code == 200
    assert no_origin.status_code == 200


async def test_public_share_post_is_exempt_from_origin_check(client):
    """§11.5 例外：`/s/{code}` 的 POST 不校验 Origin（外部访客不带会话 Cookie）。"""
    response = await client.post(
        "/s/design-a7f3",
        data={"access_code": "0000"},
        headers={"Origin": "http://evil.example"},
    )

    assert response.status_code == 200, "/s/* 应豁免 Origin 校验"
    assert "提取码不正确" in response.text


async def test_get_requests_are_not_origin_checked(auth_client):
    """GET 不校验 Origin：跨源 GET /admin 仍按身份正常返回 200。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/admin", headers={"Origin": "http://evil.example"})

    assert response.status_code == 200
