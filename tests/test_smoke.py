"""冒烟：应用能启动、健康检查、公开页可访问、404 不泄露 traceback。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


async def test_app_starts_and_healthz_ok(client):
    """应用可装配，/healthz 返回 ok + db 连通。"""
    response = await client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["db"] is True


async def test_tokens_page_public(client):
    """设计令牌总览免登录可看。"""
    response = await client.get("/tokens")

    assert response.status_code == 200
    assert "设计令牌" in response.text


async def test_root_redirects_anonymous_to_login(client):
    """站点根未登录 → /login。"""
    response = await client.get("/")

    assert response.status_code == 302
    assert response.headers["location"] == "/login"


async def test_unknown_route_returns_404_without_traceback(client):
    """未知路由返回 404 错误页，且页面上不出现 traceback / 堆栈细节。"""
    response = await client.get("/this-page-does-not-exist")

    assert response.status_code == 404
    body = response.text
    assert "页面不存在" in body
    for leaked in ("Traceback", "File \"", "sqlalchemy", "ZeroDivisionError"):
        assert leaked not in body, f"错误页泄露了内部细节：{leaked}"


async def test_unknown_api_returns_json_404(client):
    """/api/* 未知路由返回统一 JSON 结构而不是 HTML 错误页。"""
    response = await client.get("/api/does-not-exist")

    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] == "NOT_FOUND"
    assert payload["data"] is None


async def test_static_css_served(client):
    """静态资源挂载生效（tokens.css 是唯一允许写 HEX 的文件）。"""
    response = await client.get("/static/css/tokens.css")

    assert response.status_code == 200
    assert "#" in response.text
