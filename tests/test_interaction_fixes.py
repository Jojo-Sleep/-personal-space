"""本轮「确认框层级 / 删笔记立即刷新 / 树区空白取消选中」三条的浏览器回归守卫。

为什么要真浏览器：这三条全是**层叠顺序、选中态、DOM 是否立刻更新**这类只有渲染
之后才存在的性质，接口层测不到。夹具沿用 `test_responsive_cdp.py` 的 `live_site`
（真 uvicorn + 静态站点反代）与 `cdp_browser`（headless Edge），工具函数从
`test_ui_fixes.py` 复用，避免再造一套点击脚本。

三条都是**硬断言**：没有 xfail、没有 skip、找不到前提元素一律判红。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from test_responsive_cdp import (  # noqa: F401 - 夹具由下方转接
    _open_page,
    _wait_until,
    cdp_browser as _cdp_browser_fixture,
    live_site as _live_site_fixture,
)
from test_ui_fixes import (  # noqa: F401
    BROWSER_VIEWPORT,
    _click_element,
    _click_point,
    _prepare_drive,
)


@pytest.fixture(scope="module", name="live_site")
def live_site_fixture(request):
    """真 uvicorn + 静态站点反代的实时站点。"""
    return request.getfixturevalue("_live_site_fixture")


@pytest.fixture(scope="module", name="cdp_browser")
def cdp_browser_fixture(request):
    """headless Edge 的 CDP HTTP 端点。"""
    return request.getfixturevalue("_cdp_browser_fixture")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

CONFIRM_LAYER_JS = """
(() => {
  const modals = Array.from(document.querySelectorAll('.modal'));
  const titleOf = (m) => ((m.querySelector('.modal-card__title') || {}).textContent || '').trim();
  const confirm = modals.find((m) => titleOf(m).indexOf('删除标签') >= 0);
  const manager = modals.find((m) => titleOf(m).indexOf('管理标签') >= 0);
  const zOf = (m) => (m ? parseInt(getComputedStyle(m).zIndex || '0', 10) : -1);

  // 命中测试：在确认框卡片正中间取值，看最上层是不是确认框自己。
  // 只比 z-index 不够——dom 顺序、透明度、pointer-events 都可能让数字对而实际点不到。
  let hitTitle = '';
  if (confirm) {
    const card = confirm.querySelector('.modal-card');
    const r = card.getBoundingClientRect();
    const hit = document.elementFromPoint(
      Math.round(r.left + r.width / 2),
      Math.round(r.top + r.height / 2),
    );
    const owner = hit ? hit.closest('.modal') : null;
    hitTitle = owner ? titleOf(owner) : '';
  }
  return JSON.stringify({
    titles: modals.map(titleOf),
    confirmZ: zOf(confirm),
    managerZ: zOf(manager),
    hitTitle: hitTitle,
  });
})()
"""

NOTES_SNAPSHOT_JS = """
JSON.stringify((() => {
  const chips = Array.from(document.querySelectorAll('.chip'));
  const allChip = chips.find((c) => c.textContent.indexOf('全部') >= 0);
  const badge = allChip ? allChip.querySelector('.chip__count') : null;
  return {
    titles: Array.from(document.querySelectorAll('.note-card__title'))
      .map((e) => e.textContent.trim()),
    allCount: badge ? parseInt((badge.textContent || '0').trim(), 10) : -1,
    activeCount: document.querySelectorAll('.note-card--active').length,
  };
})())
"""

BLANK_POINT_JS = """
JSON.stringify((() => {
  const scroll = document.querySelector('.explorer__scroll');
  const rows = Array.from(document.querySelectorAll('.tree-row'));
  if (!scroll) return { x: 0, y: 0, onRow: true, hitTag: '' };
  const sr = scroll.getBoundingClientRect();
  // 行被筛空时整块区域都是干净的空白，不必依赖「最后一行下方」这种易变几何
  const lastBottom = rows.length
    ? rows[rows.length - 1].getBoundingClientRect().bottom
    : sr.top;
  const x = Math.round(sr.left + sr.width / 2);
  const wanted = Math.max(lastBottom + 24, sr.top + sr.height * 0.6);
  const y = Math.round(Math.min(wanted, sr.bottom - 12));
  const hit = document.elementFromPoint(x, y);
  return {
    x: x, y: y,
    onRow: Boolean(hit && hit.closest('.tree-row')),
    hitTag: hit ? hit.tagName : '',
  };
})())
"""

PREVIEW_JS = """
JSON.stringify({
  activeRows: document.querySelectorAll('.tree-row--active').length,
  target: ((document.querySelector('.explorer__target') || {}).textContent || '').trim(),
})
"""


async def _goto_notes(cdp, site: dict) -> None:
    await cdp.call("Emulation.setDeviceMetricsOverride", BROWSER_VIEWPORT)
    await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
    await cdp.goto(site["base_url"] + "/notes")
    assert await cdp.wait_ready(), "/notes 未就绪"
    assert await _wait_until(cdp, "document.querySelectorAll('.note-card').length > 0"), (
        "笔记列表没渲染出来"
    )


# ---------------------------------------------------------------------------
# 1. 删除标签的确认框必须盖在「管理标签」之上
# ---------------------------------------------------------------------------


async def _confirm_layer_state(site: dict, browser: dict) -> dict:
    cdp, ws = await _open_page(browser)
    try:
        await _goto_notes(cdp, site)
        await _click_element(cdp, "document.querySelector('.notes-tagbar__manage')")
        assert await _wait_until(
            cdp, "document.querySelectorAll('.tag-mgr__row').length > 0"
        ), "管理标签弹窗没打开"

        # 删除第一行标签 → ui.ask 弹确认框
        await _click_element(
            cdp,
            "document.querySelector('.tag-mgr__row [aria-label^=\"删除\"]')",
        )
        assert await _wait_until(
            cdp,
            "Array.from(document.querySelectorAll('.modal-card__title'))"
            ".some((e) => e.textContent.indexOf('删除标签') >= 0)",
        ), "点删除后确认框没出现"
        return json.loads(await cdp.evaluate(CONFIRM_LAYER_JS))
    finally:
        await ws.close()


def test_delete_tag_confirm_is_above_tag_manager(live_site, cdp_browser):
    """确认框 z 必须高于管理标签弹窗，且卡片中心真的命中确认框。

    历史：`Modal.vue` 和 `ConfirmDialog.vue` 都是 Teleport 到 body 的同层级
    `.modal`，后挂载的「管理标签」把确认框盖住了。现在 `ConfirmDialog` 传
    `:z="55"`（高于 --z-modal 50 / ContextMenu 51，仍低于 toast 60）。
    """
    state = asyncio.run(_confirm_layer_state(live_site, cdp_browser))

    assert "管理标签" in " ".join(state["titles"]), f"弹窗列表异常：{state['titles']}"
    assert any("删除标签" in title for title in state["titles"]), (
        f"确认框不在 DOM 里：{state['titles']}"
    )
    assert state["confirmZ"] > state["managerZ"], (
        f"确认框层级 {state['confirmZ']} 没有高于管理标签 {state['managerZ']}：{state}"
    )
    assert "删除标签" in state["hitTitle"], (
        f"确认框卡片中心被挡住了，命中 {state['hitTitle']!r}：{state}"
    )


# ---------------------------------------------------------------------------
# 2. 删除笔记后列表与计数立刻刷新
# ---------------------------------------------------------------------------


async def _delete_note_state(site: dict, browser: dict) -> dict:
    cdp, ws = await _open_page(browser)
    try:
        await _goto_notes(cdp, site)
        before = json.loads(await cdp.evaluate(NOTES_SNAPSHOT_JS))
        assert before["titles"], "删除前列表为空"
        deleted = before["titles"][0]

        # 选中第一条 → 详情面板的删除按钮 → 确认框 → 确定
        await _click_element(cdp, "document.querySelector('.note-card')")
        assert await _wait_until(
            cdp, "document.querySelector('button[aria-label=\"删除笔记\"]') !== null"
        ), "选中后没出现删除按钮"
        await _click_element(
            cdp, "document.querySelector('button[aria-label=\"删除笔记\"]')"
        )
        assert await _wait_until(
            cdp,
            "Array.from(document.querySelectorAll('.modal-card__title'))"
            ".some((e) => e.textContent.indexOf('删除「') >= 0)",
        ), "删除确认框没出现"
        await _click_element(
            cdp,
            "Array.from(document.querySelectorAll('.modal'))"
            ".find((m) => ((m.querySelector('.modal-card__title') || {}).textContent || '')"
            ".indexOf('删除「') >= 0)?.querySelector('.btn--danger')",
        )

        # 等 chips 的「全部」数字减 1 —— 这是 refreshList() 真正跑过的证据
        expected = before["allCount"] - 1
        assert await _wait_until(
            cdp,
            "(() => { const c = Array.from(document.querySelectorAll('.chip'))"
            ".find((e) => e.textContent.indexOf('全部') >= 0);"
            "const b = c && c.querySelector('.chip__count');"
            f"return b && parseInt((b.textContent || '0').trim(), 10) === {expected}; }})()",
            timeout=15.0,
        ), f"删除后 chips 的「全部」没有从 {before['allCount']} 变成 {expected}"
        after = json.loads(await cdp.evaluate(NOTES_SNAPSHOT_JS))
        return {"deleted": deleted, "before": before, "after": after}
    finally:
        await ws.close()


def test_delete_note_refreshes_list_and_counts_immediately(live_site, cdp_browser):
    """删完立刻：那条不在列表里，chips 计数 -1，且不依赖路由 watch 触发。"""
    state = asyncio.run(_delete_note_state(live_site, cdp_browser))
    deleted = state["deleted"]
    before, after = state["before"], state["after"]

    assert deleted not in after["titles"], (
        f"删除后「{deleted}」还留在列表里（说明没刷新）：{after['titles'][:5]}"
    )
    assert after["allCount"] == before["allCount"] - 1, (
        f"计数没跟着刷新：{before['allCount']} → {after['allCount']}"
    )


# ---------------------------------------------------------------------------
# 3. 点树区空白取消选中（新建落点回到根目录）
# ---------------------------------------------------------------------------


async def _blank_click_state(site: dict, browser: dict) -> dict:
    cdp, ws = await _open_page(browser)
    try:
        await _prepare_drive(cdp, site)
        await _click_element(
            cdp, "document.querySelector('.tree-row--dir .tree-row__icon')"
        )
        assert await _wait_until(
            cdp, "document.querySelectorAll('.tree-row--active').length === 1"
        ), "点目录行没有选中"
        selected = json.loads(await cdp.evaluate(PREVIEW_JS))

        # 用筛选把行清空，制造一块确定不属于任何 `.tree-row` 的空白。
        # 根目录行本来就填满容器，「最后一行下方」这种取样在满载时会落在行上。
        await cdp.evaluate(
            "(() => { const el = document.querySelector('.explorer__filter-input');"
            " el.value = 'zzz-no-such-file';"
            " el.dispatchEvent(new Event('input', { bubbles: true })); return true; })()"
        )
        assert await _wait_until(
            cdp, "document.querySelectorAll('.tree-row').length === 0"
        ), "筛选后仍有文件行，空白前提不成立"

        point = json.loads(await cdp.evaluate(BLANK_POINT_JS))
        assert not point["onRow"], (
            f"空白点落在文件行上（前提不成立）：{point}"
        )
        await _click_point(
            cdp, f"return {{ x: {point['x']}, y: {point['y']} }};"
        )
        assert await _wait_until(
            cdp, "document.querySelectorAll('.tree-row--active').length === 0"
        ), "点空白后高亮还在"
        cleared = json.loads(await cdp.evaluate(PREVIEW_JS))
        return {"point": point, "selected": selected, "cleared": cleared}
    finally:
        await ws.close()


def test_click_tree_blank_clears_selection(live_site, cdp_browser):
    """点树区（行之外）的空白 → 取消选中，落点标签回到根目录。"""
    state = asyncio.run(_blank_click_state(live_site, cdp_browser))

    assert state["selected"]["activeRows"] == 1, f"前提没成立：{state['selected']}"
    assert state["cleared"]["activeRows"] == 0, (
        f"点空白后仍选中 {state['cleared']['activeRows']} 行：{state}"
    )
    # 落点提示必须回到根（不再显示某个目录名），否则「新建」还会落进上次选中的目录
    assert state["cleared"]["target"], "落点提示为空"
    assert state["cleared"]["target"] != state["selected"]["target"], (
        f"落点没有回到根目录：{state['selected']['target']!r} → {state['cleared']['target']!r}"
    )


# ---------------------------------------------------------------------------
# 4. 登录页不再出现 Passkey / 企业 SSO 两个占位入口
# ---------------------------------------------------------------------------

LOGIN_SNAPSHOT_JS = """
JSON.stringify({
  passkey: document.querySelectorAll('.login-passkey').length,
  sso: document.querySelectorAll('.login-sso').length,
  divider: document.querySelectorAll('.login-divider').length,
  notice: document.querySelectorAll('.login-notice').length,
  submit: document.querySelectorAll('.login-submit').length,
  security: document.querySelectorAll('.login-security').length,
  text: ((document.querySelector('.login-form') || {}).textContent || ''),
})
"""


async def _login_snapshot(site: dict, browser: dict) -> dict:
    cdp, ws = await _open_page(browser)
    try:
        # 浏览器 cookie 是跨 target 共享的；先清干净，否则已登录会被重定向走
        await cdp.call("Emulation.setDeviceMetricsOverride", BROWSER_VIEWPORT)
        await cdp.call("Network.clearBrowserCookies")
        await cdp.goto(site["base_url"] + "/login")
        assert await cdp.wait_ready(), "/login 未就绪"
        assert await _wait_until(
            cdp, "document.querySelector('.login-submit') !== null"
        ), "登录表单没渲染出来"
        return json.loads(await cdp.evaluate(LOGIN_SNAPSHOT_JS))
    finally:
        await ws.close()


def test_login_page_has_no_passkey_or_sso(live_site, cdp_browser):
    """两个占位登录入口已移除；密码表单与安全说明必须还在。"""
    state = asyncio.run(_login_snapshot(live_site, cdp_browser))

    assert state["passkey"] == 0, f"Passkey 按钮还在：{state}"
    assert state["sso"] == 0, f"企业 SSO 按钮还在：{state}"
    assert state["divider"] == 0, f"「或使用邮箱密码」分隔线还在：{state}"
    assert "使用 Passkey 登录" not in state["text"], "页面仍残留 Passkey 文案"
    assert "使用企业 SSO 登录" not in state["text"], "页面仍残留 SSO 文案"
    assert state["submit"] == 1, f"密码登录按钮丢了：{state}"
    assert state["security"] == 1, f"底部安全说明丢了：{state}"



