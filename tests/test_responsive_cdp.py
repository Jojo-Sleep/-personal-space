"""真实浏览器（Edge/Chrome + CDP）：SPA 必须**真的渲染出来**才算通过。

这是唯一能验证「Vue 挂载成功、数据进了 DOM」的一层。`httpx.ASGITransport` 拿到的是
空壳 `index.html`（不执行 JS），所以 API 契约测试再全，也证明不了页面能不能用。

覆盖三件事：
1. **排版**：390 / 360 两档 × 6 个页面，`scrollWidth <= clientWidth` 且无元素越过右边界；
   同时做**反面校验** `viewport <= 设定宽度`，防止 CDP 覆盖失效导致的假绿。
2. **渲染**：17 条路由逐页断言 `window.__APP_READY__ === true`、`#app` 有实质内容、
   `document.title` 命中页面名、且没有 `console.error` / 未捕获异常。
3. **关键 DOM**：D1 的 4 张统计卡 + 7 条文件行 + 5 个导航项 + 4 个移动 Tab；
   G1 的 4 张 KPI + 7 根柱；G3 的 5 个 chip + 4 个决策按钮。

为什么不用 `--window-size`：Windows 上 Edge/Chrome 会把窗口宽钳到约 481px，
`innerWidth` 拿到 481，`scrollWidth=481` 会被误读成"越界"。这里统一走 CDP
`Emulation.setDeviceMetricsOverride` 真正把视口设成 390 / 360 再量。

依赖（缺失则整文件 skip，不会拖红别的用例）：`websockets` + 本机 Edge/Chrome。
被测站点是**另起的真实 uvicorn 进程**（临时种子库 + 临时存储 + 随机端口）。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

pytest.importorskip("websockets", reason="需要 websockets 作为 CDP 客户端")
import websockets  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent

BROWSER_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)

BROWSER = next((path for path in BROWSER_CANDIDATES if path.exists()), None)

pytestmark = pytest.mark.skipif(
    BROWSER is None, reason="本机没有可用的 Edge/Chrome，跳过真实浏览器用例"
)

VIEWPORTS = (390, 360)
VIEWPORT_HEIGHT = 844

# 量 scrollWidth/clientWidth，并列出越过视口右边界的元素（前 5 个）
MEASURE_EXPR = """
(() => {
  const de = document.documentElement;
  const vw = de.clientWidth;
  const offenders = [];
  for (const el of document.querySelectorAll('body *')) {
    const rect = el.getBoundingClientRect();
    if (rect.width > 0 && rect.right > vw + 1) {
      const cls = (el.getAttribute('class') || '').slice(0, 48);
      offenders.push(el.tagName.toLowerCase() + (cls ? '.' + cls : ''));
      if (offenders.length >= 5) break;
    }
  }
  return JSON.stringify({ viewport: vw, scroll: de.scrollWidth, offenders: offenders });
})()
"""

# 在每次导航前注入：收集 console.error / 未捕获异常 / 未处理的 Promise rejection
ERROR_COLLECTOR = """
(() => {
  window.__qaErrors = [];
  const push = (kind, text) => window.__qaErrors.push(kind + ': ' + String(text).slice(0, 300));
  window.addEventListener('error', (event) => push('error', event.message));
  window.addEventListener('unhandledrejection', (event) => push('rejection', event.reason));
  const original = console.error;
  console.error = function (...args) {
    push('console.error', args.map((arg) => String(arg)).join(' '));
    original.apply(console, args);
  };
})();
"""

# 17 条路由 × (需要的身份, 期望 document.title 里出现的标识)
# 值可以是元组：个别页面由视图自己写标题（与 router.afterEach 的 meta.title 有先后竞争），
# 两种结果都算通过 —— 竞争本身记在 QA 报告的遗留风险里。
ROUTES = (
    ("/", "lin", "我的空间"),
    ("/login", "anonymous", "登录"),
    ("/space", "lin", "我的空间"),
    ("/drive", "lin", "云空间"),
    ("/drive/trash", "lin", "回收站"),
    ("/notes", "lin", "备忘录"),
    ("/spaces", "lin", "共享空间"),
    ("/spaces/1", "lin", "设计共建"),  # 详情页把空间名写进 document.title（比 meta 更具体）
    # 分享页把「链接标题 · 权限模式」写进标题（比路由 meta 更具体，也顺带满足 SEO 诉求）；
    # 与 afterEach 的 meta.title 存在先后竞争，两种结果都接受
    ("/s/design-a7f3", "anonymous", ("分享链接", "设计共建")),
    ("/admin", "admin", "运营总览"),
    ("/admin/users", "admin", "用户与配额"),
    ("/admin/review", "admin", "内容审核"),
    ("/admin/review/1", "admin", "审核处理"),
    ("/admin/audit", "admin", "审计日志"),
    ("/admin/settings", "admin", "系统设置"),
    ("/tokens", "anonymous", "设计令牌"),
    ("/no-such-page", "anonymous", "页面不存在"),
)

OVERFLOW_PAGES = (
    ("/space", "lin"),
    ("/drive", "lin"),
    ("/notes", "lin"),
    ("/spaces/1", "lin"),
    ("/s/design-a7f3", "anonymous"),
    ("/admin", "admin"),
)


# ---------------------------------------------------------------------------
# 进程与工具
# ---------------------------------------------------------------------------


def _free_port() -> int:
    """取一个空闲端口。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_http(url: str, *, timeout: float = 40.0) -> dict:
    """轮询直到 URL 返回 200（返回 JSON）。"""
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            response = httpx.get(url, timeout=2)
            if response.status_code == 200:
                return response.json()
        except Exception as exc:  # noqa: BLE001 - 启动期连接失败属正常
            last_error = exc
        time.sleep(0.2)
    raise AssertionError(f"等待 {url} 超时：{last_error}")


