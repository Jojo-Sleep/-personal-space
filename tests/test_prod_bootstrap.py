"""上线准备：`SEED_DEMO_DATA` 开关 + 管理员新建用户 + 首启 bootstrap 超管。

三条链路各自守一个"只在生产才暴露"的坑：

1. **种子开关**：`PS_SEED_DEMO_DATA=false` 时必须**只建目录、只建表**，
   一行演示数据都不写（否则 36 个统一口令的演示账号 + 12.4 GiB 假容量会进正式库），
   并且 `/healthz` 不能再报 `seed: v2` 把运维带偏。
2. **建号入口**：关掉种子后库里一个人都没有，`POST /api/admin/users` 是唯一入口；
   它必须同时建出 `user` 与 `quota_usage` 两行，新账号登录后配额从 `0 B / N GB`
   起步，上传后按真实字节累加。
3. **首启超管**：空库连管理员都没有，建号接口就没人能调 ——
   `PS_BOOTSTRAP_ADMIN_EMAIL` / `PS_BOOTSTRAP_ADMIN_PASSWORD` 必须在
   `admin_user` 为空时建出 `User` + 账本 + `AdminUser(superadmin)` 三行，
   且幂等、且失败不阻断启动、且不破坏审计哈希链。

配额口径沿用 `app/services/quota.py`：展示用 `used = occupied - trash`，
新账号 `occupied = trash = 0`，所以「0 B」是真实账本值而不是前端特判。
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.main as main_module
from app.config import settings
from app.db import session as session_module
from app.db.base import Base
from app.errors import AppError, ValidationError
from app.models import AdminUser, AuditLog, QuotaUsage, User
from app.models.admin import ADMIN_SUPER
from app.services import admin as adminsvc
from app.services import audit as auditsvc
from app.services import auth as authsvc
from app.services import stats as stats_service
from app.services import storage as storage_service
from conftest import ADMIN_EMAIL, AUDITOR_EMAIL, BASE_URL, data_of, err_of

GB = 1024**3
MB = 1024**2

NEW_USER = {
    "username": "qa_newbie",
    "email": "qa.newbie@example.com",
    "display_name": "测试新账号",
    "password": "qa-strong-pass-2026",
    "quota_gb": 20,
    "group_name": "设计共建",
}


async def _count(session: AsyncSession, model) -> int:  # noqa: ANN001 - 测试工具
    """表行数。"""
    total = await session.execute(select(func.count()).select_from(model))
    return int(total.scalar_one() or 0)


# ---------------------------------------------------------------------------
# 需求 A：SEED_DEMO_DATA 开关
# ---------------------------------------------------------------------------


async def test_lifespan_without_seed_only_creates_tables(tmp_path, monkeypatch):
    """`SEED_DEMO_DATA=false` + 空库启动：建表建目录，但 0 行数据。"""
    db_path = tmp_path / "empty.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(settings, "SEED_DEMO_DATA", False)
    monkeypatch.setattr(settings, "STORAGE_DIR", tmp_path / "files")
    monkeypatch.setattr(settings, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(settings, "EXPORT_DIR", tmp_path / "exports")
    # lifespan 用的是 main 模块里 import 进来的名字，必须打在 main 上
    monkeypatch.setattr(main_module, "SessionLocal", maker)
    monkeypatch.setattr(main_module, "engine", engine)

    try:
        async with main_module.lifespan(main_module.app):
            async with maker() as session:
                assert await _count(session, User) == 0, "关掉种子后不应有演示账号"
                assert await _count(session, QuotaUsage) == 0, "关掉种子后不应有配额账本行"
    finally:
        await engine.dispose()

    # 表必须真的建出来了（否则空库连第一个账号都建不了）
    async with maker() as session:
        assert await _count(session, User) == 0
        assert (tmp_path / "files").is_dir() and (tmp_path / "thumbs").is_dir()


async def test_healthz_reports_disabled_seed(client, monkeypatch):
    """跳过种子时 `/healthz` 报 `seed: "disabled"`，不再谎报 `v2`。"""
    monkeypatch.setattr(settings, "SEED_DEMO_DATA", False)

    response = await client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["seed"] == "disabled"


def test_report_seed_disabled_warns_when_demo_mode_on(capsys, monkeypatch):
    """`SEED_DEMO_DATA=false` + `DEMO_MODE=true`：启动日志要给出矛盾提示。"""
    monkeypatch.setattr(settings, "SEED_DEMO_DATA", False)
    monkeypatch.setattr(settings, "DEMO_MODE", True)

    main_module._report_seed_disabled()  # noqa: SLF001 - 直接测启动日志

    out = capsys.readouterr().out
    assert "已跳过演示种子（PS_SEED_DEMO_DATA=false），当前为空库" in out
    assert "WARNING" in out and "PS_DEMO_MODE=false" in out


def test_report_seed_disabled_quiet_when_demo_mode_off(capsys, monkeypatch):
    """`DEMO_MODE=false` 时不打 WARNING（生产正常组合）。"""
    monkeypatch.setattr(settings, "SEED_DEMO_DATA", False)
    monkeypatch.setattr(settings, "DEMO_MODE", False)

    main_module._report_seed_disabled()  # noqa: SLF001

    out = capsys.readouterr().out
    assert "已跳过演示种子" in out
    assert "WARNING" not in out


# ---------------------------------------------------------------------------
# 需求 B：管理员新建用户（服务层）
# ---------------------------------------------------------------------------


async def test_service_create_user_initializes_quota_ledger(dbsession):
    """`create_user` 同时写 `user` 与 `quota_usage`，账本从 0 起步。"""
    row = await adminsvc.create_user(
        dbsession,
        username="qa_svc_user",
        email="qa.svc@example.com",
        display_name="服务层账号",
        password="qa-strong-pass-2026",
        quota_gb=5,
        group_name="低额配额",
    )

    assert row.user.username == "qa_svc_user"
    assert row.user.status == "active"
    assert row.user.group_name == "低额配额"
    assert row.quota.capacity == 5 * GB
    assert row.quota.used == 0
    assert row.quota.trash == 0
    assert row.pct == 0

    ledger = (
        await dbsession.execute(
            select(QuotaUsage).where(
                QuotaUsage.owner_type == "user", QuotaUsage.owner_id == row.user.id
            )
        )
    ).scalar_one()
    assert (ledger.used_bytes, ledger.trash_bytes) == (0, 0)
    assert ledger.capacity_bytes == 5 * GB
    assert ledger.reconciled_at is not None


async def test_service_create_user_conflicts_are_409(dbsession):
    """用户名 / 邮箱重复 → 409 AppError（不是 500），且不写第二行。"""
    await adminsvc.create_user(
        dbsession,
        username="qa_dup_svc",
        email="qa.dup.svc@example.com",
        display_name="重复测试",
        password="qa-strong-pass-2026",
    )

    with pytest.raises(AppError) as username_error:
        await adminsvc.create_user(
            dbsession,
            username="QA_DUP_SVC",  # 大小写不同但仍是同一个名字
            email="qa.dup.other@example.com",
            display_name="另一个",
            password="qa-strong-pass-2026",
        )
    assert username_error.value.status_code == 409
    assert username_error.value.code == "USERNAME_TAKEN"

    with pytest.raises(AppError) as email_error:
        await adminsvc.create_user(
            dbsession,
            username="qa_dup_svc_2",
            email="QA.DUP.SVC@example.com",
            display_name="又一个",
            password="qa-strong-pass-2026",
        )
    assert email_error.value.status_code == 409
    assert email_error.value.code == "EMAIL_TAKEN"


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    (
        ("username", "ab", "用户名"),
        ("username", "带中文的名字", "用户名"),
        ("username", "a" * 33, "用户名"),
        ("email", "not-an-email", "邮箱"),
        ("display_name", "", "展示名称"),
        ("display_name", "名" * 65, "展示名称"),
        ("password", "short", "密码"),
        ("quota_gb", 0, "配额"),
        ("quota_gb", 1025, "配额"),
        ("quota_gb", "abc", "配额"),
    ),
)
async def test_service_create_user_validates_input(dbsession, field, value, expected):
    """字段不合法 → `ValidationError`（422），并且库里没有新增账号。"""
    before = await _count(dbsession, User)
    payload = {
        "username": "qa_valid_user",
        "email": "qa.valid@example.com",
        "display_name": "校验账号",
        "password": "qa-strong-pass-2026",
        "quota_gb": 20,
    }
    payload[field] = value

    with pytest.raises(ValidationError) as error:
        await adminsvc.create_user(dbsession, **payload)

    assert expected in error.value.message
    assert await _count(dbsession, User) == before


async def test_empty_db_bootstrap_first_user_can_login(tmp_path):
    """全空库（无种子）也能从 0 建出第一个账号并登录成功。"""
    db_path = tmp_path / "bootstrap.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with maker() as session:
            row = await adminsvc.create_user(
                session,
                username="first_admin",
                email="first.admin@example.com",
                display_name="第一个账号",
                password="first-pass-2026",
            )
            assert row.quota.capacity == 20 * GB
            assert await _count(session, User) == 1
            assert await _count(session, QuotaUsage) == 1
        async with maker() as session:
            result = await authsvc.authenticate(
                session, email="first.admin@example.com", password="first-pass-2026"
            )
            assert result.ok is True, f"新账号登录失败：{result.message}"
            assert result.user is not None
            assert result.sid
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# 需求 B：管理员新建用户（接口层）
# ---------------------------------------------------------------------------


async def test_admin_creates_user_via_api(auth_client):
    """`POST /api/admin/users` → 200，返回 0 / 配额 的初始视图。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.post("/api/admin/users", json=NEW_USER))

    assert data["ok"] is True
    user = data["user"]
    assert user["username"] == NEW_USER["username"]
    assert user["email"] == NEW_USER["email"]
    assert user["display_name"] == NEW_USER["display_name"]
    assert user["status"] == "active"
    assert user["quota_gb"] == 20
    assert user["quota"]["used"] == 0
    assert user["quota"]["occupied"] == 0
    assert user["quota"]["trash"] == 0
    assert user["quota"]["capacity"] == 20 * GB
    assert user["quota"]["summary"] == "0 B / 20 GB · 0%"
    assert user["pct"] == 0


