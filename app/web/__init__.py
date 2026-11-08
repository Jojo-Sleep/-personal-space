"""后端仍直接提供的路由（B7 之后只剩三条，见 `media.py`）。

SSR 页面路由已全部删除：页面由 `frontend/` 的 Vue SPA 渲染，后端只提供 JSON API +
`dist/index.html` 的 fallback + 三个二进制/流式端点（缩略图、审计 CSV、favicon）。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.web import media

router = APIRouter()
router.include_router(media.router)

__all__ = ["router"]
