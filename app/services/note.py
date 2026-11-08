"""笔记服务（B04 只读 + Markdown 渲染）：最近笔记、计数、标签、搜索。

写操作（新建/自动保存/删除）在 B06 补齐；`render_markdown` 现在就落地，
因为 D3 的待办勾选与代码块是验收项，渲染管线不宜到 B06 才改。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Iterable

from markdown_it import MarkdownIt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.note import Note, Notebook, NoteTag, Tag

# 只开 commonmark + 表格 + 删除线；不允许裸 HTML（内容来自用户输入）
_md = (
    MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})
    .enable("table")
    .enable("strikethrough")
)

_TASK_LINE = re.compile(r"^- \[([ xX])\]\s+(.*)$")
_MD_MARKS = re.compile(r"```.*?```", re.S)


@dataclass(slots=True)
class NoteCard:
    """列表卡片：笔记 + 标签。"""

    note: Note
    tags: list[str]


def word_count(text: str) -> int:
    """中文字数：去掉空白与 Markdown 记号后计字符数。"""
    plain = _MD_MARKS.sub(" ", text or "")
    plain = re.sub(r"[#*`>\-\[\]\(\)!]", "", plain)
    return len(re.sub(r"\s+", "", plain))


def make_excerpt(md_text: str, limit: int = 120) -> str:
    """列表两行摘要：去 Markdown 记号后截断。"""
    plain = _MD_MARKS.sub(" ", md_text or "")
    plain = re.sub(r"^#+\s*", "", plain, flags=re.M)
    plain = re.sub(r"^[-*]\s*(\[[ xX]\]\s*)?", "", plain, flags=re.M)
    plain = re.sub(r"[`*_>]", "", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain[:limit]


def render_markdown(md_text: str) -> str:
    """Markdown → HTML；`- [x]` 任务列表渲染为可勾选的 checkbox。"""
    lines = (md_text or "").splitlines()
    chunks: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            chunks.append(_md.render("\n".join(buffer)))
            buffer.clear()

    index = 0
    while index < len(lines):
        matched = _TASK_LINE.match(lines[index])
        if not matched:
            buffer.append(lines[index])
            index += 1
            continue

        flush()
        items: list[str] = []
        while index < len(lines):
            task = _TASK_LINE.match(lines[index])
            if not task:
                break
            done = task.group(1).lower() == "x"
            label = html.escape(task.group(2))
            items.append(
                '<li class="task{cls}"><label class="task__label">'
                '<input class="task__input" type="checkbox" data-task-toggle{checked}>'
                '<span class="task__text">{label}</span></label></li>'.format(
                    cls=" task--done" if done else "",
                    checked=" checked" if done else "",
                    label=label,
                )
            )
            index += 1
        chunks.append('<ul class="task-list">' + "".join(items) + "</ul>")

    flush()
    return "".join(chunks)


async def get_note(db: AsyncSession, user_id: int, note_id: int) -> Note | None:
    """取一条未删除笔记（越权返回 None）。"""
    note = await db.get(Note, note_id)
    if note is None or note.user_id != user_id or note.deleted_at is not None:
        return None
    return note


async def list_notes(
    db: AsyncSession,
    user_id: int,
    *,
    tag: str | None = None,
    q: str | None = None,
    page: int = 1,
    per_page: int = 30,
) -> list[Note]:
    """按标签 / 关键词列出笔记（标题 + 正文子串匹配）。"""
    stmt = select(Note).where(Note.user_id == user_id, Note.deleted_at.is_(None))
    if tag and tag not in ("all", "全部"):
        # chips 的「工作/读书/生活」是**笔记本**维度（PRD §7.4：44/28/24），
        # 只有不是笔记本名的值才回落到标签过滤。
        book = await db.execute(
            select(Notebook.id).where(Notebook.user_id == user_id, Notebook.name == tag)
        )
        book_id = book.scalar_one_or_none()
        if book_id:
            stmt = stmt.where(Note.notebook_id == book_id)
        else:
            stmt = stmt.join(NoteTag, NoteTag.note_id == Note.id).join(
                Tag, Tag.id == NoteTag.tag_id
            ).where(Tag.name == tag)
    if q:
        keyword = f"%{q.strip()}%"
        stmt = stmt.where(Note.title.ilike(keyword) | Note.content_md.ilike(keyword))
    stmt = stmt.order_by(Note.updated_at.desc()).offset((max(1, page) - 1) * per_page).limit(per_page)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def recent_notes(db: AsyncSession, user_id: int, limit: int = 3) -> list[Note]:
    """最近更新的笔记（D1「最近笔记」3 条）。"""
    result = await db.execute(
        select(Note)
        .where(Note.user_id == user_id, Note.deleted_at.is_(None))
        .order_by(Note.updated_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def count_notes(db: AsyncSession, user_id: int) -> int:
    """未删除笔记数（D1 统计卡）。"""
    total = await db.execute(
        select(func.count())
        .select_from(Note)
        .where(Note.user_id == user_id, Note.deleted_at.is_(None))
    )
    return int(total.scalar_one() or 0)


async def counts_by_tag(db: AsyncSession, user_id: int) -> dict[str, int]:
    """chips 计数：`全部` + 各**笔记本**（工作/读书/生活）的笔记数。

    设计稿 chips 是「全部 / 工作 / 读书 / 生活」，对应笔记本而不是标签；
    标签命中（搜索第三组）仍由 `tag_hits` 负责。
    """
    total = await count_notes(db, user_id)
    rows = await db.execute(
        select(Notebook.name, func.count(Note.id))
        .join(Note, Note.notebook_id == Notebook.id)
        .where(Notebook.user_id == user_id, Note.deleted_at.is_(None))
        .group_by(Notebook.name)
        .order_by(Notebook.sort_order)
    )
    counts = {"全部": total}
    for name, value in rows.all():
        counts[str(name)] = int(value)
    return counts


async def tags_of(db: AsyncSession, note_id: int) -> list[str]:
    """单条笔记的标签名。"""
    rows = await db.execute(
        select(Tag.name)
        .join(NoteTag, NoteTag.tag_id == Tag.id)
        .where(NoteTag.note_id == note_id)
        .order_by(Tag.id)
    )
    return [str(name) for (name,) in rows.all()]


async def tags_for_notes(db: AsyncSession, note_ids: Iterable[int]) -> dict[int, list[str]]:
    """批量取标签，避免列表 N+1。"""
    ids = [int(item) for item in note_ids]
    if not ids:
        return {}
    rows = await db.execute(
        select(NoteTag.note_id, Tag.name)
        .join(Tag, Tag.id == NoteTag.tag_id)
        .where(NoteTag.note_id.in_(ids))
        .order_by(Tag.id)
    )
    mapping: dict[int, list[str]] = {note_id: [] for note_id in ids}
    for note_id, name in rows.all():
        mapping.setdefault(int(note_id), []).append(str(name))
    return mapping


async def search_notes(
    db: AsyncSession, user_id: int, q: str, limit: int = 5
) -> list[Note]:
    """标题 + 正文子串搜索（全站搜索用）。"""
    keyword = (q or "").strip()
    if not keyword:
        return []
    pattern = f"%{keyword}%"
    result = await db.execute(
        select(Note)
        .where(
            Note.user_id == user_id,
            Note.deleted_at.is_(None),
            Note.title.ilike(pattern) | Note.content_md.ilike(pattern),
        )
        .order_by(Note.updated_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def tag_hits(db: AsyncSession, user_id: int, q: str, limit: int = 5) -> list[str]:
    """标签名命中（全站搜索第三组）。"""
    keyword = (q or "").strip()
    if not keyword:
        return []
    result = await db.execute(
        select(Tag.name)
        .where(Tag.user_id == user_id, Tag.name.ilike(f"%{keyword}%"))
        .order_by(Tag.name)
        .limit(limit)
    )
    return [str(name) for (name,) in result.all()]


def highlight(text: str, keyword: str) -> str:
    """把关键词包成 `<mark>`（已转义，可安全输出）。"""
    safe = html.escape(text or "")
    key = (keyword or "").strip()
    if not key:
        return safe
    pattern = re.compile(re.escape(html.escape(key)), re.IGNORECASE)
    return pattern.sub(lambda m: f"<mark>{m.group(0)}</mark>", safe)


def snippet(md_text: str, keyword: str, width: int = 80) -> str:
    """搜索命中片段：截取关键词前后各 width/2 个字符。"""
    plain = make_excerpt(md_text, limit=4000)
    key = (keyword or "").strip()
    if not key:
        return plain[:width]
    position = plain.lower().find(key.lower())
    if position < 0:
        return plain[:width]
    half = max(8, width // 2)
    start = max(0, position - half)
    end = min(len(plain), position + len(key) + half)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(plain) else ""
    return f"{prefix}{plain[start:end]}{suffix}"


def as_card(note: Note, tags: list[str]) -> NoteCard:
    """打包列表卡片。"""
    return NoteCard(note=note, tags=tags)


__all__ = [
    "NoteCard",
    "word_count",
    "make_excerpt",
    "render_markdown",
    "get_note",
    "list_notes",
    "recent_notes",
    "count_notes",
    "counts_by_tag",
    "tags_of",
    "tags_for_notes",
    "search_notes",
    "tag_hits",
    "highlight",
    "snippet",
    "as_card",
    "default_notebook",
    "create_note",
    "save_note",
    "soft_delete",
    "note_tags_map",
    "meta_line",
]


# ---------------------------------------------------------------------------
# 写操作（B06）：新建 / 自动保存 / 软删除
# ---------------------------------------------------------------------------


async def default_notebook(db: AsyncSession, user_id: int) -> int | None:
    """取用户第一个笔记本（默认「工作」）。"""
    result = await db.execute(
        select(Notebook.id)
        .where(Notebook.user_id == user_id)
        .order_by(Notebook.sort_order.asc(), Notebook.id.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_note(
    db: AsyncSession,
    user_id: int,
    *,
    title: str | None = None,
    notebook_id: int | None = None,
    commit: bool = True,
) -> Note:
    """新建笔记（默认「无标题笔记」，落在第一个笔记本）。"""
    from app.db.base import app_time

    clean = (title or "").strip() or "无标题笔记"
    book = notebook_id or await default_notebook(db, user_id)
    note = Note(
        user_id=user_id,
        notebook_id=book,
        title=clean[:200],
        content_md="",
        excerpt="",
        word_count=0,
        created_at=app_time(),
        updated_at=app_time(),
    )
    db.add(note)
    await db.flush()
    if commit:
        await db.commit()
    return note


async def save_note(
    db: AsyncSession,
    user_id: int,
    note_id: int,
    *,
    title: str | None = None,
    content_md: str | None = None,
    commit: bool = True,
) -> Note:
    """保存标题/正文，重算摘要与字数，返回更新后的笔记。"""
    from app.db.base import app_time

    note = await get_note(db, user_id, note_id)
    if note is None:
        from app.errors import NotFoundError

        raise NotFoundError("笔记不存在")
    if title is not None:
        note.title = (title.strip() or "无标题笔记")[:200]
    if content_md is not None:
        # 只有正文**真的变了**才重算摘要与字数：
        # 种子里主角笔记的 328 字是 PRD 锚点（正文按通用规则只算得出 305），
        # 自动保存原样回写时不能把它改小，否则元信息行会从「328 字」跳到「305 字」。
        if content_md != note.content_md:
            note.content_md = content_md
            note.excerpt = make_excerpt(content_md)
            note.word_count = word_count(content_md)
    note.updated_at = app_time()
    await db.flush()
    if commit:
        await db.commit()
    return note


async def soft_delete(db: AsyncSession, user_id: int, note_id: int, commit: bool = True) -> None:
    """把笔记移入回收站（软删）。"""
    from app.db.base import app_time
    from app.errors import NotFoundError

    note = await get_note(db, user_id, note_id)
    if note is None:
        raise NotFoundError("笔记不存在")
    note.deleted_at = app_time()
    await db.flush()
    if commit:
        await db.commit()


async def note_tags_map(db: AsyncSession, user_id: int) -> dict[int, list[str]]:
    """该用户全部笔记的标签映射（列表渲染用）。"""
    rows = await db.execute(
        select(NoteTag.note_id, Tag.name)
        .join(Tag, Tag.id == NoteTag.tag_id)
        .join(Note, Note.id == NoteTag.note_id)
        .where(Note.user_id == user_id, Note.deleted_at.is_(None))
        .order_by(Tag.id)
    )
    mapping: dict[int, list[str]] = {}
    for note_id, name in rows.all():
        mapping.setdefault(int(note_id), []).append(str(name))
    return mapping


async def meta_line(db: AsyncSession, note: Note) -> str:
    """元信息行：`2026-10-16 19:20 · 更新于 2 天前 · 328 字 · #工作`。"""
    from app.db.base import fmt_dt, smart_time

    tags = await tags_of(db, note.id)
    parts = [
        fmt_dt(note.created_at),
        f"更新于 {smart_time(note.updated_at)}",
        f"{note.word_count} 字",
    ]
    if tags:
        parts.append(" ".join(f"#{name}" for name in tags[:2]))
    return " · ".join(parts)
