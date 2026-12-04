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

# 演示版：无 `?note=` 时默认打开种子主角笔记（PRD §6.5 / B06 验收 1）
PROTAGONIST_NOTE_ID = 1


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


def _tag_names(body: dict[str, Any], *, present: bool | None = None) -> list[str] | None:
    """从请求体里取出标签名数组。

    Args:
        body: 请求体。
        present: 是否"传了这个字段"。传 `None` 时按 `"tags" in body` 判断；
            `PUT` 用它区分"省略（不动标签）"与"`[]`（清空）"。

    Returns:
        标签名列表；字段缺失（或显式 `null`）时返回 `None`（= 不动标签）。

    Raises:
        ValidationError: `tags` 不是数组。
    """
    from app.errors import ValidationError

    has_key = ("tags" in body) if present is None else present
    if not has_key:
        return None
    value = body.get("tags")
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValidationError("标签需为字符串数组")
    return [str(item) for item in value]


@router.get("/notes")
async def list_notes(
    request: Request,
    tag: str = "",
    notebook: str = "",
    untagged: int = 0,
    q: str = "",
    page: int = 1,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """列表 + 计数 + 搜索（标题与正文）。

    三个筛选参数各管一件事：`tag` = **标签名**；`notebook` = 笔记本名；
    `untagged=1` = 只看无标签（「其他」视图）。旧的 `?tag=工作` 之所以还能用，
    是因为种子里「工作」既是笔记本名也是标签名（44 篇两者重合）。
    """
    items = await notesvc.list_notes(
        db,
        user.id,
        tag=tag or None,
        notebook=notebook or None,
        untagged=bool(untagged),
        q=q or None,
        page=page,
    )
    tags_map = await notesvc.tags_for_notes(db, [item.id for item in items])

    # `active_default_id`：把「无 ?note= 时默认打开主角笔记 id=1，不存在则回落到最近编辑」
    # 这条演示规则从 web/notes.py 显式搬到这里；前端逻辑 `note ?? active_default_id ?? items[0]?.id`
    default_note = await notesvc.get_note(db, user.id, PROTAGONIST_NOTE_ID)
    if default_note is None and items:
        default_note = items[0]

    return json_ok(
        {
            "items": [_card(item, tags_map.get(item.id, [])) for item in items],
            # 冻结字段：仍是**笔记本**计数（41/44/28/24 + 「全部」），别改成标签计数
            "counts_by_tag": await notesvc.counts_by_tag(db, user.id),
            # 新增：chips / 标签管理器用（all / untagged / tags[] / notebooks[]）
            "counts": await notesvc.counts_summary(db, user.id),
            "tag": tag,
            "notebook": notebook,
            "untagged": int(bool(untagged)),
            "q": q,
            "page": page,
            "active_default_id": default_note.id if default_note is not None else None,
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
    """新建笔记（默认 `无标题笔记`，可带标签名列表）。"""
    body = await _payload(request)
    note = await notesvc.create_note(
        db,
        user.id,
        title=str(body.get("title") or "") or None,
        notebook_id=int(body["notebook_id"]) if body.get("notebook_id") else None,
        content_md=str(body.get("content_md") or ""),
        tags=_tag_names(body),
    )
    return json_ok(
        {
            "id": note.id,
            "title": note.title,
            "tags": await notesvc.tags_of(db, note.id),
            "notebook_id": note.notebook_id,
        }
    )


@router.put("/notes/{note_id}")
async def save_note(
    note_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """自动保存（1s 防抖 / Ctrl+S 立即）；`tags` 为全量替换。"""
    body = await _payload(request)
    if "title" not in body and "content_md" not in body and "tags" not in body:
        return json_err("VALIDATION_ERROR", "没有需要保存的内容", 422)
    note = await notesvc.save_note(
        db,
        user.id,
        note_id,
        title=str(body["title"]) if "title" in body else None,
        content_md=str(body["content_md"]) if "content_md" in body else None,
        tags=_tag_names(body, present="tags" in body),
    )
    return json_ok(
        {
            "saved_at": app_time().isoformat(),
            "word_count": note.word_count,
            "excerpt": note.excerpt,
            "title": note.title,
            "meta_line": await notesvc.meta_line(db, note),
            # 响应即最新渲染：SPA 右侧阅读区直接用，省一次详情往返
            "html": notesvc.render_markdown(note.content_md),
            "tags": await notesvc.tags_of(db, note.id),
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


# ---------------------------------------------------------------------------
# 标签域（R2 后端）：列表 / 新建（幂等）/ 改名 / 删除
# ---------------------------------------------------------------------------


@router.get("/tags")
async def list_tags(
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """当前用户的标签 + 未删除笔记计数（按 count 降序、同 count 按 name 升序）。"""
    items = await notesvc.list_tags(db, user.id)
    return json_ok({"items": items, "total": len(items)})


@router.post("/tags")
async def create_tag(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新建标签。**幂等**：已存在（大小写不敏感）返回既有标签 + `created:false`。

    不返回 409 是刻意的：前端「新建笔记」弹窗里现场建标签时，
    输入一个已有名字应该直接选中它，而不是弹错误。
    """
    body = await _payload(request)
    tag, created = await notesvc.create_or_get_tag(db, user.id, body.get("name"))
    return json_ok({"tag": await notesvc.tag_payload(db, user.id, tag), "created": created})


@router.patch("/tags/{tag_id}")
async def rename_tag(
    tag_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """标签改名：只改 `tag.name`，`note_tag` 引用不动（引用它的笔记自动跟着改名）。"""
    body = await _payload(request)
    tag, renamed = await notesvc.rename_tag(db, user.id, tag_id, body.get("name"))
    return json_ok({"tag": await notesvc.tag_payload(db, user.id, tag), "renamed": renamed})


@router.delete("/tags/{tag_id}")
async def delete_tag(
    tag_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """删除标签（清关联 + 删 tag 行，笔记一律不删）。

    `affected_notes` = 带过该标签的笔记数；`orphan_notes` = 其中删完
    一个标签都不剩的笔记数（真正落到「其他」的）。
    """
    payload = await notesvc.delete_tag(db, user.id, tag_id)
    return json_ok(payload)


@router.get("/note-tasks")
async def list_note_tasks(
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新增待办时的来源列表：最近笔记里未完成的 Markdown 待办。"""
    tasks = await notesvc.undone_tasks(db, user.id, note_limit=20, limit=50)
    return json_ok(
        {
            "items": [
                {
                    "note_id": task.note_id,
                    "note_title": task.note_title,
                    "line": task.line,
                    "title": task.title,
                }
                for task in tasks
            ],
            "total": len(tasks),
        }
    )


__all__ = ["router"]
