"""后端仅剩的两条非 JSON 路由（见 `media.py`）。

SSR 页面路由已全部删除：页面由 `frontend/` 的 Vue SPA 独立构建、独立部署，
后端只提供 `/api/*`、`/healthz`，外加两个二进制/流式端点（缩略图、审计 CSV）。
后端不含任何 HTML、CSS、JS、模板或静态目录。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.web import media

router = APIRouter()
router.include_router(media.router)

__all__ = ["router"]
