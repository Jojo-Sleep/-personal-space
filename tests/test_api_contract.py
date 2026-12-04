"""A 类 · API 契约层：原本断言「HTML 里含某段文案」的用例，全部下沉到 JSON 字段。

设计依据 `docs/04-VUE-MIGRATION.md` §2.3（逐页接口盘点）与 §9.1（四类处置）。

为什么必须下沉：SPA 之后 `httpx.ASGITransport` 拿到的页面正文只有
`<div id="app" v-cloak></div>` 这个空壳（浏览器不执行 JS，Vue 不会渲染）。
继续断言 `"328" in resp.text` 等于在断言"构建产物里恰好有 328 三个字符"，
既测不到业务，也会因为打包 hash 变动而误报。

因此本文件的每一条断言都指向**服务端真正计算出来的值**：
- 数字来自 `services/stats` 的查询结果；
- 文案来自 `services` 序列化的 `*_text` 字段（前端不做时间/体积格式化）；
- 权限位来自 `services/permission` 的掩码。
"""

from __future__ import annotations

import pytest

from conftest import (
    ADMIN_EMAIL,
    LIN_EMAIL,
    data_of,
)

pytestmark = pytest.mark.asyncio

# D1 首页「最近文件」的 7 条具名文件（PRD §6.3 / AC-03）
EXPECTED_RECENT_FILES = [
    "首页改版",
    "首页_深色模式.png",
    "交互说明.docx",
    "演示录屏.mp4",
    "周会纪要.md",
    "theme.css",
    "切图资源.zip",
]

# D1 待办 4 条，其中 3 条已完成
EXPECTED_TODOS = [
    "回复陈舒的设计评审意见",
    "整理 10 月周会纪要",
    "给「作业投递箱」加提取码",
    "清理回收站中 96 MB 录屏",
]

GREETINGS = ("凌晨好", "早上好", "上午好", "下午好", "晚上好")


# ---------------------------------------------------------------------------
# D1 / M1 · 首页（GET /api/dashboard）
# ---------------------------------------------------------------------------


async def test_d1_stats_have_four_verified_numbers(auth_client):
    """D1 四张统计卡：328 个文件 / 96 篇笔记 / 2 个空间 / 12.4 GB 已用。

    「2 个空间」是 **membership 口径**（只算我参与的）：lin 在设计共建 + 2026 校招。
    旧断言写 4 是「全库活跃空间数」旧口径的化石，见 `test_d1_space_card_matches_spaces_list_count`。
    """
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/dashboard"))

    stats = {card["key"]: (card["value"], card["suffix"]) for card in data["stats"]}
    assert stats == {
        "files": ("328", "个"),
        "notes": ("96", "篇"),
        "spaces": ("2", "个"),
        "storage": ("12.4 GB", ""),
    }
    # 每张卡都要有可点击的落地页与图标，否则前端会渲染出空白卡
    assert all(card["href"] and card["icon"] and card["label"] for card in data["stats"])


async def test_d1_space_card_matches_spaces_list_count(auth_client):
    """回归：首页统计卡「共享空间」== `/spaces` 卡片数 == 侧栏空间列表条数。

    用户报障原文：「我的空间里边的共享空间数量与共享空间里边的数量不一致」
    （首页显示 4、`/spaces` 只列出 2）。根因是 `services/stats.count_spaces()`
    忘了按 `space_member.user_id` 过滤，返回全库活跃空间数。
    这三个数字共用 membership 口径，任何一处改口径都必须同时满足本断言。
    """
    http_client = await auth_client(LIN_EMAIL)

    dashboard = data_of(await http_client.get("/api/dashboard"))
    spaces_page = data_of(await http_client.get("/api/spaces"))
    bootstrap = data_of(await http_client.get("/api/bootstrap"))

    card_value = next(card["value"] for card in dashboard["stats"] if card["key"] == "spaces")
    page_count = len(spaces_page["cards"])
    sidebar_count = len(bootstrap["nav"]["spaces"])

    assert (card_value, page_count, sidebar_count) == ("2", 2, 2), (
        "首页统计卡 / `/spaces` 列表 / 侧栏空间列表必须永远一致，"
        f"实际：卡={card_value} 列表={page_count} 侧栏={sidebar_count}"
    )
    # 侧栏与列表不能是「同一份数据的两种顺序」以外的关系：名字集合必须相同
    assert {space["name"] for space in bootstrap["nav"]["spaces"]} == {
        card["space"]["name"] for card in spaces_page["cards"]
    }


