"""pytest 公共夹具：每个测试一份独立的临时 SQLite 库 + httpx ASGI 客户端。

隔离策略（三层）：
1. **导入前**用 `PS_*` 环境变量把数据库 / 存储目录指向临时目录，绝不触碰 `data/app.db`；
2. 会话级构建一次「种子模板库」（建表 + 幂等 seed，约 2s），每个测试用 `copyfile`
   复制一份，既省掉重复 seed 的成本，又保证用例之间互不影响；
3. 每个测试替换 `app.db.session.SessionLocal/engine` 与 storage 单例，
   并清空进程内缓存（提取码限流）与登录失败计数。

SPA 改造后的登录方式（重要）：
    页面路由 `/login` 现在返回 `dist/index.html`（空壳），**不再接受表单 POST**。
    认证统一走 `POST /api/auth/login`（JSON）→ `Set-Cookie: zsid`，
    与浏览器里 `fetch('/api/auth/login')` 的路径完全一致。
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

# ---------------------------------------------------------------------------
# ⚠️ 必须早于任何 app.* 导入：把数据库与文件存储全部搬到临时目录
# ---------------------------------------------------------------------------

TMP_ROOT = Path(tempfile.mkdtemp(prefix="zhispace-qa-"))
BOOTSTRAP_DB = TMP_ROOT / "bootstrap.db"
# 种子模板库配套的对象存储（占位文件 + 160px 缩略图）；每测试复制一份，
# 保证 file_node.thumb_key / storage_key 指向的文件同样存在。
SEED_STORAGE = TMP_ROOT / "bootstrap-files"

os.environ["PS_DB_URL"] = f"sqlite+aiosqlite:///{BOOTSTRAP_DB.as_posix()}"
os.environ["PS_STORAGE_DIR"] = str(SEED_STORAGE)
os.environ["PS_THUMB_DIR"] = str(TMP_ROOT / "bootstrap-thumbs")
os.environ["PS_EXPORT_DIR"] = str(TMP_ROOT / "bootstrap-exports")
os.environ["PS_DEMO_MODE"] = "true"

import httpx  # noqa: E402
from sqlalchemy import event, text  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import settings  # noqa: E402
from app.db import seed as seed_module  # noqa: E402
from app.db import session as session_module  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.seed_content import DEMO_PASSWORD  # noqa: E402
from app.main import app  # noqa: E402
from app.services import stats as stats_service  # noqa: E402
from app.services import storage as storage_service  # noqa: E402

BASE_URL = "http://testserver"

# 演示账号（种子固定）
LIN_EMAIL = "lin@zhiyuan.dev"
ADMIN_EMAIL = "admin@zhiyuan.dev"
AUDITOR_EMAIL = "auditor@zhiyuan.dev"
OPS_EMAIL = "ops@zhiyuan.dev"
VIEWER_EMAIL = "li.yang@team.dev"
MEMBER_EMAIL = "chen.shu@team.dev"
FULL_QUOTA_EMAIL = "wang.xiao@team.dev"


def pytest_configure(config: pytest.Config) -> None:
    """注册一条精确的 warning 过滤（见报告 R-10）。

    aiosqlite 的连接工作线程在事件循环关闭后仍会 `call_soon_threadsafe`，
    于是 pytest 把它记成 `PytestUnhandledThreadExceptionWarning: Exception in thread
    Thread-N (_connection_worker_thread) ... RuntimeError: Event loop is closed`。
    它发生在用例循环结束之后，不影响任何断言结果；正则限定到该线程，避免掩盖
    真正的后台线程异常（本项目除 aiosqlite 外无线程）。
    """
    config.addinivalue_line(
        "filterwarnings",
        "ignore:Exception in thread .*_connection_worker_thread.*"
        ":pytest.PytestUnhandledThreadExceptionWarning",
    )


def data_of(response: httpx.Response) -> Any:
    """解包 `{code, data, message}` 并断言 `code == "OK"`（成功响应专用）。"""
    assert response.status_code == 200, (
        f"期望 200，实际 {response.status_code}：{response.text[:300]}"
    )
    body = response.json()
    assert body["code"] == "OK", f"期望 code=OK，实际 {body}"
    return body["data"]


def err_of(response: httpx.Response) -> dict[str, Any]:
    """解包失败响应体（`{code, data, message}`），并断言确实是失败结构。"""
    body = response.json()
    assert set(body) == {"code", "data", "message"}, f"响应不是统一错误结构：{body}"
    assert body["code"] != "OK", f"期望失败，实际成功：{body}"
    return body


__all__ = [
    "ADMIN_EMAIL",
    "AUDITOR_EMAIL",
    "BASE_URL",
    "DEMO_PASSWORD",
    "FULL_QUOTA_EMAIL",
    "LIN_EMAIL",
    "MEMBER_EMAIL",
    "OPS_EMAIL",
    "VIEWER_EMAIL",
    "app",
    "auth_client",
    "client",
    "data_of",
    "db",
    "dbsession",
    "err_of",
    "pytest",
]


# ---------------------------------------------------------------------------
# 引擎工具
# ---------------------------------------------------------------------------


def _attach_pragmas(engine) -> None:
    """连接级 PRAGMA（与生产 session.py 保持一致）。"""

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pragma(dbapi_connection, _record) -> None:  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()

def _new_engine(db_path: Path):
    """按临时库路径建异步引擎（WAL + 外键）。"""
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    _attach_pragmas(engine)
    return engine


def _new_sessionmaker(engine) -> async_sessionmaker[AsyncSession]:
    """与生产一致的会话工厂（expire_on_commit=False 避免 MissingGreenlet）。"""
    return async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )


async def _build_template(db_path: Path) -> None:
    """建表 + 幂等 seed + WAL 归零，产出一份可复制的干净种子库。"""
    engine = _new_engine(db_path)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = _new_sessionmaker(engine)
        async with maker() as session:
            report = await seed_module.ensure_seed(session)
        assert report.counts, "种子注入失败：报告为空"
        # 把 WAL 合并回主库，复制时只需 .db 一个文件
        async with engine.connect() as conn:
            await conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
            await conn.commit()
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def seed_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """会话级种子模板库（整个测试会话只 seed 一次）。"""
    path = tmp_path_factory.mktemp("seed") / "template.db"
    asyncio.run(_build_template(path))
    return path


# ---------------------------------------------------------------------------
# 每测试：独立数据库
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def db(tmp_path: Path, seed_template: Path, monkeypatch: pytest.MonkeyPatch):
    """每个测试一份独立的临时 SQLite 库（复制种子模板）+ 独立存储目录。"""
    db_path = tmp_path / "test.db"
    shutil.copyfile(seed_template, db_path)
    wal_source = Path(str(seed_template) + "-wal")
    if wal_source.exists() and wal_source.stat().st_size > 0:
        shutil.copyfile(wal_source, Path(str(db_path) + "-wal"))

    engine = _new_engine(db_path)
    maker = _new_sessionmaker(engine)

    # 替换全局会话工厂 / 引擎：deps.get_db、db.session.ping 都走这里
    monkeypatch.setattr(session_module, "SessionLocal", maker)
    monkeypatch.setattr(session_module, "engine", engine)

    # 存储目录：复用种子期生成的对象（占位文件 + 160px 缩略图）。
    # 每个测试的上传文件用 uuid 命名，互不冲突，因此共享目录即可，
    # 既能让 thumb_key 指向真实文件，又避免每个用例 copytree 300 个文件的开销。
    # 数据库仍严格一测试一份，隔离性不受影响。
    storage_dir = SEED_STORAGE if SEED_STORAGE.exists() else tmp_path / "files"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(settings, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(settings, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(storage_service, "_storage", None)

    # 清进程内状态：提取码限流缓存、登录失败计数
    stats_service.cache.clear()

    yield db_path

    await engine.dispose()


@pytest_asyncio.fixture
async def dbsession(db):
    """直连数据库的会话（哈希链 / 行数等断言用）。"""
    async with session_module.SessionLocal() as session:
        yield session


# ---------------------------------------------------------------------------
# 每测试：HTTP 客户端
# ---------------------------------------------------------------------------


def _make_client() -> httpx.AsyncClient:
    """ASGI 客户端：不自动跟随重定向（要断言 302/303 与 Location）。"""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=BASE_URL,
        follow_redirects=False,
    )


@pytest_asyncio.fixture
async def client(db):
    """未登录客户端。"""
    async with _make_client() as http_client:
        yield http_client


@pytest_asyncio.fixture
async def auth_client(db):
    """`auth_client(email)` 工厂：走 `POST /api/auth/login` 登录，返回带 Cookie 的客户端。"""
    created: list[httpx.AsyncClient] = []

    async def _login(
        email: str, password: str = DEMO_PASSWORD, *, remember: bool = False
    ) -> httpx.AsyncClient:
        http_client = _make_client()
        created.append(http_client)
        response = await http_client.post(
            "/api/auth/login",
            json={"email": email, "password": password, "remember": remember},
        )
        assert response.status_code == 200, (
            f"登录 {email} 未成功：status={response.status_code} "
            f"body={response.text[:300]}"
        )
        payload = response.json()
        assert payload["code"] == "OK", f"登录 {email} 返回失败：{payload}"
        assert payload["data"]["ok"] is True, f"登录 {email} 未通过：{payload}"
        assert settings.SESSION_COOKIE in http_client.cookies, f"{email} 登录后未写入会话 Cookie"
        return http_client

    try:
        yield _login
    finally:
        for http_client in created:
            await http_client.aclose()