class CDP:
    """极简 CDP 客户端：`call` 发命令并等待同 id 的响应，其余消息记为事件。"""

    def __init__(self, ws):
        self.ws = ws
        self.message_id = 0

    async def call(self, method: str, params: dict | None = None) -> dict:
        self.message_id += 1
        await self.ws.send(
            json.dumps({"id": self.message_id, "method": method, "params": params or {}})
        )
        while True:
            message = json.loads(await self.ws.recv())
            if message.get("id") == self.message_id:
                if "error" in message:
                    raise AssertionError(f"CDP {method} 失败：{message['error']}")
                return message

    async def evaluate(self, expression: str, *, await_promise: bool = False):
        message = await self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        )
        return message["result"]["result"].get("value")

    async def wait_ready(self, *, timeout: float = 12.0) -> bool:
        """等 `window.__APP_READY__`（Vue 挂载 + 首屏数据渲染完成）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if await self.evaluate("window.__APP_READY__ === true") is True:
                await asyncio.sleep(0.35)  # 给列表渲染/图片回流留一点时间
                return True
            await asyncio.sleep(0.1)
        return False

    async def goto(self, url: str) -> None:
        # 先把旧文档的就绪标记打掉：否则新文档还没提交时，`wait_ready` 可能读到
        # 上一个页面的 `__APP_READY__ === true`，把"没渲染"误判成"渲染完了"。
        try:
            await self.evaluate("window.__APP_READY__ = false")
        except AssertionError:
            pass
        await self.call("Page.navigate", {"url": url})
        for _ in range(80):
            if await self.evaluate("document.readyState") == "complete":
                break
            await asyncio.sleep(0.1)

    async def set_cookies(self, base_url: str, cookies: dict[str, str]) -> None:
        """先清空再写（避免上一条路由的登录态串味）。"""
        await self.call("Network.clearBrowserCookies")
        for name, value in cookies.items():
            await self.call(
                "Network.setCookie",
                {"name": name, "value": value, "domain": "127.0.0.1", "path": "/"},
            )


async def _open_page(browser: dict) -> tuple[CDP, object]:
    """新建一个 target 并建立 CDP WebSocket。"""
    target = httpx.put(f"{browser['http']}/json/new?about:blank", timeout=10).json()
    ws = await websockets.connect(
        target["webSocketDebuggerUrl"], max_size=16 * 1024 * 1024
    )
    cdp = CDP(ws)
    await cdp.call("Page.enable")
    await cdp.call("Network.enable")
    await cdp.call("Runtime.enable")
    await cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": ERROR_COLLECTOR})
    return cdp, ws


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def live_site(seed_template: Path, tmp_path_factory: pytest.TempPathFactory):
    """另起一个真实 uvicorn（独立种子库 + 独立存储 + 随机端口）。"""
    workdir = tmp_path_factory.mktemp("live-site")
    db_path = workdir / "app.db"
    shutil.copyfile(seed_template, db_path)
    storage = workdir / "files"
    if Path(os.environ["PS_STORAGE_DIR"]).exists():
        shutil.copytree(os.environ["PS_STORAGE_DIR"], storage, dirs_exist_ok=True)
    storage.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update(
        {
            "PS_DB_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
            "PS_STORAGE_DIR": str(storage),
            "PS_THUMB_DIR": str(workdir / "thumbs"),
            "PS_EXPORT_DIR": str(workdir / "exports"),
        }
    )
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_http(f"{base_url}/healthz")

        # 会话 Cookie：与浏览器里 `fetch('/api/auth/login')` 得到的是同一种东西
        tokens: dict[str, dict[str, str]] = {"anonymous": {}}
        for label, email in (("lin", "lin@zhiyuan.dev"), ("admin", "admin@zhiyuan.dev")):
            with httpx.Client(base_url=base_url, timeout=10) as client:
                login = client.post(
                    "/api/auth/login", json={"email": email, "password": "zhiyuan2026"}
                )
                assert login.status_code == 200, f"{email} 登录失败：{login.text[:200]}"
                assert login.json()["data"]["ok"] is True
                tokens[label] = {"zsid": login.cookies["zsid"]}

        # 真实 uvicorn 下有 dist 产物才能渲染；没有就明确跳过（而不是给一堆假失败）
        if httpx.get(f"{base_url}/space").status_code != 200:
            pytest.skip("被测站点无法返回 SPA 壳")

        yield {"base_url": base_url, "tokens": tokens}
    finally:
        process.kill()
        process.wait(timeout=15)
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.fixture(scope="module")
def cdp_browser(tmp_path_factory: pytest.TempPathFactory):
    """起一个 headless 浏览器，返回它的 CDP HTTP 端点。"""
    port = _free_port()
    profile = tmp_path_factory.mktemp("browser-profile")
    process = subprocess.Popen(
        [
            str(BROWSER),
            "--headless=new",
            "--disable-gpu",
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-sync",
            "--hide-scrollbars",
            f"--user-data-dir={profile}",
            f"--remote-debugging-port={port}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cdp_http = f"http://127.0.0.1:{port}"
    try:
        _wait_http(f"{cdp_http}/json/version")
        yield {"http": cdp_http}
    finally:
        if sys.platform == "win32":
            # Edge 会派生子进程，按进程树杀，避免留下后台进程
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                capture_output=True,
                check=False,
            )
        process.kill()
        process.wait(timeout=15)


# ---------------------------------------------------------------------------
# 1. 排版：390 / 360 不横向溢出
# ---------------------------------------------------------------------------


async def _measure_overflow(site: dict, browser: dict) -> list[dict]:
    cdp, ws = await _open_page(browser)
    results: list[dict] = []
    try:
        for width in VIEWPORTS:
            await cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": width, "height": VIEWPORT_HEIGHT, "deviceScaleFactor": 1, "mobile": False},
            )
            for path, identity in OVERFLOW_PAGES:
                await cdp.set_cookies(site["base_url"], site["tokens"][identity])
                await cdp.goto(site["base_url"] + path)
                assert await cdp.wait_ready(), f"{path} 在 {width}px 下未就绪（__APP_READY__ 未置位）"
                payload = json.loads(await cdp.evaluate(MEASURE_EXPR))
                results.append(
                    {
                        "width": width,
                        "path": path,
                        "viewport": payload["viewport"],
                        "scroll": payload["scroll"],
                        "offenders": payload["offenders"],
                    }
                )
    finally:
        await ws.close()
    return results


def test_no_horizontal_overflow_at_390_and_360(live_site, cdp_browser):
    """390 / 360 两档下 6 个页面均不得横向溢出，且没有越过右边的元素。"""
    results = asyncio.run(_measure_overflow(live_site, cdp_browser))

    table = "\n".join(
        f"{row['width']:>4}px  {row['path']:<20} "
        f"viewport={row['viewport']:<4} scrollWidth={row['scroll']:<4} offenders={row['offenders']}"
        for row in results
    )
    print("\n真实排版测量结果：\n" + table)

    assert len(results) == len(VIEWPORTS) * len(OVERFLOW_PAGES), "测量覆盖不完整"

    overflow = [row for row in results if row["scroll"] > row["width"]]
    assert not overflow, f"存在横向溢出：\n{table}"

    offenders = [row for row in results if row["offenders"]]
    assert not offenders, f"存在越过视口右边界的元素：\n{table}"

    # 反面校验：若 CDP 没生效（viewport 仍是被钳过的 481），这条会立刻失败
    for row in results:
        assert row["viewport"] <= row["width"], (
            f"视口未被真正设成 {row['width']}（实际 {row['viewport']}）"
            f"——CDP 覆盖可能失效，测量结果不可信"
        )


# ---------------------------------------------------------------------------
# 2. 渲染：17 条路由逐页
# ---------------------------------------------------------------------------


async def _render_all(site: dict, browser: dict) -> list[dict]:
    cdp, ws = await _open_page(browser)
    results: list[dict] = []
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        for path, identity, expected_title in ROUTES:
            await cdp.set_cookies(site["base_url"], site["tokens"][identity])
            await cdp.goto(site["base_url"] + path)
            ready = await cdp.wait_ready()
            state = await cdp.evaluate(
                """JSON.stringify({
                     title: document.title,
                     shellLength: (document.querySelector('#app') || {}).innerHTML
                       ? document.querySelector('#app').innerHTML.length : 0,
                     bootGone: !document.getElementById('boot'),
                     path: location.pathname,
                     errors: window.__qaErrors || []
                   })"""
            )
            results.append({"path": path, "ready": ready, **json.loads(state)})
    finally:
        await ws.close()
    return results


def test_all_17_routes_render_in_real_browser(live_site, cdp_browser):
    """17 条路由真的被 Vue 渲染出来：挂载完成、#app 有内容、标题正确、无 console.error。"""
    results = asyncio.run(_render_all(live_site, cdp_browser))

    table = "\n".join(
        f"{row['path']:<20} ready={row['ready']!s:<5} len={row['shellLength']:<6} "
        f"title={row['title']!r:<22} errors={row['errors'][:1]}"
        for row in results
    )
    print("\nSPA 渲染冒烟结果：\n" + table)

    assert len(results) == len(ROUTES), "覆盖的页面数与路由表不一致"

    for row, (path, _identity, expected_title) in zip(results, ROUTES):
        allowed = (expected_title,) if isinstance(expected_title, str) else expected_title
        assert row["ready"] is True, f"{path} 未挂载完成：__APP_READY__ 未置位"
        assert row["shellLength"] > 100, f"{path} 的 #app 里没有实质内容（只有空壳）"
        assert row["bootGone"] is True, f"{path} 的首屏 loading #boot 未被移除"
        assert any(title in row["title"] for title in allowed), (
            f"{path} 的 document.title 应含 {allowed} 之一，实际 {row['title']!r}"
        )
        assert row["errors"] == [], f"{path} 有前端错误：{row['errors']}"


