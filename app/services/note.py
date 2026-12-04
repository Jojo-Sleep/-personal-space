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
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.note import Note, NoteTag, Tag, Todo

# 只开 commonmark + 表格 + 删除线；不允许裸 HTML（内容来自用户输入）
_md = (
    MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})
    .enable("table")
    .enable("strikethrough")
)

_TASK_LINE = re.compile(r"^- \[([ xX])\]\s+(.*)$")
_TASK_MARK = re.compile(r"^- \[[ xX]\]")
_MD_MARKS = re.compile(r"```.*?```", re.S)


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
                '<li class="task{cls}"><div class="task__label">'
                '<input class="task__input" type="checkbox" data-task-toggle aria-label="{label}"{checked}>'
                '<span class="task__text">{label}</span></div></li>'.format(
                    cls=" task--done" if done else "",
                    checked=" checked" if done else "",
                    label=label,
                )
            )
            index += 1
        chunks.append('<ul class="task-list">' + "".join(items) + "</ul>")

    flush()
    return "".join(chunks)


# ---------------------------------------------------------------------------
# 待办 ↔ 今日任务 状态同步
# ---------------------------------------------------------------------------


def locate_task(
    content: str, *, line: int | None = None, text: str = ""
) -> tuple[int, str] | None:
    """在笔记正文里定位一条待办，返回 `(行号, 待办文本)`，找不到返回 `None`。

    `line` 只是提示（笔记被编辑过行号会漂移）：先校验该行是否正好是目标待办，
    不匹配再按文本从上到下找第一条同名待办。
    """
    target = (text or "").strip()
    if not target:
        return None
    lines = (content or "").splitlines()
    if line is not None and 0 <= line < len(lines):
        match = _TASK_LINE.match(lines[line].strip())
        if match is not None and match.group(2).strip() == target:
            return line, target
    for index, raw in enumerate(lines):
        match = _TASK_LINE.match(raw.strip())
        if match is not None and match.group(2).strip() == target:
            return index, target
    return None


def task_done_at(content: str, line: int) -> bool:
    """读某一行待办的勾选状态。"""
    lines = (content or "").splitlines()
    if not 0 <= line < len(lines):
        return False
    match = _TASK_LINE.match(lines[line].strip())
    return match is not None and match.group(1).lower() == "x"


def _replace_line(content: str, index: int, text: str) -> str:
    """替换正文某一行，保留原有的结尾换行习惯。"""
    lines = content.splitlines()
    lines[index] = text
    return "\n".join(lines) + ("\n" if content.endswith("\n") else "")


async def set_task_done(
    db: AsyncSession,
    user_id: int,
    note_id: int,
    *,
    line: int | None = None,
    text: str = "",
    done: bool,
    commit: bool = True,
) -> bool:
    """把笔记正文里某条待办的 `- [ ]` / `- [x]` 改成目标状态。

    首页勾选（或取消）来源待办时回写笔记；定位不到（待办被删/改写）返回 `False`。
    """
    note = await get_note(db, user_id, note_id)
    if note is None:
        return False
    located = locate_task(note.content_md or "", line=line, text=text)
    if located is None:
        return False
    index, _ = located
    raw = (note.content_md or "").splitlines()[index]
    stripped = raw.strip()
    indent = raw[: len(raw) - len(raw.lstrip())]
    marked = _TASK_MARK.sub("- [x]" if done else "- [ ]", stripped, count=1)
    content = _replace_line(note.content_md or "", index, indent + marked)
    note.content_md = content
    note.excerpt = make_excerpt(content)
    note.word_count = word_count(content)
    await db.flush()
    if commit:
        await db.commit()
    return True


