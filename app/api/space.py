"""空间接口：成员角色变更、移除成员、邀请链接、新建空间、退出/转让/解散、分享链接增改。

权限全部走 `services/permission`：`MANAGE_MEMBERS` 控制成员与邀请，`RESHARE` 控制链接。
readonly / viewer 调用一律 403（UI 同时置灰，双保险）。

「退出空间」是成员自己的权利，不走 `MANAGE_MEMBERS`（否则 viewer 反而退不掉）；
「转让 / 解散」只认 `space.owner_id`——这是空间的归属，不是一条可收窄的 ACL。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import seed_content as seedtext
from app.deps import current_user, get_db
from app.errors import NotFoundError
from app.models.file import OWNER_SPACE, OWNER_USER
from app.models.share import MODE_UPLOAD
from app.models.space import ROLE_LABELS, Space
from app.models.user import User
from app.services import audit as auditsvc
from app.services import invite as invitesvc
from app.services import permission as permsvc
from app.services import quota as quotasvc
from app.services import share as sharesvc
from app.services import space_ops as spaceopssvc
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

#: `PATCH /api/shares/{id}` 的标题长度（`ShareLink.title` 是 `String(120)`）。
SHARE_TITLE_MIN = 1
SHARE_TITLE_MAX = 120


def _space_head(space: Space) -> dict[str, Any]:
    """空间基本信息（卡片里嵌的那一层）。"""
    return {
        "id": space.id,
        "name": space.name,
        "description": space.description or "",
        "status": space.status,
    }


def _link_payload(view: sharesvc.ShareView) -> dict[str, Any]:
    """分享链接卡（`ShareLink` + `ShareView` 的展示字段）。

    `access_code` 只在 `need_code=True` 时非空——列表卡要给创建者看到提取码，
    否则他没法告诉访客；`need_code=False` 时恒 `null`（旧码已失效）。

    ⚠️ 这是**成员侧**接口的载荷。公开路由 `app/api/share.py` 绝不能复用本函数：
    `tests/test_spaces_share.py` 里有一条「公开响应不含 access_code」的 gate 用例。
    """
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
        # 仅 need_code 时回传；`need_code=False` 时数据库里即便残留旧码也不外泄
        "access_code": link.access_code if link.need_code else None,
        # 归属：演示数据里 `hw-3k9d` 属于空间 2 却挂在空间 1 的列表上，
        # 前端据此把这卡置为「只能查看」
        "space_id": link.space_id,
        "node_id": link.node_id,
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
    is_owner = int(space.owner_id) == int(user.id)
    role = await permsvc.space_role(db, space.id, user.id)
    return {
        "space": _space_head(space),
        "owner_id": int(space.owner_id),
        "owner_name": owner.display_name if owner else "—",
        "quota": quota_payload(quota_view),
        "member_count": int(space.member_count or 0),
        "can_manage": bool(mask & permsvc.MANAGE_MEMBERS),
        "can_reshare": bool(mask & permsvc.RESHARE),
        "is_member": mask != permsvc.NO_ACCESS,
        # 退出 / 转让 / 解散的按钮显隐只认这两个字段：
        # 所有者两条路（转让、解散）必选其一，普通成员只有「退出」。
        "is_owner": is_owner,
        "role": role,
        "role_label": ROLE_LABELS.get(role, role),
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
    「空间不存在」（404）与「你还不是成员」（200 + 仅空间名 + 加入提示）。

    非成员分支**刻意不返回** `member_count` / `owner_name` / `quota`：
    这些东西不该让外人知道。想进来只能走邀请链接（见 `/api/join/{code}`）。
    """
    space = await db.get(Space, space_id)
    if space is None:
        raise NotFoundError("空间不存在")

    crumbs = [
        {"name": "共享空间", "href": "/spaces"},
        {"name": space.name, "href": f"/spaces/{space.id}"},
    ]
    member = await permsvc.space_member(db, space_id, user.id)

    if member is None:
        return json_ok(
            {
                "space": _space_head(space),
                "restricted": True,
                "members": [],
                "avatars": [],
                "avatar_extra": 0,
                "links": [],
                "invites": [],
                "ownership_note": seedtext.SPACE_OWNERSHIP_NOTE,
                "role_options": [],
                "crumbs": crumbs,
            }
        )

    card = await _space_card(db, space, user)

    members = await permsvc.list_members(db, space_id)
    avatar_rows, avatar_extra = await permsvc.avatars(db, space_id, limit=5)
    links = await _link_cards(db, space_id)
    # 只有能管成员的人才看得到邀请链接（含 code，等于进门的钥匙）
    invites = (
        [invitesvc.payload(item) for item in await invitesvc.list_for_space(db, space_id)]
        if card["can_manage"]
        else []
    )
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
            "invites": invites,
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


