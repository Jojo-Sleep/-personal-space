"""空间接口：成员角色变更、移除成员、邀请（占位）、新建空间、分享链接增改。

权限全部走 `services/permission`：`MANAGE_MEMBERS` 控制成员，`RESHARE` 控制链接。
readonly / viewer 调用一律 403（UI 同时置灰，双保险）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time
from app.deps import get_db
from app.models.space import ROLE_LABELS
from app.models.user import User
from app.services import audit as auditsvc
from app.services import permission as permsvc
from app.services import share as sharesvc

from app.api import api_user, json_err, json_ok  # noqa: E402

router = APIRouter()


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
