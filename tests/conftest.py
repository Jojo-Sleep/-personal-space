"""pytest 公共夹具：每个测试一份独立的临时 SQLite 库 + httpx ASGI 客户端。

隔离策略（三层）：
1. **导入前**用 `PS_*` 环境变量把数据库 / 存储目录指向临时目录，绝不触碰 `data/app.db`；
2. 会话级构建一次「种子模板库」（建表 + 幂等 seed，约 2s），每个测试用 `copyfile`
   复制一份，既省掉重复 seed 的成本，又保证用例之间互不影响；
3. 每个测试替换 `app.db.session.SessionLocal/engine` 与 storage 单例，
   并清空进程内缓存（提取码限流）与登录失败计数。

登录方式（重要）：
    后端只提供 JSON 接口，认证统一走 `POST /api/auth/login` → `Set-Cookie: zsid`，
    与浏览器里 `fetch('/api/auth/login')` 的路径完全一致；页面由前端产物独立托管。
"""

from __future__ import annotations

import asyncio
import atexit
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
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

# 会话结束（含异常退出）把这一轮的临时根目录整个删掉。
# 为什么必须删：`mkdtemp` 不会自动回收，单轮约 345 MB（种子 storage + 缩略图 +
# 导出件）；一天跑十几轮就是几个 GB，而 C 盘一旦写满，最直接的后果是要写大文件的
# 用例（配额测试曾要写 960 MB）拿到 500 而被误判成"回归"——那条用例已改成压容量
# 到 9 MiB，但临时目录本身的回收仍必须做。
# 清理是 best-effort：SQLite 连接在工作线程里可能还没释放，
# Windows 上会锁文件，忽略残留即可（下一轮是全新目录，不影响正确性）。
atexit.register(shutil.rmtree, TMP_ROOT, ignore_errors=True)

os.environ["PS_DB_URL"] = f"sqlite+aiosqlite:///{BOOTSTRAP_DB.as_posix()}"
os.environ["PS_STORAGE_DIR"] = str(SEED_STORAGE)
os.environ["PS_THUMB_DIR"] = str(TMP_ROOT / "bootstrap-thumbs")
os.environ["PS_EXPORT_DIR"] = str(TMP_ROOT / "bootstrap-exports")
os.environ["PS_DEMO_MODE"] = "true"

import httpx  # noqa: E402
from sqlalchemy import event, select, text  # noqa: E402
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
from app.models.user import User  # noqa: E402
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


# ---------------------------------------------------------------------------
# 前端产物守卫：保证跑 CDP / SPA 用例时，`frontend/dist` 确实是**当前源码**的产物
#
# 为什么需要它：
# 1. **产物不进 git**（`frontend/dist/` 在 `.gitignore:22`），被手改、被半途覆盖、
#    被变异测试写脏，在 `git status` 里**完全不可见**——今天真的发生过：一次变异
#    残留把 dist 换回了旧实现，导致整轮 CDP 读数都建立在错误页面上；
# 2. 手工约定（"跑全量前先核对 sha256"）必然失效，而**按 mtime 比对也抓不到**：
#    手改之后 dist 一定比源码新，mtime 反而会认为它最新；
# 3. `index-*.js` 被清空/覆盖的那一瞬间，页面拿到 404 → `main.js` 不执行 →
#    `window.__APP_READY__` 永不置位，表现就是 CDP 用例偶发"未挂载完成"。
#
# 所以做法是：**会话启动时确认 dist ≡ 源码，不一致才构建**。
# 三个约束是踩过坑才加的：
# - **不盲目每次重建**：vite 构建会 `emptyOutDir` 清空 `dist/assets`，两个 pytest
#   会话并行时，一个会话的重建会让另一个会话正在读的页面 404 —— 本守卫反而制造
#   出它想消灭的那种 flaky。因此源码自上次构建后没变就**一个字节都不动**产物。
# - **构建失败必须红，不许 skip**：整模块 skip 会让几十条 CDP 用例静默消失、汇总
#   行仍是绿的（green by skipping），等于把守卫关掉。只有"环境根本没装 node_modules"
#   这种能力缺失才允许 skip。
# - **收尾再复核一次**：跑动期间 dist 被改（并发构建/手改）要能被发现并告警。
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
DIST_DIR = FRONTEND_DIR / "dist"
DIST_ASSETS_DIR = DIST_DIR / "assets"