@router.post("/spaces/{space_id}/invites")
async def create_invite(
    space_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """生成邀请链接（需 `MANAGE_MEMBERS`）。

    取代原来的占位实现（那个返回 `space.zhiyuan.dev/join/1-1108` 的假 URL）。
    角色上限：不能邀请比自己更高的角色，且 owner 永远不可通过邀请授予。
    """
    await permsvc.require_space(db, space_id, user, permsvc.MANAGE_MEMBERS)
    body = await _payload(request)
    role = str(body.get("role") or "editor")
    actor_role = await permsvc.space_role(db, space_id, user.id)
    if not permsvc.can_grant_role(actor_role, role):
        return json_err("VALIDATION_ERROR", "不能邀请高于你自己的角色", 422)

    raw_uses = body.get("max_uses")
    invite = await invitesvc.create(
        db,
        space_id=space_id,
        created_by=user.id,
        role=role,
        expires_in_days=int(body.get("expires_in_days") or 0),
        max_uses=int(raw_uses) if raw_uses else None,
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="INVITE_CREATED",
        target_type="space_invite",
        target_id=invite.id,
        title=f"生成了 {invite.role_label} 邀请链接",
        space_id=space_id,
    )
    return json_ok({"invite": invitesvc.payload(invite)})


@router.get("/spaces/{space_id}/invites")
async def list_invites(
    space_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """该空间的邀请链接列表（需 `MANAGE_MEMBERS`）。"""
    await permsvc.require_space(db, space_id, user, permsvc.MANAGE_MEMBERS)
    rows = await invitesvc.list_for_space(db, space_id)
    return json_ok({"invites": [invitesvc.payload(item) for item in rows]})


@router.post("/invites/{invite_id}/status")
async def set_invite_status(
    invite_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """启用 / 停用邀请链接。"""
    invite = await invitesvc.ensure(db, invite_id)
    await permsvc.require_space(db, invite.space_id, user, permsvc.MANAGE_MEMBERS)
    body = await _payload(request)
    invite = await invitesvc.set_status(db, invite, str(body.get("status", "")))
    return json_ok({"ok": True, "invite": invitesvc.payload(invite)})


@router.patch("/invites/{invite_id}")
async def update_invite(
    invite_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """改邀请设置：角色 / 有效期 / 次数上限（**省略的字段一律不改**）。

    - `role` 只能是只读 / 编辑 / 管理员；
    - `expires_in_days` 省略 = 保持原有效期（已过期的不会因为改角色就续期），
      `0` = 永久有效，1–365 = 从当前演示时钟起重算；
    - `max_uses` 省略 = 不改，`null` = 不限次数，1–999 = 上限，且不能小于已用次数；
    - 已停用的邀请改完设置后仍保持停用，不会自动启用。
    """
    invite = await invitesvc.ensure(db, invite_id)
    await permsvc.require_space(db, invite.space_id, user, permsvc.MANAGE_MEMBERS)

    body = await _payload(request)
    changes: dict[str, Any] = {}
    if "role" in body:
        changes["role"] = str(body.get("role") or "")
    if "expires_in_days" in body:
        try:
            changes["expires_in_days"] = int(body.get("expires_in_days") or 0)
        except (TypeError, ValueError):
            return json_err("VALIDATION_ERROR", "有效期需在 0–365 天之间", 422)
    if "max_uses" in body:
        raw_uses = body.get("max_uses")
        if raw_uses is None:
            changes["max_uses"] = None
        else:
            try:
                changes["max_uses"] = int(raw_uses)
            except (TypeError, ValueError):
                return json_err("VALIDATION_ERROR", "使用次数需在 1–999 之间", 422)

    invite = await invitesvc.update(db, invite, **changes)
    return json_ok({"ok": True, "invite": invitesvc.payload(invite)})


@router.delete("/invites/{invite_id}")
async def revoke_invite(
    invite_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """删除邀请链接（需 `MANAGE_MEMBERS`；已加入的成员不受影响）。"""
    invite = await invitesvc.ensure(db, invite_id)
    await permsvc.require_space(db, invite.space_id, user, permsvc.MANAGE_MEMBERS)

    code = invite.code
    space_id = invite.space_id
    await db.delete(invite)
    await db.commit()
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="INVITE_REVOKED",
        target_type="space_invite",
        target_id=invite_id,
        title=f"删除了邀请码 {code}",
        space_id=space_id,
    )
    return json_ok({"ok": True, "id": invite_id})


@router.get("/join/{code}")
async def join_preview(
    code: str,
    user: User | None = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    """邀请落地页数据（**免登录**）。

    只暴露"进入这个空间所需要知道的信息"：空间名、邀请人、目标角色、有效期。
    绝不返回成员列表、文件、配额 —— 那属于成员才可见的内容。
    """
    invite = await invitesvc.get_by_code(db, code)
    if invite is None:
        raise NotFoundError("邀请链接不存在")
    space, creator, state = await invitesvc.detail(db, invite)
    already = bool(
        user and await permsvc.space_member(db, invite.space_id, user.id) is not None
    )
    return json_ok(
        {
            "code": invite.code,
            "space": {
                "id": space.id,
                "name": space.name,
                "description": space.description or "",
            },
            "inviter": creator.display_name if creator else "空间所有者",
            "role": invite.role,
            "role_label": ROLE_LABELS.get(invite.role, invite.role),
            "state": state,
            "state_text": invitesvc.STATE_TEXT.get(state, state),
            "expiry_text": invitesvc.expiry_text(invite),
            "can_join": state == "active",
            "already_member": already,
            "authenticated": user is not None,
        }
    )


@router.post("/join/{code}")
async def join_accept(
    code: str,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """接受邀请成为成员（需登录；幂等，已是成员不算错）。"""
    invite = await invitesvc.get_by_code(db, code)
    if invite is None:
        raise NotFoundError("邀请链接不存在")
    space_id, created, role = await invitesvc.accept(db, invite, user)
    if created:
        space = await db.get(Space, space_id)
        await auditsvc.record_activity(
            db,
            actor_id=user.id,
            actor_name=user.display_name,
            action="MEMBER_JOINED",
            target_type="space_member",
            target_id=user.id,
            title=f"通过邀请加入了 {space.name if space else '共享空间'}",
            space_id=space_id,
        )
    return json_ok(
        {
            "space_id": space_id,
            "joined": created,
            "role": role,
            "role_label": ROLE_LABELS.get(role, role),
        }
    )


@router.post("/spaces")
async def create_space(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新建共享空间（创建者成为 Owner）。

    `quota_gb` 允许 1–50，缺省 10；同时建好配额账本行（见 `permission.create_space`）。
    """
    body = await _payload(request)
    name = str(body.get("name", "")).strip()
    if not name:
        return json_err("VALIDATION_ERROR", "请填写空间名称", 422)
    try:
        quota_gb = int(body.get("quota_gb") or 10)
    except (TypeError, ValueError):
        return json_err("VALIDATION_ERROR", "空间配额需为整数", 422)
    if quota_gb < 1 or quota_gb > 50:
        return json_err("VALIDATION_ERROR", "空间配额需在 1–50 GB 之间", 422)

    space = await permsvc.create_space(
        db,
        owner_id=user.id,
        name=name,
        description=str(body.get("description", "")),
        quota_gb=quota_gb,
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="SPACE_CREATED",
        target_type="space",
        target_id=space.id,
        title=f"新建了共享空间 {space.name}",
        space_id=space.id,
    )
    return json_ok({"space_id": space.id, "name": space.name})


@router.post("/spaces/{space_id}/leave")
async def leave_space(
    space_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """退出共享空间（普通成员）。

    所有者调用返回 **409 `CONFLICT`**：`space.owner_id` 非空，不能留下无主空间，
    他必须先选择「转让所有权」或「解散空间」（见下面两个接口）。
    """
    result = await spaceopssvc.leave_space(db, space_id=space_id, user_id=user.id)
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="MEMBER_LEFT",
        target_type="space",
        target_id=space_id,
        title=f"退出了共享空间 {result.space_name}",
        space_id=space_id,
    )
    return json_ok(
        {
            "ok": True,
            "space_id": space_id,
            "member_count": result.member_count,
        }
    )


@router.post("/spaces/{space_id}/transfer")
async def transfer_space(
    space_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """转让所有权，并**自己退出**该空间（仅所有者）。

    产品口径是"转让持有权，然后自己退出"，所以这个接口一次做完两件事：
    目标成员升为 owner、`space.owner_id` 换成他、原所有者的成员行删除。
    """
    body = await _payload(request)
    raw = body.get("to_user_id")
    try:
        to_user_id = int(raw)
    except (TypeError, ValueError):
        return json_err("VALIDATION_ERROR", "请选择接收所有权的成员", 422)

    result = await spaceopssvc.transfer_owner(
        db, space_id=space_id, from_user_id=user.id, to_user_id=to_user_id
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="SPACE_OWNER_CHANGED",
        target_type="space",
        target_id=space_id,
        title=f"把空间 {result.space_name} 转让给 {result.owner_name} 并退出",
        detail={"from": user.id, "to": result.owner_id},
        space_id=space_id,
    )
    return json_ok(
        {
            "ok": True,
            "space_id": space_id,
            "owner_id": result.owner_id,
            "owner_name": result.owner_name,
            "member_count": result.member_count,
            "left": True,
        }
    )


@router.delete("/spaces/{space_id}")
async def dissolve_space(
    space_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """解散空间：文件（含回收站）、链接、邀请、成员、配额账本全部删除（仅所有者）。

    不可撤销，前端必须走二次确认。审计活动在删除后写入：`activity_log.space_id`
    没有外键，留着这条记录正好说明"这个 id 曾经存在过、被谁解散了"。
    """
    result = await spaceopssvc.dissolve_space(db, space_id=space_id, user_id=user.id)
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="SPACE_DELETED",
        target_type="space",
        target_id=space_id,
        title=f"解散了共享空间 {result.space_name}（{result.files} 个文件）",
        detail={
            "files": result.files,
            "folders": result.folders,
            "freed_bytes": result.freed_bytes,
            "member_count": result.member_count,
        },
        space_id=space_id,
    )
    return json_ok(
        {
            "ok": True,
            "space_id": space_id,
            "name": result.space_name,
            "files": result.files,
            "folders": result.folders,
            "freed_bytes": result.freed_bytes,
            "member_count": result.member_count,
        }
    )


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
        # 同时带了 node_id 时必须确认节点确实在该空间：否则可以借一个
        # 有权限的空间壳去分享别人空间里的文件（链接会挂错归属）。
        if node_id:
            node = await permsvc.require_node(db, int(node_id), user, permsvc.RESHARE)
            if node.owner_type != OWNER_SPACE or int(node.owner_id) != int(space_id):
                raise NotFoundError()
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
                # 提取码只在创建这一刻回给创建者（列表卡不展示），否则他没法告诉访客
                "access_code": link.access_code,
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


@router.patch("/shares/{share_id}")
async def update_share(
    share_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """改分享设置：标题 / 权限 / 有效期 / 提取码（**省略的字段一律不改**）。

    每个字段的"省略"语义都不一样，这是本接口最容易踩的地方：
    - `title` / `mode` / `need_code` 省略 = 保持原值；
    - `expires_in` 省略 = **保持原 `expires_at` 不动**（已过期的链接不会因为
      改了个标题就自动续期）；传 `0` 才是"改为不限期"；
    - `need_code=false` → 顺手清空 `access_code`（旧码立即失效）；
    - `need_code=true` 且原本无码 → 服务层自动补一个；
    - `regenerate_code`（别名 `reset_code`）只在需要提取码时生效，换一个 4 位新码。

    鉴权与 `POST /api/shares` 完全同源（`RESHARE`）：空间链接看 `space_id`，
    节点链接看 `node_id`。无权 403、链接不存在 404（不泄露存在性）。
    """
    link = await sharesvc.ensure_link(db, share_id)
    if link.space_id:
        await permsvc.require_space(db, link.space_id, user, permsvc.RESHARE)
    elif link.node_id:
        await permsvc.require_node(db, link.node_id, user, permsvc.RESHARE)
    else:
        # 既无空间也无节点的孤儿链接：当不存在处理
        raise NotFoundError("链接不存在")

    body = await _payload(request)

    title: str | None = None
    if "title" in body:
        title = str(body.get("title") or "").strip()
        if not (SHARE_TITLE_MIN <= len(title) <= SHARE_TITLE_MAX):
            return json_err(
                "VALIDATION_ERROR", f"标题需 {SHARE_TITLE_MIN}–{SHARE_TITLE_MAX} 个字符", 422
            )

    mode: str | None = None
    if "mode" in body:
        mode = str(body.get("mode") or "")
        if mode not in sharesvc.MODES:
            return json_err("VALIDATION_ERROR", "权限取值不合法", 422)

    expires_in: int | None = None
    if "expires_in" in body:
        raw_expiry = body.get("expires_in")
        try:
            expires_in = int(raw_expiry)
        except (TypeError, ValueError):
            return json_err("VALIDATION_ERROR", "有效期取值不合法", 422)
        if expires_in not in sharesvc.EXPIRY_OPTIONS:
            return json_err("VALIDATION_ERROR", "有效期取值不合法", 422)

    need_code: bool | None = None
    if "need_code" in body:
        need_code = bool(body.get("need_code"))

    # 前端按设计 §5.3 发 `regenerate_code`；`reset_code` 是等价别名，两个都收
    regenerate = bool(body.get("regenerate_code") or body.get("reset_code"))

    link = await sharesvc.update_settings(
        db,
        link,
        title=title,
        mode=mode,
        expires_in=expires_in,
        need_code=need_code,
        regenerate_code=regenerate,
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="SHARE_UPDATED",
        target_type="share_link",
        target_id=link.id,
        title=f"修改了共享链接设置 {link.title}",
        space_id=link.space_id,
    )
    # 回完整载荷：前端拿它直接替换卡片，不必再拉一次空间详情
    return json_ok({"share": _link_payload(sharesvc.view_of(link))})


@router.delete("/shares/{share_id}")
async def delete_share(
    share_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """删除分享链接（鉴权与 `PATCH /api/shares/{id}` 完全同源）。

    空间链接看 `space_id`、节点链接看 `node_id`（`RESHARE`）；两者皆无的孤儿
    链接按不存在处理（404）。删除后短链立即失效，已发出的链接不可再访问。
    """
    link = await sharesvc.ensure_link(db, share_id)
    if link.space_id:
        await permsvc.require_space(db, link.space_id, user, permsvc.RESHARE)
    elif link.node_id:
        await permsvc.require_node(db, link.node_id, user, permsvc.RESHARE)
    else:
        raise NotFoundError("链接不存在")

    title = link.title
    space_id = link.space_id
    await db.delete(link)
    await db.commit()
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action="SHARE_DELETED",
        target_type="share_link",
        target_id=share_id,
        title=f"删除了共享链接 {title}",
        space_id=space_id,
    )
    return json_ok({"ok": True, "id": share_id})


__all__ = ["router"]
