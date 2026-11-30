"""备忘录标签域（R2 后端）：标签 CRUD + 真标签过滤 + `counts` 结构 + 笔记↔标签绑定。

种子事实（`seed.py` 的 `_seed_notes()`，全库 96 篇）：
- 笔记本：工作 44 / 读书 28 / 生活 24
- 标签：工作 44、生活 29（24 篇生活 + 5 篇读书）、读书 28、会议 14、设计 11、灵感 5
- 「设计」那 11 篇（工作笔记本里 index%4==0）**同时都带「工作」**，所以删「设计」
  时 `orphan_notes == 0`；删「工作」时 `orphan_notes == 22`（44 − 22 篇有第二标签）。

所有断言都在 `/api/*` 与临时库上（`dbsession` 只读查询），绝不触碰 `data/app.db`。
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models.note import Note, NoteTag, Tag
from conftest import LIN_EMAIL, MEMBER_EMAIL, data_of, err_of

pytestmark = pytest.mark.asyncio

TOTAL_NOTES = 96
TAG_COUNT = 6


async def _tags(http_client) -> dict[str, dict]:
    """`GET /api/tags` → `{名字: {id,name,count}}`（按名字索引，避免写死 id）。"""
    data = data_of(await http_client.get("/api/tags"))
    return {item["name"]: item for item in data["items"]}


async def _tag_rows(dbsession) -> int:
    """标签表行数（不含「其他」这种隐式槽位——它不该被落成真行）。"""
    return int(await dbsession.scalar(select(func.count()).select_from(Tag)) or 0)


async def _note_tag_rows(dbsession) -> int:
    """`note_tag` 关联行数（改名不该改变它，删标签该减少它）。"""
    return int(await dbsession.scalar(select(func.count()).select_from(NoteTag)) or 0)


async def _note_tags(http_client, note_id: int) -> list[str]:
    """单篇笔记的标签名（走详情接口，验证的是对外契约）。"""
    return data_of(await http_client.get(f"/api/notes/{note_id}"))["tags"]


# ---------------------------------------------------------------------------
# 1–3：标签列表与 counts 结构
# ---------------------------------------------------------------------------


async def test_tags_list_sorted_by_count(auth_client, client):
    """`GET /api/tags`：6 个标签，按 count 降序；未登录 401。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/tags"))

    assert data["total"] == TAG_COUNT
    assert [(item["name"], item["count"]) for item in data["items"]] == [
        ("工作", 44),
        ("生活", 29),
        ("读书", 28),
        ("会议", 14),
        ("设计", 11),
        ("灵感", 5),
    ]

    anonymous = await client.get("/api/tags")
    assert anonymous.status_code == 401
    assert err_of(anonymous)["code"] == "UNAUTHORIZED"


async def test_counts_field_matches_chips(auth_client):
    """`counts`：`all` / `untagged` / `tags[]` / `notebooks[]` 四件齐且数字对得上。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes"))

    counts = data["counts"]
    assert counts["all"] == TOTAL_NOTES
    assert counts["untagged"] == 0, "种子每篇都至少 1 个标签，「其他」不该凭空出现"
    assert [(item["name"], item["count"]) for item in counts["tags"]] == [
        ("工作", 44),
        ("生活", 29),
        ("读书", 28),
        ("会议", 14),
        ("设计", 11),
        ("灵感", 5),
    ]
    assert [(item["name"], item["count"]) for item in counts["notebooks"]] == [
        ("工作", 44),
        ("读书", 28),
        ("生活", 24),
    ]


async def test_counts_by_tag_semantics_frozen(auth_client):
    """护栏：`counts_by_tag` 仍是**笔记本**计数，`active_default_id` / 分页默认值不变。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes"))

    assert data["counts_by_tag"] == {"全部": 96, "工作": 44, "读书": 28, "生活": 24}
    assert data["active_default_id"] == 1, "无 ?note= 时应默认打开主角笔记"
    assert len(data["items"]) == 30, "默认 per_page=30（前端分页依赖它）"


# ---------------------------------------------------------------------------
# 4–7：真标签过滤 / 未知标签 / 其他视图
# ---------------------------------------------------------------------------