async def test_new_user_can_login_and_upload_counts_real_bytes(auth_client):
    """新账号登录 → 配额 0 B / 20 GB → 上传 2 MB 后账本真实累加。"""
    admin = await auth_client(ADMIN_EMAIL)
    data_of(await admin.post("/api/admin/users", json=NEW_USER))

    newbie = await auth_client(NEW_USER["email"], NEW_USER["password"])

    listing = data_of(await newbie.get("/api/files"))
    assert listing["quota"]["used"] == 0
    assert listing["quota"]["cap"] == 20 * GB
    # `GET /api/files` 下发的是 `QuotaView.as_dict()`（键名 used/cap/pct），
    # 与管理端 `quota_payload`（capacity/summary）不是同一套键，别混用。
    assert (listing["quota"]["used_text"], listing["quota"]["cap_text"]) == ("0 B", "20 GB")
    assert listing["quota"]["pct"] == 0
    assert listing["items"] == [], "新账号的云空间应为空"

    payload = b"q" * (2 * MB)
    upload = data_of(
        await newbie.post(
            "/api/files/upload",
            files={"file": ("qa-2mb.bin", payload, "application/octet-stream")},
            data={"owner_type": "user"},
        )
    )
    assert upload["size"] == len(payload)
    assert upload["quota"]["used"] == len(payload)
    assert upload["quota"]["occupied"] == len(payload)

    after = data_of(await newbie.get("/api/files"))["quota"]
    assert after["used"] == len(payload)
    assert after["cap"] == 20 * GB
    assert after["used_text"] == "2 MB"


