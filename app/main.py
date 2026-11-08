"""应用装配：lifespan（建目录 / 建表 / 幂等 seed）、静态挂载、异常处理器、模板过滤器。

约定：任何路由都不得把 traceback 返回给浏览器 —— 404 / 403 / 500 一律渲染 `errors/error.html`，
`/api/*` 前缀则统一返回 `{code, data, message}`。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import ApiForbidden, ApiUnauthorized, json_err
from app.api import router as api_router
from app.config import BASE_DIR, settings
from app.db.base import (
    Base,
    fmt_clock,
    fmt_date,
    file_time,
    fmt_dt,
    relative_time,
    smart_time,
    to_local,
)
from app.db.session import SessionLocal, engine, ping
from app.deps import ctx, render, templates
from app.errors import AppError
from app.models import ALL_MODELS  # noqa: F401 - 导入以注册全部表
from app.security import humanize_bytes, pct, same_origin
from app.web import router as web_router

logger = logging.getLogger("zhispace")

REDIRECT_CODES = {301, 302, 303, 307, 308}

ERROR_TITLES = {
    403: ("没有权限", "你的账号没有访问这个页面的权限。如果需要，请联系空间所有者或管理员。"),
    404: ("页面不存在", "你访问的页面可能已被移动或删除。可以回到首页继续浏览。"),
    500: ("服务出了点问题", "这次请求没有完成，稍后再试一次。如果反复出现，请联系管理员。"),
}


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
    yield
    await engine.dispose()


def _wants_json(request: Request) -> bool:
    """判断请求是否期望 JSON（/api 前缀或显式 Accept）。"""
    if request.url.path.startswith("/api/"):
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


def _error_context(request: Request, code: int, detail: str = "") -> dict[str, Any]:
    """构造错误页上下文。"""
    title, desc = ERROR_TITLES.get(code, ("请求未完成", "请稍后再试或回到首页。"))
    back_url = "/tokens"
    context = ctx(request)
    context.update(
        {
            "error_code": code,
            "error_title": title,
            "error_desc": desc or detail,
            "error_detail": detail,
            "back_url": back_url,
            "page_title": f"{code} · {title}",
        }
    )
    return context


def register_error_handlers(app: FastAPI) -> None:
    """注册 404 / 403 / 500 与业务异常的处理器。"""

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        location = (exc.headers or {}).get("Location")
        if exc.status_code in REDIRECT_CODES and location:
            return RedirectResponse(url=location, status_code=exc.status_code)
        if _wants_json(request):
            return JSONResponse(
                status_code=exc.status_code,
                content={
                    "code": "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR",
                    "data": None,
                    "message": str(exc.detail or ""),
                },
            )
        code = exc.status_code if exc.status_code in ERROR_TITLES else 404
        return render(
            request,
            "errors/error.html",
            _error_context(request, code, str(exc.detail or "")),
            status_code=exc.status_code,
        )

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        if _wants_json(request):
            return JSONResponse(
                status_code=exc.status_code,
                content={"code": exc.code, "data": exc.payload or None, "message": exc.message},
            )
        code = exc.status_code if exc.status_code in ERROR_TITLES else 403
        return render(
            request,
            "errors/error.html",
            _error_context(request, code, exc.message),
            status_code=exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        logger.warning("入参校验失败 %s: %s", request.url.path, exc.errors())
        if _wants_json(request):
            return JSONResponse(
                status_code=422,
                content={
                    "code": "VALIDATION_ERROR",
                    "data": None,
                    "message": "请检查填写内容",
                },
            )
        return render(
            request,
            "errors/error.html",
            _error_context(request, 403, "请检查填写内容后重试"),
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):
        logger.exception("未处理异常 %s", request.url.path)
        if _wants_json(request):
            return JSONResponse(
                status_code=500,
                content={"code": "INTERNAL_ERROR", "data": None, "message": "服务出了点问题"},
            )
        return render(
            request,
            "errors/error.html",
            _error_context(request, 500, ""),
            status_code=500,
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


def register_filters() -> None:
    """注册模板过滤器：数字、体积、时间、百分比。"""
    env = templates.env
    env.filters["num"] = lambda value: f"{int(value or 0):,}"
    env.filters["filesize"] = lambda value: humanize_bytes(int(value or 0))
    env.filters["dt"] = fmt_dt
    env.filters["clock"] = fmt_clock
    env.filters["date"] = fmt_date
    env.filters["reltime"] = relative_time
    env.filters["smart"] = smart_time
    env.filters["filetime"] = file_time
    env.filters["local"] = to_local
    env.filters["pct"] = lambda used, total: pct(int(used or 0), int(total or 1))
    env.globals["app_version"] = __version__


def create_app() -> FastAPI:
    """应用工厂：装配中间件、路由、静态资源与异常处理。"""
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

        例外：公开分享页 `/s/*` 面向外部访客、不带会话 Cookie，不做同源校验。
        """
        if request.method not in ("GET", "HEAD", "OPTIONS", "TRACE"):
            path = request.url.path
            if not path.startswith("/s/") and not same_origin(request):
                logger.warning("跨源写请求被拒：%s %s origin=%s",
                               request.method, path, request.headers.get("origin"))
                return JSONResponse(
                    status_code=403,
                    content={"code": "FORBIDDEN", "data": None, "message": "跨源请求被拒绝"},
                )
        return await call_next(request)

    register_filters()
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

    return application


app = create_app()

__all__ = ["app", "create_app", "lifespan"]