async def sync_todos_from_note(
    db: AsyncSession,
    user_id: int,
    note_id: int,
    old_content: str,
    new_content: str,
    *,
    commit: bool = True,
) -> int:
    """笔记保存后：把正文里**状态发生变化**的待办同步回来源今日待办。

    只处理「这次保存里勾选状态真的变了」的待办：单纯编辑正文不会覆盖
    用户在首页手动勾选过的状态。返回同步条数。
    """
    from app.db.base import app_time

    result = await db.execute(
        select(Todo).where(Todo.user_id == user_id, Todo.source_note_id == note_id)
    )
    changed = 0
    for todo in result.scalars().all():
        target = todo.source_text or todo.title
        located = locate_task(new_content, line=todo.source_line, text=target)
        if located is None:
            continue
        index, found_text = located
        now_done = task_done_at(new_content, index)
        old_located = locate_task(old_content, line=todo.source_line, text=target)
        if old_located is not None:
            was_done = task_done_at(old_content, old_located[0])
            if was_done == now_done:
                continue
        if now_done == bool(todo.done):
            continue
        todo.done = now_done
        todo.completed_at = app_time() if now_done else None
        todo.source_line = index
        todo.source_text = found_text
        changed += 1
    if changed and commit:
        await db.commit()
    return changed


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
    untagged: bool = False,
    q: str | None = None,
    page: int = 1,
    per_page: int = 30,
) -> list[Note]:
    """按标签 / 关键词列出笔记（标题 + 正文子串匹配）。

    两个筛选维度互相排斥的只有 `untagged`：它表示「一篇标签都没有」，
    与 `tag` 同时出现时以 `untagged` 为准（前端「其他」视图不会带 `tag`）。

    Args:
        db: 会话。
        user_id: 当前用户。
        tag: **标签名**精确过滤（`全部` / `all` 视为不过滤）。
        untagged: 只看没有标签的笔记。
        q: 标题 + 正文关键词。
        page: 页号（从 1 开始）。
        per_page: 每页条数。

    Returns:
        该页笔记列表。
    """
    stmt = select(Note).where(Note.user_id == user_id, Note.deleted_at.is_(None))
    if untagged:
        # NOT EXISTS 比 "LEFT JOIN + IS NULL" 更省：不需要为每篇笔记展开一次连接
        has_tag = (
            select(NoteTag.note_id).where(NoteTag.note_id == Note.id).exists()
        )
        stmt = stmt.where(~has_tag)
    elif tag and tag not in ("all", "全部"):
        # 按标签名精确拿 tag，再连 note_tag。
        stmt = (
            stmt.join(NoteTag, NoteTag.note_id == Note.id)
            .join(Tag, Tag.id == NoteTag.tag_id)
            .where(Tag.user_id == user_id, Tag.name == tag)
        )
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


@dataclass(slots=True)
class NoteTask:
    """从笔记正文里抽取出的一条未完成待办（新增待办的来源项）。"""

    note_id: int
    note_title: str
    line: int
    title: str


async def undone_tasks(
    db: AsyncSession, user_id: int, note_limit: int = 20, limit: int = 8
) -> list[NoteTask]:
    """最近笔记里未勾选的待办，供首页「从备忘录选择」使用。

    只扫最近 `note_limit` 篇笔记，避免全表扫描。
    """
    result = await db.execute(
        select(Note.id, Note.title, Note.content_md)
        .where(Note.user_id == user_id, Note.deleted_at.is_(None))
        .order_by(Note.updated_at.desc())
        .limit(note_limit)
    )
    tasks: list[NoteTask] = []
    for note_id, title, content in result.all():
        for line_no, line in enumerate((content or "").splitlines()):
            match = _TASK_LINE.match(line.strip())
            if match is None or match.group(1).lower() == "x":
                continue
            tasks.append(
                NoteTask(
                    note_id=int(note_id),
                    note_title=title,
                    line=line_no,
                    title=match.group(2).strip(),
                )
            )
            if len(tasks) >= limit:
                return tasks
    return tasks


async def count_notes(db: AsyncSession, user_id: int) -> int:
    """未删除笔记数（D1 统计卡）。"""
    total = await db.execute(
        select(func.count())
        .select_from(Note)
        .where(Note.user_id == user_id, Note.deleted_at.is_(None))
    )
    return int(total.scalar_one() or 0)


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


__all__ = [
    "word_count",
    "make_excerpt",
    "render_markdown",
    "get_note",
    "list_notes",
    "recent_notes",
    "count_notes",
    "tags_of",
    "tags_for_notes",
    "search_notes",
    "tag_hits",
    "snippet",
    "locate_task",
    "task_done_at",
    "set_task_done",
    "sync_todos_from_note",
    "create_note",
    "save_note",
    "soft_delete",
    "meta_line",
    # 标签域（R2）
    "RESERVED_TAG_NAMES",
    "TAG_NAME_MAX_LENGTH",
    "normalize_tag_name",
    "normalize_tag_names",
    "find_tag_by_name",
    "get_tag",
    "tag_count",
    "list_tags",
    "tag_payload",
    "create_or_get_tag",
    "rename_tag",
    "delete_tag",
    "set_note_tags",
    "count_untagged",
    "counts_summary",
]


# ---------------------------------------------------------------------------
# 写操作（B06）：新建 / 自动保存 / 软删除
# ---------------------------------------------------------------------------


