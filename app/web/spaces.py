"""D4/M4 共享空间页面：空间卡 + 成员表 + 共享链接卡 + 归属说明。

`/spaces` 复用同一模板的列表变体（`space=None`）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import seed_content as seedtext
from app.deps import ctx, get_db, render, require_user
from app.models.file import OWNER_SPACE
from app.models.share import ShareLink
from app.models.space import Space
from app.models.user import User
from app.services import permission as permsvc
from app.services import quota as quotasvc
from app.services import share as sharesvc
from app.services import stats

router = APIRouter()

# 演示版：D4 在「设计共建」页同时展示投递箱链接（PRD §6.6 两张核心链接卡）
EXTRA_LINK_CODES = ("hw-3k9d",)


async def _space_card(db: AsyncSession, space, user: User) -> dict:
    """空间卡数据（列表变体与详情页共用）。"""
    owner = await db.get(User, space.owner_id)
    quota_view = await quotasvc.account(db, OWNER_SPACE, space.id)
    mask = await permsvc.space_mask(db, space.id, user)
    return {
        "space": space,
        "owner_name": owner.display_name if owner else "—",
        "quota": quota_view,
        "member_count": int(space.member_count or 0),
        "can_manage": bool(mask & permsvc.MANAGE_MEMBERS),
        "can_reshare": bool(mask & permsvc.RESHARE),
        "is_member": mask != permsvc.NO_ACCESS,
    }


async def _link_cards(db: AsyncSession, space_id: int) -> list[sharesvc.ShareView]:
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
    return [sharesvc.view_of(link) for link in links]


@router.get("/spaces", name="spaces_index")
async def spaces_index(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    """空间列表轻量变体（4 个空间卡）。"""
    spaces = await stats.spaces_of_user(db, user.id)
    cards = [await _space_card(db, space, user) for space in spaces]
    quota_view = await quotasvc.account(db, "user", user.id)
    context = ctx(
        request,
        user=user,
        page_title="共享空间",
        active_nav="spaces",
        spaces=spaces,
        quota=quota_view,
        space=None,
        cards=cards,
        crumbs=[{"name": "共享空间", "href": "/spaces"}],
        ownership_note=seedtext.SPACE_OWNERSHIP_NOTE,
    )
    return render(request, "spaces/detail.html", context)


@router.get("/spaces/{space_id}", name="space_detail")
async def space_detail(
    request: Request,
    space_id: int,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    """D4/M4：成员与权限 + 共享链接 + 归属说明。"""
    space = await db.get(Space, space_id)
    if space is None:
        from app.errors import NotFoundError

        raise NotFoundError("空间不存在")

    member = await permsvc.space_member(db, space_id, user.id)
    if member is None:
        # 非成员：只给空间卡 + 归属说明，不暴露成员邮箱与链接
        card = await _space_card(db, space, user)
        context = ctx(
            request,
            user=user,
            page_title=space.name,
            active_nav="spaces",
            spaces=await stats.spaces_of_user(db, user.id),
            quota=await quotasvc.account(db, "user", user.id),
            space=space,
            card=card,
            restricted=True,
            members=[],
            avatars=[],
            avatar_extra=0,
            links=[],
            crumbs=[
                {"name": "共享空间", "href": "/spaces"},
                {"name": space.name, "href": f"/spaces/{space.id}"},
            ],
            ownership_note=seedtext.SPACE_OWNERSHIP_NOTE,
            role_options=[],
        )
        return render(request, "spaces/detail.html", context)

    card = await _space_card(db, space, user)
    members = await permsvc.list_members(db, space_id)
    avatars, extra = await permsvc.avatars(db, space_id, limit=5)
    links = await _link_cards(db, space_id)
    spaces = await stats.spaces_of_user(db, user.id)
    quota_view = await quotasvc.account(db, "user", user.id)

    context = ctx(
        request,
        user=user,
        page_title=space.name,
        active_nav="spaces",
        spaces=spaces,
        quota=quota_view,
        space=space,
        card=card,
        restricted=False,
        members=members,
        avatars=avatars,
        avatar_extra=extra,
        links=links,
        crumbs=[
            {"name": "共享空间", "href": "/spaces"},
            {"name": space.name, "href": f"/spaces/{space.id}"},
        ],
        ownership_note=seedtext.SPACE_OWNERSHIP_NOTE,
        role_options=[
            {"value": "admin", "label": "管理员"},
            {"value": "editor", "label": "编辑"},
            {"value": "viewer", "label": "只读"},
        ],
    )
    return render(request, "spaces/detail.html", context)


__all__ = ["router"]