async def _count_selectors(site: dict, browser: dict, targets: tuple[tuple[str, str, dict], ...]):
    cdp, ws = await _open_page(browser)
    output: dict[str, dict[str, int]] = {}
    try:
        for path, identity, selectors in targets:
            await cdp.set_cookies(site["base_url"], site["tokens"][identity])
            await cdp.goto(site["base_url"] + path)
            assert await cdp.wait_ready(), f"{path} 未就绪"
            expression = "JSON.stringify({" + ",".join(
                f'"{name}": document.querySelectorAll("{selector}").length'
                for name, selector in selectors.items()
            ) + "})"
            output[path] = json.loads(await cdp.evaluate(expression))
    finally:
        await ws.close()
    return output


def test_key_pages_have_expected_dom(live_site, cdp_browser):
    """关键页面的元素数量：D1 统计卡/文件行/导航/Tab，G1 KPI/柱状图，G3 chip/决策按钮。"""
    targets = (
        (
            "/space",
            "lin",
            {
                "stat_card": ".stat-card",
                "file_row": ".file-row",
                "nav_item": ".nav-item",
                "tab_item": ".tabbar__item",
                "todo": ".todo",
            },
        ),
        (
            "/admin",
            "admin",
            {"kpi": ".admin-kpi", "bar": ".barchart__bar", "risk": ".admin-risk"},
        ),
        (
            "/admin/review",
            "admin",
            {"chip": ".chip", "decision": ".admin-decision-actions .btn"},
        ),
    )

    counts = asyncio.run(_count_selectors(live_site, cdp_browser, targets))

    print("\n关键页面 DOM 计数：" + json.dumps(counts, ensure_ascii=False))

    assert counts["/space"]["stat_card"] == 4, "D1 应有 4 张统计卡"
    assert counts["/space"]["file_row"] == 7, "D1 应有 7 条最近文件"
    assert counts["/space"]["nav_item"] == 5, "侧栏应有 5 个导航项"
    assert counts["/space"]["tab_item"] == 4, "移动 Tab 应有 4 项"
    assert counts["/space"]["todo"] == 4, "D1 应有 4 条待办"

    assert counts["/admin"]["kpi"] == 4, "G1 应有 4 张 KPI"
    assert counts["/admin"]["bar"] == 7, "G1 应有 7 根柱"
    assert counts["/admin"]["risk"] == 3, "G1 应有 3 条风险事件"

    assert counts["/admin/review"]["chip"] == 5, "G3 应有 5 个队列 chip"
    assert counts["/admin/review"]["decision"] == 4, "G3 应有 4 个决策按钮"