async def test_create_user_conflicts_via_api_are_409(auth_client):
    """重复用户名 / 邮箱 → 409 + 明确 code（前端据此在弹窗内提示）。"""
    admin = await auth_client(ADMIN_EMAIL)
    data_of(await admin.post("/api/admin/users", json=NEW_USER))

    duplicate_username = await admin.post(
        "/api/admin/users", json={**NEW_USER, "email": "qa.other@example.com"}
    )
    assert duplicate_username.status_code == 409
    assert err_of(duplicate_username)["code"] == "USERNAME_TAKEN"

    duplicate_email = await admin.post(
        "/api/admin/users", json={**NEW_USER, "username": "qa_other_username"}
    )
    assert duplicate_email.status_code == 409
    assert err_of(duplicate_email)["code"] == "EMAIL_TAKEN"


@pytest.mark.parametrize(
    "override",
    (
        {"username": "ab"},
        {"email": "not-an-email"},
        {"display_name": ""},
        {"password": "short"},
        {"quota_gb": 0},
        {"quota_gb": 2048},
    ),
)
async def test_create_user_invalid_payload_is_422(auth_client, override):
    """字段不合法 → 422 `VALIDATION_ERROR`（不是 500）。"""
    admin = await auth_client(ADMIN_EMAIL)

    response = await admin.post("/api/admin/users", json={**NEW_USER, **override})

    assert response.status_code == 422, response.text[:300]
    assert err_of(response)["code"] == "VALIDATION_ERROR"


