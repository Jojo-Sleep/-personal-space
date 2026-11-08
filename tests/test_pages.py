"""B 类 · 页面路由 = SPA 壳（17 条 × 3 种身份）。

改造后每一条页面路由（含 `/` 与 catch-all）都由 FastAPI 的 `spa_fallback` 返回
**同一份** `app/static/dist/index.html`，真正的页面渲染发生在浏览器里的 Vue Router。

所以这一层只测「壳」是否稳定：
- 状态码 200 + `text/html`（**不再是 302 跳转**，未登录也 200，由前端守卫跳登录）；
- 含挂载点 `id="app"` 与内联首屏 loading(`#boot`)；
- 引用带 hash 的构建产物 `/static/dist/assets/*.js`；
- 三份设计系统 CSS 用**绝对路径**引入（Vite 不参与打包，见 §4.3）；
- `Cache-Control: no-cache`（否则换 hash 后用户拿到旧 HTML 引用旧 JS → 白屏）。

「页面里真的有内容」由 `test_responsive_cdp.py` 的真实浏览器断言负责。
"""

from __future__ import annotations

import pytest

from conftest import ADMIN_EMAIL, LIN_EMAIL

pytestmark = pytest.mark.asyncio

# 17 条页面路由（16 条命名路径 + 1 条 catch-all），与 PRD §5 的页面清单一一对应
PAGE_ROUTES = (
    ("/", "站点根（前端守卫分流）"),
    ("/login", "登录页"),
    ("/space", "D1/M1 个人空间"),
    ("/drive", "D2/M2 云空间"),
    ("/drive/trash", "D2/M2 回收站"),
    ("/notes", "D3/M3 备忘录"),
    ("/spaces", "D4 共享空间列表"),
    ("/spaces/1", "D4/M4 设计共建"),
    ("/s/design-a7f3", "公开分享页（提取码）"),
    ("/admin", "G1 运营总览"),
    ("/admin/users", "G2 用户与配额"),
    ("/admin/review", "G3 内容审核"),
    ("/admin/review/1", "G5 审核处理"),
    ("/admin/audit", "G4 审计日志"),
    ("/admin/settings", "系统设置"),
    ("/tokens", "T1 设计令牌"),
    ("/no-such-page", "catch-all → NotFoundView"),
)

IDENTITIES = ("anonymous", "lin", "admin")

# 三份设计系统 CSS 必须**逐个**命中（少一行整站无样式，但仍然是 200，最难发现）
REQUIRED_CSS = ("/static/css/tokens.css", "/static/css/app.css", "/static/css/admin.css")


async def _client_for(identity: str, client, auth_client):
    """按身份取客户端（anonymous 复用未登录客户端）。"""
    if identity == "lin":
        return await auth_client(LIN_EMAIL)
    if identity == "admin":
        return await auth_client(ADMIN_EMAIL)
    return client


@pytest.mark.parametrize("identity", IDENTITIES)
@pytest.mark.parametrize("path,label", PAGE_ROUTES, ids=[route[0] for route in PAGE_ROUTES])
async def test_page_route_serves_spa_shell(client, auth_client, identity, path, label):
    """17 条页面路由 × 3 种身份一律 200 + HTML 空壳（不再有 302）。"""
    http_client = await _client_for(identity, client, auth_client)

    response = await http_client.get(path)

    assert response.status_code == 200, f"{label} {path} 返回 {response.status_code}"
    assert response.headers["content-type"].startswith("text/html")
    body = response.text

    assert 'id="app"' in body, f"{path} 不是 SPA 壳：缺少挂载点 #app"
    assert 'id="boot"' in body, f"{path} 缺少首屏 loading 骨架 #boot"
    assert "/static/dist/assets/" in body and ".js" in body, f"{path} 未引用带 hash 的入口 JS"
    for css in REQUIRED_CSS:
        assert css in body, f"{path} 缺少设计系统样式 {css}"
    assert "no-cache" in response.headers.get("cache-control", ""), "index.html 必须 no-cache"
    assert "Traceback" not in body


@pytest.mark.parametrize("path,label", PAGE_ROUTES, ids=[route[0] for route in PAGE_ROUTES])
async def test_page_routes_are_identical_shell(client, path, label):
    """所有页面路由返回**同一份** index.html（证明 fallback 生效、没有残留 SSR 分支）。"""
    root = await client.get("/space")
    other = await client.get(path)

    assert root.status_code == other.status_code == 200
    assert root.text == other.text, f"{path} 的响应体与 /space 不一致，说明还有别的渲染入口"


async def test_login_page_has_login_brand_in_shell(client):
    """`/login` 的标题仍是登录页（brand 由 `/api/bootstrap` 提供，壳里先给默认 title）。"""
    response = await client.get("/login")

    assert response.status_code == 200
    assert "<title>知远空间</title>" in response.text, "index.html 的品牌 title 缺失"