async def create_note(
    db: AsyncSession,
    user_id: int,
    *,
    title: str | None = None,
    content_md: str = "",
    tags: list[str] | None = None,
    commit: bool = True,
) -> Note:
    """新建笔记（默认「无标题笔记」）。

    笔记靠标签归类，「其他」视图 = 无标签。
    `tags` 传的是**标签名**，逐个 `get_or_create` 后批量写 `note_tag`。

    Args:
        db: 会话。
        user_id: 当前用户。
        title: 标题，空则「无标题笔记」。
        content_md: 正文 Markdown。
        tags: 标签名列表（可为空）。
        commit: 是否提交事务。

    Returns:
        新建的笔记。
    """
    from app.db.base import app_time

    clean = (title or "").strip() or "无标题笔记"
    note = Note(
        user_id=user_id,
        title=clean[:200],
        content_md=content_md or "",
        excerpt=make_excerpt(content_md or ""),
        word_count=word_count(content_md or ""),
        created_at=app_time(),
        updated_at=app_time(),
    )
    db.add(note)
    await db.flush()
    if tags:
        await set_note_tags(db, user_id, note.id, tags, commit=False)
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
    tags: list[str] | None = None,
    commit: bool = True,
) -> Note:
    """保存标题/正文/标签，重算摘要与字数，返回更新后的笔记。

    `tags` 是**全量替换**语义：`None` = 不动标签；`[]` = 清空（落到「其他」）；
    非空列表 = 恰好这几个。前端在详情面板只改标签时也只发 `tags`。
    """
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
            old_content = note.content_md
            note.content_md = content_md
            note.excerpt = make_excerpt(content_md)
            note.word_count = word_count(content_md)
            # 备忘录里勾选/取消待办 → 同步回来源今日任务
            await sync_todos_from_note(
                db, user_id, note.id, old_content, content_md, commit=False
            )
    if tags is not None:
        await set_note_tags(db, user_id, note.id, tags, commit=False)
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


# ---------------------------------------------------------------------------
# 标签域（R2）：列表 / 新建（幂等）/ 改名 / 删除 / 笔记 ↔ 标签绑定
# ---------------------------------------------------------------------------

#: 系统保留名：这些名字是 chips 的固定槽位（「全部」「其他」）或回收站语义，
#: 一旦被用户建成真标签，界面上就会出现两个「其他」，或者「全部」变成可点的过滤器。
RESERVED_TAG_NAMES: frozenset[str] = frozenset({"全部", "其他", "置顶", "回收站"})

#: `Tag.name` 是 `String(32)`；SQLite 不报错而是**静默截断**，所以必须在应用层挡住。
TAG_NAME_MAX_LENGTH = 32


def normalize_tag_name(raw: object) -> str:
    """把用户输入的标签名规范化。

    规则（4 个标签接口共用）：`strip()` → 去掉**开头所有** `#` → 再 `strip()`。

    Args:
        raw: 原始输入（可能是 `"  #会议  "` 这种）。

    Returns:
        规范化后的标签名。

    Raises:
        ValidationError: 空名 / 超过 32 字 / 系统保留名。
    """
    from app.errors import ValidationError

    name = str(raw if raw is not None else "").strip()
    while name.startswith("#"):
        name = name[1:].strip()
    if not name:
        raise ValidationError("标签名不能为空")
    if len(name) > TAG_NAME_MAX_LENGTH:
        raise ValidationError(f"标签名最多 {TAG_NAME_MAX_LENGTH} 个字符")
    if name in RESERVED_TAG_NAMES:
        raise ValidationError("这是系统保留的名称")
    return name


def normalize_tag_names(values: list[object]) -> list[str]:
    """批量规范化，并按 `lower()` 去重（保留首次出现的顺序与大小写）。

    Args:
        values: 原始输入列表。

    Returns:
        规范化后的标签名列表（可能为空）。
    """
    names: list[str] = []
    seen: set[str] = set()
    for value in values:
        name = normalize_tag_name(value)
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        names.append(name)
    return names


async def find_tag_by_name(db: AsyncSession, user_id: int, name: str) -> Tag | None:
    """按名字查标签（**大小写不敏感**）。

    SQLite 的 `uq_tag_user_name` 是大小写敏感的，`Work` 与 `work` 会是两行；
    查重必须走 `lower()`，否则「先建 QA 再建 qa」就会得到两个标签。

    Args:
        db: 会话。
        user_id: 当前用户（标签是每用户独立命名空间）。
        name: 标签名（调用方负责先规范化）。

    Returns:
        命中的标签或 `None`。
    """
    result = await db.execute(
        select(Tag).where(Tag.user_id == user_id, func.lower(Tag.name) == name.lower())
    )
    return result.scalars().first()