async def test_auditor_cannot_create_user(auth_client):
    """只读审计员没有 `users:write` → 403。"""
    auditor = await auth_client(AUDITOR_EMAIL)

    response = await auditor.post("/api/admin/users", json=NEW_USER)

    assert response.status_code == 403
    assert err_of(response)["code"] == "FORBIDDEN"


async def test_created_user_shows_up_in_admin_list(auth_client):
    """新建账号出现在 G2 列表里，配额列显示 `0 B / 20 GB · 0%`。"""
    admin = await auth_client(ADMIN_EMAIL)
    created = data_of(await admin.post("/api/admin/users", json=NEW_USER))["user"]

    listing = data_of(await admin.get("/api/admin/users", params={"q": NEW_USER["username"]}))

    row = next((item for item in listing["rows"] if item["id"] == created["id"]), None)
    assert row is not None, f"列表里找不到新建的账号：{listing['rows']}"
    assert row["quota"]["summary"] == "0 B / 20 GB · 0%"
    assert row["pct"] == 0
    assert row["group_label"] == "设计共建"
    assert row["last_login_text"] == "从未登录"


# ---------------------------------------------------------------------------
# 需求 D：调整配额与建号接口同口径（1–1024 GB / 非数字 422 而不是 500）
# ---------------------------------------------------------------------------


async def _new_user_id(admin) -> int:
    """建一个干净账号，返回其 id（配额相关用例都在它身上改，不污染种子行）。"""
    created = data_of(await admin.post("/api/admin/users", json=NEW_USER))["user"]
    return int(created["id"])


@pytest.mark.parametrize(
    ("quota", "label"),
    (
        (0.01, "低于下界 1 GB"),
        (0, "0 GB"),
        (-5, "负数"),
        (1025, "高于上界 1024 GB"),
        (99999, "超大值"),
    ),
)
async def test_update_quota_rejects_out_of_range(auth_client, quota, label):
    """`POST /admin/users/{id}` 的配额必须与建号同口径：超界 → 422，不是 200。"""
    admin = await auth_client(ADMIN_EMAIL)
    user_id = await _new_user_id(admin)

    response = await admin.post(f"/api/admin/users/{user_id}", json={"quota_gb": quota})

    assert response.status_code == 422, f"{label} 应 422，实际 {response.status_code}：{response.text[:200]}"
    assert err_of(response)["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    ("quota", "label"),
    (
        ("abc", "非数字字符串"),
        ("nan", "NaN"),
        ("inf", "Infinity"),
        (None, "null"),
        ("", "空串"),
        ([], "数组"),
        ({}, "对象"),
    ),
)
async def test_update_quota_rejects_non_numeric_as_422_not_500(auth_client, quota, label):
    """回归：API 层裸 `float()` 会把 `"abc"` 变成 500；现在必须 422。"""
    admin = await auth_client(ADMIN_EMAIL)
    user_id = await _new_user_id(admin)

    response = await admin.post(f"/api/admin/users/{user_id}", json={"quota_gb": quota})

    assert response.status_code == 422, (
        f"{label} 应 422（不是 500），实际 {response.status_code}：{response.text[:200]}"
    )
    assert err_of(response)["code"] == "VALIDATION_ERROR"