# ---------------------------------------------------------------------------
# 3. 浏览器内登录 / 视口开关 / 缩略图
# ---------------------------------------------------------------------------


def test_login_works_from_browser_fetch(live_site, cdp_browser):
    """页面内 `fetch('/api/auth/login')` 能登录（同源 Cookie + Origin 中间件都通过）。"""

    async def run() -> dict:
        cdp, ws = await _open_page(browser=cdp_browser)
        try:
            await cdp.goto(live_site["base_url"] + "/login")
            await cdp.set_cookies(live_site["base_url"], {})
            result = await cdp.evaluate(
                """fetch('/api/auth/login', {
                     method: 'POST',
                     headers: { 'Content-Type': 'application/json' },
                     body: JSON.stringify({ email: 'lin@zhiyuan.dev', password: 'zhiyuan2026' })
                   }).then(r => r.json()).then(b => JSON.stringify({
                     ok: b.data && b.data.ok,
                     next: b.data && b.data.next,
                     displayName: b.data && b.data.user && b.data.user.display_name
                   }))""",
                await_promise=True,
            )
            cookies = await cdp.call("Network.getAllCookies")
            names = [cookie["name"] for cookie in cookies["result"]["cookies"]]
            return {"payload": json.loads(result), "cookies": names}
        finally:
            await ws.close()

    outcome = asyncio.run(run())

    assert outcome["payload"]["ok"] is True, f"浏览器内登录失败：{outcome['payload']}"
    assert outcome["payload"]["next"] == "/space"
    assert outcome["payload"]["displayName"] == "林知远"
    assert "zsid" in outcome["cookies"], "登录成功后浏览器里应存在 zsid Cookie"


