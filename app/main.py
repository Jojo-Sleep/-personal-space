"""应用装配：lifespan（建目录 / 建表 / 幂等 seed）、异常处理器、路由挂载。

**纯 API 服务**：本进程不托管任何前端资源，也不渲染任何 HTML。
- 页面由 `frontend/` 的 Vue SPA 独立构建、独立部署（开发期 Vite :5173，生产期静态服务器）；
- 后端只提供 `/api/*` JSON 与两个二进制端点（缩略图 `/thumb/{id}`、审计 CSV
  `/admin/audit/export.csv`，见 `app/web/media.py`）；
- 未知路径一律 404 JSON，**不会**把 traceback 或 HTML 错误页吐给客户端。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import ApiForbidden, ApiUnauthorized, json_err
from app.api import router as api_router
from app.config import DEFAULT_SECRET_KEY, settings
from app.db.base import Base, app_time
from app.db.session import SessionLocal, engine, ensure_schema, ping
from app.errors import AppError
from app.models import ALL_MODELS  # noqa: F401 - 导入以注册全部表
from app.security import same_origin
from app.services import stats as statsvc
from app.web import router as web_router

logger = logging.getLogger("zhispace")

# 超过这个耗时就打一条"慢请求"日志（默认 uvicorn access log 未开启时用）
SLOW_REQUEST_MS = 500

# 首启引导出来的超级管理员的展示名（审计与用户列表里都会看到这个值）
BOOTSTRAP_ADMIN_DISPLAY_NAME = "系统管理员"

def _ensure_dirs() -> None:
    """启动前确保 data 目录族存在。"""
    for path in settings.data_dirs:
        path.mkdir(parents=True, exist_ok=True)


def _enforce_strict_config() -> None:
    """生产守卫：`PS_STRICT_CONFIG=true` 时拒绝把演示密钥带上线。

    判定条件刻意收窄为三条同时成立（关种子 + 默认密钥 + 显式开启守卫）：
    默认值下测试与本地演示零变化；只有运维主动打开守卫、又忘了改密钥时才拦截。
    """
    if not settings.STRICT_CONFIG or settings.SEED_DEMO_DATA:
        return
    if settings.SECRET_KEY == DEFAULT_SECRET_KEY:
        raise RuntimeError(
            "PS_STRICT_CONFIG=true 且 PS_SEED_DEMO_DATA=false，"
            "但 PS_SECRET_KEY 仍是演示默认值；请先设置随机密钥再启动"
        )


async def _purge_expired_trash() -> None:
    """启动时清理超过保留期的回收站节点。

    **演示模式一律跳过**：演示库的删除时间是 2026-10-xx 的锚点，用真实时钟
    （2026-12）去比会把整个回收站清空，破坏种子断言。生产/DEMO_MODE=false 才执行。
    """
    if settings.DEMO_MODE:
        return
    from app.services import file as filesvc

    cutoff = app_time() - timedelta(days=settings.TRASH_RETENTION_DAYS)
    async with SessionLocal() as session:
        freed = await filesvc.purge_expired(session, cutoff)
    if freed:
        logger.info("回收站保留期清理完成：释放 %s 字节", freed)


async def _seed_data() -> str:
    """建表 + 幂等注入种子，返回一行启动摘要。"""
    from app.db import seed as seed_module

    async with SessionLocal() as session:
        report = await seed_module.ensure_seed(session)
    if report.checks:
        return f"{report.summary()} | {' · '.join(report.checks)}"
    return report.summary()


def _report_seed_disabled() -> None:
    """跳过演示种子时的启动日志（生产空库场景）。

    两个提醒：
    1. 明确告知"当前为空库"，避免运维把"没有账号"误判成种子注入失败；
    2. `DEMO_MODE=true` + 空库是矛盾组合 —— 页面时钟冻结在演示锚点
       （2026-10-18 17:00），而库里没有任何账号/文件，页面会出现
       "冻结时间 + 空列表"的怪异组合，生产应同时设 `PS_DEMO_MODE=false`。
    """
    message = "[共享空间] 已跳过演示种子（PS_SEED_DEMO_DATA=false），当前为空库"
    logger.info("已跳过演示种子（SEED_DEMO_DATA=false）")
    print(message, flush=True)

    if settings.DEMO_MODE:
        warning = (
            "[共享空间] WARNING: PS_SEED_DEMO_DATA=false 但 PS_DEMO_MODE=true —— "
            "空库叠着冻结的演示时钟，生产环境请同时设置 PS_DEMO_MODE=false"
        )
        logger.warning(
            "SEED_DEMO_DATA=false 但 DEMO_MODE=true：空库 + 冻结时钟是矛盾组合，请显式设置 PS_DEMO_MODE"
        )
        print(warning, flush=True)


def _bootstrap_username(email: str) -> str:
    """从邮箱前缀派生合法的 `User.username`。

    `User.username` 有 unique 约束且只接受 `[A-Za-z0-9_]`、1–32 位
    （见 `adminsvc.USERNAME_PATTERN`），而运维只会填邮箱：
    `ops@example.com` → `ops`，`zhang.san@example.com` → `zhangsan`。
    清洗后不足 3 位时补 `admin`，保持可读性且一定合法。
    """
    prefix = (email or "").split("@", 1)[0]
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", prefix)[:32]
    if len(cleaned) < 3:
        cleaned = f"{cleaned}admin"[:32]
    return cleaned


def _bootstrap_problem(reason: str) -> None:
    """引导失败时的日志：ERROR + stdout（**不抛异常、不阻断启动**）。

    服务本身还能起来（只建表、只提供 API），但没有任何后台管理员 ——
    运维必须看到这条日志才知道「为什么后台登不进去」，所以不能静默。
    """
    logger.error("首启管理员未创建：%s", reason)
    print(
        f"[共享空间] ERROR: 首启管理员未创建 —— {reason}"
        "（服务继续启动，但没有任何后台管理员）",
        flush=True,
    )


async def _bootstrap_admin() -> None:
    """按环境变量创建「首启超级管理员」（幂等：`admin_user` 非空即跳过）。

    这是 `PS_SEED_DEMO_DATA=false` 的空库唯一的进入方式：建号接口
    `POST /api/admin/users` 需要已登录的管理员，而空库里一个都没有。

    状态机（任何一条都不会被静默吞掉）：
    - `admin_user` 表非空 → 跳过（`debug` 级，演示站/已引导过的库都走这条）；
    - 表为空 + 两个变量都空 → 跳过（默认路径，**不打 ERROR**）；
    - 表为空 + 只配了一个 / 密码不足 8 位 → ERROR 日志，**不阻断启动**；
    - 表为空 + 两者都配 → 建 `User` + `QuotaUsage` + `AdminUser(role=superadmin)`，
      并写一条 `actor_name="SYSTEM"` 的审计（`auditsvc.append` 维护哈希链，
      不破坏 `POST /admin/audit/verify`）。

    复用 `adminsvc.create_user(commit=False)` 而不是直写 ORM：邮箱格式、密码长度、
    用户名格式都由服务层统一校验（避免 bootstrap 与建号接口两套规则漂移），
    账本行也顺带建好；它内部的唯一性检查在空库上是白跑两次 SELECT，可以接受。
    三行写入放在**同一个事务**里，失败则整体回滚，不会留下「有账号没后台身份」的半成品。
    """
    from app.db.base import app_time
    from app.models.admin import ADMIN_SUPER, AdminUser
    from app.services import admin as adminsvc
    from app.services import audit as auditsvc

    email = (settings.BOOTSTRAP_ADMIN_EMAIL or "").strip()
    password = settings.BOOTSTRAP_ADMIN_PASSWORD or ""

    async with SessionLocal() as session:
        existing = await session.execute(select(func.count()).select_from(AdminUser))
        if int(existing.scalar_one() or 0) > 0:
            logger.debug("admin_user 非空，跳过首启管理员引导")
            return
        if not email and not password:
            logger.debug("未配置 PS_BOOTSTRAP_ADMIN_*，跳过首启管理员引导（默认）")
            return
        if not email or not password:
            _bootstrap_problem(
                "PS_BOOTSTRAP_ADMIN_EMAIL 与 PS_BOOTSTRAP_ADMIN_PASSWORD 必须同时设置"
            )
            return
        if len(password) < adminsvc.PASSWORD_MIN_LENGTH:
            _bootstrap_problem(
                f"PS_BOOTSTRAP_ADMIN_PASSWORD 至少 {adminsvc.PASSWORD_MIN_LENGTH} 位"
            )
            return

        try:
            row = await adminsvc.create_user(
                session,
                username=_bootstrap_username(email),
                email=email,
                display_name=BOOTSTRAP_ADMIN_DISPLAY_NAME,
                password=password,
                commit=False,
            )
        except AppError as exc:
            _bootstrap_problem(f"创建账号失败：{exc.message}")
            return

        session.add(
            AdminUser(user_id=row.user.id, role=ADMIN_SUPER, created_at=app_time())
        )
        await auditsvc.append(
            session,
            actor_id=None,
            actor_name="SYSTEM",
            actor_role="system",
            action=auditsvc.ACT_ADMIN_BOOTSTRAPPED,
            target_type="user",
            target_id=row.user.id,
            target_label=row.user.display_name,
            after={
                "email": email,
                "role": ADMIN_SUPER,
                "source": "PS_BOOTSTRAP_ADMIN_EMAIL",
            },
        )
        await session.commit()

    logger.warning("已按 PS_BOOTSTRAP_ADMIN_* 创建初始超级管理员 %s", email)
    print(
        f"[共享空间] 已按环境变量创建初始超级管理员 {email}（admin_user 表原为空）。"
        "请立即登录后台修改密码，并从部署环境中移除 PS_BOOTSTRAP_ADMIN_PASSWORD。",
        flush=True,
    )


async def _todo_daily_loop() -> None:
    """每日本地 00:00 刷新待办：清空普通待办、重置日常待办。

    分片睡眠并反复校准，触发误差控制在 1 分钟内，也能感知系统时间调整；
    执行失败只记日志，不影响 API 进程。
    """
    while True:
        target = (statsvc.local_now() + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        while statsvc.local_now() < target:
            remain = (target - statsvc.local_now()).total_seconds()
            await asyncio.sleep(min(30.0, max(1.0, remain)))
        try:
            async with SessionLocal() as session:
                removed, reset = await statsvc.refresh_todos(session)
            logger.info("每日待办刷新完成：清理 %s 条普通待办，重置 %s 条日常待办", removed, reset)
        except Exception:  # noqa: BLE001 - 定时任务异常不应终止进程
            logger.exception("每日待办刷新失败")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：目录 → 建表 → （可选）种子 → （可选）首启管理员 → 打印摘要。

    种子注入由 `settings.SEED_DEMO_DATA` 控制（生产 `/` 关掉）。**无论开关取值，
    `_ensure_dirs()` 与 `create_all` 都必须执行** —— 空库启动时正是靠这里建表建目录，
    否则关闭种子后连表都不存在，第一个账号也建不出来。

    首启管理员由 `PS_BOOTSTRAP_ADMIN_EMAIL` / `PS_BOOTSTRAP_ADMIN_PASSWORD` 控制，
    只在 `admin_user` 表为空时生效（见 `_bootstrap_admin`），失败不阻断启动。
    """
    _enforce_strict_config()
    _ensure_dirs()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(ensure_schema)

    if settings.SEED_DEMO_DATA:
        try:
            summary = await _seed_data()
            logger.info("seed %s", summary)
            print(f"[共享空间] {summary}", flush=True)
        except Exception as exc:  # noqa: BLE001 - 启动期问题要显式暴露
            logger.exception("种子注入失败")
            print(f"[共享空间] 种子注入失败：{exc}", flush=True)
            raise
    else:
        # 缩略图补齐也属于种子链（它扫的是种子注入的图片节点），一并跳过。
        _report_seed_disabled()

    # 放在种子之后：演示站的种子已经建好 3 个后台身份，bootstrap 会自然跳过；
    # 只有「关种子 + 空库」时才轮到它出手。
    await _bootstrap_admin()

    # 回收站保留期清理：只对真实时钟生效（DEMO_MODE=true 时内部直接返回）
    await _purge_expired_trash()

    # 启动补偿：宕机/重启可能错过 00:00，先补跑一次跨天刷新（幂等）
    todo_refresh_task: asyncio.Task | None = None
    if not settings.DEMO_MODE:
        try:
            async with SessionLocal() as session:
                removed, reset = await statsvc.refresh_todos(session)
            logger.info("启动待办刷新：清理 %s 条普通待办，重置 %s 条日常待办", removed, reset)
        except Exception:  # noqa: BLE001 - 补偿失败不阻断启动
            logger.exception("启动待办刷新失败")
        todo_refresh_task = asyncio.create_task(_todo_daily_loop())

    print(
        f"[共享空间] API 就绪 · v{__version__} · 演示时钟 {settings.DEMO_NOW} · 监听端口以启动命令为准",
        flush=True,
    )
    print(
        "[共享空间] 本端口只提供 /api/* 与 /healthz，**没有页面**。"
        "界面请打开前端：开发 npm run dev → http://127.0.0.1:5173 · "
        "预览 npm run preview → http://localhost:4173",
        flush=True,
    )
    yield
    if todo_refresh_task is not None:
        todo_refresh_task.cancel()
        with suppress(asyncio.CancelledError):
            await todo_refresh_task
    await engine.dispose()