async def test_update_quota_accepts_one_gb_and_syncs_ledger(auth_client, dbsession):
    """1 GB（下界）= 200：回显 `quota_gb: 1.0`，`user.quota_bytes` 与账本 capacity 同步。"""
    admin = await auth_client(ADMIN_EMAIL)
    user_id = await _new_user_id(admin)

    data = data_of(await admin.post(f"/api/admin/users/{user_id}", json={"quota_gb": 1}))

    assert data["ok"] is True
    assert data["user"]["quota_gb"] == 1.0
    assert data["user"]["pct"] == 0

    user = await dbsession.get(User, user_id)
    assert user is not None and user.quota_bytes == 1 * GB
    ledger = (
        await dbsession.execute(
            select(QuotaUsage).where(
                QuotaUsage.owner_type == "user", QuotaUsage.owner_id == user_id
            )
        )
    ).scalar_one()
    assert ledger.capacity_bytes == 1 * GB
    assert ledger.used_bytes == 0


async def test_update_quota_round_trip_back_to_20_gb(auth_client):
    """改小再改回：口径一致，回显与容量都对得上（防止只能改大/改小一次）。"""
    admin = await auth_client(ADMIN_EMAIL)
    user_id = await _new_user_id(admin)

    small = data_of(await admin.post(f"/api/admin/users/{user_id}", json={"quota_gb": 2}))
    assert small["user"]["quota_gb"] == 2.0

    back = data_of(await admin.post(f"/api/admin/users/{user_id}", json={"quota_gb": 20}))
    assert back["user"]["quota_gb"] == 20.0


async def test_update_quota_service_requires_explicit_value(dbsession):
    """服务层：`set_quota(None / "")` 必须报错（不能悄悄重置成默认 20 GB）。"""
    with pytest.raises(ValidationError) as null_error:
        await adminsvc.set_quota(dbsession, 2, None)
    assert "请填写配额" in null_error.value.message

    with pytest.raises(ValidationError):
        await adminsvc.set_quota(dbsession, 2, "")

    with pytest.raises(ValidationError) as nan_error:
        await adminsvc.set_quota(dbsession, 2, "nan")
    assert "数字" in nan_error.value.message


# ---------------------------------------------------------------------------
# 需求 C：首启 bootstrap 超级管理员（空库的唯一入口）
# ---------------------------------------------------------------------------

BOOTSTRAP_EMAIL = "root@example.com"
BOOTSTRAP_PASSWORD = "root-pass-2026"


async def _start_empty_app(
    tmp_path,
    monkeypatch,
    *,
    email: str = "",
    password: str = "",
    seed: bool = False,
):
    """用一份**全新空库**跑一次真实 `lifespan`，返回 `(会话工厂, 引擎)`。

    同时把 `app.db.session.SessionLocal/engine` 也指过来 ——
    `deps.get_db` 读的是那个模块级名字，否则 HTTP 请求会连到 conftest 的种子库上。
    """
    db_path = tmp_path / "boot.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(settings, "SEED_DEMO_DATA", seed)
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_EMAIL", email)
    monkeypatch.setattr(settings, "BOOTSTRAP_ADMIN_PASSWORD", password)
    monkeypatch.setattr(settings, "STORAGE_DIR", tmp_path / "files")
    monkeypatch.setattr(settings, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(settings, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(main_module, "SessionLocal", maker)
    monkeypatch.setattr(main_module, "engine", engine)
    monkeypatch.setattr(session_module, "SessionLocal", maker)
    monkeypatch.setattr(session_module, "engine", engine)
    monkeypatch.setattr(storage_service, "_storage", None)
    stats_service.cache.clear()

    async with main_module.lifespan(main_module.app):
        pass
    return maker, engine


def _client() -> httpx.AsyncClient:
    """ASGI 客户端（与 conftest 同参数，独立 Cookie 罐）。"""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main_module.app),
        base_url=BASE_URL,
        follow_redirects=False,
    )


@pytest.mark.parametrize(
    ("email", "expected"),
    (
        ("ops@example.com", "ops"),
        ("zhang.san@example.com", "zhangsan"),
        ("a.b-c_d@example.com", "abc_d"),  # `.` `-` 去掉，`_` 保留
        ("x@example.com", "xadmin"),  # 不足 3 位补 admin
        ("名字@example.com", "admin"),  # 全被清掉 → 只剩 admin
        (f"{'u' * 40}@example.com", "u" * 32),  # 截断到 32
    ),
)
def test_bootstrap_username_is_derived_and_legal(email, expected):
    """`username` 从邮箱前缀派生后必须满足 `[A-Za-z0-9_]{3,32}`。"""
    derived = main_module._bootstrap_username(email)  # noqa: SLF001

    assert derived == expected
    assert adminsvc.USERNAME_PATTERN.match(derived), f"派生出的用户名不合法：{derived}"


