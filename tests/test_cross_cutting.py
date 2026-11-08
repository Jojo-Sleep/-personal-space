"""横切能力：接口鉴权、配额上限、彻底删除、主题、搜索、分享下载、CSRF 同源校验。

两条与 SSR 版不同的语义（迁移设计 §6.4、§9.2）：

1. **主题不再渲染进 HTML**：`<html data-theme>` 由 `frontend/index.html` 的内联脚本
   按 Cookie 预设，服务端权威值只在 `GET /api/bootstrap.data.theme`。所以断言
   「Cookie 写入 + bootstrap 回读一致」，而不是断言页面字符串。
2. **`/s/*` 的 Origin 豁免已取消**：`/s/` 下不再承载任何后端路由，
   分享页的写操作走 `/api/share/*`，必须通过同源校验。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.file import FileNode
from conftest import FULL_QUOTA_EMAIL, LIN_EMAIL, data_of

pytestmark = pytest.mark.asyncio

LIN_ID = 1


async def _node(db_session, name: str) -> FileNode:
    node = (
        await db_session.execute(
            select(FileNode).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == LIN_ID,
                FileNode.name == name,
                FileNode.is_dir.is_(False),
            )
        )
    ).scalars().first()
    assert node is not None, f"种子里找不到节点 {name}"
    return node


# ---------------------------------------------------------------------------
# 鉴权与配额
# ---------------------------------------------------------------------------


async def test_api_requires_login_returns_401(client):
    """未登录调 `/api/*` 返回 401 JSON（不是 302 跳转），前端据此跳登录页。"""
    response = await client.get("/api/files")

    assert response.status_code == 401
    payload = response.json()
    assert payload["code"] == "UNAUTHORIZED"
    assert payload["data"] is None
    assert response.headers["content-type"].startswith("application/json")


async def test_quota_exceeded_blocks_upload(auth_client):
    """配额已满的账号（王骁 20/20）上传 → 409 QUOTA_EXCEEDED。"""
    full_user = await auth_client(FULL_QUOTA_EMAIL)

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
    http_client = await auth_client(LIN_EMAIL)
    upload = data_of(
        await http_client.post(
            "/api/files/upload",
            files={"file": ("qa-purge.txt", b"x" * 512, "text/plain")},
            data={"owner_type": "user"},
        )
    )
    node_id = upload["node_id"]
    occupied_before = upload["quota"]["occupied"]

    await http_client.delete(f"/api/files/{node_id}")
    after_trash = data_of(await http_client.get("/api/files"))["quota"]
    assert after_trash["occupied"] == occupied_before

    purged = data_of(await http_client.delete(f"/api/files/{node_id}/purge"))

    assert purged["freed_bytes"] == 512
    assert purged["quota"]["occupied"] == occupied_before - 512


# ---------------------------------------------------------------------------
# 主题 / 搜索
# ---------------------------------------------------------------------------


async def test_theme_preference_lands_in_cookie_and_bootstrap(auth_client):
    """主题偏好写 Cookie，并由 `/api/bootstrap.theme` 权威回读（HTML 不再承载）。"""
    http_client = await auth_client(LIN_EMAIL)

    saved = data_of(await http_client.post("/api/prefs/theme", json={"theme": "dark"}))

    assert saved["theme"] == "dark"
    assert http_client.cookies.get("zs_theme") == "dark"
    assert data_of(await http_client.get("/api/bootstrap"))["theme"] == "dark"

    # 页面壳本身不预置主题（避免把用户偏好烘进静态文件）
    page = await http_client.get("/space")
    assert 'data-theme="dark"' not in page.text.replace("\n", "")


async def test_theme_value_is_validated(auth_client):
    """非法主题值 → 422（不静默降级）。"""
    http_client = await auth_client(LIN_EMAIL)

    response = await http_client.post("/api/prefs/theme", json={"theme": "rainbow"})

    assert response.status_code == 422


async def test_global_search_groups_results(auth_client):
    """全局搜索按 文件 / 笔记 / 标签 三组返回，各 ≤5。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/search", params={"q": "周会"}))

    assert set(data) >= {"files", "notes", "tags"}
    assert all(len(data[key]) <= 5 for key in ("files", "notes", "tags"))
    assert data["files"] or data["notes"], "「周会」应有命中"