async def get_tag(db: AsyncSession, user_id: int, tag_id: int) -> Tag | None:
    """按 id 取**自己的**标签（他人标签一律 `None`，不泄露存在性）。"""
    tag = await db.get(Tag, tag_id)
    if tag is None or tag.user_id != user_id:
        return None
    return tag


async def tag_count(db: AsyncSession, user_id: int, tag_id: int) -> int:
    """某标签在**未删除**笔记里的使用条数（chips 与 `GET /api/tags` 的口径）。"""
    total = await db.execute(
        select(func.count())
        .select_from(NoteTag)
        .join(Note, Note.id == NoteTag.note_id)
        .where(
            NoteTag.tag_id == tag_id,
            Note.user_id == user_id,
            Note.deleted_at.is_(None),
        )
    )
    return int(total.scalar_one() or 0)


async def list_tags(db: AsyncSession, user_id: int) -> list[dict[str, object]]:
    """标签 + 计数，按 `count` 降序、同 count 按 `name` 升序。

    用 **LEFT JOIN**：刚建出来还没挂笔记的标签（count=0）也要出现在列表里，
    否则用户在弹窗里"现场新建"的标签会立刻从管理器里消失。

    Args:
        db: 会话。
        user_id: 当前用户。

    Returns:
        `[{id, name, count}, ...]`
    """
    counted = func.count(Note.id)
    rows = await db.execute(
        select(Tag.id, Tag.name, counted)
        .select_from(Tag)
        .outerjoin(NoteTag, NoteTag.tag_id == Tag.id)
        .outerjoin(
            Note,
            (Note.id == NoteTag.note_id)
            & (Note.user_id == user_id)
            & (Note.deleted_at.is_(None)),
        )
        .where(Tag.user_id == user_id)
        .group_by(Tag.id, Tag.name)
        .order_by(counted.desc(), Tag.name.asc())
    )
    return [
        {"id": int(tag_id), "name": str(name), "count": int(count)}
        for tag_id, name, count in rows.all()
    ]


async def tag_payload(db: AsyncSession, user_id: int, tag: Tag) -> dict[str, object]:
    """单个标签的对外结构 `{id, name, count}`。"""
    return {"id": tag.id, "name": tag.name, "count": await tag_count(db, user_id, tag.id)}


async def create_or_get_tag(
    db: AsyncSession, user_id: int, raw_name: object, *, commit: bool = True
) -> tuple[Tag, bool]:
    """新建标签；已存在（大小写不敏感）则返回既有标签。

    **幂等而非 409**：前端「新建笔记」弹窗里是"现场新建标签"，
    输入一个已存在的名字应该直接选中它，不该报错。

    Args:
        db: 会话。
        user_id: 当前用户。
        raw_name: 原始名字（内部会规范化）。
        commit: 是否提交事务。

    Returns:
        `(tag, created)`
    """
    name = normalize_tag_name(raw_name)
    existing = await find_tag_by_name(db, user_id, name)
    if existing is not None:
        return existing, False
    tag = Tag(user_id=user_id, name=name)
    db.add(tag)
    await db.flush()
    if commit:
        await db.commit()
    return tag, True


async def rename_tag(
    db: AsyncSession, user_id: int, tag_id: int, raw_name: object, *, commit: bool = True
) -> tuple[Tag, bool]:
    """改名：只 `UPDATE tag.name`，`note_tag` 引用不动（引用它的笔记自动跟着改名）。

    Args:
        db: 会话。
        user_id: 当前用户。
        tag_id: 标签 id。
        raw_name: 新名字（内部规范化）。
        commit: 是否提交。

    Returns:
        `(tag, renamed)`；新名与本名 `lower()` 相等时 `renamed=False`
        （允许只改大小写，例如 `Work` → `work`）。

    Raises:
        NotFoundError: 标签不存在或不属于当前用户。
        ConflictError: 目标名已被**另一个**标签占用。
        ValidationError: 名字非法。
    """
    from app.errors import ConflictError, NotFoundError

    tag = await get_tag(db, user_id, tag_id)
    if tag is None:
        raise NotFoundError("标签不存在")
    name = normalize_tag_name(raw_name)
    same_as_self = name.lower() == tag.name.lower()
    if not same_as_self:
        clash = await find_tag_by_name(db, user_id, name)
        if clash is not None and clash.id != tag.id:
            raise ConflictError(f"已有同名标签「{clash.name}」")
        tag.name = name
        await db.flush()
        if commit:
            await db.commit()
        return tag, True
    if name != tag.name:
        # 仅大小写不同：允许改，但语义上不算"改名"（前端不必刷新列表顺序）
        tag.name = name
        await db.flush()
        if commit:
            await db.commit()
    return tag, False