async def test_tag_filter_meeting_is_14(auth_client):
    """`?tag=会议` → 14 条，且每条都真的带「会议」（旧实现按 notebook 匹配会回 0 条）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes", params={"tag": "会议"}))

    assert len(data["items"]) == 14
    assert all("会议" in item["tags"] for item in data["items"])
    assert data["tag"] == "会议"


async def test_tag_filter_life_is_29_not_24(auth_client):
    """`?tag=生活` → 29 条（24 篇生活笔记本 + 5 篇带「生活」标签的读书笔记）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes", params={"tag": "生活"}))

    assert len(data["items"]) == 29, "标签口径应为 29；若回 24 说明走了 notebook 分支"
    assert all("生活" in item["tags"] for item in data["items"])


async def test_notebook_param_filters_by_notebook(auth_client):
    """`?notebook=工作` → 44 条（笔记本维度单独成参数，不再借道 `tag`）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes", params={"notebook": "工作"}))

    assert len(data["items"]) == 30, "44 条要分页，第一页仍是 30"
    assert data["notebook"] == "工作"


async def test_tag_filter_unknown_returns_empty(auth_client):
    """不存在的标签 → 200 + 空列表（不是 404：chips 点一下不能报错）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes", params={"tag": "不存在的标签"}))

    assert data["items"] == []
    assert data["counts"]["all"] == TOTAL_NOTES, "过滤不该影响总数"


async def test_untagged_view_empty_for_seed(auth_client):
    """种子里没有无标签笔记：`?untagged=1` → 0 条。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.get("/api/notes", params={"untagged": 1}))

    assert data["items"] == []
    assert data["untagged"] == 1
    assert data["counts"]["untagged"] == 0


# ---------------------------------------------------------------------------
# 8–10：新建笔记带标签 / 不带标签 / 笔记本默认值
# ---------------------------------------------------------------------------


async def test_create_note_with_new_tags_creates_rows(auth_client, dbsession):
    """`POST /api/notes {tags:[…]}`：新标签落 `tag` 行 + `note_tag` 关联 + 计数上涨。"""
    http_client = await auth_client(LIN_EMAIL)
    before = await _tag_rows(dbsession)

    created = data_of(
        await http_client.post(
            "/api/notes", json={"title": "评审复盘", "tags": ["会议", "新标签QA"]}
        )
    )

    assert created["tags"] == ["会议", "新标签QA"]
    assert created["notebook_id"] is None, "不传 notebook_id 就是 null（Q4）"
    assert await _tag_rows(dbsession) == before + 1, "新标签必须落 tag 行，否则外键会炸"
    assert await _note_tags(http_client, created["id"]) == ["会议", "新标签QA"]

    tags = await _tags(http_client)
    assert tags["新标签QA"]["count"] == 1
    assert data_of(await http_client.get("/api/notes"))["counts"]["all"] == TOTAL_NOTES + 1


async def test_create_note_without_tags_stays_untagged(auth_client, dbsession):
    """`POST /api/notes {title}`：不建标签行，笔记出现在「其他」视图。"""
    http_client = await auth_client(LIN_EMAIL)
    before = await _tag_rows(dbsession)

    created = data_of(await http_client.post("/api/notes", json={"title": "没有标签的随手记"}))

    assert created["tags"] == []
    assert await _tag_rows(dbsession) == before, "「其他」不是真标签，不许写 tag 行"

    untagged = data_of(await http_client.get("/api/notes", params={"untagged": 1}))
    assert [item["id"] for item in untagged["items"]] == [created["id"]]
    assert untagged["counts"]["untagged"] == 1


async def test_create_note_notebook_defaults_to_null(auth_client, dbsession):
    """新建笔记的 `notebook_id` 落库是 `NULL`（不再兜底第一个笔记本）。"""
    http_client = await auth_client(LIN_EMAIL)

    created = data_of(await http_client.post("/api/notes", json={"title": "不属于任何笔记本"}))

    notebook_id = await dbsession.scalar(select(Note.notebook_id).where(Note.id == created["id"]))
    assert notebook_id is None


# ---------------------------------------------------------------------------
# 11–13：新建标签（规范化 / 幂等 / 大小写去重 / 保留字与非法名）
# ---------------------------------------------------------------------------


async def test_create_tag_idempotent_and_normalized(auth_client):
    """`#会议 ` 规范化成「会议」并幂等命中已有标签（200 + created:false）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.post("/api/tags", json={"name": "#会议 "}))

    assert data["created"] is False
    assert data["tag"]["name"] == "会议"
    assert data["tag"]["id"] == (await _tags(http_client))["会议"]["id"]
    assert data["tag"]["count"] == 14


