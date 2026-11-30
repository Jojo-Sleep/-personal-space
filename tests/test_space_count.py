"""回归：共享空间计数「三处同源」——首页统计卡 / `/spaces` 列表 / 侧栏空间列表。

用户报障原文：「我的空间里边的共享空间数量与共享空间里边的数量不一致」
（lin 账号首页统计卡显示 4，`/spaces` 页头只写 2）。

根因（`app/services/stats.py` 改前）::

    select count(*) from space where status = 'active'

`user_id` 形参从未被引用，于是返回**全库**活跃空间数（种子 4 个），
而不是「我参与的」（lin = 设计共建 + 2026 校招 = 2）。

本文件与 `test_api_contract.py::test_d1_space_card_matches_spaces_list_count` 的分工：
- 那条用 `== ("2", 2, 2)` 钉住**演示锚点**，种子一变就要跟着改；
- 本文件断言的是**关系**：三处恒等于「我参与的活跃空间数」，且同一份口径要能
  承受不同账号、不同量级、以及运行期的成员进出。种子增删空间时本文件应保持绿。

为了让「相等」不是三处一起错（自证），每个用例都拿两个**独立代码路径**当参照：
1. `services.stats.spaces_of_user()` —— SQL SELECT 连 `space_member`（列表/侧栏的口径）；
2. `GET /api/spaces/{id}` 的 `restricted` 标记 —— `services.permission.space_member`
   的单条查询，与上面两条 SQL 完全不同的一条路径；
另外用 `space` 表的全库活跃空间数做**反向保护**：首页卡的数字不许退化成它。

数据隔离：本项目 `conftest.py` 为每个用例复制一份临时种子库（`PS_DB_URL` 指向 tmp），
因此本文件里的「新建空间 / 加成员 / 移出成员」全部落在临时副本上，
`data/app.db` 不会被写入（用例结束临时库随 tmp 目录销毁）。
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models.space import SPACE_STATUS_ACTIVE, Space, SpaceMember
from app.models.user import User
from app.services import stats
from conftest import ADMIN_EMAIL, LIN_EMAIL, MEMBER_EMAIL, data_of

pytestmark = pytest.mark.asyncio

# 种子锚点：只用于「量级必须不同」的证明，不用于唯一断言
SEED_ANCHORS = (
    (LIN_EMAIL, 2, "林知远：设计共建 + 2026 校招"),
    (MEMBER_EMAIL, 3, "陈舒：设计共建 + 作业投递箱 + 读书会"),
    (ADMIN_EMAIL, 0, "齐活林：不在任何共享空间里"),
)

CARD_KEY = "spaces"


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _to_int(value: str) -> int:
    """统计卡的值是 `fmt_num` 出的千分位字符串（`2` / `1,234`）。"""
    return int(str(value).replace(",", ""))


async def _api_counts(http_client) -> dict:
    """一次取齐三处来源（首页卡 / `/spaces` 列表 / 侧栏），外加两处名字清单。"""
    dashboard = data_of(await http_client.get("/api/dashboard"))
    spaces_page = data_of(await http_client.get("/api/spaces"))
    bootstrap = data_of(await http_client.get("/api/bootstrap"))

    card = next(item for item in dashboard["stats"] if item["key"] == CARD_KEY)
    return {
        "card": _to_int(card["value"]),
        "suffix": card["suffix"],
        "href": card["href"],
        "list": len(spaces_page["cards"]),
        "sidebar": len(bootstrap["nav"]["spaces"]),
        "list_names": [item["space"]["name"] for item in spaces_page["cards"]],
        "sidebar_names": [item["name"] for item in bootstrap["nav"]["spaces"]],
    }


async def _fresh_session(dbsession):
    """结束当前读事务，保证读到 API 刚提交的行（SQLite 默认快照隔离会读到旧值）。"""
    await dbsession.rollback()
    return dbsession


async def _user_id(dbsession, email: str) -> int:
    await _fresh_session(dbsession)
    result = await dbsession.execute(select(User.id).where(User.email == email))
    return int(result.scalar_one())


async def _active_space_ids(dbsession) -> list[int]:
    """全库活跃空间 id（反向保护 & 详情交叉验证都要用）。"""
    await _fresh_session(dbsession)
    result = await dbsession.execute(
        select(Space.id).where(Space.status == SPACE_STATUS_ACTIVE).order_by(Space.id)
    )
    return [int(row) for row in result.scalars().all()]


async def _library_wide_count(dbsession) -> int:
    """全库活跃空间数——**旧口径**下的错误答案，用来做反向保护。"""
    await _fresh_session(dbsession)
    result = await dbsession.execute(
        select(func.count()).select_from(Space).where(Space.status == SPACE_STATUS_ACTIVE)
    )
    return int(result.scalar_one() or 0)


async def _member_count_via_detail(http_client, space_ids: list[int]) -> int:
    """第二参照源：逐个数详情页，用 `restricted` 反推我参与了几个。

    走的是 `services.permission.space_member`（单条 `space_member` 查询），
    与统计卡 / 列表用的两条聚合 SQL 完全不是同一条路径。
    """
    joined = 0
    for space_id in space_ids:
        detail = data_of(await http_client.get(f"/api/spaces/{space_id}"))
        if detail["restricted"] is False:
            joined += 1
    return joined


async def _delete_member_row(dbsession, space_id: int, user_id: int) -> None:
    """把成员关系直接删掉（`permission.remove_member()` 不允许移除 owner，
    这里要模拟的正是「唯一成员被移出」，所以走数据库）。空间本身保持 active。"""
    await _fresh_session(dbsession)
    await dbsession.execute(
        SpaceMember.__table__.delete().where(
            SpaceMember.space_id == space_id, SpaceMember.user_id == user_id
        )
    )
    await dbsession.commit()


def _assert_three_sources_equal(counts: dict) -> None:
    """三处（以及两处名字清单）必须彼此一致，失败时把三个数一起打出来。"""
    assert counts["card"] == counts["list"] == counts["sidebar"], (
        "首页统计卡 / `/spaces` 列表 / 侧栏空间列表必须永远一致，"
        f"实际：卡={counts['card']} 列表={counts['list']} 侧栏={counts['sidebar']}"
    )
    assert counts["suffix"] == "个", f"统计卡后缀应为「个」，实际 {counts['suffix']!r}"
    assert counts["href"] == "/spaces", f"统计卡落地页应为 /spaces，实际 {counts['href']!r}"
    assert sorted(counts["list_names"]) == sorted(counts["sidebar_names"]), (
        "列表与侧栏不能只是「数量恰好相同」，名字集合也必须一致："
        f"列表={counts['list_names']} 侧栏={counts['sidebar_names']}"
    )
    assert len(counts["list_names"]) == counts["list"], "列表名字数与卡片数不一致（重复卡片？）"


# ---------------------------------------------------------------------------
# 1. 三处同源：不同账号 × 不同量级
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("email, anchor, note", SEED_ANCHORS, ids=[row[2] for row in SEED_ANCHORS])
async def test_three_sources_agree_for_account(auth_client, dbsession, email, anchor, note):
    """账号 → 卡 / 列表 / 侧栏 / 详情反推 / 服务层，五个数字必须全部相等。

    三个账号的锚点分别是 2 / 3 / 0：数量级不同，才排得掉「三处恰好同值」的巧合。
    """
    http_client = await auth_client(email)
    user_id = await _user_id(dbsession, email)
    space_ids = await _active_space_ids(dbsession)

    counts = await _api_counts(http_client)
    via_detail = await _member_count_via_detail(http_client, space_ids)

    # 服务层两条口径（改前只有 count_spaces 是错的，spaces_of_user 一直是对的）
    await _fresh_session(dbsession)
    counted = await stats.count_spaces(dbsession, user_id)
    listed = [space.id for space in await stats.spaces_of_user(dbsession, user_id)]

    _assert_three_sources_equal(counts)
    assert counts["card"] == via_detail, (
        f"{email}：统计卡={counts['card']} 但按详情页 restricted 反推是 {via_detail} 个"
    )
    assert counts["list"] == len(listed), (
        f"{email}：列表 {counts['list']} 张卡 ≠ spaces_of_user 返回 {len(listed)} 行"
    )
    assert counted == len(listed), (
        f"{email}：count_spaces={counted} ≠ len(spaces_of_user)={len(listed)}——两条口径已漂移"
    )
    assert len(set(listed)) == len(listed), f"{email}：spaces_of_user 出现重复空间 {listed}"
    assert counts["card"] == anchor, (
        f"{email}（{note}）的「我参与的空间数」应为 {anchor}，实际 {counts['card']}"
    )


async def test_counts_differ_across_accounts(auth_client, dbsession):
    """三个账号的计数必须两两不同：{2, 3, 0}。

    这条专门防「全库同一个数」的假绿——如果 `count_spaces` 又忘了按 user_id 过滤，
    三个账号会一起变成 4，三处「彼此相等」仍然成立，但这里的集合会退化成一个元素。
    """
    measured: dict[str, int] = {}
    for email, _anchor, _note in SEED_ANCHORS:
        http_client = await auth_client(email)
        measured[email] = (await _api_counts(http_client))["card"]

    values = list(measured.values())
    assert len(set(values)) == len(values), f"不同账号看到的共享空间数竟然相同：{measured}"
    assert set(values) == {0, 2, 3}, f"实测集合应为 {{0, 2, 3}}，实际 {measured}"
    assert await _library_wide_count(dbsession) == 4, "种子应有 4 个活跃空间（旧口径的错误答案）"


# ---------------------------------------------------------------------------
# 2. 反向保护：不许退回「全库数」，也不许漏掉影子成员
# ---------------------------------------------------------------------------


async def test_space_card_never_falls_back_to_library_wide_count(auth_client, dbsession):
    """首页卡 / 列表 / 侧栏都不得等于全库活跃空间数（4）。

    lin 只参与 2 个空间，其余 2 个（作业投递箱 / 读书会）他是外人——旧口径的 4 就是
    把别人的空间也算进来了，这条断言直接钉住「不许倒退」。
    """
    library_wide = await _library_wide_count(dbsession)
    assert library_wide == 4, f"种子活跃空间数应为 4，实际 {library_wide}"

    lin = await auth_client(LIN_EMAIL)
    counts = await _api_counts(lin)
    _assert_three_sources_equal(counts)
    assert counts["card"] != library_wide and counts["card"] < library_wide, (
        f"首页统计卡 {counts['card']} 退化成了全库活跃空间数 {library_wide}"
    )
    assert counts["card"] == 2
    assert "作业投递箱" not in counts["list_names"], (
        f"lin 不是「作业投递箱」的成员，列表里不该出现：{counts['list_names']}"
    )
    assert "读书会" not in counts["sidebar_names"], (
        f"lin 不是「读书会」的成员，侧栏里不该出现：{counts['sidebar_names']}"
    )


# ---------------------------------------------------------------------------
# 3. 动态行为：数字必须跟着 `space_member` 走（不是缓存、不是 space 表）
# ---------------------------------------------------------------------------


async def test_new_space_moves_all_three_together(auth_client, dbsession):
    """新建空间 → 三处同时 0 → 1。

    admin 不属于任何种子空间，量级最干净：任何非零都只能来自这次新建。
    """
    admin = await auth_client(ADMIN_EMAIL)
    before = await _api_counts(admin)
    _assert_three_sources_equal(before)
    assert before["card"] == 0, f"新建前 admin 不应属于任何空间，实际 {before['card']}"

    created = data_of(
        await admin.post("/api/spaces", json={"name": "QA 计数一致性临时空间", "quota_gb": 1})
    )
    space_id = int(created["space_id"])
    detail = data_of(await admin.get(f"/api/spaces/{space_id}"))
    assert detail["restricted"] is False, "新建者应直接成为成员（详情页不该是受限视图）"

    after = await _api_counts(admin)
    _assert_three_sources_equal(after)
    assert (after["card"], after["list"], after["sidebar"]) == (1, 1, 1), (
        f"新建空间后三处应同时 +1，实际 卡={after['card']} 列表={after['list']} "
        f"侧栏={after['sidebar']}"
    )
    assert "QA 计数一致性临时空间" in after["list_names"]
    assert "QA 计数一致性临时空间" in after["sidebar_names"]

    # 别的账号不该被顺带 +1（新建者才成为 owner，membership 只多一行）
    lin = await auth_client(LIN_EMAIL)
    assert (await _api_counts(lin))["card"] == 2, "新建空间只应影响创建者自己的计数"


async def test_removing_member_row_moves_all_three_back(auth_client, dbsession):
    """把唯一成员移出（空间仍 active）→ 三处同时回到 0。

    这条是「数字真的绑在成员关系上」的判别性实验：空间行还在、状态还是 active，
    唯一变化的只有 `space_member` 那一行；三处数字必须跟着归零。
    """
    admin = await auth_client(ADMIN_EMAIL)
    admin_id = await _user_id(dbsession, ADMIN_EMAIL)

    created = data_of(
        await admin.post("/api/spaces", json={"name": "QA 移出成员临时空间", "quota_gb": 1})
    )
    space_id = int(created["space_id"])
    assert (await _api_counts(admin))["card"] == 1

    await _delete_member_row(dbsession, space_id, admin_id)

    # 空间本身没有被删：仍在 space 表、仍是 active（所以"少一个"只能来自成员关系）
    assert space_id in await _active_space_ids(dbsession), "临时空间不该被删掉"

    reverted = await _api_counts(admin)
    _assert_three_sources_equal(reverted)
    assert (reverted["card"], reverted["list"], reverted["sidebar"]) == (0, 0, 0), (
        "成员被移出后三处应同时回到 0，实际 卡={} 列表={} 侧栏={}".format(
            reverted["card"], reverted["list"], reverted["sidebar"]
        )
    )


async def test_membership_join_and_leave_via_api(auth_client, dbsession):
    """全 API 链路：lin 被邀请加入 → 三方 2→3；被移出 → 三方 3→2。

    刻意不碰数据库：证明前端读的三个接口在**同一次会话里**对成员变化即时生效，
    不存在「首页数字被缓存住」的问题（`overview()` 每次都现算）。
    """
    admin = await auth_client(ADMIN_EMAIL)
    lin = await auth_client(LIN_EMAIL)
    lin_id = await _user_id(dbsession, LIN_EMAIL)

    before = await _api_counts(lin)
    _assert_three_sources_equal(before)
    baseline = before["card"]

    created = data_of(
        await admin.post("/api/spaces", json={"name": "QA 邀请临时空间", "quota_gb": 1})
    )
    space_id = int(created["space_id"])
    invite = data_of(
        await admin.post(f"/api/spaces/{space_id}/invites", json={"role": "viewer"})
    )["invite"]["code"]

    joined = data_of(await lin.post(f"/api/join/{invite}"))
    assert joined["joined"] is True, f"加入失败：{joined}"
    assert joined["space_id"] == space_id

    after_join = await _api_counts(lin)
    _assert_three_sources_equal(after_join)
    assert (after_join["card"], after_join["list"], after_join["sidebar"]) == (
        baseline + 1,
        baseline + 1,
        baseline + 1,
    ), (
        f"加入后三处应同时 {baseline}+1，实际 卡={after_join['card']} "
        f"列表={after_join['list']} 侧栏={after_join['sidebar']}"
    )
    assert "QA 邀请临时空间" in after_join["list_names"]
    assert "QA 邀请临时空间" in after_join["sidebar_names"]

    removed = data_of(await admin.delete(f"/api/spaces/{space_id}/members/{lin_id}"))
    assert removed["ok"] is True

    after_leave = await _api_counts(lin)
    _assert_three_sources_equal(after_leave)
    assert (after_leave["card"], after_leave["list"], after_leave["sidebar"]) == (
        baseline,
        baseline,
        baseline,
    ), (
        f"移出后三处应同时回到 {baseline}，实际 卡={after_leave['card']} "
        f"列表={after_leave['list']} 侧栏={after_leave['sidebar']}"
    )


# ---------------------------------------------------------------------------
# 4. 全库横扫：两条服务层口径对每个账号都必须一致
# ---------------------------------------------------------------------------


async def test_count_spaces_equals_spaces_of_user_for_every_account(dbsession):
    """对种子里的**每一个**账号，`count_spaces` 都等于 `len(spaces_of_user)`。

    只抽查 2~3 个账号可能漏掉「某个角色 / 某种成员组合」下的漂移（例如影子成员、
    owner、viewer）；这里把全表扫一遍，并要求样本里同时存在 0 个和 ≥2 个空间的账号，
    否则这条横扫本身就是空断言。
    """
    await _fresh_session(dbsession)
    result = await dbsession.execute(select(User.id, User.email).order_by(User.id))
    users = [(int(row[0]), row[1]) for row in result.all()]
    assert len(users) >= 12, f"种子账号数异常：{len(users)}"

    measured: list[tuple[str, int, int]] = []
    for user_id, email in users:
        counted = await stats.count_spaces(dbsession, user_id)
        listed = await stats.spaces_of_user(dbsession, user_id)
        assert counted == len(listed), (
            f"{email}：count_spaces={counted} 与 len(spaces_of_user)={len(listed)} 不一致"
        )
        assert len({space.id for space in listed}) == len(listed), (
            f"{email}：spaces_of_user 返回了重复空间（缺 DISTINCT / 连表放大了行数）"
        )
        measured.append((email, counted, len(listed)))

    values = {counted for _email, counted, _listed in measured}
    assert 0 in values, "横扫样本里没有「一个空间都没有」的账号，断言不够判别"
    assert max(values) >= 2, f"横扫样本里最大只有 {max(values)} 个空间，量级不足：{measured}"
