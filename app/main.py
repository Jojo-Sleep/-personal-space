"""应用装配：lifespan（建目录 / 建表 / 幂等 seed）、静态挂载、异常处理器、SPA fallback。

B7 之后后端不再渲染任何 HTML：
- 页面一律由 `frontend/` 的 Vue SPA 渲染，`GET /{full_path:path}` 兜底返回 `dist/index.html`；
- `/api/*` 与静态资源缺失一律返回 JSON / 404，**不会**把 traceback 或 HTML 错误页吐给浏览器；
- 仍然直连后端的只有三条显式路由（缩略图 / 审计 CSV / favicon，见 `app/web/media.py`）。
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import ApiForbidden, ApiUnauthorized, json_err
from app.api import router as api_router
from app.config import BASE_DIR, settings
from app.db.base import Base
from app.db.session import SessionLocal, engine, ping
from app.errors import AppError
from app.models import ALL_MODELS  # noqa: F401 - 导入以注册全部表
from app.security import same_origin
from app.web import router as web_router

logger = logging.getLogger("zhispace")

REDIRECT_CODES = {301, 302, 303, 307, 308}

# Vite 构建产物目录与入口
DIST_DIR = BASE_DIR / "app" / "static" / "dist"
INDEX_FILE = DIST_DIR / "index.html"

# 带扩展名的路径视为静态资源：不返回 index.html，直接 404
ASSET_EXT = re.compile(r"\.[a-zA-Z0-9]{1,8}$")

# 不由 fallback 接管的路径前缀（显式路由已注册在前，这里是双保险）
RESERVED_PREFIXES = {"api", "static", "thumb"}


def _ensure_dirs() -> None:
    """启动前确保 data 目录族存在。"""
    for path in settings.data_dirs:
        path.mkdir(parents=True, exist_ok=True)


async def _seed_data() -> str:
    """建表 + 幂等注入种子，返回一行启动摘要。"""
    from app.db import seed as seed_module

    async with SessionLocal() as session:
        report = await seed_module.ensure_seed(session)
    if report.checks:
        return f"{report.summary()} | {' · '.join(report.checks)}"
    return report.summary()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：目录 → 建表 → 种子 → 打印摘要。"""
    _ensure_dirs()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    try:
        summary = await _seed_data()
        logger.info("seed %s", summary)
        print(f"[知远空间] {summary}", flush=True)
    except Exception as exc:  # noqa: BLE001 - 启动期问题要显式暴露
        logger.exception("种子注入失败")
        print(f"[知远空间] 种子注入失败：{exc}", flush=True)
        raise

    print(
        f"[知远空间] 就绪 · v{__version__} · http://127.0.0.1:8000 · 演示时钟 {settings.DEMO_NOW}",
        flush=True,
    )
    if not INDEX_FILE.exists():
        print(
            "[知远空间] 警告：前端产物缺失，请先执行 cd frontend && npm ci && npm run build",
            flush=True,
        )
    yield
    await engine.dispose()


def register_error_handlers(app: FastAPI) -> None:
    """注册统一 JSON 错误处理（不再有 HTML 错误页）。"""

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        location = (exc.headers or {}).get("Location")
        if exc.status_code in REDIRECT_CODES and location:
            return RedirectResponse(url=location, status_code=exc.status_code)
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR",
                "data": None,
                "message": str(exc.detail or ""),
            },
        )

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "data": exc.payload or None, "message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        logger.warning("入参校验失败 %s: %s", request.url.path, exc.errors())
        return JSONResponse(
            status_code=422,
            content={"code": "VALIDATION_ERROR", "data": None, "message": "请检查填写内容"},
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):
        logger.exception("未处理异常 %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={"code": "INTERNAL_ERROR", "data": None, "message": "服务出了点问题"},
        )

    @app.exception_handler(ApiUnauthorized)
    async def unauthorized_handler(request: Request, exc: ApiUnauthorized):
        """接口层未登录：401 + code=UNAUTHORIZED，由前端跳登录页。"""
        from app.security import clear_cookie

        response = json_err("UNAUTHORIZED", "登录已失效，请重新登录", 401)
        clear_cookie(response, settings.SESSION_COOKIE)
        return response

    @app.exception_handler(ApiForbidden)
    async def forbidden_handler(request: Request, exc: ApiForbidden):
        """接口层无后台身份：403 + code=FORBIDDEN，前端据此跳 /space（不是 302）。"""
        return json_err("FORBIDDEN", "没有后台访问权限", 403)


def create_app() -> FastAPI:
    """应用工厂：装配中间件、路由、静态资源、SPA fallback 与异常处理。"""
    application = FastAPI(
        title=settings.APP_NAME,
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    application.mount(
        "/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static"
    )

    @application.middleware("http")
    async def verify_write_origin(request: Request, call_next):
        """§11.5：所有非 GET 请求校验 Origin（缺失回落 Referer），与 SameSite=Lax 双保险。

        B7 之后**没有例外**：`/s/*` 的 SSR 写路由（表单提交）已删除，公开分享页的
        "投递箱上传"走 `POST /api/share/{code}/upload`，与其它写接口一样受同源校验。
        外部访客打开的是我们域下的 SPA 页面，`Origin` 天然同源，不影响正常使用。
        """
        if request.method not in ("GET", "HEAD", "OPTIONS", "TRACE"):
            if not same_origin(request):
                logger.warning(
                    "跨源写请求被拒：%s %s origin=%s",
                    request.method,
                    request.url.path,
                    request.headers.get("origin"),
                )
                return JSONResponse(
                    status_code=403,
                    content={"code": "FORBIDDEN", "data": None, "message": "跨源请求被拒绝"},
                )
        return await call_next(request)

    register_error_handlers(application)
    application.include_router(web_router)
    application.include_router(api_router)

    @application.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, Any]:
        """健康检查：进程 + 数据库 + 种子版本。"""
        from app.db import seed as seed_module

        db_ok = await ping()
        seed_version = seed_module.SEED_VERSION if db_ok else ""
        return {"ok": True, "db": db_ok, "seed": seed_version, "version": __version__}

    @application.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        """SPA fallback：把页面路径交给 `dist/index.html`，由 Vue Router 决定渲染哪个页面。

        三条显式路由（`/thumb/*`、`/admin/audit/export.csv`、`/favicon.ico`）注册在前，
        会优先匹配，所以这里不需要特判它们。

        不吞掉的路径：
        - `api` / `static` / `thumb` 前缀 → 404 JSON；
        - 带扩展名的路径（`*.js`、`*.png`…）→ 404 JSON，避免"资源 404 却返回 HTML"这种最难受的排查场景。
        """
        head = full_path.split("/", 1)[0]
        if head in RESERVED_PREFIXES or ASSET_EXT.search(full_path):
            return JSONResponse(
                status_code=404,
                content={"code": "NOT_FOUND", "data": None, "message": "资源不存在"},
            )

        if not INDEX_FILE.exists():
            return JSONResponse(
                status_code=503,
                content={
                    "code": "APP_NOT_BUILT",
                    "data": None,
                    "message": "前端产物缺失，请先执行 cd frontend && npm run build",
                },
            )

        return FileResponse(
            INDEX_FILE,
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    return application


app = create_app()

__all__ = ["app", "create_app", "lifespan", "DIST_DIR", "INDEX_FILE"]
