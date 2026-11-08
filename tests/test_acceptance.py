"""PRD §9 验收标准（AC-02/03/04/06/07/08/10）的可自动断言部分。

这里只放"从页面/接口能直接验证"的条目；需要人眼或真实浏览器的条目（对比度、
键盘全流程、无横向溢出的视觉确认）见 QA 报告 §7 遗留风险。
"""

from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.asyncio


def _count(html: str, pattern: str) -> int:
    """统计某个标记出现的次数。"""
    return len(re.findall(pattern, html))


# ---------------------------------------------------------------------------
# AC-03 个人空间（D1/M1）
# ---------------------------------------------------------------------------


async def test_d1_first_screen_has_all_six_blocks(auth_client):
    """AC-03：首屏同时可见 4 张统计卡、7 条最近文件、3 条待办、3 条笔记、3 条动态。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get("/space")
    body = response.text

    assert response.status_code == 200
    # 4 张统计卡
    for value in ("328", "96", "12.4 GB"):
        assert value in body, f"D1 统计卡缺少 {value}"
    assert "共享空间" in body
    # 7 条最近文件
    assert _count(body, r'class="file-row"') == 7, "最近文件应为 7 条"
    # 待办进度 3/4 + 3 条待办
    assert ">3/4<" in body, "待办进度应为 3/4"
    assert _count(body, r"data-todo-item=") == 4, "待办列表应为 4 条（3 条已完成）"
    # 3 条最近笔记 / 3 条共享动态
    assert _count(body, r'class="mini-item"') == 3
    assert _count(body, r'class="activity"') == 3


async def test_todo_progress_updates_and_persists(auth_client):
    """AC-03：勾选最后一条待办 → 3/4 变 4/4，刷新后仍保持。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    toggled = await http_client.post("/api/todos/4", json={"done": True})
    assert toggled.status_code == 200
    assert toggled.json()["data"]["progress"] == {"done": 4, "total": 4}

    refreshed = await http_client.get("/space")
    assert ">4/4<" in refreshed.text


# ---------------------------------------------------------------------------
# AC-04 云空间（D2/M2）
# ---------------------------------------------------------------------------


async def test_home_redesign_folder_has_32_items(auth_client, dbsession):
    """AC-04：进入「首页改版」显示 32 项。"""
    from sqlalchemy import select

    from app.models.file import FileNode

    http_client = await auth_client("lin@zhiyuan.dev")
    folder_id = (
        await dbsession.execute(
            select(FileNode.id).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == 1,
                FileNode.name == "首页改版",
                FileNode.is_dir.is_(True),
            )
        )
    ).scalars().first()

    response = await http_client.get("/api/files", params={"folder": folder_id})

    assert len(response.json()["data"]["items"]) == 32
    page = await http_client.get(f"/drive?folder={folder_id}")
    assert "32" in page.text


async def test_drawer_shares_with_design_space(auth_client, dbsession):
    """AC-04：抽屉共享条文案 `已共享给 设计共建 · 5 人`。"""
    from sqlalchemy import select

    from app.models.file import FileNode

    http_client = await auth_client("lin@zhiyuan.dev")
    node_id = (
        await dbsession.execute(
            select(FileNode.id).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == 1,
                FileNode.name == "首页_深色模式.png",
            )
        )
    ).scalars().first()

    response = await http_client.get(f"/drive?panel={node_id}")

    assert response.status_code == 200
    assert "已共享给 设计共建 · 5 人" in response.text
    assert "PNG 图片" in response.text


async def test_drawer_shows_image_dimensions(auth_client, dbsession):
    """AC-04：抽屉类型行含图片宽高 `PNG 图片 · 2400×1600`。"""
    from sqlalchemy import select

    from app.models.file import FileNode

    http_client = await auth_client("lin@zhiyuan.dev")
    node_id = (
        await dbsession.execute(
            select(FileNode.id).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == 1,
                FileNode.name == "首页_深色模式.png",
            )
        )
    ).scalars().first()

    response = await http_client.get(f"/drive?panel={node_id}")

    assert "PNG 图片 · 2400×1600" in response.text


async def test_drawer_renders_real_thumbnail(auth_client, dbsession):
    """AC-04：抽屉缩略图是真实图片（`<img>` + `/thumb/{id}` 返回 PNG）。"""
    from sqlalchemy import select

    from app.models.file import FileNode

    http_client = await auth_client("lin@zhiyuan.dev")
    node = (
        await dbsession.execute(
            select(FileNode).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == 1,
                FileNode.name == "首页_深色模式.png",
            )
        )
    ).scalars().first()
    assert node.thumb_key, "seed 应为图片节点生成缩略图（thumb_key 非空）"

    response = await http_client.get(f"/drive?panel={node.id}")

    assert "缩略图占位" not in response.text, "占位文案应已删除"
    assert f'src="/thumb/{node.id}"' in response.text
    assert "<img" in response.text

    image = await http_client.get(f"/thumb/{node.id}")
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/")
    assert len(image.content) > 100, "缩略图内容过小，疑似空图"
    assert image.content.startswith(b"\x89PNG"), "缩略图应是真实 PNG 字节"

    import io

    from PIL import Image

    with Image.open(io.BytesIO(image.content)) as thumb:
        assert 0 < thumb.width <= 480, f"缩略图宽度异常：{thumb.width}"
        assert 0 < thumb.height <= 480, f"缩略图高度异常：{thumb.height}"


