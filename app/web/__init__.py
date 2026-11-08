"""页面路由汇总：认证、首页、云空间、备忘录、共享空间、后台、公开页。

B08/B09 起本文件只剩「注册」职责，不再包含任何 STUB 路由；
B10 追加 G4 审计日志（`web/audit.py`），STUB 与占位模板至此双清零。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.web import admin as admin_routes
from app.web import audit as audit_routes
from app.web import auth as auth_routes
from app.web import dashboard, drive, notes, public, spaces
from app.web import review as review_routes

router = APIRouter()
router.include_router(auth_routes.router)
router.include_router(dashboard.router)
router.include_router(drive.router)
router.include_router(notes.router)
router.include_router(spaces.router)
router.include_router(admin_routes.router)
router.include_router(review_routes.router)
router.include_router(audit_routes.router)
router.include_router(public.router)

__all__ = ["router"]