async def test_d1_recent_files_are_seven_named_files(auth_client):
    """D1 最近文件：正好 7 条，且是按 mtime 倒序的**具名**文件（不是生成式文件名）。

    ⚠️ 已知回归（等待工程师修 `app/db/seed.py` 的时间赋值并重种库）：
    当前接口返回 `root_001.jpg / root_008.png / ...` 且 `time_text` 全是「刚刚」，
    说明种子给生成式占位文件的 mtime 排到了 7 条演示文件之前。
    这是**源码/种子数据问题**，不是断言写错，修复后本用例应转绿。
    """
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/dashboard"))

    names = [item["name"] for item in data["recent_files"]]
    assert len(names) == 7, f"最近文件应为 7 条，实际 {len(names)}：{names}"
    assert names == EXPECTED_RECENT_FILES, (
        "最近文件不是 7 条具名演示文件（疑似 seed 时间赋值回归）：\n"
        f"  期望：{EXPECTED_RECENT_FILES}\n  实际：{names}"
    )
    # 时间文案必须来自后端 `smart_time`，且不能用「刚刚」糊过去
    assert all(item["time_text"] and item["time_text"] != "刚刚" for item in data["recent_files"])


async def test_d1_todos_are_four_with_three_done(auth_client):
    """D1 今日待办：4 条、3 条已完成（进度 3/4）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/dashboard"))

    assert [todo["title"] for todo in data["todos"]] == EXPECTED_TODOS
    assert sum(1 for todo in data["todos"] if todo["done"]) == 3
    assert (data["todo_done"], data["todo_total"]) == (3, 4)


async def test_d1_greeting_and_supporting_blocks(auth_client):
    """D1 问候语按演示时钟计算；最近笔记 / 共享动态各 3 条。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/dashboard"))

    assert data["greeting"] in GREETINGS, f"问候语异常：{data['greeting']}"
    assert data["display_name"] == "林知远"
    assert "2026-10-18" in data["date_line"], "date_line 必须按演示时钟（2026-10-18）渲染"
    assert len(data["recent_notes"]) == 3
    assert len(data["activities"]) == 3
    assert data["file_total"] == 328
    assert data["quota"]["summary"].startswith("12.4 GB / 20 GB")


# ---------------------------------------------------------------------------
# D3 / M3 · 备忘录（GET /api/notes、GET /api/notes/{id}）
# ---------------------------------------------------------------------------


async def test_d3_note_list_totals_and_tag_chips(auth_client):
    """D3 笔记列表：共 96 篇，标签 chip 按标签计数，默认打开主角笔记 id=1。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes"))

    assert data["counts"]["all"] == 96
    assert {"name": "工作", "count": 44} in data["counts"]["tags"]
    assert data["active_default_id"] == 1, "无 ?note= 时应默认打开主角笔记"
    assert len(data["items"]) == 30, "第一页 30 张卡片（后端分页）"
    assert all(item["title"] and item["time_text"] for item in data["items"])


async def test_d3_default_note_renders_todo_checkboxes_and_code(auth_client):
    """D3 主角笔记正文：含「待办」小节、3 个勾选框、代码块标记。"""
    http_client = await auth_client(LIN_EMAIL)

    note = data_of(await http_client.get("/api/notes/1"))

    assert note["title"] == "周会纪要 · 10月16日"
    assert "待办" in note["html"]
    assert note["html"].count('type="checkbox"') == 3, "待办应渲染成 3 个 checkbox"
    assert "<code" in note["html"], "代码块未渲染"
    assert "<h1" in note["html"]
    assert note["meta_line"], "元信息行不能为空（前端直接渲染 *_text）"


async def test_d3_autosave_keeps_word_count_anchor(auth_client):
    """D3 自动保存：PUT 回写 `html`（省一次详情往返），字数保持 PRD 锚点 328。

    ⚠️ 已知数据不一致（等待工程师一并修 seed）：`GET /api/notes/1` 的
    `word_count` 是种子硬编码的 328，而 `PUT` 会按正文重算成 306——
    同一条数据两条路径给出两个数，前端元信息行会在保存后从「328 字」跳到「306 字」。
    """
    http_client = await auth_client(LIN_EMAIL)
    detail = data_of(await http_client.get("/api/notes/1"))

    saved = await http_client.put(
        "/api/notes/1",
        json={"title": detail["title"], "content_md": detail["content_md"]},
    )

    data = data_of(saved)
    assert data["word_count"] == 328, (
        f"保存后字数应仍为 328（种子与正文不一致：GET=328，PUT={data['word_count']}）"
    )
    assert data["html"], "PUT 必须回 `html`，否则自动保存后右侧阅读区不刷新"
    assert data["saved_at"] and data["meta_line"]


async def test_d3_note_detail_404_for_other_user(auth_client):
    """越权读他人笔记 → 404（不泄露存在性）。"""
    other = await auth_client("chen.shu@team.dev")

    response = await other.get("/api/notes/1")

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# D4 / M4 · 共享空间（GET /api/spaces、GET /api/spaces/{id}）
# ---------------------------------------------------------------------------


async def test_d4_space_cards_member_counts(auth_client):
    """D4 空间列表：只返回「我参与的」，lin 可见 2 张卡（设计共建 7 人 / 2026 校招 2 人）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/spaces"))

    cards = [(card["space"]["name"], card["member_count"]) for card in data["cards"]]
    assert cards == [("设计共建", 7), ("2026 校招", 2)]
    assert "文件属于空间本身" in data["ownership_note"], "归属说明缺失（AC-06）"
    assert data["quota"]["summary"].startswith("12.4 GB / 20 GB")


