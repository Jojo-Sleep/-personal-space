"""PRD §9 验收标准（AC-02/03/04/06/07/08/10/13）的可自动断言部分。

断言全部落在 `/api/*` 与二进制端点上：SPA 之后「页面里有某段文案」不再是可测对象，
但**条款本身**（328 个文件、12.4 GB、32 项、7 条最近文件、1,284 条哈希链…）
全都能在服务端算出来。需要真实排版的条款（对比度、无横向溢出、键盘全流程）
见 `test_responsive_cdp.py` 与 QA 报告 §7 遗留风险。
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from conftest import ADMIN_EMAIL, LIN_EMAIL, data_of

pytestmark = pytest.mark.asyncio

LIN_ID = 1
PNG_NAME = "首页_深色模式.png"


async def _walk_nodes(http_client):
    """深度遍历个人空间，产出所有节点（种子目录层数固定，递归成本可忽略）。"""

    async def walk(folder=None):
        params = {"folder": folder} if folder else {}
        data = data_of(await http_client.get("/api/files", params=params))
        for item in data["items"]:
            yield item
            if item["is_dir"]:
                async for child in walk(item["id"]):
                    yield child

    return [node async for node in walk()]


# ---------------------------------------------------------------------------
# AC-03 个人空间（D1/M1）
# ---------------------------------------------------------------------------


async def test_ac03_first_screen_six_blocks(auth_client):
    """AC-03：首屏 4 张统计卡 + 7 条最近文件 + 4 条待办 + 3 条笔记 + 3 条动态。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/dashboard"))

    assert len(data["stats"]) == 4
    assert len(data["recent_files"]) == 7
    assert len(data["todos"]) == 4
    assert len(data["recent_notes"]) == 3
    assert len(data["activities"]) == 3
    # 只列「我参与的空间」：lin 在设计共建 + 2026 校招（另两个他没被邀请）
    assert [space["name"] for space in data["spaces"]] == ["设计共建", "2026 校招"]


async def test_ac03_todo_progress_updates_and_persists(auth_client):
    """AC-03：勾选最后一条待办 → 4/4，刷新后仍保持 4/4。"""
    http_client = await auth_client(LIN_EMAIL)

    toggled = data_of(await http_client.post("/api/todos/4", json={"done": True}))
    assert toggled["progress"] == {"done": 4, "total": 4}

    refreshed = data_of(await http_client.get("/api/dashboard"))
    assert (refreshed["todo_done"], refreshed["todo_total"]) == (4, 4)


# ---------------------------------------------------------------------------
# AC-04 云空间（D2/M2）
# ---------------------------------------------------------------------------


async def test_ac04_home_redesign_folder_has_32_items(auth_client):
    """AC-04：进入「首页改版」显示 32 项。"""
    http_client = await auth_client(LIN_EMAIL)

    nodes = await _walk_nodes(http_client)
    folder = next(node for node in nodes if node["name"] == "首页改版" and node["is_dir"])

    data = data_of(await http_client.get("/api/files", params={"folder": folder["id"]}))

    assert data["total"] == 32
    assert len(data["items"]) == 32


async def test_ac04_drawer_shows_share_target_and_dimensions(auth_client):
    """AC-04：抽屉共享条 `已共享给 设计共建 · 5 人` + `PNG 图片 · 2400×1600`。"""
    http_client = await auth_client(LIN_EMAIL)

    nodes = await _walk_nodes(http_client)
    image = next(node for node in nodes if node["name"] == PNG_NAME)

    detail = data_of(await http_client.get(f"/api/files/{image['id']}"))

    assert detail["shared"] is True
    assert detail["shared_label"] == "设计共建 · 5 人"
    assert (detail["image_w"], detail["image_h"]) == (2400, 1600)
    assert "PNG" in detail["mime_label"]
    assert detail["thumb_url"] == f"/thumb/{image['id']}"


async def test_ac04_drawer_renders_real_thumbnail(auth_client):
    """AC-04：`/thumb/{id}` 返回 160px 真实 PNG 字节。"""
    http_client = await auth_client(LIN_EMAIL)

    nodes = await _walk_nodes(http_client)
    image = next(node for node in nodes if node["name"] == PNG_NAME)

    response = await http_client.get(f"/thumb/{image['id']}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/")
    assert response.content.startswith(b"\x89PNG"), "缩略图应是真实 PNG 字节"
    with Image.open(io.BytesIO(response.content)) as thumb:
        assert 0 < thumb.width <= 480
        assert 0 < thumb.height <= 480


async def test_ac04_thumbnail_is_private_to_owner(auth_client):
    """越权取他人私有图片的缩略图 → 404（不是 403，避免泄露存在性）。"""
    lin = await auth_client(LIN_EMAIL)
    nodes = await _walk_nodes(lin)
    image = next(node for node in nodes if node["name"] == PNG_NAME)

    other = await auth_client("chen.shu@team.dev")
    response = await other.get(f"/thumb/{image['id']}")

    assert response.status_code == 404


async def test_ac04_thumbnail_404_for_non_image(auth_client):
    """非图片节点 → 404，不返回空图。"""
    http_client = await auth_client(LIN_EMAIL)
    nodes = await _walk_nodes(http_client)
    markdown = next(node for node in nodes if node["name"] == "周会纪要.md")

    response = await http_client.get(f"/thumb/{markdown['id']}")

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# AC-06 共享空间（D4/M4）
# ---------------------------------------------------------------------------