# 依赖前端产物的测试模块（这三个必须真跑，不许被 skip 掉）。
DIST_CONSUMER_MODULES = (
    "test_responsive_cdp.py",
    "test_spa_build.py",
    "test_ui_fixes.py",
)

# 构建戳：放在 `node_modules/` 里（已被 gitignore，且 `vite build` 不会清空）；
# 放 `dist/` 里会被 `emptyOutDir` 一起删掉，放仓库根目录又会多出一条 untracked。
STAMP_FILE = FRONTEND_DIR / "node_modules" / ".dist-guard.json"

# 影响产物的源码范围（改了其中任何一个都应触发重建）。
SRC_PATHS = (
    FRONTEND_DIR / "index.html",
    FRONTEND_DIR / "package.json",
    FRONTEND_DIR / "vite.config.js",
    FRONTEND_DIR / "vite.config.ts",
    FRONTEND_DIR / "src",
    FRONTEND_DIR / "public",
)

# `status`:
#   pending    尚未判定
#   current    源码未变，沿用现有 dist（未动产物）
#   built      已重新构建
#   unavailable 缺 node_modules / npm —— 允许 skip（环境能力缺失）
#   broken     工具链在、但构建失败 —— 必须红，不许 skip
BUILD_STATE: dict[str, Any] = {"status": "pending"}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dist_digest() -> str:
    """产物指纹：`文件名=sha256前12位`（CSS + JS + index.html 全算）。"""
    parts: list[str] = []
    index = DIST_DIR / "index.html"
    if index.is_file():
        parts.append(f"index.html={_sha256_file(index)[:12]}")
    for path in sorted(DIST_ASSETS_DIR.glob("*")):
        if path.suffix in {".css", ".js"}:
            parts.append(f"{path.name}={_sha256_file(path)[:12]}")
    return " ".join(parts) if parts else "(无产物)"


def _src_latest_mtime() -> float:
    """源码树里最新的 mtime（作为"源码自某时刻起没变过"的依据）。"""
    latest = 0.0
    for root in SRC_PATHS:
        if not root.exists():
            continue
        if root.is_file():
            latest = max(latest, root.stat().st_mtime)
            continue
        for path in root.rglob("*"):
            if path.is_file():
                latest = max(latest, path.stat().st_mtime)
    return latest