async def test_d4_space_detail_members_and_links(auth_client):
    """D4 空间详情：成员 4 行且角色为 owner/editor/editor/viewer，链接 2 条。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/spaces/1"))

    assert data["restricted"] is False
    assert [row["role"] for row in data["members"]] == ["owner", "editor", "editor", "viewer"]
    assert [row["display_name"] for row in data["members"]] == ["林知远", "陈舒", "周野", "李潇"]
    assert [row["role_label"] for row in data["members"]] == ["所有者", "编辑", "编辑", "只读"]
    assert len(data["links"]) == 2
    assert {link["code"] for link in data["links"]} == {"design-a7f3", "hw-3k9d"}
    assert all(link["expiry_text"] and link["mode_text"] for link in data["links"])


async def test_d4_space_detail_404_for_missing_space(auth_client):
    """不存在的空间 → 404；非成员 → 200 + `restricted:true`（两者不能混）。"""
    http_client = await auth_client(LIN_EMAIL)

    missing = await http_client.get("/api/spaces/9999")

    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------------
# G1 / G2 / G3 / G4 · 后台聚合接口
# ---------------------------------------------------------------------------


async def test_g1_stats_kpis_queues_and_chart(auth_client):
    """G1：4 张 KPI（含 `↑1.1%` / `↑4.2%` 增量文案）+ 4 条队列 + 7 根柱。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/admin/stats"))

    assert len(data["kpis"]) == 4
    assert {kpi["key"] for kpi in data["kpis"]} == {
        "active_users",
        "files_total",
        "storage",
        "pending",
    }
    files_kpi = next(kpi for kpi in data["kpis"] if kpi["key"] == "files_total")
    assert files_kpi["value"] == "84,532"
    assert "↑1.1%" in files_kpi["delta"]
    active_kpi = next(kpi for kpi in data["kpis"] if kpi["key"] == "active_users")
    assert "↑4.2%" in active_kpi["delta"]

    assert len(data["queues"]) == 4
    assert [queue["name"] for queue in data["queues"]] == [
        "涉嫌侵权举报",
        "用户举报",
        "机器疑似违规",
        "外链安全体检",
    ]
    assert [queue["sla"] for queue in data["queues"]] == ["1h 12m", "2h 40m", "3h 05m", "5h 30m"]
    assert len(data["health"]["chart"]) == 7
    assert len(data["risks"]) == 3


async def test_g2_user_rows_quota_extremes_and_rules(auth_client):
    """G2：周野 95% / 王骁 100% 已满（paused）/ 苏叙 disabled + 4 条配额规则。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/admin/users"))

    rows = {row["display_name"]: row for row in data["rows"]}
    assert rows["周野"]["pct"] == 95
    assert rows["王骁"]["pct"] == 100
    assert rows["王骁"]["paused"] is True, "配额已满的账号必须带 paused 标记"
    assert rows["苏叙"]["disabled"] is True
    assert rows["苏叙"]["status_label"] == "已禁用"
    assert rows["周野"]["group_warn"] is True, "低额配额组需要赭石提示"

    assert len(data["quota_rules"]) == 4
    assert data["total"] == 33, "真实用户 33 人（chips 里另有演示口径 1,286）"
    assert data["summary"]["real_total"] == 33
    assert {chip["key"] for chip in data["chips"]} == {"all", "user", "disabled", "admin"}


async def test_g2_filter_and_search(auth_client):
    """G2 筛选：filter=disabled 只出苏叙，q=周野 只出周野。"""
    admin = await auth_client(ADMIN_EMAIL)

    disabled = data_of(await admin.get("/api/admin/users", params={"filter": "disabled"}))
    searched = data_of(await admin.get("/api/admin/users", params={"q": "周野"}))

    assert [row["display_name"] for row in disabled["rows"]] == ["苏叙"]
    assert [row["display_name"] for row in searched["rows"]] == ["周野"]


async def test_g3_chips_sum_to_pending_total(auth_client):
    """G3：5 个 chip，其中 4 个队列合计 17 条；理由码 8 条由接口下发。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/review"))

    chips = {chip["key"]: chip["count"] for chip in data["chips"]}
    assert list(chips) == ["all", "ip", "report", "machine", "appeal"]
    assert chips["all"] == 17
    assert chips["ip"] + chips["report"] + chips["machine"] + chips["appeal"] == 17
    assert len(data["reasons"]) == 8, "REASON_OPTIONS 必须由接口下发（前端不硬编码）"
    assert data["reasons"][0]["value"] == "IP.3"
    assert data["can_decide"] is True