async def test_global_search_empty_keyword_returns_empty_groups(auth_client):
    """空关键词不查库，直接返回三组空列表（前端 Ctrl+K 打开时不发无意义查询）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/search", params={"q": "  "}))

    assert data == {"files": [], "notes": [], "tags": []}


# ---------------------------------------------------------------------------
# 分享下载
# ---------------------------------------------------------------------------


async def test_download_mode_link_streams_file(auth_client, dbsession):
    """可下载模式的链接能真正下到文件（Content-Disposition: attachment）。"""
    http_client = await auth_client(LIN_EMAIL)
    node = await _node(dbsession, "首页_深色模式.png")

    created = data_of(
        await http_client.post(
            "/api/shares",
            json={
                "node_id": node.id,
                "title": "QA 下载验证",
                "mode": "download",
                "expires_in": 7,
                "need_code": False,
            },
        )
    )
    code = created["share"]["code"]

    browse = data_of(await http_client.get(f"/api/share/{code}"))
    assert browse["state"] == "browse"
    assert browse["can_download"] is True
    assert "首页_深色模式.png" in [item["name"] for item in browse["items"]]

    download = await http_client.get(f"/api/share/{code}/download/{node.id}")

    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]
    assert download.content.startswith(b"\x89PNG")


async def test_old_share_routes_are_gone(client):
    """旧的 `/s/{code}/download/{id}` 与 `POST /s/{code}` 后端路由已废弃。

    用**行为**断言而不是翻路由表：本项目的 FastAPI 版本把 `include_router` 收成了
    嵌套对象（`app.routes` 顶层看不到 `/api/*`），翻表会得到假阴性。
    真正的判据是：
    - `GET /s/.../download/1` 现在落到 SPA fallback（返回 HTML 壳，不再是二进制流）；
    - `POST /s/hw-3k9d/upload` 现在没有路由（catch-all 只注册了 GET → 405）。
    """
    html = await client.get("/s/design-a7f3/download/1")
    assert html.status_code == 200
    assert html.headers["content-type"].startswith("text/html"), (
        "旧的 /s/*/download/* 仍是后端路由（应已收进 /api/share/）"
    )

    upload = await client.post(
        "/s/hw-3k9d/upload", files={"file": ("qa.txt", b"x", "text/plain")}
    )
    assert upload.status_code == 405, "旧的 POST /s/*/upload 仍存在（应已收进 /api/share/）"


# ---------------------------------------------------------------------------
# CSRF / 同源校验（架构 §11.5）
# ---------------------------------------------------------------------------


async def test_cross_origin_write_requests_are_rejected(auth_client):
    """跨源写请求（Origin 不匹配）必须 403，且不落库。"""
    http_client = await auth_client(LIN_EMAIL)

    response = await http_client.post(
        "/api/notes",
        json={"title": "csrf-should-not-exist"},
        headers={"Origin": "http://evil.example"},
    )

    assert response.status_code == 403, "跨源写入未被拦截：/api/* 未校验 Origin"
    payload = response.json()
    assert payload["code"] == "FORBIDDEN"
    assert payload["data"] is None

    listed = data_of(await http_client.get("/api/notes", params={"q": "csrf-should-not-exist"}))
    assert listed["items"] == []


async def test_cross_origin_referer_only_is_rejected(auth_client):
    """无 Origin、只有跨源 Referer → 也必须 403（§11.5 的回落规则）。"""
    http_client = await auth_client(LIN_EMAIL)

    response = await http_client.post(
        "/api/notes",
        json={"title": "referer-should-not-exist"},
        headers={"Referer": "http://evil.example/attack.html"},
    )

    assert response.status_code == 403


async def test_same_origin_and_no_origin_writes_still_allowed(auth_client):
    """同源 Origin 与完全无 Origin（curl / 无头客户端）不得被误杀。"""
    http_client = await auth_client(LIN_EMAIL)

    same_origin = await http_client.post(
        "/api/notes", json={"title": "qa-same-origin"}, headers={"Origin": "http://testserver"}
    )
    no_origin = await http_client.post("/api/notes", json={"title": "qa-no-origin"})

    assert same_origin.status_code == 200
    assert no_origin.status_code == 200


async def test_share_write_is_no_longer_exempt_from_origin_check(client):
    """`/s/*` 豁免已取消：分享页的写操作走 `/api/share/*`，跨源必须 403。"""
    response = await client.post(
        "/api/share/design-a7f3/verify",
        json={"access_code": "0000"},
        headers={"Origin": "http://evil.example"},
    )

    assert response.status_code == 403, "分享页写操作必须做同源校验（原来 /s/* 是豁免的）"
    assert response.json()["code"] == "FORBIDDEN"


async def test_share_write_from_same_origin_is_allowed(client):
    """同源提交提取码正常（中间件不能把正常访客也拦住）。"""
    response = await client.post(
        "/api/share/design-a7f3/verify",
        json={"access_code": "0000"},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["ok"] is False


async def test_share_upload_is_origin_checked(client, dbsession):
    """投递箱上传（`POST /api/share/{code}/upload`）也受同源校验。

    这是本轮**安全姿态的变化**：SSR 时代 `/s/{code}` 的 POST 被 `verify_write_origin`
    显式豁免；B7 把写路由收进 `/api/share/` 后豁免随之取消，外部页面无法再借用户
    浏览器向投递箱灌文件。同源仍必须放行，否则真实访客传不了作业。
    """
    from sqlalchemy import func, select

    from app.models.file import FileNode

    async def space_file_count() -> int:
        result = await dbsession.execute(
            select(func.count()).select_from(FileNode).where(FileNode.owner_type == "space")
        )
        return int(result.scalar_one())

    before = await space_file_count()

    cross = await client.post(
        "/api/share/hw-3k9d/upload",
        files={"file": ("qa-cross.pdf", b"%PDF-1.4 cross", "application/pdf")},
        headers={"Origin": "http://evil.example"},
    )

    assert cross.status_code == 403, "跨源向投递箱上传必须被拦（/s/* 豁免已取消）"
    assert cross.json()["code"] == "FORBIDDEN"

    dbsession.expire_all()
    assert await space_file_count() == before, "被拒的跨源上传不能落库"

    same = await client.post(
        "/api/share/hw-3k9d/upload",
        files={"file": ("qa-same.pdf", b"%PDF-1.4 same", "application/pdf")},
        headers={"Origin": "http://testserver"},
    )

    assert same.status_code == 200
    assert same.json()["data"] == {"ok": True, "filename": "qa-same.pdf"}


async def test_get_requests_are_not_origin_checked(auth_client):
    """GET 不校验 Origin：跨源 GET 仍按身份正常返回。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/api/admin/stats", headers={"Origin": "http://evil.example"})

    assert response.status_code == 200
    assert response.json()["code"] == "OK"
