"""17 条页面路由可达性 + 关键文案断言（PRD §6 / §7 的验收锚点）。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio

# (路径, 需要的身份)：身份取 anonymous / lin / admin
FOREGROUND_ROUTES = (
    ("/space", "lin"),
    ("/drive", "lin"),
    ("/drive/trash", "lin"),
    ("/notes", "lin"),
    ("/spaces", "lin"),
    ("/spaces/1", "lin"),
)
ADMIN_ROUTES = (
    ("/admin", "admin"),
    ("/admin/users", "admin"),
    ("/admin/review", "admin"),
    ("/admin/review/1", "admin"),
    ("/admin/audit", "admin"),
    ("/admin/settings", "admin"),
)


@pytest.mark.parametrize("path,who", FOREGROUND_ROUTES)
async def test_foreground_routes_ok(auth_client, path, who):
    """前台 6 条自渲染页面在登录后 200。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get(path)

    assert response.status_code == 200, f"{path} 返回 {response.status_code}"
    assert "Traceback" not in response.text


@pytest.mark.parametrize("path,who", ADMIN_ROUTES)
async def test_admin_routes_ok(auth_client, path, who):
    """后台 6 条页面在超管身份下 200（含 G4 审计日志）。"""
    http_client = await auth_client("admin@zhiyuan.dev")

    response = await http_client.get(path)

    assert response.status_code == 200, f"{path} 返回 {response.status_code}"
    assert "Traceback" not in response.text


@pytest.mark.parametrize("path", ("/login", "/tokens"))
async def test_public_routes_ok(client, path):
    """免登录页面：/login 与 /tokens。"""
    response = await client.get(path)

    assert response.status_code == 200


@pytest.mark.parametrize("code", ("design-a7f3", "hw-3k9d"))
async def test_share_pages_are_public(client, code):
    """/s/{code} 免登录可访问（两道核心链接）。"""
    response = await client.get(f"/s/{code}")

    assert response.status_code == 200
    assert "Traceback" not in response.text


async def test_space_page_shows_real_counts(auth_client):
    """D1 统计卡：文件 328 个 / 已用容量 12.4 GB，全部来自真实查询。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get("/space")

    assert response.status_code == 200
    assert "328" in response.text, "D1 未渲染文件总数 328"
    assert "12.4 GB" in response.text, "D1 未渲染已用容量 12.4 GB"
    assert "下午好" in response.text or "早上好" in response.text or "晚上好" in response.text


async def test_admin_dashboard_kpis(auth_client):
    """G1 KPI：文件总数 84,532 / ↑1.1%，活跃用户 ↑4.2% 较上周。"""
    http_client = await auth_client("admin@zhiyuan.dev")

    response = await http_client.get("/admin")

    assert response.status_code == 200
    body = response.text
    assert "文件总数" in body
    assert "↑1.1%" in body
    assert "↑4.2% 较上周" in body
    assert "84,532" in body


async def test_admin_users_has_quota_rules(auth_client):
    """G2 底部配额计算规则卡必须存在。"""
    http_client = await auth_client("admin@zhiyuan.dev")

    response = await http_client.get("/admin/users")

    assert response.status_code == 200
    assert "配额计算规则" in response.text


async def test_admin_review_has_four_decisions(auth_client):
    """G3 四个决策按钮文案齐全。"""
    http_client = await auth_client("admin@zhiyuan.dev")

    response = await http_client.get("/admin/review")

    assert response.status_code == 200
    body = response.text
    for label in ("通过并还原", "限制可见范围", "删除并通知", "升级专家复核"):
        assert label in body, f"G3 缺少决策按钮：{label}"


async def test_admin_review_item_position(auth_client):
    """G5 位置文案：第 1 / 17 条待处理。"""
    http_client = await auth_client("admin@zhiyuan.dev")

    response = await http_client.get("/admin/review/1")

    assert response.status_code == 200
    assert "第 1 / 17 条待处理" in response.text