async def test_bootstrap_admin_creates_superadmin_on_empty_db(tmp_path, monkeypatch):
    """空库 + 两个变量都配 → 建出 User + 账本 + AdminUser(superadmin) + SYSTEM 审计。"""
    maker, engine = await _start_empty_app(
        tmp_path, monkeypatch, email=BOOTSTRAP_EMAIL, password=BOOTSTRAP_PASSWORD
    )
    try:
        async with maker() as session:
            admins = list((await session.execute(select(AdminUser))).scalars().all())
            assert len(admins) == 1, "首启应该只建一个后台身份"
            assert admins[0].role == ADMIN_SUPER

            user = await session.get(User, admins[0].user_id)
            assert user is not None
            assert user.email == BOOTSTRAP_EMAIL
            assert user.status == "active"
            assert user.quota_bytes == 20 * GB
            assert user.display_name == main_module.BOOTSTRAP_ADMIN_DISPLAY_NAME
            assert adminsvc.USERNAME_PATTERN.match(user.username)

            ledger = (
                await session.execute(
                    select(QuotaUsage).where(
                        QuotaUsage.owner_type == "user", QuotaUsage.owner_id == user.id
                    )
                )
            ).scalar_one()
            assert (ledger.used_bytes, ledger.trash_bytes) == (0, 0)
            assert ledger.capacity_bytes == 20 * GB

            # 审计：一条 SYSTEM 记录，且哈希链必须仍然可校验
            audit_rows = list((await session.execute(select(AuditLog))).scalars().all())
            assert len(audit_rows) == 1
            assert audit_rows[0].action == auditsvc.ACT_ADMIN_BOOTSTRAPPED
            assert audit_rows[0].actor_name == "SYSTEM"
            chain = await auditsvc.verify_chain(session)
            assert chain.ok is True and chain.count == 1, chain.as_dict()

        # 能登录，且拿到后台身份
        async with maker() as session:
            result = await authsvc.authenticate(
                session, email=BOOTSTRAP_EMAIL, password=BOOTSTRAP_PASSWORD
            )
            assert result.ok is True, result.message
            assert result.user is not None
    finally:
        await engine.dispose()


async def test_bootstrap_admin_is_idempotent(tmp_path, monkeypatch):
    """`admin_user` 已有行 → 再配变量也不重复创建（行数不变）。"""
    maker, engine = await _start_empty_app(
        tmp_path, monkeypatch, email=BOOTSTRAP_EMAIL, password=BOOTSTRAP_PASSWORD
    )
    await engine.dispose()

    # 第二次启动：同一份库，换一套变量
    maker2, engine2 = await _start_empty_app(
        tmp_path, monkeypatch, email="second@example.com", password="second-pass-2026"
    )
    try:
        async with maker2() as session:
            assert await _count(session, AdminUser) == 1
            assert await _count(session, User) == 1
            assert await _count(session, AuditLog) == 1
            emails = list((await session.execute(select(User.email))).scalars().all())
            assert emails == [BOOTSTRAP_EMAIL]
    finally:
        await engine2.dispose()


async def test_bootstrap_admin_skipped_when_demo_seed_present(tmp_path, monkeypatch):
    """种子库（有 3 个后台身份）即使配了变量也不会再建一个。"""
    maker, engine = await _start_empty_app(
        tmp_path, monkeypatch, email=BOOTSTRAP_EMAIL, password=BOOTSTRAP_PASSWORD, seed=True
    )
    try:
        async with maker() as session:
            admin_count = await _count(session, AdminUser)
            assert admin_count == 3, f"种子库应有 3 个后台身份，实际 {admin_count}"
            emails = list((await session.execute(select(User.email))).scalars().all())
            assert BOOTSTRAP_EMAIL not in emails, "种子库不该再插入 bootstrap 账号"
    finally:
        await engine.dispose()


