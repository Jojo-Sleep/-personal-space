"""D3 备忘录页面：左 320 列表 + 右编辑器（同一模板，移动端切换）。

页面只做取上下文与渲染；渲染 Markdown、元信息行、标签计数都在服务层。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import ctx, get_db, render, require_user
from app.models.user import User
from app.services import note as notesvc
from app.services import quota as quotasvc
from app.services import stats

router = APIRouter()

TAG_CHIPS = ("全部", "工作", "读书", "生活")
PROTAGONIST_NOTE_ID = 1


@router.get("/notes", name="notes")
async def notes_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    note: int | None = None,
    tag: str = "",
    q: str = "",
):
    """D3/M3：默认打开最近编辑的一篇。"""
    counts = await notesvc.counts_by_tag(db, user.id)
    tag_value = "" if tag in ("", "全部", "all") else tag

    items = await notesvc.list_notes(db, user.id, tag=tag_value or None, q=q or None)
    tags_map = await notesvc.tags_for_notes(db, [item.id for item in items])

    active = None
    if note:
        active = await notesvc.get_note(db, user.id, note)
    if active is None and not tag_value:
        # 演示版：无 ?note 时默认打开种子主角笔记（PRD §6.5 / B06 验收 1），
        # 主角不存在时回落到「最近编辑的一篇」。
        active = await notesvc.get_note(db, user.id, PROTAGONIST_NOTE_ID)
    if active is None and items:
        active = items[0]
    if active is None and not items:
        active = None

    rendered = notesvc.render_markdown(active.content_md) if active else ""
    meta = await notesvc.meta_line(db, active) if active else ""
    active_tags = await notesvc.tags_of(db, active.id) if active else []

    cards = []
    for item in items:
        cards.append(
            {
                "note": item,
                "tags": tags_map.get(item.id, []),
                "active": bool(active and item.id == active.id),
            }
        )

    spaces = await stats.spaces_of_user(db, user.id)
    quota_view = await quotasvc.account(db, "user", user.id)

    crumbs = [{"name": "备忘录", "href": "/notes"}]
    if active_tags:
        crumbs.append({"name": active_tags[0], "href": f"/notes?tag={active_tags[0]}"})

    context = ctx(
        request,
        user=user,
        page_title="备忘录",
        active_nav="notes",
        spaces=spaces,
        quota=quota_view,
        crumbs=crumbs,
        cards=cards,
        active=active,
        active_html=rendered,
        active_meta=meta,
        active_tags=active_tags,
        counts=counts,
        tag_chips=[(name, counts.get(name, counts.get("全部", 0) if name == "全部" else 0)) for name in TAG_CHIPS],
        current_tag=tag_value,
        query=q,
        has_detail=bool(note or (active and active.id)),
        note_count=counts.get("全部", 0),
    )
    return render(request, "notes/index.html", context)


__all__ = ["router", "TAG_CHIPS"]
