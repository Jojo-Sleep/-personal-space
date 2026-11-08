"""备忘录：默认笔记内容、自动保存落库、中文搜索、软删除。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio

MAIN_NOTE_ID = 1
MAIN_NOTE_TITLE = "周会纪要 · 10月16日"


async def test_default_note_has_h1_todo_and_code_block(auth_client):
    """默认打开主角笔记，正文含 H1、待办勾选与代码块。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get("/notes")

    assert response.status_code == 200
    body = response.text
    assert MAIN_NOTE_TITLE in body
    assert "<h1" in body, "Markdown 未渲染出 H1"
    assert "checkbox" in body, "待办未渲染成勾选框"
    assert "<code" in body, "代码块未渲染"


async def test_autosave_persists_to_database(auth_client):
    """PUT /api/notes/{id} 写库后，GET 接口与页面都能读到新内容。"""
    http_client = await auth_client("lin@zhiyuan.dev")
    new_title = "QA 自动保存验证"
    new_body = f"# {new_title}\n\n自动保存写入的第 42 行内容。"

    saved = await http_client.put(
        f"/api/notes/{MAIN_NOTE_ID}",
        json={"title": new_title, "content_md": new_body},
    )

    assert saved.status_code == 200
    data = saved.json()["data"]
    assert data["title"] == new_title
    assert data["word_count"] > 0

    detail = await http_client.get(f"/api/notes/{MAIN_NOTE_ID}")
    assert detail.status_code == 200
    assert detail.json()["data"]["content_md"] == new_body

    page = await http_client.get(f"/notes?note={MAIN_NOTE_ID}")
    assert page.status_code == 200
    assert new_title in page.text
    assert "自动保存写入的第 42 行内容" in page.text


async def test_search_hits_chinese_keyword(auth_client):
    """中文搜索：标题命中（笔记列表）与接口返回一致。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    page = await http_client.get("/notes", params={"q": "深色模式"})
    api = await http_client.get("/api/notes", params={"q": "深色模式"})

    assert page.status_code == 200
    assert "深色模式设计要点" in page.text
    items = api.json()["data"]["items"]
    assert items, "中文搜索无命中"
    assert any("深色模式" in item["title"] for item in items)


async def test_create_then_delete_note_disappears_from_list(auth_client):
    """新建 → 出现在列表 → 删除后列表不再包含。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    created = await http_client.post("/api/notes", json={"title": "QA 临时笔记"})
    assert created.status_code == 200
    note_id = created.json()["data"]["id"]

    listed = await http_client.get("/api/notes", params={"q": "QA 临时笔记"})
    assert any(item["id"] == note_id for item in listed.json()["data"]["items"])

    deleted = await http_client.delete(f"/api/notes/{note_id}")
    assert deleted.status_code == 200

    after = await http_client.get("/api/notes", params={"q": "QA 临时笔记"})
    assert all(item["id"] != note_id for item in after.json()["data"]["items"])

    # 页面上的搜索框会回显关键词，因此只断言「正文区没有这篇笔记」：列表不再渲染它的链接
    page = await http_client.get("/notes", params={"q": "QA 临时笔记"})
    assert f"/notes?note={note_id}" not in page.text


async def test_other_user_cannot_read_note(auth_client):
    """他人笔记一律 404。"""
    other = await auth_client("chen.shu@team.dev")

    response = await other.get(f"/api/notes/{MAIN_NOTE_ID}")

    assert response.status_code == 404