async def delete_tag(
    db: AsyncSession, user_id: int, tag_id: int, *, commit: bool = True
) -> dict[str, object]:
    """删除标签：清 `note_tag` 关联 + 删 `tag` 行；**笔记一律不删**。

    `affected_notes` 与 `orphan_notes` 必须分开给：前者是"带过这个标签"的笔记数，
    后者是其中**删完就一个标签都不剩**的数量（真正落到「其他」的）。
    种子里「设计」那 11 篇同时还带「工作」，所以删「设计」时 `orphan_notes == 0`——
    前端据此决定要不要提"会变成「其他」"。

    Args:
        db: 会话。
        user_id: 当前用户。
        tag_id: 标签 id。
        commit: 是否提交。

    Returns:
        `{ok, tag:{id,name}, affected_notes, orphan_notes}`

    Raises:
        NotFoundError: 标签不存在或不属于当前用户。
    """
    from app.errors import NotFoundError

    tag = await get_tag(db, user_id, tag_id)
    if tag is None:
        raise NotFoundError("标签不存在")

    # 只统计**未删除**笔记：回收站里的笔记不该让 chips 的数字比点进去的条数大。
    # 真库里 `note id=1` 已被软删且带「工作」标签，若把它算进来，界面会显示
    # 「工作 44」而点进去只有 43 条。
    linked = await db.execute(
        select(NoteTag.note_id)
        .join(Note, Note.id == NoteTag.note_id)
        .where(
            NoteTag.tag_id == tag.id,
            Note.user_id == user_id,
            Note.deleted_at.is_(None),
        )
    )
    note_ids = {int(note_id) for (note_id,) in linked.all()}

    still_tagged: set[int] = set()
    if note_ids:
        others = await db.execute(
            select(NoteTag.note_id)
            .where(NoteTag.tag_id != tag.id, NoteTag.note_id.in_(note_ids))
            .distinct()
        )
        still_tagged = {int(note_id) for (note_id,) in others.all()}

    payload = {
        "ok": True,
        "tag": {"id": tag.id, "name": tag.name},
        "affected_notes": len(note_ids),
        "orphan_notes": len(note_ids - still_tagged),
    }

    # 关联行**全删**（含回收站里那些笔记的关联）：标签本身都没了，
    # 留着孤儿关联只会让 `note_tag` 越积越多，也不影响上面已经算好的两个数字。
    await db.execute(delete(NoteTag).where(NoteTag.tag_id == tag.id))
    await db.delete(tag)
    await db.flush()
    if commit:
        await db.commit()
    return payload


async def set_note_tags(
    db: AsyncSession,
    user_id: int,
    note_id: int,
    names: list[object],
    *,
    commit: bool = True,
) -> list[str]:
    """**全量替换**一篇笔记的标签集合。

    Args:
        db: 会话。
        user_id: 当前用户。
        note_id: 笔记 id。
        names: 标签名列表；`[]` = 清空（该篇落到「其他」）。
        commit: 是否提交。

    Returns:
        替换后的标签名列表（按入参顺序）。

    Raises:
        NotFoundError: 笔记不存在 / 不是自己的 / 已删除。
        ValidationError: 标签名非法。
    """
    from app.errors import NotFoundError

    note = await get_note(db, user_id, note_id)
    if note is None:
        raise NotFoundError("笔记不存在")

    resolved: list[Tag] = []
    for name in normalize_tag_names(list(names)):
        tag, _created = await create_or_get_tag(db, user_id, name, commit=False)
        resolved.append(tag)

    await db.execute(delete(NoteTag).where(NoteTag.note_id == note.id))
    for tag in resolved:
        db.add(NoteTag(note_id=note.id, tag_id=tag.id))
    await db.flush()
    if commit:
        await db.commit()
    return [tag.name for tag in resolved]


async def count_untagged(db: AsyncSession, user_id: int) -> int:
    """没有**任何**标签的未删除笔记数（「其他」视图的计数）。"""
    has_tag = select(NoteTag.note_id).where(NoteTag.note_id == Note.id).exists()
    total = await db.execute(
        select(func.count())
        .select_from(Note)
        .where(Note.user_id == user_id, Note.deleted_at.is_(None), ~has_tag)
    )
    return int(total.scalar_one() or 0)


async def counts_summary(db: AsyncSession, user_id: int) -> dict[str, object]:
    """`GET /api/notes` 的 `counts` 字段：{all, untagged, tags[]}。"""
    return {
        "all": await count_notes(db, user_id),
        "untagged": await count_untagged(db, user_id),
        "tags": [{"name": item["name"], "count": item["count"]} for item in await list_tags(db, user_id)],
    }