async def test_ac06_two_core_share_links_copy(auth_client):
    """AC-06：两张核心链接卡的过期/权限文案与 PRD 一致。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/spaces/1"))
    links = {link["code"]: link for link in data["links"]}

    assert links["design-a7f3"]["expiry_text"] == "7 天后过期"
    assert "仅预览" in links["design-a7f3"]["mode_text"]
    assert links["hw-3k9d"]["expiry_text"] == "不限期"
    assert "仅可上传" in links["hw-3k9d"]["mode_text"]
    assert "文件属于空间本身" in data["ownership_note"]


# ---------------------------------------------------------------------------
# AC-07 后台总览（G1）
# ---------------------------------------------------------------------------


async def test_ac07_queues_and_risk_levels(auth_client):
    """AC-07：4 条队列（含剩余时长）+ 3 条风险事件且高/中/低齐全。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/admin/stats"))

    assert [queue["sla"] for queue in data["queues"]] == ["1h 12m", "2h 40m", "3h 05m", "5h 30m"]
    assert len(data["risks"]) == 3
    assert {risk["level"] for risk in data["risks"]} == {"high", "medium", "low"}
    assert {risk["level_label"] for risk in data["risks"]} == {"高", "中", "低"}
    assert any("批量注册" in risk["title"] for risk in data["risks"])
    assert data["health"]["sla_rate"]


# ---------------------------------------------------------------------------
# AC-08 用户与配额（G2）
# ---------------------------------------------------------------------------


async def test_ac08_quota_levels_and_filter(auth_client):
    """AC-08：王骁 100%（paused）、周野 95%、苏叙已禁用；chips 筛选生效。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/admin/users"))
    rows = {row["display_name"]: row for row in data["rows"]}

    assert rows["王骁"]["pct"] == 100 and rows["王骁"]["paused"] is True
    assert rows["周野"]["pct"] == 95
    assert rows["苏叙"]["disabled"] is True

    disabled = data_of(await admin.get("/api/admin/users", params={"filter": "disabled"}))
    assert [row["display_name"] for row in disabled["rows"]] == ["苏叙"]
    assert all(chip["count"] >= 0 for chip in disabled["chips"])


# ---------------------------------------------------------------------------
# AC-10 审计日志（G4）
# ---------------------------------------------------------------------------


async def test_ac10_audit_table_chain_and_retention(auth_client):
    """AC-10：审计表格 + 理由码 + 哈希链摘要 + 保留策略。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/audit"))

    assert data["rows"], "审计表格不能为空"
    assert any(row["reason_code"] == "IP.3" for row in data["rows"]), "逐字事件的理由码应可见"
    assert data["chain_total"] == 1284
    assert len(data["tail_hash"]) == 64
    assert "90 天" in data["retention_note"]
    assert "PRD" in data["sample_note"]


async def test_ac10_verify_chain_and_export_csv(auth_client):
    """AC-10：校验全链 `{ok,count,broken_seq}`；导出得到带 BOM 的 CSV 流。"""
    admin = await auth_client(ADMIN_EMAIL)

    verified = data_of(await admin.post("/api/admin/audit/verify"))
    assert verified["ok"] is True
    assert verified["count"] == 1284
    assert verified["broken_seq"] is None

    exported = await admin.get("/admin/audit/export.csv")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert "attachment" in exported.headers["content-disposition"]
    body = exported.content
    assert body.startswith(b"\xef\xbb\xbf"), "CSV 必须带 UTF-8 BOM，否则 Excel 中文乱码"
    header = body.decode("utf-8-sig").splitlines()[0]
    assert "序号" in header and "本行哈希" in header
    assert int(exported.headers["X-Export-Rows"]) > 0


# ---------------------------------------------------------------------------
# AC-02 / AC-13 身份隔离与容错
# ---------------------------------------------------------------------------


async def test_ac02_foreground_account_is_denied_admin_apis(auth_client):
    """AC-02：前台账号访问后台接口一律 403 JSON（不是 200、不是 302）。"""
    http_client = await auth_client(LIN_EMAIL)

    for path in (
        "/api/admin/stats",
        "/api/admin/users",
        "/api/review",
        "/api/audit",
        "/api/admin/users/1/detail",
    ):
        response = await http_client.get(path)
        assert response.status_code == 403, f"{path} 应 403，实际 {response.status_code}"
        assert response.json()["code"] == "FORBIDDEN"


async def test_ac13_no_endpoint_returns_500(auth_client):
    """AC-13：主要接口在正确身份下均不返回 5xx。"""
    lin = await auth_client(LIN_EMAIL)
    admin = await auth_client(ADMIN_EMAIL)

    targets = (
        (lin, "/api/bootstrap"),
        (lin, "/api/dashboard"),
        (lin, "/api/files"),
        (lin, "/api/files?trash=1"),
        (lin, "/api/notes"),
        (lin, "/api/notes/1"),
        (lin, "/api/spaces"),
        (lin, "/api/spaces/1"),
        (lin, "/api/search?q=周会"),
        (admin, "/api/admin/stats"),
        (admin, "/api/admin/users"),
        (admin, "/api/review"),
        (admin, "/api/review/1"),
        (admin, "/api/audit"),
    )
    for http_client, path in targets:
        response = await http_client.get(path)
        assert response.status_code < 500, f"{path} 返回 {response.status_code}"
        assert response.json()["code"] == "OK", f"{path} 返回 {response.json()}"