async def test_thumbnail_is_private_to_owner(auth_client, dbsession):
    """越权取他人私有图片的缩略图 → 404（不是 403，避免泄露存在性）。"""
    from sqlalchemy import select

    from app.models.file import FileNode

    node = (
        await dbsession.execute(
            select(FileNode).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == 1,
                FileNode.name == "首页_深色模式.png",
            )
        )
    ).scalars().first()
    other = await auth_client("chen.shu@team.dev")

    response = await other.get(f"/thumb/{node.id}")

    assert response.status_code == 404


async def test_thumbnail_404_for_non_image(auth_client, dbsession):
    """非图片（无缩略图）节点 → 404，不返回空图。"""
    from sqlalchemy import select

    from app.models.file import FileNode

    http_client = await auth_client("lin@zhiyuan.dev")
    node = (
        await dbsession.execute(
            select(FileNode).where(
                FileNode.owner_type == "user",
                FileNode.owner_id == 1,
                FileNode.name == "周会纪要.md",
            )
        )
    ).scalars().first()

    response = await http_client.get(f"/thumb/{node.id}")

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# AC-06 共享空间（D4/M4）
# ---------------------------------------------------------------------------


async def test_d4_link_cards_copy(auth_client):
    """AC-06：两张核心链接卡的过期/权限文案与 PRD 一致。"""
    http_client = await auth_client("lin@zhiyuan.dev")

    response = await http_client.get("/spaces/1")
    body = response.text

    assert "7 天后过期" in body
    assert "仅预览" in body
    assert "不限期" in body
    assert "对方仅可上传" in body
    assert "共享空间的文件归属" in body or "归属" in body


# ---------------------------------------------------------------------------
# AC-07 后台总览（G1）
# ---------------------------------------------------------------------------


async def test_g1_queues_and_risks(auth_client):
    """AC-07：队列健康度四行 + 剩余时长；风险事件 3 条含高/中/低。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/admin")
    body = response.text

    for name in ("涉嫌侵权举报", "用户举报", "机器疑似违规", "外链安全体检"):
        assert name in body, f"G1 缺少队列 {name}"
    # 模板渲染为「剩余 1h 12m」（数字与单位间有空格），这里先归一空白再比对
    normalized = re.sub(r"[ \t\u00a0]+", "", body)
    for slo in ("剩余1h12m", "剩余2h40m", "剩余3h05m", "剩余5h30m"):
        assert slo in normalized, f"G1 缺少队列剩余时长 {slo}"
    assert "SLA合规96.2%" in normalized
    assert body.count('class="admin-risk"') == 3, "近期风险事件应为 3 条"
    for title in ("疑似批量注册", "共享链接异常流量"):
        assert title in body
    for level in ("高", "中", "低"):
        assert level in body


# ---------------------------------------------------------------------------
# AC-08 用户与配额（G2）
# ---------------------------------------------------------------------------


async def test_g2_quota_levels_and_chips(auth_client):
    """AC-08：王骁 100% 已满、周野 95%、苏叙已禁用；chips 筛选生效。"""
    admin = await auth_client("admin@zhiyuan.dev")

    page = await admin.get("/admin/users")
    body = page.text
    assert "已满 · 已暂停上传" in body
    assert "95%" in body
    assert "已禁用" in body
    assert "演示数据：展示" in body, "G2 表头应标注演示口径"

    disabled = await admin.get("/admin/users?filter=disabled")
    disabled_body = disabled.text
    assert "苏叙" in disabled_body
    assert "林知远" not in disabled_body, "filter=disabled 不应出现正常用户"

    searched = await admin.get("/admin/users", params={"q": "周野"})
    assert "周野" in searched.text
    assert "林知远" not in searched.text


# ---------------------------------------------------------------------------
# AC-10 审计日志（G4）
# ---------------------------------------------------------------------------


async def test_g4_shows_verbatim_events_and_verify_entry(auth_client):
    """AC-10：G4 展示审计表格、理由码、校验全链入口与保留策略说明。"""
    admin = await auth_client("admin@zhiyuan.dev")

    response = await admin.get("/admin/audit")
    body = response.text

    assert response.status_code == 200
    assert "审计日志" in body
    assert "哈希链" in body
    assert "校验全链" in body or "校验" in body
    assert "IP.3" in body, "8 条逐字事件的理由码应可见"
    assert "1,284" in body
    assert "90 天" in body


# ---------------------------------------------------------------------------
# AC-13 一致性与容错
# ---------------------------------------------------------------------------


async def test_no_page_returns_500(auth_client):
    """AC-13：主要页面在正确身份下均不返回 500。"""
    lin = await auth_client("lin@zhiyuan.dev")
    admin = await auth_client("admin@zhiyuan.dev")

    targets = (
        (lin, "/space"),
        (lin, "/drive"),
        (lin, "/drive/trash"),
        (lin, "/notes"),
        (lin, "/spaces"),
        (lin, "/spaces/1"),
        (lin, "/tokens"),
        (admin, "/admin"),
        (admin, "/admin/users"),
        (admin, "/admin/review"),
        (admin, "/admin/review/1"),
        (admin, "/admin/audit"),
        (admin, "/admin/settings"),
    )
    for http_client, path in targets:
        response = await http_client.get(path)
        assert response.status_code < 500, f"{path} 返回 {response.status_code}"
