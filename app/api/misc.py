"""杂项接口：全局搜索、主题偏好、占位说明埋点、待办勾选。

只做参数读取 → 调服务层 → 返回统一 JSON；不在路由里写 SQL。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.deps import get_db
from app.models.ops import ACT_PLACEHOLDER_CLICKED
from app.models.user import User
from app.security import set_cookie
from app.services import audit as auditsvc
from app.services import file as filesvc
from app.services import note as notesvc
from app.services import stats

router = APIRouter()

# 这些常量从 app.api 取，避免与本包初始化顺序耦合
from app.api import api_user, json_err, json_ok, quota_payload  # noqa: E402


async def _payload(request: Request) -> dict[str, Any]:
    """容错读取 JSON 体（表单或空体都返回 {}）。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - 空体/非 JSON 一律当空处理
        return {}
    return body if isinstance(body, dict) else {}


@router.get("/search")
async def global_search(
    request: Request,
    q: str = "",
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """全局搜索：文件 / 笔记 / 标签各 ≤5 条。"""
    keyword = (q or "").strip()
    if not keyword:
        return json_ok({"files": [], "notes": [], "tags": []})

    nodes = await filesvc.search_nodes(db, "user", user.id, keyword, limit=5)
    note_rows = await notesvc.search_notes(db, user.id, keyword, limit=5)
    tags = await notesvc.tag_hits(db, user.id, keyword, limit=5)

    return json_ok(
        {
            "q": keyword,
            "files": [
                {
                    "id": node.id,
                    "name": node.name,
                    "kind": filesvc.kind_of(node),
                    "icon": filesvc.icon_of(node),
                    "is_dir": bool(node.is_dir),
                    "meta": f"{node.size:,} B" if not node.is_dir else "文件夹",
                    "href": f"/drive?panel={node.id}",
                }
                for node in nodes
            ],
            "notes": [
                {
                    "id": note.id,
                    "title": note.title,
                    "snippet": notesvc.snippet(note.content_md, keyword),
                    "href": f"/notes?note={note.id}",
                }
                for note in note_rows
            ],
            "tags": tags,
        }
    )


@router.post("/prefs/theme")
async def set_theme(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """保存主题偏好：写 Cookie + 同步 `user.theme`（服务端兜底）。"""
    payload = await _payload(request)
    theme = str(payload.get("theme", "")).lower()
    if theme not in ("light", "dark"):
        return json_err("VALIDATION_ERROR", "主题取值不合法", 422)

    user.theme = theme
    await db.commit()

    response = json_ok({"theme": theme})
    set_cookie(response, settings.THEME_COOKIE, theme, max_age=31536000, http_only=False)
    return response


@router.post("/placeholder")
async def placeholder_click(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """占位功能点击埋点：写一条 PLACEHOLDER_CLICKED 活动。"""
    payload = await _payload(request)
    feature = str(payload.get("feature", "占位功能"))[:80]
    dependency = str(payload.get("dependency", ""))[:120]
    message = f"演示版说明：{feature} 需接入 {dependency or '对应外部服务'}，当前展示为占位逻辑。"

    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action=ACT_PLACEHOLDER_CLICKED,
        target_type="feature",
        title=feature,
        detail={"dependency": dependency},
    )
    return json_ok({"message": message, "feature": feature})


@router.post("/todos/{todo_id}")
async def toggle_todo(
    todo_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """勾选/取消待办，返回最新进度 `{done,total}`。"""
    payload = await _payload(request)
    done = payload.get("done")
    todo = await stats.toggle_todo(db, user.id, todo_id, done)
    if todo is None:
        return json_err("NOT_FOUND", "待办不存在", 404)

    done_count, total = await stats.todo_progress(db, user.id)
    return json_ok(
        {
            "id": todo.id,
            "done": todo.done,
            "progress": {"done": done_count, "total": total},
        }
    )


@router.post("/todos")
async def create_todo(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新增一条待办。"""
    payload = await _payload(request)
    title = str(payload.get("title", "")).strip()
    if not title:
        return json_err("VALIDATION_ERROR", "请填写待办内容", 422)

    routine = payload.get("routine", False)
    if not isinstance(routine, bool):
        return json_err("VALIDATION_ERROR", "routine 需为布尔值", 422)

    # 可选来源：从备忘录选出待办时带上 note_id + line，服务层校验后建立同步关系
    note_id = payload.get("note_id")
    line = payload.get("line")
    if note_id is not None:
        try:
            note_id = int(note_id)
            line = int(line) if line is not None else None
        except (TypeError, ValueError):
            return json_err("VALIDATION_ERROR", "来源待办参数不合法", 422)
    else:
        note_id = None
        line = None

    todo = await stats.create_todo(
        db,
        user.id,
        title,
        routine=routine,
        source_note_id=note_id,
        source_line=line,
    )

    done_count, total = await stats.todo_progress(db, user.id)
    return json_ok(
        {
            "id": todo.id,
            "title": todo.title,
            "routine": bool(todo.routine),
            "progress": {"done": done_count, "total": total},
        }
    )


@router.delete("/todos/{todo_id}")
async def delete_todo(
    todo_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """删除一条待办，返回最新进度 `{done,total}`。"""
    ok = await stats.delete_todo(db, user.id, todo_id)
    if not ok:
        return json_err("NOT_FOUND", "待办不存在", 404)

    done_count, total = await stats.todo_progress(db, user.id)
    return json_ok({"ok": True, "progress": {"done": done_count, "total": total}})


@router.post("/todos/{todo_id}/routine")
async def set_todo_routine(
    todo_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """切换「日常」标记：日常任务每天刷新后保留，普通任务次日清空。"""
    payload = await _payload(request)
    routine = payload.get("routine")
    if not isinstance(routine, bool):
        return json_err("VALIDATION_ERROR", "routine 需为布尔值", 422)

    todo = await stats.set_todo_routine(db, user.id, todo_id, routine)
    if todo is None:
        return json_err("NOT_FOUND", "待办不存在", 404)
    return json_ok({"id": todo.id, "routine": bool(todo.routine)})


@router.get("/dashboard")
async def dashboard(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """D1/M1 首页全量聚合（`services.stats.overview` 的逐字段序列化）。

    前端**不做任何时间/体积格式化**：`size_text` / `time_text` / `date_line`
    全部由服务层按演示时钟（`app_time()`）算好，否则 328 / 12.4 GB / 下午好 会对不上。
    """
    data = await stats.overview(db, user)
    return json_ok(
        {
            "greeting": data.greeting,
            "display_name": data.display_name,
            "date_line": data.date_line,
            "stats": [
                {
                    "key": card.key,
                    "label": card.label,
                    "value": card.value,
                    "suffix": card.suffix,
                    "icon": card.icon,
                    "href": card.href,
                }
                for card in data.stats
            ],
            "recent_files": [
                {
                    "id": item.node.id,
                    "name": item.node.name,
                    "is_dir": bool(item.node.is_dir),
                    "icon": item.icon,
                    "size_text": item.size_text,
                    "time_text": item.time_text,
                    "status_label": item.status_label,
                    "shared": bool(item.shared),
                    "href": f"/drive?panel={item.node.id}",
                }
                for item in data.recent_files
            ],
            "todos": [
                {
                    "id": todo.id,
                    "title": todo.title,
                    "done": bool(todo.done),
                    "routine": bool(todo.routine),
                }
                for todo in data.todos
            ],
            "todo_done": int(data.todo_done),
            "todo_total": int(data.todo_total),
            "recent_notes": [
                {
                    "id": item.note.id,
                    "title": item.note.title,
                    "excerpt": item.note.excerpt,
                    "tags": list(item.tags),
                    "time_text": item.time_text,
                }
                for item in data.recent_notes
            ],
            "activities": [
                {
                    "actor": item.actor,
                    "text": item.text,
                    "time_text": item.time_text,
                    "icon": item.icon,
                }
                for item in data.activities
            ],
            "quota": quota_payload(data.quota),
            "spaces": [
                {
                    "id": space.id,
                    "name": space.name,
                    "member_count": int(space.member_count or 0),
                }
                for space in data.spaces
            ],
            "file_total": int(data.file_total),
        }
    )


__all__ = ["router"]