async def test_bootstrap_admin_without_password_only_logs_error(tmp_path, monkeypatch, capsys):
    """只配 email 不配 password → ERROR 日志、不创建、**不抛异常**（服务能起）。"""
    maker, engine = await _start_empty_app(
        tmp_path, monkeypatch, email=BOOTSTRAP_EMAIL, password=""
    )
    try:
        async with maker() as session:
            assert await _count(session, AdminUser) == 0
            assert await _count(session, User) == 0
            assert await _count(session, AuditLog) == 0
    finally:
        await engine.dispose()

    out = capsys.readouterr().out
    assert "ERROR: 首启管理员未创建" in out
    assert "PS_BOOTSTRAP_ADMIN_EMAIL 与 PS_BOOTSTRAP_ADMIN_PASSWORD 必须同时设置" in out


async def test_bootstrap_admin_without_email_only_logs_error(tmp_path, monkeypatch, capsys):
    """只配 password 不配 email → 同样只报错、不创建。"""
    maker, engine = await _start_empty_app(
        tmp_path, monkeypatch, email="", password=BOOTSTRAP_PASSWORD
    )
    try:
        async with maker() as session:
            assert await _count(session, User) == 0
            assert await _count(session, AdminUser) == 0
    finally:
        await engine.dispose()

    assert "必须同时设置" in capsys.readouterr().out


async def test_bootstrap_admin_with_short_password_only_logs_error(
    tmp_path, monkeypatch, capsys
):
    """密码 7 位 → ERROR 日志、不创建、不抛异常。"""
    maker, engine = await _start_empty_app(
        tmp_path, monkeypatch, email=BOOTSTRAP_EMAIL, password="1234567"
    )
    try:
        async with maker() as session:
            assert await _count(session, User) == 0
            assert await _count(session, AdminUser) == 0
    finally:
        await engine.dispose()

    out = capsys.readouterr().out
    assert "ERROR: 首启管理员未创建" in out
    assert "PS_BOOTSTRAP_ADMIN_PASSWORD 至少 8 位" in out


async def test_bootstrap_admin_end_to_end(tmp_path, monkeypatch):
    """上线验收链路：空库引导超管 → 登录 → 建真实用户 → 该用户配额 0 → 传 2 MB。

    全程走真实 HTTP（ASGI），不是直接调服务层：
    `POST /api/auth/login` → `POST /api/admin/users` → 新账号登录 → `GET /api/files`
    → `POST /api/files/upload`。这条链路是「关了种子也能用」的唯一证明。
    """
    maker, engine = await _start_empty_app(
        tmp_path, monkeypatch, email=BOOTSTRAP_EMAIL, password=BOOTSTRAP_PASSWORD
    )
    try:
        async with _client() as root:
            login = await root.post(
                "/api/auth/login",
                json={"email": BOOTSTRAP_EMAIL, "password": BOOTSTRAP_PASSWORD},
            )
            payload = data_of(login)
            assert payload["admin"] is not None
            assert payload["admin"]["role"] == ADMIN_SUPER
            assert "users:write" in payload["admin"]["caps"]

            created = data_of(
                await root.post(
                    "/api/admin/users",
                    json={
                        "username": "real_user",
                        "email": "real.user@example.com",
                        "display_name": "第一个真实用户",
                        "password": "real-pass-2026",
                    },
                )
            )
            assert created["user"]["quota"]["summary"] == "0 B / 20 GB · 0%"

        async with _client() as newbie:
            data_of(
                await newbie.post(
                    "/api/auth/login",
                    json={"email": "real.user@example.com", "password": "real-pass-2026"},
                )
            )
            listing = data_of(await newbie.get("/api/files"))
            assert listing["items"] == []
            assert listing["quota"]["used"] == 0
            assert listing["quota"]["cap"] == 20 * GB

            size = 2 * MB
            upload = data_of(
                await newbie.post(
                    "/api/files/upload",
                    files={"file": ("qa-2mb.bin", b"z" * size, "application/octet-stream")},
                    data={"owner_type": "user"},
                )
            )
            assert upload["size"] == size
            assert upload["quota"]["used"] == size
            assert data_of(await newbie.get("/api/files"))["quota"]["used_text"] == "2 MB"

        # 审计链：引导那一条 + 种子无关，校验仍通过
        async with maker() as session:
            chain = await auditsvc.verify_chain(session)
            assert chain.ok is True, chain.as_dict()
    finally:
        await engine.dispose()

