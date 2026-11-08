"""笔记接口：列表 / 详情 / 新建 / 自动保存 / 删除。

页面与岛屿脚本共用同一批服务函数；越权访问统一 404（不泄露他人笔记存在性）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time
from app.deps import get_db
from app.errors import NotFoundError
from app.models.user import User
from app.services import note as notesvc

from app.api import api_user, json_err, json_ok  # noqa: E402

router = APIRouter()


async def _payload(request: Request) -> dict[str, Any]:
    """容错读取 JSON 体。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return body if isinstance(body, dict) else {}


def _card(note, tags: list[str]) -> dict[str, Any]:
    """列表卡片结构。"""
    from app.db.base import smart_time

    return {
        "id": note.id,
        "title": note.title,
        "excerpt": note.excerpt,
        "updated_at": note.updated_at.isoformat() if note.updated_at else "",
        "time_text": smart_time(note.updated_at),
        "tags": tags,
        "words": note.word_count,
    }


@router.get("/notes")
async def list_notes(
    request: Request,
    tag: str = "",
    q: str = "",
    page: int = 1,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """列表 + 标签计数 + 搜索（标题与正文）。"""
    items = await notesvc.list_notes(db, user.id, tag=tag or None, q=q or None, page=page)
    tags_map = await notesvc.tags_for_notes(db, [item.id for item in items])
    return json_ok(
        {
            "items": [_card(item, tags_map.get(item.id, [])) for item in items],
            "counts_by_tag": await notesvc.counts_by_tag(db, user.id),
            "tag": tag,
            "q": q,
            "page": page,
        }
    )


@router.get("/notes/{note_id}")
async def note_detail(
    note_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """单篇笔记（含渲染后的 HTML 与元信息行）。"""
    note = await notesvc.get_note(db, user.id, note_id)
    if note is None:
        raise NotFoundError("笔记不存在")
    return json_ok(
        {
            "id": note.id,
            "title": note.title,
            "content_md": note.content_md,
            "html": notesvc.render_markdown(note.content_md),
            "tags": await notesvc.tags_of(db, note.id),
            "word_count": note.word_count,
            "meta_line": await notesvc.meta_line(db, note),
            "updated_at": note.updated_at.isoformat() if note.updated_at else "",
        }
    )


@router.post("/notes")
async def create_note(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新建笔记（默认 `无标题笔记`）。"""
    body = await _payload(request)
    note = await notesvc.create_note(
        db,
        user.id,
        title=str(body.get("title") or "") or None,
        notebook_id=int(body["notebook_id"]) if body.get("notebook_id") else None,
    )
    return json_ok({"id": note.id, "title": note.title})


@router.put("/notes/{note_id}")
async def save_note(
    note_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """自动保存（1s 防抖 / Ctrl+S 立即）。"""
    body = await _payload(request)
    if "title" not in body and "content_md" not in body:
        return json_err("VALIDATION_ERROR", "没有需要保存的内容", 422)
    note = await notesvc.save_note(
        db,
        user.id,
        note_id,
        title=str(body["title"]) if "title" in body else None,
        content_md=str(body["content_md"]) if "content_md" in body else None,
    )
    return json_ok(
        {
            "saved_at": app_time().isoformat(),
            "word_count": note.word_count,
            "excerpt": note.excerpt,
            "title": note.title,
            "meta_line": await notesvc.meta_line(db, note),
        }
    )


@router.delete("/notes/{note_id}")
async def delete_note(
    note_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """删除笔记（软删）。"""
    await notesvc.soft_delete(db, user.id, note_id)
    return json_ok({"ok": True})


__all__ = ["router"]