def test_viewport_390_flag_sets_data_vp_in_browser(live_site, cdp_browser):
    """`?viewport=390` 在浏览器里真的把 `data-vp="390"` 挂到 `<html>` 上（原服务端断言已迁移）。"""

    async def run() -> dict:
        cdp, ws = await _open_page(cdp_browser)
        try:
            await cdp.set_cookies(live_site["base_url"], live_site["tokens"]["lin"])
            await cdp.goto(live_site["base_url"] + "/space?viewport=390")
            assert await cdp.wait_ready()
            forced = json.loads(
                await cdp.evaluate(
                    """JSON.stringify({
                         vp: document.documentElement.dataset.vp || '',
                         bodyClass: document.body.className
                       })"""
                )
            )
            await cdp.goto(live_site["base_url"] + "/space")
            assert await cdp.wait_ready()
            normal = json.loads(
                await cdp.evaluate(
                    "JSON.stringify({ vp: document.documentElement.dataset.vp || '' })"
                )
            )
            return {"forced": forced, "normal": normal}
        finally:
            await ws.close()

    outcome = asyncio.run(run())

    assert outcome["forced"]["vp"] == "390", "?viewport=390 未设置 <html data-vp>"
    assert "vp-mobile" in outcome["forced"]["bodyClass"]
    assert outcome["normal"]["vp"] == "", "无 viewport 参数时不应残留 data-vp"


def test_thumb_route_serves_image(live_site):
    """F-02 补强：`/thumb/{id}` 返回真实 PNG，且越权访问 404。"""
    base_url = live_site["base_url"]
    with httpx.Client(base_url=base_url, timeout=10) as lin:
        lin.post("/api/auth/login", json={"email": "lin@zhiyuan.dev", "password": "zhiyuan2026"})
        params: dict = {}
        parent = None
        for name in ("设计稿", "2026-Q4"):
            params = {} if parent is None else {"folder": parent}
            items = lin.get("/api/files", params=params).json()["data"]["items"]
            parent = next(item for item in items if item["name"] == name and item["is_dir"])["id"]
        image = next(
            item
            for item in lin.get("/api/files", params={"folder": parent}).json()["data"]["items"]
            if item["name"] == "首页_深色模式.png"
        )

        response = lin.get(f"/thumb/{image['id']}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/")
    assert len(response.content) > 100
    assert response.content.startswith(b"\x89PNG")

    import io

    from PIL import Image

    with Image.open(io.BytesIO(response.content)) as thumb:
        assert 0 < thumb.width <= 480
        assert 0 < thumb.height <= 480

    with httpx.Client(base_url=base_url, timeout=10) as chen:
        chen.post("/api/auth/login", json={"email": "chen.shu@team.dev", "password": "zhiyuan2026"})
        forbidden = chen.get(f"/thumb/{image['id']}")

    assert forbidden.status_code == 404, "他人私有图片的缩略图必须 404（不泄露存在性）"
