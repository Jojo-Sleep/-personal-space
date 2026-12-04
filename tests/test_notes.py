"""备忘录：默认笔记内容、自动保存落库、中文搜索、软删除（全部断言在 API 层）。

SSR 版曾经断言「页面正文里有 `<h1>` / `checkbox` / 新标题」，SPA 之后这些字符串
只存在于 `GET /api/notes/{id}` 的 `data.html` 里（前端 `v-html` 直接渲染它）。
"""

from __future__ import annotations

import pytest

from conftest import LIN_EMAIL, data_of

pytestmark = pytest.mark.asyncio

MAIN_NOTE_ID = 1
MAIN_NOTE_TITLE = "周会纪要 · 10月16日"


async def test_default_note_has_todo_checkboxes_and_code_block(auth_client):
    """默认主角笔记：H1 + 「待办」小节 + 3 个勾选框 + 代码块。"""
    http_client = await auth_client(LIN_EMAIL)

    note = data_of(await http_client.get(f"/api/notes/{MAIN_NOTE_ID}"))

    assert note["title"] == MAIN_NOTE_TITLE
    assert "<h1" in note["html"], "Markdown 未渲染出 H1"
    assert "待办" in note["html"]
    assert note["html"].count('type="checkbox"') == 3, "待办未渲染成勾选框"
    assert "<code" in note["html"], "代码块未渲染"
    assert note["word_count"] == 328


async def test_autosave_persists_and_returns_rendered_html(auth_client):
    """`PUT /api/notes/{id}` 写库后 GET 与列表都读到新内容，且响应自带 `html`。"""
    http_client = await auth_client(LIN_EMAIL)
    new_title = "QA 自动保存验证"
    new_body = f"# {new_title}\n\n自动保存写入的第 42 行内容。"

    saved = data_of(
        await http_client.put(
            f"/api/notes/{MAIN_NOTE_ID}",
            json={"title": new_title, "content_md": new_body},
        )
    )

    assert saved["title"] == new_title
    assert saved["word_count"] > 0
    assert new_title in saved["html"], "PUT 必须回 `html`，否则右侧阅读区不刷新"
    assert saved["meta_line"]

    detail = data_of(await http_client.get(f"/api/notes/{MAIN_NOTE_ID}"))
    assert detail["content_md"] == new_body
    assert detail["title"] == new_title

    listed = data_of(await http_client.get("/api/notes"))
    assert new_title in [item["title"] for item in listed["items"]]


async def test_autosave_rejects_empty_payload(auth_client):
    """空保存体 → 422（前端 1s 防抖偶发空请求时要有明确回执）。"""
    http_client = await auth_client(LIN_EMAIL)

    response = await http_client.put(f"/api/notes/{MAIN_NOTE_ID}", json={})

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_search_hits_chinese_keyword(auth_client):
    """中文搜索：`?q=深色模式` 在标题与正文上都能命中。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes", params={"q": "深色模式"}))

    assert data["items"], "中文搜索无命中"
    assert any("深色模式" in item["title"] for item in data["items"])
    assert data["q"] == "深色模式"


async def test_tag_filter_reduces_list(auth_client):
    """标签筛选：`?tag=工作` 的条目都带该标签，条数与 `counts.tags` 对应。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes", params={"tag": "工作"}))

    assert data["tag"] == "工作"
    assert all("工作" in item["tags"] for item in data["items"])
    assert next(tag for tag in data["counts"]["tags"] if tag["name"] == "工作")["count"] == 44


async def test_create_then_delete_note_disappears_from_list(auth_client):
    """新建 → 出现在列表 → 删除后列表不再包含。"""
    http_client = await auth_client(LIN_EMAIL)

    created = data_of(await http_client.post("/api/notes", json={"title": "QA 临时笔记"}))
    note_id = created["id"]

    listed = data_of(await http_client.get("/api/notes", params={"q": "QA 临时笔记"}))
    assert any(item["id"] == note_id for item in listed["items"])

    deleted = data_of(await http_client.delete(f"/api/notes/{note_id}"))
    assert deleted["ok"] is True

    after = data_of(await http_client.get("/api/notes", params={"q": "QA 临时笔记"}))
    assert all(item["id"] != note_id for item in after["items"])


async def test_other_user_cannot_read_note(auth_client):
    """他人笔记一律 404（不泄露存在性）。"""
    other = await auth_client("chen.shu@team.dev")

    response = await other.get(f"/api/notes/{MAIN_NOTE_ID}")

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"
