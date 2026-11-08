"""D1 个人空间首页路由：只做「取上下文 → 渲染」，业务聚合在 `services/stats.py`。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import ctx, get_db, render, require_user
from app.models.user import User
from app.services import stats

router = APIRouter()


@router.get("/space", name="dashboard")
async def dashboard_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    """D1/M1：一次聚合全部数据，模板零查询。"""
    data = await stats.overview(db, user)
    context = ctx(
        request,
        user=user,
        page_title="我的空间",
        active_nav="space",
        dashboard=data,
        spaces=data.spaces,
        quota=data.quota,
    )
    return render(request, "space/index.html", context)


__all__ = ["router"]
