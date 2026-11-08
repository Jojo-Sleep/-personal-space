"""认证：未登录拦截、失败计数递减、登录成功分流、前后台身份隔离。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio

LOGIN_REQUIRED_PATHS = ("/space", "/drive", "/notes", "/admin")


@pytest.mark.parametrize("path", LOGIN_REQUIRED_PATHS)
async def test_protected_pages_redirect_to_login(client, path):
    """未登录访问受保护页面 → 302 到 /login（带 next 保留原路径）。"""
    response = await client.get(path)

    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith("/login")
    if path != "/admin":
        assert f"next={path}" in location


async def test_wrong_password_shows_remaining_attempts(client):
    """错误密码提示「邮箱或密码不正确，还可尝试 N 次」，且剩余次数递减。"""
    email = "lin@zhiyuan.dev"

    expected_remaining = (4, 3, 2)
    for remaining in expected_remaining:
        response = await client.post(
            "/login", data={"email": email, "password": "wrong-password"}
        )
        assert response.status_code == 200
        assert f"邮箱或密码不正确，还可尝试 {remaining} 次" in response.text


async def test_login_success_redirects_to_space(client):
    """正确密码 303 → /space，并写入会话 Cookie。"""
    response = await client.post(
        "/login", data={"email": "lin@zhiyuan.dev", "password": "zhiyuan2026"}
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/space"
    assert "zsid" in response.cookies
    set_cookie = response.headers["set-cookie"]
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie.lower() or "samesite=lax" in set_cookie.lower()


async def test_login_page_redirects_when_already_logged_in(auth_client):
    """已登录再访问 /login：前台回 /space。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get("/login")

    assert response.status_code == 302
    assert response.headers["location"] == "/space"


async def test_admin_account_lands_on_admin_console(auth_client):
    """后台账号登录后默认进 /admin。"""
    http_client = await auth_client("admin@zhiyuan.dev")

    response = await http_client.get("/admin")

    assert response.status_code == 200
    assert "运营总览" in response.text


async def test_foreground_account_cannot_enter_admin(auth_client):
    """前台账号（林知远）访问 /admin 被拒：302 回 /space，不泄露后台结构。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get("/admin")

    assert response.status_code in (302, 403)
    if response.status_code == 302:
        assert response.headers["location"] == "/space"


async def test_readonly_auditor_can_read_admin_dashboard(auth_client):
    """只读审计员也具备 admin:view，可以进 /admin 看总览。"""
    http_client = await auth_client("auditor@zhiyuan.dev")

    response = await http_client.get("/admin")

    assert response.status_code == 200
    assert "只读审计员" in response.text


async def test_logout_revokes_session(auth_client):
    """登出后访问 /space 又回到登录页（会话已撤销）。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    logout = await http_client.post("/logout")
    assert logout.status_code == 303
    assert logout.headers["location"].startswith("/login")

    after = await http_client.get("/space")
    assert after.status_code == 302
    assert after.headers["location"].startswith("/login")
