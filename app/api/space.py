"""空间接口：成员角色变更、移除成员、邀请（占位）、新建空间、分享链接增改。

权限全部走 `services/permission`：`MANAGE_MEMBERS` 控制成员，`RESHARE` 控制链接。
readonly / viewer 调用一律 403（UI 同时置灰，双保险）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time
from app.db import seed_content as seedtext
from app.deps import get_db
from app.errors import NotFoundError
from app.models.file import OWNER_SPACE, OWNER_USER
from app.models.share import MODE_UPLOAD
from app.models.space import ROLE_LABELS, Space
from app.models.user import User
from app.services import audit as auditsvc
from app.services import permission as permsvc
from app.services import quota as quotasvc
from app.services import share as sharesvc
from app.services import stats

from app.api import api_user, json_err, json_ok, quota_payload  # noqa: E402

router = APIRouter()

# 演示版：D4 在「设计共建」页同时展示投递箱链接（PRD §6.6 两张核心链接卡）。
# 与 web/spaces.py 的 EXTRA_LINK_CODES 保持一致；B7 删除 web/ 后以本文件为准。
EXTRA_LINK_CODES = ("hw-3k9d",)

ROLE_OPTIONS: tuple[dict[str, str], ...] = (
    {"value": "admin", "label": "管理员"},
    {"value": "editor", "label": "编辑"},
    {"value": "viewer", "label": "只读"},
)


def _space_head(space: Space) -> dict[str, Any]:
    """空间基本信息（卡片里嵌的那一层）。"""
    return {
        "id": space.id,
        "name": space.name,
        "description": space.description or "",
        "status": space.status,
    }


def _link_payload(view: sharesvc.ShareView) -> dict[str, Any]:
    """分享链接卡（`ShareLink` + `ShareView` 的展示字段）。"""
    link = view.link
    return {
        "id": link.id,
        "code": link.code,
        "title": link.title,
        "url": view.url,
        "mode": link.mode,
        "mode_text": view.mode_text,
        "mode_upload": link.mode == MODE_UPLOAD,
        "need_code": bool(link.need_code),
        "expires_at": link.expires_at.isoformat() if link.expires_at else None,
        "expiry_text": view.expiry_text,
        "status": link.status,
        "status_text": view.status_text,
        "status_tone": view.status_tone,
    }


async def _space_card(db: AsyncSession, space: Space, user: User) -> dict[str, Any]:
    """空间卡数据（列表变体与详情页共用）。"""
    owner = await db.get(User, space.owner_id)
    quota_view = await quotasvc.account(db, OWNER_SPACE, space.id)
    mask = await permsvc.space_mask(db, space.id, user)
    return {
        "space": _space_head(space),
        "owner_name": owner.display_name if owner else "—",
        "quota": quota_payload(quota_view),
        "member_count": int(space.member_count or 0),
        "can_manage": bool(mask & permsvc.MANAGE_MEMBERS),
        "can_reshare": bool(mask & permsvc.RESHARE),
        "is_member": mask != permsvc.NO_ACCESS,
    }


async def _link_cards(db: AsyncSession, space_id: int) -> list[dict[str, Any]]:
    """空间链接卡视图（含演示版附加链接）。"""
    links = list(await sharesvc.list_for_space(db, space_id))
    if space_id == 1:
        existing = {link.code for link in links}
        for code in EXTRA_LINK_CODES:
            if code in existing:
                continue
            extra = await sharesvc.get_by_code(db, code)
            if extra is not None:
                links.append(extra)
    return [_link_payload(sharesvc.view_of(link)) for link in links]


@router.get("/spaces")
async def list_spaces(
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """D4 空间列表：4 张空间卡 + 个人配额 + 归属说明。"""
    spaces = await stats.spaces_of_user(db, user.id)
    cards = [await _space_card(db, space, user) for space in spaces]
    quota_view = await quotasvc.account(db, OWNER_USER, user.id)
    return json_ok(
        {
            "cards": cards,
            "quota": quota_payload(quota_view),
            "ownership_note": seedtext.SPACE_OWNERSHIP_NOTE,
        }
    )


@router.get("/spaces/{space_id}")
async def space_detail(
    space_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """D4/M4 空间详情。

    **非成员返回 200 + `restricted:true`**（不是 403/404）：SPA 需要区分
    「空间不存在」（404）与「你还不是成员」（200 + 只给空间卡与归属说明）。
    """
    space = await db.get(Space, space_id)
    if space is None:
        raise NotFoundError("空间不存在")

    card = await _space_card(db, space, user)
    crumbs = [
        {"name": "共享空间", "href": "/spaces"},
        {"name": space.name, "href": f"/spaces/{space.id}"},
    ]
    member = await permsvc.space_member(db, space_id, user.id)

    if member is None:
        return json_ok(
            {
                "space": _space_head(space),
                "card": card,
                "restricted": True,
                "members": [],
                "avatars": [],
                "avatar_extra": 0,
                "links": [],
                "ownership_note": seedtext.SPACE_OWNERSHIP_NOTE,
                "role_options": [],
                "crumbs": crumbs,
            }
        )

    members = await permsvc.list_members(db, space_id)
    avatar_rows, avatar_extra = await permsvc.avatars(db, space_id, limit=5)
    links = await _link_cards(db, space_id)
    return json_ok(
        {
            "space": _space_head(space),
            "card": card,
            "restricted": False,
            "members": [
                {
                    "user_id": row.user.id,
                    "display_name": row.user.display_name,
                    "email": row.user.email,
                    "avatar_color": row.user.avatar_color,
                    "role": row.member.role,
                    "role_label": row.role_label,
                    "joined_text": row.joined_text,
                    "is_owner": bool(row.is_owner),
                    "can_change": bool(row.can_change),
                }
                for row in members
            ],
            "avatars": [{"name": name, "color": color} for name, color in avatar_rows],
            "avatar_extra": int(avatar_extra),
            "links": links,
            "ownership_note": seedtext.SPACE_OWNERSHIP_NOTE,
            "role_options": [dict(item) for item in ROLE_OPTIONS],
            "crumbs": crumbs,
        }
    )


async def _payload(request: Request) -> dict[str, Any]:
    """容错读取 JSON 体。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return body if isinstance(body, dict) else {}