async def test_create_tag_dedupes_case_insensitively(auth_client):
    """`QA` 与 `qa` 必须是同一个标签（SQLite 的唯一约束是大小写敏感的）。"""
    http_client = await auth_client(LIN_EMAIL)

    first = data_of(await http_client.post("/api/tags", json={"name": "QA"}))
    second = data_of(await http_client.post("/api/tags", json={"name": "qa"}))

    assert first["created"] is True
    assert second["created"] is False
    assert second["tag"]["id"] == first["tag"]["id"]
    assert len((await _tags(http_client))) == TAG_COUNT + 1


async def test_create_tag_rejects_reserved_and_illegal(auth_client):
    """保留名 / 空名 / 超 32 字一律 422 `VALIDATION_ERROR`。"""
    http_client = await auth_client(LIN_EMAIL)

    for reserved in ("全部", "其他", "置顶", "回收站"):
        response = await http_client.post("/api/tags", json={"name": reserved})
        assert response.status_code == 422, f"{reserved} 不该被建成真标签"
        body = err_of(response)
        assert body["code"] == "VALIDATION_ERROR"
        assert "保留" in body["message"]

    for illegal, why in (("", "空名"), ("   ", "全空白"), ("标" * 33, "超 32 字")):
        response = await http_client.post("/api/tags", json={"name": illegal})
        assert response.status_code == 422, f"{why} 应被拒绝"


# ---------------------------------------------------------------------------
# 14–16：改名（连带笔记 / 冲突 409 / 改回自己）
# ---------------------------------------------------------------------------


async def test_rename_tag_moves_all_notes(auth_client, dbsession):
    """`PATCH 会议→例会`：14 篇跟着改名，`note_tag` 行数不变（只 UPDATE tag.name）。"""
    http_client = await auth_client(LIN_EMAIL)
    tag_id = (await _tags(http_client))["会议"]["id"]
    before_links = await _note_tag_rows(dbsession)

    data = data_of(await http_client.patch(f"/api/tags/{tag_id}", json={"name": "例会"}))

    assert data["renamed"] is True
    assert data["tag"]["name"] == "例会"
    assert data["tag"]["count"] == 14
    assert await _note_tag_rows(dbsession) == before_links, "改名不该动关联表"

    renamed = data_of(await http_client.get("/api/notes", params={"tag": "例会"}))
    old = data_of(await http_client.get("/api/notes", params={"tag": "会议"}))
    assert len(renamed["items"]) == 14
    assert old["items"] == []


async def test_rename_tag_conflict_409(auth_client):
    """改成已存在的名字 → 409 `CONFLICT`，且名字**没有被改掉**（不能先写后校验）。"""
    http_client = await auth_client(LIN_EMAIL)
    tag_id = (await _tags(http_client))["会议"]["id"]

    response = await http_client.patch(f"/api/tags/{tag_id}", json={"name": "设计"})

    assert response.status_code == 409
    body = err_of(response)
    assert body["code"] == "CONFLICT"
    assert "设计" in body["message"]
    assert (await _tags(http_client))["会议"]["count"] == 14, "冲突时名字必须保持原样"


async def test_rename_tag_to_self_is_noop(auth_client):
    """改成自己 → 200 + `renamed:false`（查重必须排除自己，否则必 409）。"""
    http_client = await auth_client(LIN_EMAIL)
    tag_id = (await _tags(http_client))["会议"]["id"]

    data = data_of(await http_client.patch(f"/api/tags/{tag_id}", json={"name": "会议"}))

    assert data["renamed"] is False
    assert data["tag"]["name"] == "会议"