def register_error_handlers(app: FastAPI) -> None:
    """注册统一 JSON 错误处理（不再有 HTML 错误页）。"""

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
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
    """应用工厂：装配中间件、路由与异常处理（无任何静态资源托管）。"""
    application = FastAPI(
        title=settings.APP_NAME,
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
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

    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        """统一响应头 + 请求 id + 慢请求日志。

        - `X-Content-Type-Options: nosniff`：禁止浏览器按内容嗅探 MIME
          （配合 `/raw` 的 inline 白名单，避免上传件被当 HTML 执行）；
        - `Referrer-Policy`：跨站时不泄露路径；
        - `X-Request-Id`：无则生成，有则透传，便于把前端报错与后端日志对上；
        - 耗时超过 `SLOW_REQUEST_MS` 打 warning（含方法/路径/状态/耗时）。
        """
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        if "X-Content-Type-Options" not in response.headers:
            response.headers["X-Content-Type-Options"] = "nosniff"
        if "Referrer-Policy" not in response.headers:
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Request-Id"] = request_id
        if elapsed_ms >= SLOW_REQUEST_MS:
            logger.warning(
                "慢请求 %s %s → %s · %.0fms · rid=%s",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
                request_id,
            )
        return response

    register_error_handlers(application)
    application.include_router(web_router)
    application.include_router(api_router)

    @application.get("/", tags=["ops"], include_in_schema=False)
    async def api_root() -> dict[str, Any]:
        """根路径不是页面：返回一段 JSON 指路。

        分离之后 `/` 最容易让人误判成"白屏故障"（浏览器打开 8000 得到 404）。
        这里给一条**纯 JSON**说明，既不托管任何 HTML，也不会被误认为 SPA fallback。
        """
        return {
            "code": "API_ONLY",
            "data": {
                "service": settings.APP_NAME,
                "version": __version__,
                "health": "/healthz",
                "api": "/api/*",
                "frontend": {
                    "dev": "http://127.0.0.1:5173",
                    "preview": "http://localhost:4173",
                },
            },
            "message": "这是纯 API 服务，页面由 frontend/ 构建后单独托管；本端口没有 HTML",
        }

    @application.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, Any]:
        """健康检查：进程 + 数据库 + 种子状态。

        `seed` 的三种取值：
        - `"disabled"`：`PS_SEED_DEMO_DATA=false`，本实例按设计**不注入**演示数据
          （生产常态，空库不代表故障，所以不能报成 `""` 或版本号）；
        - `"v2"` 等版本号：演示种子已注入/已就绪；
        - `""`：数据库不通，无法判断。
        """
        from app.db import seed as seed_module

        db_ok = await ping()
        if not settings.SEED_DEMO_DATA:
            seed_version = "disabled"
        elif db_ok:
            seed_version = seed_module.SEED_VERSION
        else:
            seed_version = ""
        return {"ok": True, "db": db_ok, "seed": seed_version, "version": __version__}

    return application


app = create_app()

__all__ = ["app", "create_app", "lifespan"]
