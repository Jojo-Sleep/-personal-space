"""认证：`POST /api/auth/login` 的失败计数、锁定、分流、开放重定向防护与登出。

与 SSR 版的三个语义差别（都写进了迁移设计 §2.1 / §6.4）：
1. **密码错不是 401**：返回 HTTP 200 + `{ok:false, remaining, requires_captcha}`，
   否则前端 401 拦截器会把"密码错"当成"会话失效"，把用户从登录页再踢一次；
2. 失败达上限 → **429 `RATE_LIMITED`** + `lock_seconds`（按钮倒计时用），不是 200 文案；
3. 未登录访问 `/api/*` → **401 JSON**（不是 302 跳转）。
"""

from __future__ import annotations

import pytest

from conftest import ADMIN_EMAIL, DEMO_PASSWORD, LIN_EMAIL, data_of, err_of

pytestmark = pytest.mark.asyncio

LOCKED_EMAIL = "chen.shu@team.dev"


async def test_wrong_password_returns_200_with_decreasing_remaining(client):
    """错误密码：HTTP 200 + `ok:false`，`remaining` 逐次递减 4 → 3 → 2。"""
    for expected in (4, 3, 2):
        response = await client.post(
            "/api/auth/login", json={"email": LIN_EMAIL, "password": "wrong-password"}
        )

        assert response.status_code == 200, "密码错必须是 200，否则前端 401 拦截器会误判"
        payload = response.json()
        assert payload["code"] == "OK"
        assert payload["data"]["ok"] is False
        assert payload["data"]["remaining"] == expected
        assert payload["data"]["requires_captcha"] is False
        assert "还可尝试" in payload["message"]


async def test_five_failures_lock_account_with_429(client):
    """连续 5 次失败 → 429 `RATE_LIMITED` + `requires_captcha` + `lock_seconds`。"""
    for _ in range(4):
        response = await client.post(
            "/api/auth/login", json={"email": LOCKED_EMAIL, "password": "bad-password"}
        )
        assert response.status_code == 200

    locked = await client.post(
        "/api/auth/login", json={"email": LOCKED_EMAIL, "password": "bad-password"}
    )

    assert locked.status_code == 429
    payload = err_of(locked)
    assert payload["code"] == "RATE_LIMITED"
    assert payload["data"]["ok"] is False
    assert payload["data"]["requires_captcha"] is True
    assert payload["data"]["remaining"] == 0
    assert payload["data"]["lock_seconds"] > 0
    assert "人机验证" in payload["message"]


async def test_login_success_sets_httponly_cookie_and_next(client):
    """正确密码：`ok:true` + `next=/space` + HttpOnly / SameSite=lax 的会话 Cookie。"""
    response = await client.post(
        "/api/auth/login", json={"email": LIN_EMAIL, "password": DEMO_PASSWORD}
    )

    data = data_of(response)
    assert data["ok"] is True
    assert data["next"] == "/space", "前台账号登录后应落到个人空间"
    assert data["user"]["display_name"] == "林知远"
    assert data["admin"] is None, "前台账号不该带后台身份"
    assert "zsid" in response.cookies

    set_cookie = response.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie


async def test_admin_account_lands_on_admin_console(client):
    """后台账号登录后 `next=/admin`，且 `admin.caps` 非空。"""
    response = await client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": DEMO_PASSWORD}
    )

    data = data_of(response)
    assert data["next"] == "/admin"
    assert data["admin"]["role"]
    assert data["admin"]["can_write"] is True
    assert "admin:view" in data["admin"]["caps"]


@pytest.mark.parametrize(
    "next_url,expected",
    (
        ("/drive", "/drive"),
        ("/admin/review?queue=ip", "/admin/review?queue=ip"),
        ("https://evil.example/phish", "/space"),
        ("//evil.example/phish", "/space"),
        ("/login?next=/admin", "/space"),
    ),
)
async def test_next_is_sanitised_against_open_redirect(client, next_url, expected):
    """`next` 只允许站内相对路径（`_safe_next` 逐行搬到 api/auth.py，不能丢）。"""
    response = await client.post(
        "/api/auth/login",
        json={"email": LIN_EMAIL, "password": DEMO_PASSWORD, "next": next_url},
    )

    assert data_of(response)["next"] == expected


async def test_login_requires_email_and_password(client):
    """缺邮箱或密码 → 422 `VALIDATION_ERROR`（前端做字段级提示）。"""
    response = await client.post("/api/auth/login", json={"email": "", "password": ""})

    assert response.status_code == 422
    assert err_of(response)["code"] == "VALIDATION_ERROR"


async def test_logout_revokes_session_and_is_idempotent(auth_client):
    """登出后 `/api/*` 回到 401；重复登出仍 200（幂等）。"""
    http_client = await auth_client(LIN_EMAIL)
    assert (await http_client.get("/api/files")).status_code == 200

    logout = await http_client.post("/api/auth/logout")

    assert logout.status_code == 200
    assert data_of(logout)["ok"] is True
    assert (await http_client.get("/api/files")).status_code == 401, "登出后会话必须失效"
    assert (await http_client.post("/api/auth/logout")).status_code == 200


async def test_api_requires_login_returns_401_json(client):
    """未登录调 `/api/*` → 401 JSON（`code=UNAUTHORIZED`），不是 302。"""
    response = await client.get("/api/dashboard")

    assert response.status_code == 401
    payload = err_of(response)
    assert payload["code"] == "UNAUTHORIZED"
    assert payload["data"] is None


async def test_foreground_account_has_no_admin_identity(auth_client):
    """前台账号拿到 `admin:null`，后台接口一律 403（不是 302 跳 /space）。"""
    http_client = await auth_client(LIN_EMAIL)

    bootstrap = data_of(await http_client.get("/api/bootstrap"))
    denied = await http_client.get("/api/admin/stats")

    assert bootstrap["admin"] is None
    assert denied.status_code == 403
    assert err_of(denied)["code"] == "FORBIDDEN"


async def test_readonly_auditor_can_read_admin_dashboard(auth_client):
    """只读审计员具备 `admin:view`，可以进后台总览。"""
    auditor = await auth_client("auditor@zhiyuan.dev")

    data = data_of(await auditor.get("/api/admin/stats"))

    assert len(data["kpis"]) == 4


async def test_bootstrap_is_public_and_theme_aware(client):
    """`/api/bootstrap` 匿名 200，返回品牌 / 主题 / 空身份；主题按 Cookie 优先。"""
    anonymous = data_of(await client.get("/api/bootstrap"))

    assert anonymous["authenticated"] is False
    assert anonymous["user"] is None
    assert anonymous["admin"] is None
    assert anonymous["theme"] == "light"
    assert anonymous["brand"]["app_name_login"] == "纸间"
    assert anonymous["brand"]["demo_password"] == DEMO_PASSWORD
    assert anonymous["nav"]["spaces"] == []

    client.cookies.set("zs_theme", "dark")
    themed = data_of(await client.get("/api/bootstrap"))
    assert themed["theme"] == "dark", "主题优先级 Cookie → user.theme → light"


async def test_authenticated_bootstrap_feeds_the_shell(auth_client):
    """登录后 bootstrap 一次喂饱外壳：用户 / 空间切换器 / 个人配额。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/bootstrap"))

    assert data["authenticated"] is True
    assert data["user"]["display_name"] == "林知远"
    assert [space["name"] for space in data["nav"]["spaces"]] == [
        "设计共建",
        "作业投递箱",
        "读书会",
        "2026 校招",
    ]
    assert data["nav"]["quota"]["summary"] == "12.4 GB / 20 GB · 62%"