# ---------------------------------------------------------------------------
# 17–18：删除标签（笔记不删 / 孤儿计数）
# ---------------------------------------------------------------------------


async def test_delete_tag_keeps_notes_reports_orphans(auth_client, dbsession):
    """`DELETE 设计`：11 篇受影响、0 篇变孤儿，笔记一条都不少。"""
    http_client = await auth_client(LIN_EMAIL)
    tag_id = (await _tags(http_client))["设计"]["id"]
    before_notes = int(await dbsession.scalar(select(func.count()).select_from(Note)) or 0)

    data = data_of(await http_client.delete(f"/api/tags/{tag_id}"))

    assert data["ok"] is True
    assert data["tag"]["name"] == "设计"
    assert data["affected_notes"] == 11
    assert data["orphan_notes"] == 0, "这 11 篇同时还带「工作」，不会落到「其他」"
    assert int(await dbsession.scalar(select(func.count()).select_from(Note)) or 0) == before_notes

    gone = data_of(await http_client.get("/api/notes", params={"tag": "设计"}))
    assert gone["items"] == []
    assert gone["counts"]["all"] == TOTAL_NOTES
    assert gone["counts"]["untagged"] == 0

    work_tag_id = (await _tags(http_client))["工作"]["id"]
    linked = int(
        await dbsession.scalar(
            select(func.count()).select_from(NoteTag).where(NoteTag.tag_id == work_tag_id)
        )
        or 0
    )
    assert linked == 44, "删「设计」不该影响「工作」的 44 篇"


async def test_delete_last_tag_makes_notes_untagged(auth_client):
    """`DELETE 工作`：22 篇失去唯一标签 → 落到「其他」；总数仍是 96。"""
    http_client = await auth_client(LIN_EMAIL)
    tag_id = (await _tags(http_client))["工作"]["id"]

    data = data_of(await http_client.delete(f"/api/tags/{tag_id}"))

    assert data["affected_notes"] == 44
    assert data["orphan_notes"] == 22, "44 篇里 22 篇还有第二标签（会议/设计），另 22 篇变孤儿"

    untagged = data_of(await http_client.get("/api/notes", params={"untagged": 1}))
    assert len(untagged["items"]) == 22
    assert untagged["counts"]["untagged"] == 22
    assert untagged["counts"]["all"] == TOTAL_NOTES


# ---------------------------------------------------------------------------
# 19–20：`PUT /api/notes/{id}` 的 tags 全量替换
# ---------------------------------------------------------------------------


async def test_put_note_tags_replaces_fully(auth_client):
    """`PUT {tags:["灵感"]}` 恰好只剩「灵感」；再 `PUT {tags:[]}` 清空 → 落入「其他」。"""
    http_client = await auth_client(LIN_EMAIL)

    replaced = data_of(await http_client.put("/api/notes/1", json={"tags": ["灵感"]}))
    assert replaced["tags"] == ["灵感"], "tags 是全量替换，不是追加"
    assert await _note_tags(http_client, 1) == ["灵感"]

    cleared = data_of(await http_client.put("/api/notes/1", json={"tags": []}))
    assert cleared["tags"] == []
    assert await _note_tags(http_client, 1) == []

    untagged = data_of(await http_client.get("/api/notes", params={"untagged": 1}))
    assert [item["id"] for item in untagged["items"]] == [1]


async def test_put_tags_only_body_is_accepted(auth_client):
    """只发 `tags` 的 `PUT` 必须 200（详情面板里点标签就是只发这一个字段）。"""
    http_client = await auth_client(LIN_EMAIL)

    data = data_of(await http_client.put("/api/notes/1", json={"tags": ["会议"]}))

    assert data["tags"] == ["会议"]
    assert data["word_count"] == 328, "只改标签不该动字数"
    # 标题与正文都没传 → 一个字都不该变（下面用详情再确认一遍）
    detail = data_of(await http_client.get("/api/notes/1"))
    assert detail["title"] == "周会纪要 · 10月16日"
    assert "#会议" in detail["meta_line"]


# ---------------------------------------------------------------------------
# 21：软删笔记不进任何计数（chips 数字必须等于点进去的条数）
# ---------------------------------------------------------------------------


