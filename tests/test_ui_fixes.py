"""R1~R9 交互修正的回归用例（QA 独立新增，2026-11-15）。

分层原则
--------
- **接口层**（chips 数字、删标签不删笔记、公开页不泄露提取码）用 `conftest` 的
  `auth_client` 夹具跑 `httpx.ASGITransport`，每个用例一份临时种子库，秒级完成；
- **DOM 层**（点行只选中 / 点文件名才打开、右键文案、R1 建空间跳转）必须真的渲染，
  所以复用 `tests/test_responsive_cdp.py` 的 `live_site`（真 uvicorn + 静态站点反代）
  与 `cdp_browser`（headless Edge）夹具。pytest 9 按**模块属性名**注册导入来的夹具，
  因此这里统一用「别名导入 + 同名夹具转接」的写法。

所有用例**都不依赖 `data/app.db`**：夹具用 `PS_DB_URL` 把库与存储指到临时目录，
建空间 / 建标签 / 删标签这些写操作只落在临时库里。
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from conftest import LIN_EMAIL, data_of
from test_responsive_cdp import (  # noqa: F401 - 工具函数与夹具（夹具由下方转接）
    EDITABLE_TEXT_FILE,
    _open_page,
    _wait_until,
    cdp_browser as _cdp_browser_fixture,
    live_site as _live_site_fixture,
)


@pytest.fixture(scope="module", name="live_site")
def live_site_fixture(request):
    """真 uvicorn + 静态站点反代的实时站点（原定义在 `test_responsive_cdp.py`）。"""
    return request.getfixturevalue("_live_site_fixture")


@pytest.fixture(scope="module", name="cdp_browser")
def cdp_browser_fixture(request):
    """headless Edge 的 CDP HTTP 端点（同上）。"""
    return request.getfixturevalue("_cdp_browser_fixture")


BROWSER_VIEWPORT = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}

PAGE_SIZE = 30


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


async def _collect_notes(client: httpx.AsyncClient, **params) -> list[dict]:
    """把某个筛选下的笔记全部翻出来（`GET /api/notes` 每页固定 30 条）。"""
    collected: list[dict] = []
    for page in range(1, 21):
        data = data_of(await client.get("/api/notes", params={**params, "page": page}))
        collected.extend(data["items"])
        if len(data["items"]) < PAGE_SIZE:
            break
    return collected


def _tree_row_js(name: str) -> str:
    """「名字等于 name 的那一行」的 JS 表达式（求值为 DOM 节点或 null）。"""
    return (
        "Array.from(document.querySelectorAll('.tree-row'))"
        f".find((row) => ((row.querySelector('.tree-row__name') || {{}}).textContent || '')"
        f".trim() === {json.dumps(name, ensure_ascii=False)})"
    )


async def _click_element(cdp, element_js: str) -> dict:
    """用**真实鼠标事件**点某个元素。

    ⚠️ 不能用 `el.click()`：文件行的类型图标渲染成 `<svg>`，而 `SVGElement` 上没有
    `click()` 方法（`typeof svg.click === 'function'` 为 false），直接调用会抛
    `icon.click is not a function`。第一版脚本正是栽在这里——现象是"点图标毫无反应"，
    看起来像页面 bug，实际是脚本 bug。`Input.dispatchMouseEvent` 走浏览器真实输入通道。
    """
    raw = await cdp.evaluate(
        "(() => {"
        f"  const el = {element_js};"
        "  if (!el) return null;"
        "  el.scrollIntoView({ block: 'center' });"
        "  const rect = el.getBoundingClientRect();"
        "  return JSON.stringify({ x: Math.round(rect.left + rect.width / 2),"
        "                          y: Math.round(rect.top + rect.height / 2) });"
        "})()"
    )
    assert raw, "要点击的元素不存在"
    box = json.loads(raw)
    await cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": box["x"], "y": box["y"]})
    for kind in ("mousePressed", "mouseReleased"):
        await cdp.call(
            "Input.dispatchMouseEvent",
            {"type": kind, "x": box["x"], "y": box["y"],
             "button": "left", "buttons": 1, "clickCount": 1},
        )
    return box


async def _click_point(cdp, point_js: str) -> dict:
    """在指定坐标（JS 表达式返回 `{x, y}`）派发一次真实鼠标左键点击。"""
    raw = await cdp.evaluate(f"JSON.stringify((() => {{ {point_js} }})())")
    assert raw and raw != "null", "取不到点击坐标"
    box = json.loads(raw)
    await cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": box["x"], "y": box["y"]})
    for kind in ("mousePressed", "mouseReleased"):
        await cdp.call(
            "Input.dispatchMouseEvent",
            {"type": kind, "x": box["x"], "y": box["y"],
             "button": "left", "buttons": 1, "clickCount": 1},
        )
    return box


# ---------------------------------------------------------------------------
# R2 · chips 数字 == 点进去的条数（接口层）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chip_count_equals_tag_list_total(auth_client):
    """`counts.tags[i].count` 必须等于 `?tag=` 翻完所有页的实际条数。

    这是 PRD §4.4 的硬规则（"chip 上的数字必须等于点进去后的条数"）。一旦有人把
    chips 改回读 `counts_by_tag`（笔记本口径），「生活」会显示 24 而列表仍是 29，
    这条立刻红。
    """
    client = await auth_client(LIN_EMAIL)
    data = data_of(await client.get("/api/notes"))
    counts = data["counts"]

    assert counts["all"] == 96, f"全部条数应为 96，实际 {counts['all']}"
    assert len(await _collect_notes(client)) == counts["all"]

    untagged = await _collect_notes(client, untagged=1)
    assert len(untagged) == counts["untagged"]

    assert counts["tags"], "counts.tags 不该为空"
    for tag in counts["tags"]:
        items = await _collect_notes(client, tag=tag["name"])
        assert len(items) == tag["count"], (
            f"chip「{tag['name']}」写 {tag['count']}，点进去只有 {len(items)} 条"
        )
        assert all(tag["name"] in (item.get("tags") or []) for item in items), (
            f"「{tag['name']}」的列表里混进了不带该标签的笔记"
        )

    numbers = [tag["count"] for tag in counts["tags"]]
    assert numbers == sorted(numbers, reverse=True), f"counts.tags 未按 count 降序：{numbers}"


@pytest.mark.asyncio
async def test_chip_count_equals_life_total_29(auth_client):
    """「生活」是 29 而不是 24 —— 标签口径与笔记本口径的分水岭。"""
    client = await auth_client(LIN_EMAIL)
    counts = data_of(await client.get("/api/notes"))["counts"]
    life = next(tag for tag in counts["tags"] if tag["name"] == "生活")
    assert life["count"] == 29, f"「生活」标签条数应为 29，实际 {life['count']}"
    assert len(await _collect_notes(client, tag="生活")) == 29

    # 冻结字段仍是笔记本口径（24），两套口径互不影响
    data = data_of(await client.get("/api/notes"))
    assert data["counts_by_tag"] == {"全部": 96, "工作": 44, "读书": 28, "生活": 24}


# ---------------------------------------------------------------------------
# R2 · 删标签不删笔记（接口层，两条分支）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_tag_keeps_notes_and_reports_orphans(auth_client):
    """删标签后：笔记还在、内容不变；`affected_notes` / `orphan_notes` 与事实一致。"""
    client = await auth_client(LIN_EMAIL)

    # 自建两个临时标签（不碰种子标签）
    tag_a = data_of(await client.post("/api/tags", json={"name": "QA临时甲"}))["tag"]
    tag_b = data_of(await client.post("/api/tags", json={"name": "QA临时乙"}))["tag"]

    target = data_of(await client.get("/api/notes"))["items"][0]
    detail = data_of(await client.get(f"/api/notes/{target['id']}"))
    original_tags = detail["tags"]
    original_title = detail["title"]

    data_of(
        await client.put(
            f"/api/notes/{target['id']}",
            json={"tags": [*original_tags, tag_a["name"], tag_b["name"]]},
        )
    )
    before_counts = data_of(await client.get("/api/notes"))["counts"]

    # 第一次删除：该笔记还有其它标签 → orphan_notes == 0
    first = data_of(await client.delete(f"/api/tags/{tag_a['id']}"))
    assert first["affected_notes"] == 1, f"affected_notes 应为 1，实际 {first}"
    assert first["orphan_notes"] == 0, f"还有其它标签时 orphan_notes 应为 0，实际 {first}"

    kept = data_of(await client.get(f"/api/notes/{target['id']}"))
    assert kept["title"] == original_title, "删标签把笔记的标题改坏了"
    assert tag_a["name"] not in kept["tags"]
    assert tag_b["name"] in kept["tags"]

    # 第二次删除（先摘掉原标签，制造真正的孤儿）→ orphan_notes == 1
    data_of(await client.put(f"/api/notes/{target['id']}", json={"tags": [tag_b["name"]]}))
    second = data_of(await client.delete(f"/api/tags/{tag_b['id']}"))
    assert second["affected_notes"] == 1
    assert second["orphan_notes"] == 1, f"最后一枚标签被删后应产生孤儿，实际 {second}"

    orphan = data_of(await client.get(f"/api/notes/{target['id']}"))
    assert orphan["tags"] == [], "标签清空后该篇应无标签（落到「其他」）"

    after_counts = data_of(await client.get("/api/notes"))["counts"]
    assert after_counts["all"] == before_counts["all"] == 96, "删标签把笔记也删了"
    assert after_counts["untagged"] == before_counts["untagged"] + 1

    # 「其他」是派生视图，不是 tag 表里的一行
    tag_names = [tag["name"] for tag in data_of(await client.get("/api/tags"))["items"]]
    assert "其他" not in tag_names, "「其他」被误写成了真标签"


# ---------------------------------------------------------------------------
# R8 · 公开分享页绝不泄露提取码（接口层，安全边界）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_public_share_never_leaks_access_code(client, auth_client):
    """成员侧能看到提取码；匿名侧连字段名和码值都不得出现（全文扫描）。"""
    public = await client.get("/api/share/design-a7f3")
    assert public.status_code == 200, f"公开页应 200，实际 {public.status_code}"
    assert "access_code" not in public.text, "公开响应里出现了 access_code 键"
    assert "4826" not in public.text, "公开响应里出现了提取码明文"
    assert "access_code" not in json.dumps(public.json().get("data", {}).get("link", {}))

    member = await auth_client(LIN_EMAIL)
    space = data_of(await member.get("/api/spaces/1"))
    links = {link["code"]: link for link in space["links"]}
    assert links["design-a7f3"]["access_code"] == "4826", "成员侧应能看到提取码"
    assert links["design-a7f3"]["need_code"] is True
    assert links["hw-3k9d"]["access_code"] is None, "无提取码的链接不该回传码"
    assert links["design-a7f3"]["space_id"] == 1 and links["hw-3k9d"]["space_id"] == 2


# ---------------------------------------------------------------------------
# R5 · 点行只选中 / 点文件名才打开（真实浏览器）
# ---------------------------------------------------------------------------


async def _prepare_drive(cdp, site: dict) -> None:
    await cdp.call("Emulation.setDeviceMetricsOverride", BROWSER_VIEWPORT)
    await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
    await cdp.goto(site["base_url"] + "/drive")
    assert await cdp.wait_ready(), "/drive 未就绪"
    assert await _wait_until(cdp, "document.querySelectorAll('.tree-row').length >= 3"), (
        "根目录没渲染出文件行"
    )


async def _preview_state(cdp) -> dict:
    return json.loads(
        await cdp.evaluate(
            "JSON.stringify({"
            "  title: ((document.querySelector('.explorer__preview-title') || {})"
            "    .textContent || '').trim(),"
            "  activeRows: document.querySelectorAll('.tree-row--active').length,"
            "  viewer: document.querySelectorAll('.viewer').length,"
            "  empty: ((document.querySelector('.explorer__preview') || {}).textContent || '')"
            "    .trim().slice(0, 40)"
            "})"
        )
    )


async def _row_click_state(site: dict, browser: dict) -> dict:
    """点图标（非名称区）→ 只选中；点行尾空白 → 也只选中；点文件名 → 开窗；Esc → 清选中。"""
    cdp, ws = await _open_page(browser)
    try:
        await _prepare_drive(cdp, site)
        row = _tree_row_js(EDITABLE_TEXT_FILE)
        assert await cdp.evaluate(f"Boolean({row})"), f"树里没有「{EDITABLE_TEXT_FILE}」这一行"
        state: dict[str, object] = {}

        # ① 点类型图标（行的非名称区域）
        await _click_element(cdp, f"({row}).querySelector('.tree-row__icon')")
        assert await _wait_until(
            cdp,
            "((document.querySelector('.explorer__preview-title') || {}).textContent || '')"
            f".trim() === {json.dumps(EDITABLE_TEXT_FILE, ensure_ascii=False)}",
        ), "点图标后右栏没有出现该文件的预览标题"
        state["after_icon"] = await _preview_state(cdp)

        # ② 点行的左内边距（真正的"非名称区域"）：同样只能选中，不能开窗
        #    注：行尾的横向量测见 test_tree_row_tail_blank_selects_without_expanding ——
        #    那里记录了一个"行尾空白其实是文件名热区"的偏差。
        await _click_point(
            cdp,
            f"const row = {row}; const rect = row.getBoundingClientRect();"
            " return { x: Math.round(rect.left + 3), y: Math.round(rect.top + rect.height / 2) };",
        )
        await asyncio.sleep(1.0)
        state["after_blank"] = await _preview_state(cdp)

        # ③ 点文件名 → 打开查看窗口
        await _click_element(cdp, f"({row}).querySelector('.tree-row__name-btn')")
        assert await _wait_until(cdp, "document.querySelectorAll('.viewer').length > 0"), (
            "点文件名没有打开查看窗口"
        )
        state["after_name"] = json.loads(
            await cdp.evaluate(
                "JSON.stringify({"
                "  viewer: document.querySelectorAll('.viewer').length,"
                "  title: ((document.querySelector('.viewer__title') || {}).textContent || '')"
                "    .trim(),"
                "  badge: ((document.querySelector('.viewer__title-row .badge') || {})"
                "    .textContent || '').trim()"
                "})"
            )
        )

        # ④ 关窗 + Esc → 选中清空
        await cdp.evaluate(
            "(() => { const btn = document.querySelector"
            "('.viewer__head button[aria-label=\"关闭\"]'); if (btn) btn.click(); })()"
        )
        await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 0")
        await cdp.evaluate(
            "(() => { const el = document.querySelector('.explorer__scroll');"
            " el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); })()"
        )
        assert await _wait_until(cdp, "document.querySelectorAll('.tree-row--active').length === 0"), (
            "Esc 没有清空选中"
        )
        state["after_escape"] = await _preview_state(cdp)
        return state
    finally:
        await ws.close()


def test_tree_row_click_selects_but_name_click_opens(live_site, cdp_browser):
    """R5：点行（图标 / 行尾空白）只选中且有右栏预览、绝不弹窗；点文件名才打开。"""
    state = asyncio.run(_row_click_state(live_site, cdp_browser))

    assert state["after_icon"]["viewer"] == 0, f"点图标就弹了查看窗口：{state['after_icon']}"
    assert state["after_icon"]["activeRows"] == 1, f"点行没有高亮该行：{state['after_icon']}"
    assert state["after_icon"]["title"] == EDITABLE_TEXT_FILE, (
        f"右栏预览标题应为 {EDITABLE_TEXT_FILE}，实际 {state['after_icon']['title']!r}"
    )

    assert state["after_blank"]["viewer"] == 0, f"点非名称区就弹了查看窗口：{state['after_blank']}"
    assert state["after_blank"]["activeRows"] == 1

    assert state["after_name"]["viewer"] > 0, "点文件名没有打开查看窗口"
    assert state["after_name"]["title"] == EDITABLE_TEXT_FILE
    assert state["after_name"]["badge"] != "编辑中", (
        f"点文件名应只读打开，不该直接进编辑态（徽章 {state['after_name']['badge']!r}）"
    )

    assert state["after_escape"]["activeRows"] == 0
    assert state["after_escape"]["viewer"] == 0
    assert "选择左侧的文件预览" in state["after_escape"]["empty"], (
        f"Esc 后右栏没有回到空态：{state['after_escape']['empty']!r}"
    )


async def _wait_rows_stable(cdp, *, timeout: float = 8.0) -> int:
    """等树的行数**连续多次不变**再测量。

    树是懒加载的：首屏渲染完还会继续追加子节点（展开目录、翻页），行数在几百毫秒里
    可能从 3 涨到 24。早期版本在这里直接断言，全量跑时偶发把"后台追加的行"读成
    "点行尾把目录点开了" —— 这是**用例自身的时序问题**，不是页面 bug。
    """
    last: int | None = None
    hits = 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        count = await cdp.evaluate("document.querySelectorAll('.tree-row').length")
        if count == last:
            hits += 1
            if hits >= 3:  # 连续 4 次采样（≈600ms）不变才认
                return int(count or 0)
        else:
            hits = 0
            last = count
        await asyncio.sleep(0.2)
    return int(last or 0)


# 把**每一条**目录行的几何都量出来（行宽 / 按钮宽 / 行尾空白宽 / 命中元素 /
# `aria-expanded`），让 Python 侧挑一条"真的有行尾空白"的行来点。
# 为什么不再写死 `querySelector('.tree-row--dir')`（行 DOM 顺序第一个）：
# 那条行可能是长名字目录，名字真的伸到了行尾（`btnRight ≈ rowRight`），
# 此时"点 right-12 命中按钮"是**正确行为**，断言前提不成立 —— 全量偶发红就来自这里。
TAIL_CANDIDATES_JS = """
(() => {
  const viewport = document.documentElement.clientWidth;
  const candidates = Array.from(document.querySelectorAll('.tree-row--dir')).map((row) => {
    const rect = row.getBoundingClientRect();
    const btn = row.querySelector('.tree-row__name-btn');
    const brect = btn ? btn.getBoundingClientRect() : { width: 0, right: rect.right };
    const x = Math.round(rect.right - 12);
    const y = Math.round(rect.top + rect.height / 2);
    const inView = y > 0 && y < window.innerHeight && x > 0 && x < viewport;
    const hit = inView ? document.elementFromPoint(x, y) : null;
    return {
      name: ((row.querySelector('.tree-row__name') || {}).textContent || '').trim(),
      rowW: Math.round(rect.width),
      rowRight: Math.round(rect.right),
      btnW: Math.round(brect.width),
      btnRight: Math.round(brect.right),
      gap: Math.round(rect.right - brect.right),
      x: x,
      y: y,
      inView: inView,
      expanded: row.getAttribute('aria-expanded'),
      hit: hit ? hit.tagName + '.' + String(hit.getAttribute('class') || '') : null,
    };
  });
  return JSON.stringify({
    viewport: viewport,
    total: document.querySelectorAll('.tree-row').length,
    candidates: candidates,
  });
})()
"""


async def _pick_tail_row(cdp, *, attempts: int = 4) -> tuple[dict | None, dict]:
    """挑一条**行尾确实有空白**（`gap >= 12`）且按钮没占半行宽的目录行。"""
    payload: dict = {"viewport": 0, "total": 0, "candidates": []}
    for _ in range(attempts):
        payload = json.loads(await cdp.evaluate(TAIL_CANDIDATES_JS))
        usable = [
            item
            for item in payload["candidates"]
            if item["inView"] and item["gap"] >= 12 and item["btnW"] * 2 < item["rowW"]
        ]
        if usable:
            # 名字最短的那条最稳：行尾空白最多，也不会因为"名字真的伸到行尾"而让前提摇摆
            usable.sort(key=lambda item: len(item["name"]))
            return usable[0], payload
        await asyncio.sleep(0.3)  # 给布局/树回流留时间再来一次
    return None, payload


async def _tail_click_state(site: dict, browser: dict) -> dict:
    """量「行尾空白」归谁：命中元素 + 点它对**该行自己**是否展开。"""
    cdp, ws = await _open_page(browser)
    try:
        await _prepare_drive(cdp, site)
        rows_before = await _wait_rows_stable(cdp)
        target, payload = await _pick_tail_row(cdp)
        state: dict = {
            "rowsBefore": rows_before,
            "viewport": payload["viewport"],
            "candidates": payload["candidates"],
            "target": target,
        }
        if target is None:  # 没有任何一行留着行尾空白 —— 交给用例去报
            return state

        await _click_point(cdp, f"return {{ x: {target['x']}, y: {target['y']} }};")
        await asyncio.sleep(1.6)
        after = json.loads(
            await cdp.evaluate(
                "JSON.stringify((() => {"
                f"  const name = {json.dumps(target['name'], ensure_ascii=False)};"
                "  const row = Array.from(document.querySelectorAll('.tree-row'))"
                "    .find((item) => ((item.querySelector('.tree-row__name') || {})"
                "      .textContent || '').trim() === name);"
                "  return { rows: document.querySelectorAll('.tree-row').length,"
                "    expanded: row ? row.getAttribute('aria-expanded') : 'row-missing',"
                "    active: document.querySelectorAll('.tree-row--active').length,"
                "    viewer: document.querySelectorAll('.viewer').length };"
                "})())"
            )
        )
        state.update(
            {
                "hit": target["hit"],
                "expandedBefore": target["expanded"],
                "expandedAfter": after["expanded"],
                "rowsAfter": after["rows"],
                "activeAfter": after["active"],
                "viewerAfter": after["viewer"],
            }
        )
        return state
    finally:
        await ws.close()


def test_tree_row_tail_blank_selects_without_expanding(live_site, cdp_browser):
    """R5-①：点行尾空白应只选中，目录不展开。

    历史：`.tree-row__name-btn{flex:1 1 auto}` 会把按钮撑满整行，行尾空白也成了
    文件名热区（点目录行尾 → 展开，实测 24 → 82 行）。这条用例原本带
    `xfail(strict=False)` 记录偏差；`flex` 改成 `0 1 auto` + `max-width:100%` 后
    行为已修正，标记必须去掉——`strict=False` 下"修好 → xpass、再坏 → xfail"两种
    状态都是绿的，等于没有守卫。现在它是**硬断言**。

    抗抖动（全量偶发红后加固，2026-11-15）：
    1. 先等行数连续 4 次采样不变（懒加载会持续追加行，别把"追加"读成"展开"）；
    2. 只在**行尾确实有 ≥12px 空白**（`rowRight - btnRight >= 12` 且按钮窄于半行）的
       目录行上取点。写死"第一个目录行"时，若那行名字很长，`right-12` 本来就落在
       按钮上——那是正确行为，断言前提不成立；
    3. 判断"是否展开"用该行自己的 `aria-expanded`，不再用全局行数差。
       一条可用候选都找不到时仍然**判红**（旧 `flex:1 1 auto` 下正是这种情况），
       不会退化成 skip。
    """
    state = asyncio.run(_tail_click_state(live_site, cdp_browser))

    target = state["target"]
    assert target is not None, (
        "整棵树没有一条目录行留着行尾空白（btnRight ≈ rowRight）："
        f"要么实现退回 flex:1 1 auto，要么分栏被压窄到没有空白。"
        f"viewport={state['viewport']} rows={state['rowsBefore']} "
        f"candidates={state['candidates'][:4]}"
    )
    assert state["hit"] and "tree-row__name-btn" not in state["hit"], (
        f"行尾空白落在文件名按钮上：{state['hit']}（行「{target['name']}」"
        f" rowW={target['rowW']} btnW={target['btnW']} gap={target['gap']}）"
    )
    assert state["expandedAfter"] == state["expandedBefore"], (
        f"点行尾空白把目录展开了：「{target['name']}」"
        f" aria-expanded {state['expandedBefore']} → {state['expandedAfter']}"
    )
    assert state["rowsAfter"] == state["rowsBefore"], (
        f"行数变了：{state['rowsBefore']} → {state['rowsAfter']}"
    )
    assert state["viewerAfter"] == 0, "点行尾空白弹出了查看器"
    assert state["activeAfter"] >= 1, "点行尾空白没有选中该行"


# ---------------------------------------------------------------------------
# R4 · 右键菜单文案「删除」
# ---------------------------------------------------------------------------


async def _context_menu_state(site: dict, browser: dict) -> dict:
    cdp, ws = await _open_page(browser)
    try:
        await _prepare_drive(cdp, site)

        fired = await cdp.evaluate(
            "(() => {"
            f"  const row = {_tree_row_js(EDITABLE_TEXT_FILE)};"
            "  if (!row) return false;"
            "  const rect = row.getBoundingClientRect();"
            "  row.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true,"
            "    clientX: rect.left + 60, clientY: rect.top + 10 }));"
            "  return true;"
            "})()"
        )
        assert fired, "没能右键到目标行"
        assert await _wait_until(cdp, "document.querySelectorAll('.context-menu__item').length > 0")

        menu = json.loads(
            await cdp.evaluate(
                "JSON.stringify({"
                "  items: Array.from(document.querySelectorAll('.context-menu__item'))"
                "    .map((el) => el.textContent.trim()),"
                "  raw: ((document.querySelector('.context-menu') || {}).textContent || '')"
                "})"
            )
        )

        clicked = await cdp.evaluate(
            "(() => { const item = Array.from(document.querySelectorAll('.context-menu__item'))"
            "  .find((el) => el.textContent.trim().startsWith('删除'));"
            " if (!item) return 'no-item'; item.click(); return 'ok'; })()"
        )
        assert clicked == "ok", f"菜单里没有「删除」：{menu['items']}"
        assert await _wait_until(cdp, "document.querySelectorAll('.modal').length > 0")

        confirm = json.loads(
            await cdp.evaluate(
                "JSON.stringify({"
                "  title: ((document.querySelector('.modal-card__title') || {}).textContent || '')"
                "    .trim(),"
                "  desc: ((document.querySelector('.modal .meta') || {}).textContent || '').trim()"
                "})"
            )
        )

        # 取消，避免真的把种子文件挪进回收站
        await cdp.evaluate(
            "(() => { const foot = document.querySelector('.modal-card__foot');"
            " const btn = Array.from(foot.querySelectorAll('button'))"
            "   .find((item) => item.textContent.trim() === '取消');"
            " if (btn) btn.click(); })()"
        )
        await _wait_until(cdp, "document.querySelectorAll('.modal').length === 0")
        return {"menu": menu, "confirm": confirm}
    finally:
        await ws.close()


def test_context_menu_says_delete_not_move_to_trash(live_site, cdp_browser):
    """R4：菜单项是「删除」，确认框标题「删除「X」？」且描述保留"可在回收站还原"的出口。"""
    state = asyncio.run(_context_menu_state(live_site, cdp_browser))
    items = state["menu"]["items"]

    assert "删除" in items, f"右键菜单应含「删除」，实际 {items}"
    assert "移到回收站" not in state["menu"]["raw"], "右键菜单仍有旧文案「移到回收站」"
    assert not any("移到回收站" in item for item in items)

    assert state["confirm"]["title"] == f"删除「{EDITABLE_TEXT_FILE}」？", (
        f"确认框标题不对：{state['confirm']['title']!r}"
    )
    assert "还原" in state["confirm"]["desc"], (
        f"确认框描述应说明可在回收站还原，实际 {state['confirm']['desc']!r}"
    )


# ---------------------------------------------------------------------------
# R1 · 首页「新建共享空间」走真弹窗并跳转
# ---------------------------------------------------------------------------


async def _home_new_space_state(site: dict, browser: dict) -> dict:
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call("Emulation.setDeviceMetricsOverride", BROWSER_VIEWPORT)
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + "/space")
        assert await cdp.wait_ready(), "/space 未就绪"

        state: dict[str, object] = {
            "placeholder_text": "演示版说明" in (await cdp.evaluate("document.body.innerText") or "")
        }

        clicked = await cdp.evaluate(
            "(() => { const btn = Array.from(document.querySelectorAll('button'))"
            "  .find((el) => el.textContent.trim() === '新建共享空间');"
            " if (!btn) return 'no-button'; btn.click(); return 'ok'; })()"
        )
        assert clicked == "ok", "首页没有「新建共享空间」按钮"
        assert await _wait_until(cdp, "document.querySelectorAll('.modal-card__title').length > 0")

        state["modal"] = json.loads(
            await cdp.evaluate(
                "JSON.stringify({"
                "  title: document.querySelector('.modal-card__title').textContent.trim(),"
                "  fields: Array.from(document.querySelectorAll('.modal-card__body .field__label'))"
                "    .map((el) => el.textContent.trim())"
                "})"
            )
        )

        name = "QA临时空间-用例"
        await cdp.evaluate(
            "(() => { const el = document.querySelector"
            "('.modal-card__body input[type=\"text\"]');"
            f" el.value = {json.dumps(name, ensure_ascii=False)};"
            " el.dispatchEvent(new Event('input', { bubbles: true })); })()"
        )
        await cdp.evaluate(
            "(() => { const foot = document.querySelector('.modal-card__foot');"
            " const btn = Array.from(foot.querySelectorAll('button')).pop();"
            " if (btn) btn.click(); })()"
        )

        path = ""
        for _ in range(120):
            path = await cdp.evaluate("location.pathname") or ""
            if path.startswith("/spaces/"):
                break
            await asyncio.sleep(0.15)
        state["path"] = path

        with httpx.Client(
            base_url=site["base_url"], cookies=site["tokens"]["lin"], trust_env=False, timeout=15
        ) as http:
            cards = http.get("/api/spaces").json()["data"]["cards"]
            state["space_count_after_create"] = len(cards)
            state["new_space_in_list"] = any(card["space"]["name"] == name for card in cards)
            created_id = int(path.rsplit("/", 1)[-1]) if path.rsplit("/", 1)[-1].isdigit() else None
            if created_id:
                # 清理：把这次创建的空间解散（只落在临时库里）
                state["dissolve_status"] = http.delete(f"/api/spaces/{created_id}").status_code
                left = http.get("/api/spaces").json()["data"]["cards"]
                state["spaces_after_dissolve"] = len(left)
                state["residue"] = [
                    card["space"]["name"] for card in left if card["space"]["name"] == name
                ]
        return state
    finally:
        await ws.close()


def test_home_new_space_opens_real_modal_and_redirects(live_site, cdp_browser):
    """R1：首页按钮出真弹窗（不是"演示版说明"），创建后落在 /spaces/{id}，数据已落库。"""
    state = asyncio.run(_home_new_space_state(live_site, cdp_browser))

    assert state["placeholder_text"] is False, "首页仍出现「演示版说明」占位层"
    assert state["modal"]["title"] == "新建共享空间", f"弹窗标题不对：{state['modal']}"
    fields = " ".join(state["modal"]["fields"])
    for expected in ("名称", "说明", "配额"):
        assert expected in fields, f"弹窗缺少「{expected}」字段，实际 {state['modal']['fields']}"

    assert state["path"].startswith("/spaces/"), f"创建后没有跳转，实际路径 {state['path']!r}"
    assert state["new_space_in_list"] is True, "创建的空间没有出现在 GET /api/spaces"
    assert state["dissolve_status"] == 200, "临时空间没能解散（清理失败）"
    assert state["residue"] == [], f"清理后仍残留：{state['residue']}"