def _read_stamp() -> dict[str, Any] | None:
    try:
        raw = json.loads(STAMP_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _write_stamp(src_mtime: float, dist: str) -> None:
    try:
        STAMP_FILE.write_text(
            json.dumps({"src_mtime": src_mtime, "dist": dist, "stamp_mtime": time.time()}),
            encoding="utf-8",
        )
    except OSError:  # 戳写不进去不影响正确性，下一轮会退化成重新构建
        pass


def _dist_is_current() -> bool:
    """dist 与源码一致吗？两条都要成立：源码自构建后没动过 + 产物哈希没变。"""
    stamp = _read_stamp()
    if stamp is None:
        return False
    if not (DIST_DIR / "index.html").is_file():
        return False
    # 源码 mtime 晚于构建戳 → 源码变了
    if _src_latest_mtime() > float(stamp.get("stamp_mtime", 0)):
        return False
    return stamp.get("dist") == _dist_digest()


def _run_build(npm: str) -> tuple[bool, str, float]:
    """跑一次构建，返回 (是否成功, 失败摘要, 耗时秒)。"""
    started = time.monotonic()
    try:
        done = subprocess.run(
            [npm, "run", "build"],
            cwd=str(FRONTEND_DIR),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "npm run build 超时（300s）", time.monotonic() - started
    elapsed = time.monotonic() - started
    if done.returncode == 0:
        return True, "", elapsed
    tail = [line for line in (done.stderr or done.stdout or "").splitlines() if line.strip()]
    return False, "npm run build 失败：" + " / ".join(tail[-6:]), elapsed


def _ensure_dist() -> None:
    """会话级：确认 dist ≡ 源码，必要时构建（失败重试，扛并发构建碰撞）。"""
    if not (FRONTEND_DIR / "node_modules").is_dir():
        BUILD_STATE.update(
            status="unavailable",
            reason=(
                "缺少 frontend/node_modules，无法构建前端产物"
                "（请先 cd frontend && npm install）"
            ),
        )
        return
    npm = shutil.which("npm")
    if npm is None:
        BUILD_STATE.update(status="unavailable", reason="PATH 里找不到 npm，无法构建前端产物")
        return

    if _dist_is_current():
        BUILD_STATE.update(status="current", dist=_dist_digest())
        return

    # 最多 3 次：两个会话并行时，对方正在 `emptyOutDir`，第一次很可能撞死。
    reason = ""
    for attempt in range(3):
        ok, reason, elapsed = _run_build(npm)
        if ok:
            digest = _dist_digest()
            _write_stamp(_src_latest_mtime(), digest)
            BUILD_STATE.update(
                status="built",
                seconds=round(elapsed, 2),
                dist=digest,
                attempts=attempt + 1,
            )
            return
        if attempt < 2:
            time.sleep(2.0)

    BUILD_STATE.update(status="broken", reason=reason)


@pytest.fixture(autouse=True)
def _dist_guard(request: pytest.FixtureRequest) -> None:
    """依赖产物（以及验证产物）的模块：环境缺能力 → skip；构建坏了 → 红。"""
    if Path(str(request.path)).name not in DIST_CONSUMER_MODULES:
        return
    status = BUILD_STATE.get("status")
    if status == "unavailable":
        pytest.skip(str(BUILD_STATE.get("reason")))
    if status == "broken":
        pytest.fail(
            "前端产物无法按当前源码构建，本模块的结论不可信，因此判红而非跳过："
            f"{BUILD_STATE.get('reason')}"
        )


def pytest_sessionstart(session: pytest.Session) -> None:
    """在任何用例（以及任何 fixture）之前把产物确认好。"""
    _ensure_dist()
    state = BUILD_STATE
    if state["status"] == "current":
        line = f"[dist-guard] 源码未变，沿用现有产物：{state['dist']}"
    elif state["status"] == "built":
        line = (
            f"[dist-guard] 已按源码构建前端产物（{state['seconds']}s，"
            f"第 {state.get('attempts', 1)} 次成功）：{state['dist']}"
        )
    else:
        line = f"[dist-guard] 未构建（{state['status']}）：{state.get('reason')}"
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(line)
    else:  # pragma: no cover - 极端情况下没有终端插件
        print(line)


def pytest_terminal_summary(terminalreporter) -> None:
    """收尾对账：跑动期间 dist 被改（并发构建/手改）要能被发现。"""
    state = BUILD_STATE
    recorded = state.get("dist")
    if not recorded:
        terminalreporter.write_line(
            f"[dist-guard] 本轮未确认产物（{state['status']}）：{state.get('reason')}"
        )
        return
    now = _dist_digest()
    if now == recorded:
        terminalreporter.write_line(f"[dist-guard] 收尾复核一致：{now}")
        return
    terminalreporter.write_line(
        "[dist-guard][警告] 本轮跑动期间 dist 变了（可能与并发构建/手改有关）："
        f"跑前 {recorded} / 跑后 {now}。本轮的 CDP 结论需要重跑确认。"
    )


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
    """`auth_client(username)` 工厂：走 `POST /api/auth/login` 登录，返回带 Cookie 的客户端。

    登录只认用户名；传邮箱时先查库换成 username，方便沿用按邮箱写的老用例。
    """
    created: list[httpx.AsyncClient] = []

    async def _login(
        identifier: str, password: str = DEMO_PASSWORD, *, remember: bool = False
    ) -> httpx.AsyncClient:
        username = identifier
        if "@" in identifier:
            async with session_module.SessionLocal() as session:
                row = (
                    await session.execute(select(User).where(User.email == identifier))
                ).scalar_one_or_none()
            if row is not None:
                username = row.username

        http_client = _make_client()
        created.append(http_client)
        response = await http_client.post(
            "/api/auth/login",
            json={"username": username, "password": password, "remember": remember},
        )
        assert response.status_code == 200, (
            f"登录 {identifier} 未成功：status={response.status_code} "
            f"body={response.text[:300]}"
        )
        payload = response.json()
        assert payload["code"] == "OK", f"登录 {identifier} 返回失败：{payload}"
        assert payload["data"]["ok"] is True, f"登录 {identifier} 未通过：{payload}"
        assert settings.SESSION_COOKIE in http_client.cookies, (
            f"{identifier} 登录后未写入会话 Cookie"
        )
        return http_client

    try:
        yield _login
    finally:
        for http_client in created:
            await http_client.aclose()