async def test_soft_deleted_notes_excluded_from_all_tag_counts(auth_client, dbsession):
    """软删一篇带「灵感」的笔记 → 标签 count 减 1，且 `?tag=` 的条数与 count 相等。

    真库里 `note id=1` 早被软删且带着「工作」标签：若不排除 `deleted_at`，
    chips 会显示「工作 44」而点进去只有 43 条。这里把这个坑钉死——
    `list_tags` / `counts.tags` / `?tag=` 三处口径必须完全一致。
    """
    http_client = await auth_client(LIN_EMAIL)
    tag_name = "灵感"
    before = (await _tags(http_client))[tag_name]["count"]
    listed_before = data_of(await http_client.get("/api/notes", params={"tag": tag_name}))
    assert len(listed_before["items"]) == before, "删除前的基线：count 与列表条数已经相等"
    untagged_before = data_of(await http_client.get("/api/notes"))["counts"]["untagged"]

    # 挑第一篇，记下它当时带的全部标签（种子里「灵感」那 5 篇都还带别的标签）
    victim = listed_before["items"][0]["id"]
    victim_tags = await _note_tags(http_client, victim)
    assert tag_name in victim_tags
    assert (await http_client.delete(f"/api/notes/{victim}")).status_code == 200

    after_tags = await _tags(http_client)
    after_listed = data_of(await http_client.get("/api/notes", params={"tag": tag_name}))
    counts = data_of(await http_client.get("/api/notes"))["counts"]

    assert after_tags[tag_name]["count"] == before - 1, "软删的笔记必须从标签 count 里减掉"
    assert len(after_listed["items"]) == after_tags[tag_name]["count"], "chips 数字必须等于列表条数"
    assert [c for c in counts["tags"] if c["name"] == tag_name][0]["count"] == before - 1
    assert counts["all"] == TOTAL_NOTES - 1, "counts.all 也不该再算软删的笔记"
    # 它带着标签，所以既不算「有标签」也不算「其他」——两种口径都不该动
    assert counts["untagged"] == untagged_before
    for name in victim_tags:
        if name == tag_name:
            continue
        assert (await _tags(http_client))[name]["count"] == (
            [c for c in counts["tags"] if c["name"] == name][0]["count"]
        ), f"「{name}」的 count 与其他标签同口径"


async def test_soft_deleted_notes_excluded_from_delete_tag_math(auth_client):
    """软删的笔记不进 `affected_notes` / `orphan_notes`。

    先软删一篇「灵感」下的笔记，再删标签：受影响条数必须等于
    `?tag=灵感` 当前的条数（而不是历史绑定过的条数）。
    """
    http_client = await auth_client(LIN_EMAIL)
    before = (await _tags(http_client))["灵感"]["count"]

    listed = data_of(await http_client.get("/api/notes", params={"tag": "灵感"}))
    victim = listed["items"][0]["id"]
    assert (await http_client.delete(f"/api/notes/{victim}")).status_code == 200

    tag_id = (await _tags(http_client))["灵感"]["id"]
    data = data_of(await http_client.delete(f"/api/tags/{tag_id}"))

    assert data["affected_notes"] == before - 1, "软删的那篇不该被算进 affected_notes"
    assert data["orphan_notes"] <= data["affected_notes"]


# ---------------------------------------------------------------------------
# 22：越权
# ---------------------------------------------------------------------------


async def test_other_user_cannot_touch_tag(auth_client):
    """他人标签的 PATCH / DELETE 一律 404（不泄露他人标签存在性）。"""
    lin = await auth_client(LIN_EMAIL)
    tag_id = (await _tags(lin))["会议"]["id"]

    other = await auth_client(MEMBER_EMAIL)
    patch = await other.patch(f"/api/tags/{tag_id}", json={"name": "偷改"})
    delete = await other.delete(f"/api/tags/{tag_id}")

    assert patch.status_code == 404
    assert err_of(patch)["code"] == "NOT_FOUND"
    assert delete.status_code == 404
    assert err_of(delete)["code"] == "NOT_FOUND"

    assert (await _tags(lin))["会议"]["name"] == "会议", "他人改名不该生效"
