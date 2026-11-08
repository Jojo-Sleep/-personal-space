"""冒烟：应用能装配、根路径与未知路径都落到 SPA 壳、静态资源可取、`/thumb` 未登录 401。

改造后「未知路径返回 404 错误页」的行为消失了：404 由前端 `NotFoundView` 渲染
（`/:pathMatch(.*)*`），服务端只负责把 `index.html` 交出去。所以这里断言的是
**壳 200 + 客户端 404 路由存在**，而不是服务端 404。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


async def test_app_starts_and_healthz_ok(client):
    """应用可装配，`/healthz` 返回 ok + db 连通 + 种子版本。"""
    response = await client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["db"] is True


async def test_root_serves_spa_shell_not_redirect(client):
    """站点根不再 302 到 /login，而是直接给壳（分流由前端守卫做）。"""
    response = await client.get("/")

    assert response.status_code == 200
    assert 'id="app"' in response.text
    assert "location" not in response.headers, "根路径不应再返回跳转"


async def test_unknown_page_serves_shell_for_client_side_404(client):
    """未知页面路径返回壳（200），由 Vue Router 的 catch-all 渲染 NotFoundView。"""
    response = await client.get("/this-page-does-not-exist")

    assert response.status_code == 200
    assert 'id="app"' in response.text
    for leaked in ("Traceback", "sqlalchemy", "ZeroDivisionError"):
        assert leaked not in response.text


async def test_static_css_served(client):
    """静态资源挂载生效（tokens.css 是唯一允许写 HEX 的文件）。"""
    response = await client.get("/static/css/tokens.css")

    assert response.status_code == 200
    assert "#" in response.text


async def test_thumb_requires_login_returns_401_json(client):
    """`/thumb/{id}` 未登录 → 401 JSON（`<img>` 拿到 HTML 只会变破图，排查无线索）。"""
    response = await client.get("/thumb/1")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["code"] == "UNAUTHORIZED"


async def test_favicon_redirects_to_svg(client):
    """favicon 仍由后端 302 到静态 SVG（浏览器自动请求，不能落到 SPA 壳）。"""
    response = await client.get("/favicon.ico")

    assert response.status_code == 302
    assert response.headers["location"] == "/static/img/favicon.svg"
