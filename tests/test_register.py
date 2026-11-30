"""免费注册：邮箱 + 密码直接开通，不接任何验证码服务。

回归重点：
- **不需要验证码**：body 里没有任何 code / verify / captcha 字段也必须成功；
- 注册完**自动登录**（写会话 Cookie），不是只建账号再让用户回登录页；
- 复用 `adminsvc.create_user` 的校验与配额账本，重复邮箱走 409 而不是 500；
- 邮箱本地部分含 `.` `-` `+` 时自动折成合法用户名，撞名时追加后缀。
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.file import QuotaUsage
from app.models.ops import ActivityLog
from app.models.user import User
from conftest import data_of

pytestmark = pytest.mark.asyncio

NEW_EMAIL = "newcomer@example.com"
NEW_PASSWORD = "zhiyuan2026"


async def test_register_needs_no_verification_code_and_logs_in(client):
    """只给邮箱与密码 → 200 + 会话 Cookie + bootstrap 已登录。"""
    response = await client.post(
        "/api/auth/register",
        json={"email": NEW_EMAIL, "password": NEW_PASSWORD},
    )
    assert response.status_code == 200, response.text[:300]
    body = response.json()
    assert body["code"] == "OK", body

    payload = body["data"]
    assert payload["ok"] is True
    assert payload["user"]["email"] == NEW_EMAIL
    assert payload["next"] == "/space"
    assert payload["admin"] is None, "新注册用户不该有后台身份"

    assert settings.SESSION_COOKIE in response.cookies, (
        f"注册没有写会话 Cookie：{dict(response.cookies)}"
    )

    boot = data_of(await client.get("/api/bootstrap"))
    assert boot["authenticated"] is True, "注册后 bootstrap 仍是匿名"
    assert boot["user"]["email"] == NEW_EMAIL


async def test_register_creates_quota_ledger_and_activity(client, dbsession):
    """账号、0 B / 20 GB 账本行、注册活动流三样都要落地。"""
    data_of(
        await client.post(
            "/api/auth/register",
            json={"email": NEW_EMAIL, "password": NEW_PASSWORD, "display_name": "新同学"},
        )
    )

    dbsession.expire_all()
    user = (
        await dbsession.execute(select(User).where(func.lower(User.email) == NEW_EMAIL))
    ).scalar_one()
    assert user.display_name == "新同学"
    assert user.status == "active"
    assert "$argon2" in user.password_hash or user.password_hash.startswith("$"), (
        "密码不是哈希落库"
    )

    ledger = (
        await dbsession.execute(
            select(QuotaUsage).where(
                QuotaUsage.owner_type == "user", QuotaUsage.owner_id == user.id
            )
        )
    ).scalar_one_or_none()
    assert ledger is not None, "注册没有建配额账本行"
    assert ledger.used_bytes == 0 and ledger.trash_bytes == 0
    assert ledger.capacity_bytes == user.quota_bytes > 0

    count = (
        await dbsession.execute(
            select(func.count())
            .select_from(ActivityLog)
            .where(ActivityLog.action == "USER_REGISTERED")
        )
    ).scalar_one()
    assert int(count) == 1, f"注册活动流应写 1 条，实际 {count}"


async def test_duplicate_email_is_409_not_500(client):
    """第二次注册同一邮箱 → 409 `EMAIL_TAKEN`，且后端中文文案可用。"""
    data_of(
        await client.post(
            "/api/auth/register", json={"email": NEW_EMAIL, "password": NEW_PASSWORD}
        )
    )
    again = await client.post(
        "/api/auth/register", json={"email": NEW_EMAIL, "password": NEW_PASSWORD}
    )
    assert again.status_code == 409, again.text[:300]
    assert again.json()["code"] == "EMAIL_TAKEN"
    assert "已被注册" in again.json()["message"]


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("not-an-email", NEW_PASSWORD),
        (NEW_EMAIL, "short"),
        ("", NEW_PASSWORD),
    ],
)
async def test_invalid_input_is_422(client, email, password):
    """邮箱格式 / 密码长度 / 空值都在服务层收敛成 422，不是 500。"""
    response = await client.post(
        "/api/auth/register", json={"email": email, "password": password}
    )
    assert response.status_code == 422, response.text[:300]
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_email_local_part_is_normalized_into_legal_username(client, dbsession):
    """`first.last+tag@…` 的本地部分折成合法用户名，并能用它登录。"""
    mail = "First.Last+tag@example.com"
    data_of(
        await client.post("/api/auth/register", json={"email": mail, "password": NEW_PASSWORD})
    )
    dbsession.expire_all()
    user = (
        await dbsession.execute(select(User).where(func.lower(User.email) == mail.lower()))
    ).scalar_one()
    assert 3 <= len(user.username) <= 32
    assert all(ch.isalnum() or ch == "_" for ch in user.username), user.username
    assert user.username == "first_last_tag", user.username

    # 用户名也能当登录标识（auth._find_user 支持两者）
    logged = await client.post(
        "/api/auth/login", json={"email": user.username, "password": NEW_PASSWORD}
    )
    assert data_of(logged)["ok"] is True


async def test_username_collision_gets_numeric_suffix(client, dbsession):
    """已有同名 username 时自动加 `_2`，两个账号都能登录。"""
    # 先占住 `collide` 这个名字；邮箱不同，所以不是邮箱冲突
    data_of(
        await client.post(
            "/api/auth/register",
            json={"email": "collide@a.com", "password": NEW_PASSWORD},
        )
    )
    data_of(
        await client.post(
            "/api/auth/register",
            json={"email": "collide@b.com", "password": NEW_PASSWORD},
        )
    )

    dbsession.expire_all()
    names = (
        await dbsession.execute(
            select(User.username).where(User.username.like("collide%")).order_by(User.username)
        )
    ).scalars().all()
    assert names == ["collide", "collide_2"], names

    for mail in ("collide@a.com", "collide@b.com"):
        fresh = data_of(
            await client.post(
                "/api/auth/login", json={"email": mail, "password": NEW_PASSWORD}
            )
        )
        assert fresh["ok"] is True