@router.post("/spaces/{space_id}/members/{user_id}")
async def change_member_role(
    space_id: int,
    user_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """变更成员角色（Owner 不可降级）。"""
    await permsvc.require_space(db, space_id, user, permsvc.MANAGE_MEMBERS)
    body = await _payload(request)
    role = str(body.get("role", ""))
    member = await permsvc.change_role(
        db, space_id=space_id, target_user_id=user_id, role=role
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="MEMBER_ROLE_CHANGED",
        target_type="space_member",
        target_id=user_id,
        title=f"成员角色改为 {ROLE_LABELS.get(role, role)}",
        space_id=space_id,
    )
    return json_ok(
        {"ok": True, "badge": {"role": member.role, "label": ROLE_LABELS.get(member.role, member.role)}}
    )


@router.delete("/spaces/{space_id}/members/{user_id}")
async def remove_member(
    space_id: int,
    user_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """移除成员（其上传的文件保留在空间中）。"""
    await permsvc.require_space(db, space_id, user, permsvc.MANAGE_MEMBERS)
    remaining = await permsvc.remove_member(
        db, space_id=space_id, target_user_id=user_id
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="MEMBER_REMOVED",
        target_type="space_member",
        target_id=user_id,
        title="移除了空间成员",
        space_id=space_id,
    )
    return json_ok({"ok": True, "member_count": remaining})


@router.post("/spaces/{space_id}/invite")
async def invite_member(
    space_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """邀请成员（占位：返回可复制的邀请链接，不发送邮件）。"""
    await permsvc.require_space(db, space_id, user, permsvc.MANAGE_MEMBERS)
    return json_ok(
        {
            "invite_url": f"space.zhiyuan.dev/join/{space_id}-{app_time().strftime('%m%d')}",
            "message": "演示版说明：邀请成员 需接入 团队目录与邀请邮件服务，当前展示为占位链接。",
        }
    )


@router.post("/spaces")
async def create_space(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新建共享空间（创建者成为 Owner）。"""
    body = await _payload(request)
    name = str(body.get("name", "")).strip()
    if not name:
        return json_err("VALIDATION_ERROR", "请填写空间名称", 422)
    space = await permsvc.create_space(
        db,
        owner_id=user.id,
        name=name,
        description=str(body.get("description", "")),
    )
    return json_ok({"space_id": space.id, "name": space.name})


@router.post("/shares")
async def create_share(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """创建分享链接（空间或节点，需 RESHARE 权限）。"""
    body = await _payload(request)
    space_id = body.get("space_id")
    node_id = body.get("node_id")
    if space_id:
        await permsvc.require_space(db, int(space_id), user, permsvc.RESHARE)
    elif node_id:
        await permsvc.require_node(db, int(node_id), user, permsvc.RESHARE)

    mode = str(body.get("mode", "preview"))
    expires_in = int(body.get("expires_in") or 0)
    need_code = bool(body.get("need_code"))
    link = await sharesvc.create(
        db,
        created_by=user.id,
        title=str(body.get("title") or "未命名分享"),
        mode=mode,
        space_id=int(space_id) if space_id else None,
        node_id=int(node_id) if node_id else None,
        expires_in=expires_in,
        need_code=need_code,
        access_code=str(body.get("access_code") or "") or None,
    )
    view = sharesvc.view_of(link)
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="SHARE_CREATED",
        target_type="share_link",
        target_id=link.id,
        title=f"创建了共享链接 {link.title}",
        space_id=link.space_id,
    )
    return json_ok(
        {
            "share": {
                "id": link.id,
                "code": link.code,
                "url": view.url,
                "mode": link.mode,
                "need_code": link.need_code,
                "expires_at": link.expires_at.isoformat() if link.expires_at else None,
                "expiry_text": view.expiry_text,
                "status": link.status,
                "status_text": view.status_text,
            }
        }
    )


@router.post("/shares/{share_id}/status")
async def set_share_status(
    share_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """启用 / 停用分享链接。"""
    link = await sharesvc.ensure_link(db, share_id)
    if link.space_id:
        await permsvc.require_space(db, link.space_id, user, permsvc.RESHARE)
    elif link.node_id:
        await permsvc.require_node(db, link.node_id, user, permsvc.RESHARE)
    body = await _payload(request)
    status = str(body.get("status", ""))
    link = await sharesvc.set_status(db, link, status)
    return json_ok({"ok": True, "status": link.status, "status_text": sharesvc.status_text(link)})


__all__ = ["router"]
