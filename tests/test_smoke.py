"""冒烟：应用能装配、后端只认 `/api/*`、`/thumb` 未登录 401。

前后端分离后，「访问 `/` 或任意页面路径拿到 HTML 壳」这件事已经不存在了：
页面由前端产物自己提供（见 `test_spa_build.py`），后端对一切非 API 路径一律 404 JSON；
唯一例外是 `/`——它回一段 `API_ONLY` 的 JSON 指路牌，避免把"纯 API 服务"误判成白屏故障。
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


async def test_root_is_json_hint_not_html(client):
    """站点根不再返回页面（更不 302），而是 `API_ONLY` JSON 指路牌。"""
    response = await client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["code"] == "API_ONLY"
    assert "<html" not in response.text


async def test_unknown_page_returns_json_without_leaks(client):
    """未知路径返回 404 JSON，且不泄露 traceback / 内部栈信息。"""
    response = await client.get("/this-page-does-not-exist")

    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] == "NOT_FOUND"
    for leaked in ("Traceback", "sqlalchemy", "ZeroDivisionError"):
        assert leaked not in response.text


async def test_thumb_requires_login_returns_401_json(client):
    """`/thumb/{id}` 未登录 → 401 JSON（`<img>` 拿到 HTML 只会变破图，排查无线索）。"""
    response = await client.get("/thumb/1")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["code"] == "UNAUTHORIZED"