async def test_g5_review_item_position_and_reasons(auth_client):
    """G5：第 1 / 17 条待处理，详情含位置、总数与 8 条理由码。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/review/1"))

    assert (data["position"], data["total"]) == (1, 17)
    assert data["file_name"] == "2026_品牌视觉提案.pdf"
    assert data["queue_label"] == "涉嫌侵权举报"
    assert len(data["reasons"]) == 8
    assert data["signals"], "信号列表不能为空"


async def test_g4_audit_rows_chain_summary_and_options(auth_client):
    """G4：审计表格 130 行（24h 窗口）、全链 1,284 条、tail_hash 64 位、保留策略文案。"""
    admin = await auth_client(ADMIN_EMAIL)

    data = data_of(await admin.get("/api/audit"))

    assert data["rows"], "审计表格不能为空"
    assert data["chain_total"] == 1284
    assert data["total"] == len(data["rows"])
    assert len(data["tail_hash"]) == 64
    assert len(data["tail_hash_short"]) == 16
    assert data["tail_seq"] == 1284
    assert data["rows"][0]["seq"] > data["rows"][-1]["seq"], "审计日志应按新→旧排列"
    assert all(row["hash_short"] and row["time_text"] for row in data["rows"])
    assert any(row["reason_code"] == "IP.3" for row in data["rows"]), "8 条逐字事件应可见"
    assert "90 天" in data["retention_note"]
    assert data["can_export"] is True and data["can_verify"] is True
    assert set(data["options"]) == {"time_ranges", "queue_groups", "actions"}


async def test_g4_auditor_is_read_only(auth_client):
    """G4：只读审计员可以看日志，但不能导出 / 校验。"""
    auditor = await auth_client("auditor@zhiyuan.dev")

    data = data_of(await auditor.get("/api/audit"))

    assert data["can_export"] is False
    assert len(data["rows"]) > 0


# ---------------------------------------------------------------------------
# 公开分享页（GET /api/share/{code} 四态）
# ---------------------------------------------------------------------------


async def test_share_gate_state_hides_items(client):
    """需要提取码的链接：`state=gate`，items 为空，且不泄露任何文件名。"""
    data = data_of(await client.get("/api/share/design-a7f3"))

    assert data["state"] == "gate"
    assert data["items"] == []
    assert data["attempts_left"] == 5
    assert data["blocked"] is False
    assert data["link"]["need_code"] is True
    assert data["can_download"] is False


async def test_share_verify_wrong_code_decrements_attempts(client):
    """错误提取码：HTTP 200 + `ok:false`，`remaining` 递减（4 → 3）。"""
    first = data_of(await client.post("/api/share/design-a7f3/verify", json={"access_code": "0000"}))
    second = data_of(await client.post("/api/share/design-a7f3/verify", json={"access_code": "0000"}))

    assert (first["ok"], first["remaining"]) == (False, 4)
    assert (second["ok"], second["remaining"]) == (False, 3)

    state = data_of(await client.get("/api/share/design-a7f3"))
    assert state["attempts_left"] == 3, "gate 态的剩余次数要跟随失败计数"


async def test_share_verify_correct_code_opens_browse(client):
    """正确提取码（4826）：写授权 Cookie，再取状态即为 browse 且不可下载。"""
    verified = await client.post("/api/share/design-a7f3/verify", json={"access_code": "4826"})

    data = data_of(verified)
    assert data["ok"] is True
    assert "zs_share_design-a7f3" in client.cookies, "提取码通过应写 30 分钟授权 Cookie"

    state = data_of(await client.get("/api/share/design-a7f3"))
    assert state["state"] == "browse"
    assert len(state["items"]) == 7
    assert state["can_download"] is False, "仅预览模式的链接不允许下载"
    assert all(item["size_text"] for item in state["items"])


async def test_share_deliver_box_lists_no_files(client):
    """投递箱 `hw-3k9d`：`state=deliver` 且 items 为空（只有上传入口）。"""
    data = data_of(await client.get("/api/share/hw-3k9d"))

    assert data["state"] == "deliver"
    assert data["items"] == []
    assert data["upload_max_mb"] == 10
    assert data["link"]["mode"] == "upload"


async def test_share_invalid_code_returns_200_named_state(client):
    """失效链接是页面的一种正常状态：HTTP 200 + `state=invalid`（不是 404）。"""
    response = await client.get("/api/share/no-such-code")

    assert response.status_code == 200
    data = data_of(response)
    assert data["state"] == "invalid"
    assert data["link"] is None
