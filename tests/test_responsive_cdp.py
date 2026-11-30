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
被测形态是**分离部署的真实形态**：另起一个 uvicorn 进程（临时种子库 + 临时存储 +
随机端口）只提供 API，再由 `static_host.StaticHost` 托管 `frontend/dist` 并把
`/api`、`/thumb` 反代过去 —— 浏览器访问的是这个静态站点。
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
import warnings
from pathlib import Path

import httpx
import pytest

pytest.importorskip("websockets", reason="需要 websockets 作为 CDP 客户端")
import websockets  # noqa: E402

from static_host import StaticHost  # noqa: E402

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


# 测试脚手架不该继承外部代理配置：本机或 CI 上若残留 `HTTP_PROXY`（哪怕是个死地址），
# httpx 会把这些 127.0.0.1 的请求也交给代理，于是同一份代码在不同机器的环境变量下
# 表现不同——这本身就是最坏的一类不确定性。所以本文件所有访问本地服务的 httpx 调用
# 都显式 `trust_env=False`：只认真实网络，不认环境里的代理开关。


def _wait_http(url: str, *, timeout: float = 40.0, expect_json: bool = True) -> object:
    """轮询直到 URL 返回 200；`expect_json` 决定是否解析 JSON 并返回。

    后端探活用 JSON（`/healthz`），静态站点探活只要 200（返回的是 HTML）。
    """
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            response = httpx.get(url, timeout=2, trust_env=False)
            if response.status_code == 200:
                return response.json() if expect_json else response.text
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


async def _wait_until(cdp: CDP, expression: str, *, timeout: float = 12.0) -> bool:
    """轮询一段返回布尔的 JS 表达式，直到为真。

    树是懒加载的：点击目录后子节点要等一次 `/api/files` 往返才出现，
    在线保存也要等 `PUT` + 重新 `GET content` —— 这些都是异步的，
    直接断言会拿到"点完还没渲染"的中间态。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await cdp.evaluate(expression) is True:
            await asyncio.sleep(0.25)  # 给 Vue 的下一帧回流留时间
            return True
        await asyncio.sleep(0.1)
    return False


async def _open_page(browser: dict) -> tuple[CDP, object]:
    """新建一个 target 并建立 CDP WebSocket。"""
    target = httpx.put(
        f"{browser['http']}/json/new?about:blank", timeout=10, trust_env=False
    ).json()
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
    backend_url = f"http://127.0.0.1:{port}"
    host = None
    try:
        _wait_http(f"{backend_url}/healthz")

        # 后端只回 JSON，页面得由前端产物自己提供：起一个"静态站点 + /api 反代"，
        # 浏览器访问的是这个（这才是分离后的真实部署形态）。
        dist = PROJECT_ROOT / "frontend" / "dist"
        if not (dist / "index.html").is_file():
            pytest.skip("缺少前端产物：请先 cd frontend && npm run build")
        host = StaticHost(dist, backend_url, _free_port()).start()
        base_url = f"http://127.0.0.1:{host.port}"
        _wait_http(f"{base_url}/", expect_json=False)

        # 会话 Cookie：与浏览器里 `fetch('/api/auth/login')` 得到的是同一种东西
        tokens: dict[str, dict[str, str]] = {"anonymous": {}}
        for label, email in (
            ("lin", "lin@zhiyuan.dev"),
            ("admin", "admin@zhiyuan.dev"),
            # 陈舒：设计共建里是 editor（普通成员），作业投递箱里是 owner ——
            # 一张页面里同时存在「退出」与「转让/解散」两种菜单，正好验权限分流。
            ("chen", "chen.shu@team.dev"),
        ):
            with httpx.Client(base_url=base_url, timeout=10, trust_env=False) as client:
                login = client.post(
                    "/api/auth/login", json={"email": email, "password": "zhiyuan2026"}
                )
                assert login.status_code == 200, f"{email} 登录失败：{login.text[:200]}"
                assert login.json()["data"]["ok"] is True
                tokens[label] = {"zsid": login.cookies["zsid"]}

        # 邀请落地页需要一条真实存在的邀请：`space_invite` 种子为空（由用户现生成），
        # 所以这里用 lin（空间 1 的 owner）走接口造一条，供 /join/{code} 路由用。
        with httpx.Client(
            base_url=base_url, timeout=10, cookies=tokens["lin"], trust_env=False
        ) as client:
            made = client.post(
                "/api/spaces/1/invites",
                json={"role": "viewer", "expires_in_days": 7},
                headers={"Origin": base_url},
            )
            assert made.status_code == 200, f"造邀请失败：{made.text[:200]}"
            invite_code = made.json()["data"]["invite"]["code"]

        # 静态站点必须能把任意前端路由回落到 index.html，否则浏览器里只会看到 404
        if httpx.get(f"{base_url}/space", trust_env=False).status_code != 200:
            pytest.skip("静态站点无法返回 SPA 壳")

        yield {
            "base_url": base_url,
            "backend_url": backend_url,
            "tokens": tokens,
            "invite_code": invite_code,
        }
    finally:
        if host is not None:
            host.stop()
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


#: 一次挂载尝试要抓的诊断量。`boot` 是 `#boot` 的**文字**：
#: 启动链卡住时前端会把错误写回这一层（`frontend/src/main.js:57-68`），
#: 抓不到文字就只能看到一句"未置位"，永远判不出是产物 404 还是接口挂住。
_STATE_JS = """JSON.stringify({
  title: document.title,
  shellLength: (document.querySelector('#app') || {}).innerHTML
    ? document.querySelector('#app').innerHTML.length : 0,
  bootGone: !document.getElementById('boot'),
  path: location.pathname,
  boot: ((document.getElementById('boot') || {}).textContent || '')
    .replace(/\\s+/g, ' ').trim().slice(0, 160),
  errors: window.__qaErrors || []
})"""


def _snapshot(path: str, ready: bool, seconds: float, state: dict) -> dict:
    """把一次挂载尝试的「就绪与否 + 诊断」拍平成一条快照。"""
    return {
        "path": path,
        "ready": ready,
        "seconds": round(seconds, 2),
        "title": state.get("title", ""),
        "shell_length": state.get("shellLength", 0),
        "boot_gone": state.get("bootGone", False),
        "location_path": state.get("path", ""),
        "boot": state.get("boot", ""),
        "errors": state.get("errors") or [],
    }


def _format_attempt(index: int, attempt: dict) -> str:
    """把一条尝试快照格式化成断言消息里的一段（失败时直接可判根因）。"""
    return (
        f"  第 {index} 次：ready={attempt['ready']} 耗时={attempt['seconds']}s "
        f"#app={attempt['shell_length']} 字符 "
        f"bootGone={attempt['boot_gone']} location={attempt['location_path']!r}\n"
        f"    #boot={attempt['boot']!r}\n"
        f"    __qaErrors={attempt['errors']!r}"
    )


async def _visit(cdp: CDP, site: dict, path: str, identity: str) -> dict:
    """访问一条路由并抓一次诊断快照（计时含导航 + 等挂载）。"""
    await cdp.set_cookies(site["base_url"], site["tokens"][identity])
    started = time.monotonic()
    await cdp.goto(site["base_url"] + path)
    ready = await cdp.wait_ready()
    elapsed = time.monotonic() - started
    state = json.loads(await cdp.evaluate(_STATE_JS))
    return _snapshot(path, ready, elapsed, state)


async def _render_all(site: dict, browser: dict) -> list[dict]:
    cdp, ws = await _open_page(browser)
    results: list[dict] = []
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        for path, identity, _expected_title in ROUTES:
            attempts = [await _visit(cdp, site, path, identity)]
            if not attempts[0]["ready"]:
                # 12s 对 ≈0.9s/条 是 13 倍余量，超时意味着启动链**卡住**而不是慢。
                # 可能路径有三条，**目前都还没有被实证观测到**：
                #   a) 构建产物窗口期：`index-*.js` 404 → `main.js` 根本不执行，
                #      `#boot` 停在原始文案（推理，无实例；曾怀疑的那次 dist 异常
                #      已查明是变异测试的人为残留，与本路径无关）；
                #   b) `auth.bootstrap()` 的一次网络往返挂住（`#boot` 会出现
                #      "页面初始化失败…"）；
                #   c) `router.isReady()` 在等一个永不 resolve 的守卫（`#boot` 仍是原文案）。
                # 三者只能靠 `#boot` 文本区分，所以先补一次重试当第二层，
                # 但**必须留痕**：`strict=False` 式"两态皆绿"的教训不能再犯。
                attempts.append(await _visit(cdp, site, path, identity))
                if attempts[1]["ready"]:
                    warnings.warn(
                        f"{path} 首次挂载未就绪（耗时 {attempts[0]['seconds']}s，"
                        f"#boot={attempts[0]['boot']!r}，"
                        f"__qaErrors={attempts[0]['errors']!r}），"
                        f"重试后成功（{attempts[1]['seconds']}s）——"
                        "说明启动链卡顿过一次：请排查构建产物漂移或慢接口。",
                        RuntimeWarning,
                        stacklevel=1,
                    )
            last = attempts[-1]
            results.append(
                {
                    "path": path,
                    "ready": last["ready"],
                    "attempts": attempts,
                    "title": last["title"],
                    "shellLength": last["shell_length"],
                    "bootGone": last["boot_gone"],
                    "errors": last["errors"],
                }
            )
    finally:
        await ws.close()
    return results


def test_all_17_routes_render_in_real_browser(live_site, cdp_browser):
    """17 条路由真的被 Vue 渲染出来：挂载完成、#app 有内容、标题正确、无 console.error。"""
    results = asyncio.run(_render_all(live_site, cdp_browser))

    table = "\n".join(
        f"{row['path']:<20} ready={row['ready']!s:<5} tries={len(row['attempts'])} "
        f"len={row['shellLength']:<6} title={row['title']!r:<22} "
        f"errors={row['errors'][:1]}"
        for row in results
    )
    print("\nSPA 渲染冒烟结果：\n" + table)

    assert len(results) == len(ROUTES), "覆盖的页面数与路由表不一致"

    for row, (path, _identity, expected_title) in zip(results, ROUTES):
        allowed = (expected_title,) if isinstance(expected_title, str) else expected_title
        assert row["ready"] is True, (
            f"{path} 未挂载完成：__APP_READY__ 未置位（共 {len(row['attempts'])} 次尝试，"
            "两次都没等到就绪即判红，诊断如下）\n"
            + "\n".join(
                _format_attempt(index, attempt)
                for index, attempt in enumerate(row["attempts"], start=1)
            )
        )
        assert row["shellLength"] > 100, f"{path} 的 #app 里没有实质内容（只有空壳）"
        assert row["bootGone"] is True, f"{path} 的首屏 loading #boot 未被移除"
        assert any(title in row["title"] for title in allowed), (
            f"{path} 的 document.title 应含 {allowed} 之一，实际 {row['title']!r}"
        )
        assert row["errors"] == [], f"{path} 有前端错误：{row['errors']}"


async def _join_page_state(site: dict, browser: dict) -> dict:
    """匿名打开邀请落地页，抓关键文案。"""
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["anonymous"])
        await cdp.goto(f"{site['base_url']}/join/{site['invite_code']}")
        ready = await cdp.wait_ready()
        state = await cdp.evaluate(
            """JSON.stringify({
                 title: document.title,
                 cardText: (document.querySelector('.join-card') || {}).innerText || '',
                 button: (document.querySelector('.join-card .btn--primary') || {}).innerText || '',
                 hint: (document.querySelector('.join-card__hint') || {}).innerText || '',
                 errors: window.__qaErrors || []
               })"""
        )
        return {"ready": ready, **json.loads(state)}
    finally:
        await ws.close()


def test_join_page_renders_for_anonymous(live_site, cdp_browser):
    """`/join/{code}` 免登录可看：空间名 + 邀请人 + 角色 + "登录后加入"。"""
    state = asyncio.run(_join_page_state(live_site, cdp_browser))

    assert state["ready"] is True, "/join 未挂载完成"
    assert "邀请加入" in state["title"], f"标题应含「邀请加入」，实际 {state['title']!r}"
    assert "设计共建" in state["cardText"], f"卡片应显示空间名，实际 {state['cardText']!r}"
    assert "邀请你加入" in state["cardText"], "卡片应显示邀请人与角色"
    assert "登录后加入" in state["button"], f"未登录时主按钮文案应为「登录后加入」，实际 {state['button']!r}"
    assert "登录后会自动回到这个页面" in state["hint"], "应提示登录后回流"
    # 未登录不该看到成员/配额这类成员才可见的信息
    assert "成员" not in state["cardText"] or "成员数" not in state["cardText"]
    assert state["errors"] == [], f"/join 有前端错误：{state['errors']}"


async def _space_tabs_state(site: dict, browser: dict) -> dict:
    """在空间详情页依次切三个 tab，数各自的特征节点。

    文件 tab 在树形改造后不再是「目录树 + 表格」两栏，而是**左树 + 右预览**，
    且树是懒加载的（根层只返回一层）。因此这里额外做两步：
    ① 点开第一个目录，断言可见行数变多（证明懒加载真的生效）；
    ② 点一个文件行，断言右栏标题等于该行文件名（证明预览被真正驱动）。
    """
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(f"{site['base_url']}/spaces/1")
        assert await cdp.wait_ready(), "/spaces/1 未就绪"

        counts = {}
        for index, key in enumerate(("files", "members", "links")):
            await cdp.evaluate(
                f"document.querySelectorAll('.space-tabs__item')[{index}].click()"
            )
            await asyncio.sleep(0.5)
            counts[key] = json.loads(
                await cdp.evaluate(
                    """JSON.stringify({
                         tabs: document.querySelectorAll('.space-tabs__item').length,
                         tree: document.querySelectorAll('.explorer__tree').length,
                         explorer: document.querySelectorAll('.explorer').length,
                         preview: document.querySelectorAll('.explorer__preview').length,
                         invitePanel: document.querySelectorAll('.invite-panel').length,
                         rows: document.querySelectorAll('.tree-row').length,
                         dirs: document.querySelectorAll('.tree-row--dir').length,
                         files: document.querySelectorAll('.tree-row:not(.tree-row--dir)').length,
                         legacyRows: document.querySelectorAll('.explorer tbody tr').length,
                         links: document.querySelectorAll('.space-links__head').length
                       })"""
                )
            )
            if index == 0:
                counts[key].update(await _expand_and_preview(cdp))

        counts["errors"] = json.loads(
            await cdp.evaluate("JSON.stringify(window.__qaErrors || [])")
        )
        return counts
    finally:
        await ws.close()


async def _expand_and_preview(cdp: CDP) -> dict:
    """展开第一个目录并预览第一个文件行，返回实测数据。

    目录必须**先展开**再挑文件：空间根层只挂着 1 个目录（`设计稿`），
    展开前树里根本没有文件行。

    Args:
        cdp: CDP 客户端。

    Returns:
        `{rowsInitial, rowsExpanded, grown, dirsExpanded, clickedName, clickedTitle}`
    """
    before = json.loads(
        await cdp.evaluate(
            "JSON.stringify({rows: document.querySelectorAll('.tree-row').length})"
        )
    )
    opened = await cdp.evaluate(
        """(() => {
             const dir = document.querySelector('.tree-row--dir');
             if (!dir) return false;
             const nameBtn = dir.querySelector('.tree-row__name-btn');
             if (!nameBtn) return false;
             nameBtn.click();
             return true;
           })()"""
    )
    assert opened is True, "树里找不到可展开的目录行（.tree-row--dir）"

    grown = await _wait_until(
        cdp, f"document.querySelectorAll('.tree-row').length > {before['rows']}"
    )
    after = json.loads(
        await cdp.evaluate(
            """JSON.stringify({
                 rows: document.querySelectorAll('.tree-row').length,
                 dirs: document.querySelectorAll('.tree-row--dir').length,
                 expandedDirs: document.querySelectorAll('.tree-row--dir .tree-row__chevron').length
               })"""
        )
    )

    clicked = json.loads(
        await cdp.evaluate(
            """(() => {
                 const row = document.querySelector('.tree-row:not(.tree-row--dir)');
                 if (!row) return JSON.stringify({name: '', title: ''});
                 const name = (row.querySelector('.tree-row__name') || {}).textContent || '';
                 row.scrollIntoView({block: 'center'});
                 row.click();
                 return JSON.stringify({name: name.trim(), title: ''});
               })()"""
        )
    )
    if clicked["name"]:
        await _wait_until(
            cdp, "document.querySelectorAll('.explorer__preview-title').length === 1"
        )
        clicked["title"] = (
            await cdp.evaluate(
                "(document.querySelector('.explorer__preview-title') || {}).textContent || ''"
            )
        ).strip()

    return {
        "rowsInitial": before["rows"],
        "rowsExpanded": after["rows"],
        "grown": grown,
        "dirsExpanded": after["dirs"],
        "clickedName": clicked["name"],
        "clickedTitle": clicked["title"],
    }


def test_space_detail_three_tabs(live_site, cdp_browser):
    """空间详情三 tab 都能渲染：文件（左树 + 右预览）/ 成员与权限 / 共享链接。

    树形改造后的语义（替代原来的「`.explorer tbody tr` 有数据行」）：
    根层至少 1 行 → 点开目录后行数变多 → 点文件行后右栏标题等于文件名。
    """
    state = asyncio.run(_space_tabs_state(live_site, cdp_browser))

    print("\n空间详情三 tab 实测：" + json.dumps(state, ensure_ascii=False))

    assert state["files"]["tabs"] == 3, f"应有 3 个 tab，实际 {state['files']['tabs']}"
    # 文件 tab：左树 + 右预览（不再是「目录树 + 表格」）
    assert state["files"]["explorer"] == 1, "文件 tab 应渲染文件浏览器"
    assert state["files"]["tree"] == 1, "文件 tab 应有左侧目录树"
    assert state["files"]["preview"] == 1, "文件 tab 应有右侧预览栏"
    assert state["files"]["rows"] >= 1, "文件 tab 的树里应至少有一行（根层）"
    assert state["files"]["legacyRows"] == 0, "树形改造后不应再有表格行"
    # 懒加载：展开目录后可见行数必须变多
    assert state["files"]["grown"] is True, (
        f"展开目录后行数没有增加（{state['files']['rowsInitial']} → "
        f"{state['files']['rowsExpanded']}），懒加载可能失效"
    )
    assert state["files"]["rowsExpanded"] > state["files"]["rowsInitial"], (
        "展开目录后可见行数应严格增加"
    )
    # 预览：点文件行后右栏标题必须是该行文件名
    assert state["files"]["clickedName"], "展开后的目录里应有文件行可供预览"
    assert state["files"]["clickedTitle"] == state["files"]["clickedName"], (
        f"右栏标题应等于被点行的文件名：{state['files']['clickedTitle']!r} != "
        f"{state['files']['clickedName']!r}"
    )
    # 成员与权限 tab：邀请面板
    assert state["members"]["invitePanel"] == 1, "成员 tab 应渲染邀请面板"
    assert state["members"]["explorer"] == 0, "离开文件 tab 后浏览器应被卸载"
    # 共享链接 tab
    assert state["links"]["links"] == 1, "共享链接 tab 应渲染链接区"
    assert state["errors"] == [], f"空间详情页有前端错误：{state['errors']}"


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
    with httpx.Client(base_url=base_url, timeout=10, trust_env=False) as lin:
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

    with httpx.Client(base_url=base_url, timeout=10, trust_env=False) as chen:
        chen.post("/api/auth/login", json={"email": "chen.shu@team.dev", "password": "zhiyuan2026"})
        forbidden = chen.get(f"/thumb/{image['id']}")

    assert forbidden.status_code == 404, "他人私有图片的缩略图必须 404（不泄露存在性）"


# ---------------------------------------------------------------------------
# 4. 文件树 + 预览 + 查看/编辑窗口（D2 云空间 / D4 空间详情共用 FileExplorer）
# ---------------------------------------------------------------------------

# 在线编辑必须挑**有真实字节**的文本文件：种子里的 `root_00X.md` 只有元数据，
# `read_content()` 会把它判成 placeholder（`editable=false`），窗口里点不出「在线编辑」。
EDITABLE_TEXT_FILE = "周会纪要.md"
NEW_DOC_NAME = "QA新建表格"


def _row_exists_js(name: str) -> str:
    """「树里存在该名字的行」的 JS 布尔表达式。"""
    return (
        "Array.from(document.querySelectorAll('.tree-row__name'))"
        f".some((node) => node.textContent.trim() === {json.dumps(name, ensure_ascii=False)})"
    )


def _click_in_bar_js(bar_selector: str, label: str) -> str:
    """在指定动作条里按文案点按钮。

    Args:
        bar_selector: `.explorer__preview-actions`（右栏）或 `.viewer__actions`（窗口）。
        label: 按钮文案（预览 / 在线编辑 / 保存 / 取消 / 删除…）。
    """
    return (
        "(() => {"
        f"  const label = {json.dumps(label, ensure_ascii=False)};"
        f"  const bar = document.querySelector({json.dumps(bar_selector)});"
        "  if (!bar) return 'no-bar';"
        "  const btn = Array.from(bar.querySelectorAll('button, a'))"
        "    .find((item) => item.textContent.trim() === label);"
        "  if (!btn) return 'no-button';"
        "  btn.click();"
        "  return 'ok';"
        "})()"
    )


def _click_in_actions_js(label: str) -> str:
    """在右栏 `.explorer__preview-actions` 里按文案点按钮（预览 / 删除…）。"""
    return _click_in_bar_js(".explorer__preview-actions", label)


def _click_in_viewer_js(label: str) -> str:
    """在查看窗口 `.viewer__actions` 里按文案点按钮（在线编辑 / 保存…）。"""
    return _click_in_bar_js(".viewer__actions", label)


def _set_editor_js(text: str) -> str:
    """给窗口里的 textarea 赋值并派发 `input`（Vue 的 v-model 只认事件，改 value 不生效）。"""
    return (
        "(() => {"
        "  const el = document.querySelector('.viewer__editor');"
        "  if (!el) return 'no-editor';"
        f"  el.value = {json.dumps(text, ensure_ascii=False)};"
        "  el.dispatchEvent(new Event('input', { bubbles: true }));"
        "  return 'ok';"
        "})()"
    )


PREVIEW_STATE_JS = (
    "JSON.stringify({"
    "  title: ((document.querySelector('.explorer__preview-title') || {}).textContent || '').trim(),"
    "  text: ((document.querySelector('.explorer__preview .fp__text') || {}).textContent || ''),"
    "  viewer: document.querySelectorAll('.viewer').length,"
    "  viewerTitle: ((document.querySelector('.viewer__title') || {}).textContent || '').trim(),"
    "  viewerText: ((document.querySelector('.viewer .fp__text') || {}).textContent || ''),"
    "  viewerSheetCells: document.querySelectorAll('.viewer .fp__sheet-cell').length,"
    "  editor: document.querySelectorAll('.viewer__editor').length,"
    "  hasPreviewButton: Array.from("
    "    document.querySelectorAll('.explorer__preview-actions button')"
    "  ).some((btn) => btn.textContent.trim() === '预览'),"
    "  hasEditButton: Array.from("
    "    document.querySelectorAll('.viewer__actions button')"
    "  ).some((btn) => btn.textContent.trim() === '在线编辑')"
    "})"
)


async def _drive_tree_state(site: dict, browser: dict) -> dict:
    """打开 `/drive`，走一遍「展开目录 → 右栏预览 → 开窗 → 在线编辑 → 保存 → 原样写回」。

    改造后的交互链路（原先是"右栏里直接切成 textarea"）：
    右栏只读预览 → 点「预览」开窗 → 窗口里点「在线编辑」→ 保存 → 关闭窗口。
    因此断言分成两段：右栏（`.explorer__preview`）与窗口（`.viewer`）。
    """
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + "/drive")
        assert await cdp.wait_ready(), "/drive 未就绪"
        assert await _wait_until(cdp, "document.querySelectorAll('.tree-row').length >= 5"), (
            "云空间的根层树没有渲染出足够行（>=5）"
        )

        initial = json.loads(
            await cdp.evaluate(
                """JSON.stringify({
                     explorer: document.querySelectorAll('.explorer').length,
                     tree: document.querySelectorAll('.explorer__tree').length,
                     preview: document.querySelectorAll('.explorer__preview').length,
                     rows: document.querySelectorAll('.tree-row').length,
                     dirs: document.querySelectorAll('.tree-row--dir').length
                   })"""
            )
        )

        # ① 懒加载：点开第一个目录，可见行数必须变多
        opened = await cdp.evaluate(
            "(() => {"
            "  const dir = document.querySelector('.tree-row--dir');"
            "  if (!dir) return false;"
            "  const nameBtn = dir.querySelector('.tree-row__name-btn');"
            "  if (!nameBtn) return false;"
            "  nameBtn.click();"
            "  return true;"
            "})()"
        )
        assert opened is True, "树里找不到目录行（.tree-row--dir）"
        grown = await _wait_until(
            cdp, f"document.querySelectorAll('.tree-row').length > {initial['rows']}"
        )
        expanded_rows = await cdp.evaluate(
            "document.querySelectorAll('.tree-row').length"
        )

        # ② 预览一个真实文本文件（按名字定位，避免撞上只有元数据的占位 .md）
        selected = await cdp.evaluate(
            "(() => {"
            f"  const name = {json.dumps(EDITABLE_TEXT_FILE, ensure_ascii=False)};"
            "  const rows = Array.from("
            "    document.querySelectorAll('.tree-row:not(.tree-row--dir)')"
            "  );"
            "  const target = rows.find((row) => ("
            "    (row.querySelector('.tree-row__name') || {}).textContent || ''"
            "  ).trim() === name);"
            "  if (!target) return false;"
            "  target.scrollIntoView({ block: 'center' });"
            "  target.click();"
            "  return true;"
            "})()"
        )
        assert selected is True, f"云空间根层树里找不到文本文件 {EDITABLE_TEXT_FILE}"
        assert await _wait_until(
            cdp, "document.querySelectorAll('.explorer__preview .fp__text').length === 1"
        ), f"右栏没有为 {EDITABLE_TEXT_FILE} 渲染只读文本区"

        read_only = json.loads(await cdp.evaluate(PREVIEW_STATE_JS))
        original_text = read_only["text"]
        assert read_only["viewer"] == 0, "未点「预览」时不应出现查看窗口"

        # ③ 点「预览」开窗：窗口标题等于文件名、正文等于右栏文本
        assert await cdp.evaluate(_click_in_actions_js("预览")) == "ok", (
            "右栏动作条里没有「预览」按钮"
        )
        assert await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 1"), (
            "点「预览」后没有弹出查看窗口"
        )
        windowed = json.loads(await cdp.evaluate(PREVIEW_STATE_JS))
        assert windowed["viewerTitle"] == EDITABLE_TEXT_FILE, (
            f"窗口标题应为 {EDITABLE_TEXT_FILE}，实际 {windowed['viewerTitle']!r}"
        )
        assert windowed["viewerText"] == original_text, "窗口正文应与右栏预览一致"

        # ④ 窗口里进编辑态：只读文本消失、textarea 出现
        assert await cdp.evaluate(_click_in_viewer_js("在线编辑")) == "ok", (
            "窗口动作条里没有「在线编辑」按钮"
        )
        assert await _wait_until(
            cdp, "document.querySelectorAll('.viewer__editor').length === 1"
        ), "点「在线编辑」后窗口里没有出现编辑框"
        editor_mode = json.loads(await cdp.evaluate(PREVIEW_STATE_JS))

        # ⑤ 写标记并保存（直接设 value + 派发 input，不逐字 insertText）
        marker = f"QA 回归写入 {int(time.time())}"
        new_text = original_text.rstrip("\n") + "\n" + marker + "\n"
        assert await cdp.evaluate(_set_editor_js(new_text)) == "ok", "找不到编辑框"
        assert await cdp.evaluate(_click_in_viewer_js("保存")) == "ok", "编辑态里没有「保存」按钮"
        assert await _wait_until(
            cdp, "document.querySelectorAll('.viewer__editor').length === 0", timeout=20
        ), "保存后仍停留在编辑态（PUT 可能失败）"
        saved = json.loads(await cdp.evaluate(PREVIEW_STATE_JS))

        # ⑥ 还原原文本（不给演示库留脏数据）
        assert await cdp.evaluate(_click_in_viewer_js("在线编辑")) == "ok", "无法再次进入编辑态"
        assert await _wait_until(
            cdp, "document.querySelectorAll('.viewer__editor').length === 1"
        ), "第二次进入编辑态失败"
        assert await cdp.evaluate(_set_editor_js(original_text)) == "ok", "还原时找不到编辑框"
        assert await cdp.evaluate(_click_in_viewer_js("保存")) == "ok", "还原时没有「保存」按钮"
        assert await _wait_until(
            cdp, "document.querySelectorAll('.viewer__editor').length === 0", timeout=20
        ), "还原保存后仍停留在编辑态"
        restored = json.loads(await cdp.evaluate(PREVIEW_STATE_JS))

        # ⑦ 关闭窗口：Esc 与「×」都能关（这里点 ×，Esc 由下面的用例覆盖）
        assert await cdp.evaluate(
            "(() => {"
            "  const btn = document.querySelector('.viewer__actions .btn--icon');"
            "  if (!btn) return 'no-close';"
            "  btn.click();"
            "  return 'ok';"
            "})()"
        ) == "ok", "窗口里没有关闭按钮"
        closed = await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 0", timeout=10)

        return {
            **initial,
            "grown": grown,
            "rowsExpanded": expanded_rows,
            "title": read_only["title"],
            "textLen": len((original_text or "").strip()),
            "hasPreviewButton": read_only["hasPreviewButton"],
            "viewerOpened": windowed["viewer"] == 1,
            "viewerTextMatches": windowed["viewerText"] == original_text,
            "hasEditButton": windowed["hasEditButton"],
            "editorOpen": editor_mode["editor"] == 1,
            "textGoneWhileEditing": editor_mode["viewerText"] == "",
            "marker": marker,
            "savedText": saved["viewerText"],
            "restoredText": restored["viewerText"],
            "closed": closed,
            "errors": json.loads(
                await cdp.evaluate("JSON.stringify(window.__qaErrors || [])")
            ),
        }
    finally:
        await ws.close()


def test_drive_tree_preview_and_online_edit(live_site, cdp_browser):
    """`/drive`：树懒加载 + 右栏预览 + 开窗在线编辑写入并原样写回。

    数据安全：全程跑在 `live_site` 的临时库 / 临时存储上（不是 8000/8010 的开发库）。
    """
    state = asyncio.run(_drive_tree_state(live_site, cdp_browser))

    print("\n/drive 树与在线编辑实测：" + json.dumps(
        {key: value for key, value in state.items() if key != "savedText"},
        ensure_ascii=False,
    ))

    assert state["explorer"] == 1, "云空间应渲染 .explorer"
    assert state["tree"] == 1, "云空间应有 .explorer__tree"
    assert state["preview"] == 1, "云空间应有 .explorer__preview"
    assert state["rows"] >= 5, f"根层应有 >=5 行，实际 {state['rows']}"
    assert state["dirs"] >= 1, f"根层应有 >=1 个目录行，实际 {state['dirs']}"

    assert state["grown"] is True, (
        f"点开目录后可见行数没变多（{state['rows']} → {state['rowsExpanded']}），懒加载失效"
    )
    assert state["rowsExpanded"] > state["rows"], "展开目录后行数应严格增加"

    assert state["title"] == EDITABLE_TEXT_FILE, (
        f"右栏标题应为 {EDITABLE_TEXT_FILE}，实际 {state['title']!r}"
    )
    assert state["textLen"] > 0, "文本文件在右栏应有非空内容"
    assert state["hasPreviewButton"] is True, "右栏动作条应显示「预览」（在线编辑已移进窗口）"

    assert state["viewerOpened"] is True, "点「预览」后应打开 .viewer 窗口"
    assert state["viewerTextMatches"] is True, "窗口正文应与右栏预览一致"
    assert state["hasEditButton"] is True, "有真实内容的文本文件在窗口里应显示「在线编辑」"

    assert state["editorOpen"] is True, "点「在线编辑」后应出现 .viewer__editor"
    assert state["textGoneWhileEditing"] is True, "编辑态下窗口里的只读正文应消失"

    assert state["marker"] in state["savedText"], (
        f"保存后窗口正文应包含写入标记 {state['marker']!r}，实际 {state['savedText']!r}"
    )
    assert state["restoredText"].strip(), "还原保存后窗口正文不应为空"
    assert state["restoredText"].strip() == state["savedText"].replace(
        state["marker"], ""
    ).strip(), "原样写回后内容应与首次保存的原文一致"
    assert state["closed"] is True, "点关闭后 .viewer 应卸载"

    assert state["errors"] == [], f"/drive 有前端错误：{state['errors']}"


async def _create_doc_state(site: dict, browser: dict) -> dict:
    """打开 `/drive`，用「新建」创建一份 Excel，验证出现在树里且可预览，最后删掉。"""
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + "/drive")
        assert await cdp.wait_ready(), "/drive 未就绪"
        assert await _wait_until(cdp, "document.querySelectorAll('.tree-row').length >= 5"), (
            "云空间根层树未渲染"
        )

        # ① 工具栏「新建」→ 卡片刻必须出现 5 种类型
        opened = await cdp.evaluate(
            "(() => {"
            "  const bar = document.querySelector('.explorer__toolbar');"
            "  if (!bar) return 'no-toolbar';"
            "  const btn = Array.from(bar.querySelectorAll('button'))"
            "    .find((item) => item.textContent.includes('新建'));"
            "  if (!btn) return 'no-button';"
            "  btn.click();"
            "  return 'ok';"
            "})()"
        )
        assert opened == "ok", "工具栏里没有「新建」按钮"
        assert await _wait_until(
            cdp, "document.querySelectorAll('.new-doc__type').length === 5"
        ), "新建弹窗没有渲染 5 张类型卡"
        target_hint = (
            await cdp.evaluate(
                "((document.querySelector('.new-doc__target') || {}).textContent || '').trim()"
            )
        ).strip()

        # ② 选 Excel 卡 → 填名字 → 提交
        picked = await cdp.evaluate(
            "(() => {"
            "  const card = Array.from(document.querySelectorAll('.new-doc__type'))"
            "    .find((item) => item.textContent.includes('Excel'));"
            "  if (!card) return 'no-card';"
            "  card.click();"
            "  return 'ok';"
            "})()"
        )
        assert picked == "ok", "新建弹窗里没有 Excel 类型卡"
        active_label = (
            await cdp.evaluate(
                "((document.querySelector('.new-doc__type--active') || {}).textContent || '').trim()"
            )
        ).strip()
        filled = await cdp.evaluate(
            "(() => {"
            "  const input = document.querySelector('.modal-card__body .field__input');"
            "  if (!input) return 'no-input';"
            f"  input.value = {json.dumps(NEW_DOC_NAME, ensure_ascii=False)};"
            "  input.dispatchEvent(new Event('input', { bubbles: true }));"
            "  return input.value;"
            "})()"
        )
        assert filled == NEW_DOC_NAME, f"名称输入框未写入，实际 {filled!r}"
        assert await cdp.evaluate(
            "(() => {"
            "  const btn = document.querySelector('.modal-card__foot .btn--primary');"
            "  if (!btn) return 'no-submit';"
            "  btn.click();"
            "  return 'ok';"
            "})()"
        ) == "ok", "新建弹窗没有「创建」按钮"

        # ③ 树里出现 `QA新建表格.xlsx`，右栏渲染成表格（列标 + 行号 + 网格）
        assert await _wait_until(cdp, _row_exists_js(NEW_DOC_NAME + ".xlsx"), timeout=20), (
            f"提交后树里没有出现 {NEW_DOC_NAME}.xlsx"
        )
        assert await _wait_until(
            cdp, "document.querySelectorAll('.explorer__preview .fp__sheet').length === 1", timeout=20
        ), "新建的 Excel 没有在右栏渲染成表格"
        preview = json.loads(await cdp.evaluate(PREVIEW_STATE_JS))
        sheet = json.loads(
            await cdp.evaluate(
                """JSON.stringify({
                     cells: document.querySelectorAll('.explorer__preview .fp__sheet-cell').length,
                     cols: Array.from(
                       document.querySelectorAll('.explorer__preview .fp__sheet-col')
                     ).map((node) => node.textContent.trim()),
                     firstRow: Array.from(
                       document.querySelectorAll(
                         '.explorer__preview .fp__sheet tbody tr:first-child .fp__sheet-cell'
                       )
                     ).map((node) => node.textContent.trim())
                   })"""
            )
        )

        # ④ 开窗：表格在窗口里同样渲染成网格（不是一堆制表符）
        assert await cdp.evaluate(_click_in_actions_js("预览")) == "ok", "右栏没有「预览」按钮"
        assert await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 1", timeout=20), (
            "点「预览」后没有弹出查看窗口"
        )
        windowed = json.loads(await cdp.evaluate(PREVIEW_STATE_JS))

        # ⑤ 收尾：先关窗，再删掉刚建的文件（进回收站，仍在临时库里）
        await cdp.evaluate(
            "(() => {"
            "  const btn = document.querySelector('.viewer__actions .btn--icon');"
            "  if (btn) btn.click();"
            "})()"
        )
        assert await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 0", timeout=10)
        assert await cdp.evaluate(_click_in_actions_js("删除")) == "ok", "预览动作条里没有「删除」按钮"
        assert await _wait_until(
            cdp, "document.querySelectorAll('.modal-card__foot .btn--danger').length === 1"
        ), "删除确认框没有出现"
        await cdp.evaluate("document.querySelector('.modal-card__foot .btn--danger').click()")
        removed = await _wait_until(
            cdp, f"!{_row_exists_js(NEW_DOC_NAME + '.xlsx')}", timeout=20
        )

        return {
            "typeCards": 5,
            "targetHint": target_hint,
            "activeLabel": active_label,
            "rowCreated": True,
            "title": preview["title"],
            "sheetCells": sheet["cells"],
            "sheetCols": sheet["cols"],
            "firstRow": sheet["firstRow"],
            "viewerSheetCells": windowed["viewerSheetCells"],
            "cleanedUp": removed,
            "errors": json.loads(
                await cdp.evaluate("JSON.stringify(window.__qaErrors || [])")
            ),
        }
    finally:
        await ws.close()


def test_create_word_document_from_tree(live_site, cdp_browser):
    """`/drive` 新建 Excel：树里出现 `QA新建表格.xlsx`、右栏渲染成表格、跑完自行删除。

    该用例会往**临时库**写一条数据（`live_site` 的 tmp 库，不是开发库），
    并在末尾用「删除」清掉；即使删除失败，临时库也会随 fixture 一起销毁。
    """
    state = asyncio.run(_create_doc_state(live_site, cdp_browser))

    print("\n/drive 新建 Excel 实测：" + json.dumps(state, ensure_ascii=False))

    assert state["typeCards"] == 5, "新建弹窗应有 5 张类型卡"
    assert "将创建在" in state["targetHint"], f"弹窗应提示落点，实际 {state['targetHint']!r}"
    assert "Excel" in state["activeLabel"], (
        f"点过 Excel 卡后选中态应是 Excel，实际 {state['activeLabel']!r}"
    )
    assert state["rowCreated"] is True, "新建的表格没有出现在树里"
    assert state["title"] == NEW_DOC_NAME + ".xlsx", (
        f"右栏标题应为 {NEW_DOC_NAME}.xlsx，实际 {state['title']!r}"
    )
    # 模板第一行是「项目,数量」——渲染成表格后应拆成两列，列标从 A 开始
    assert state["sheetCells"] > 0, "新建的 Excel 应有内容（不是 0 字节空壳）"
    assert state["sheetCols"][:2] == ["A", "B"], f"表格列标应形如 A/B，实际 {state['sheetCols']}"
    assert state["firstRow"][:2] == ["项目", "数量"], (
        f"首行应是「项目 / 数量」两列，实际 {state['firstRow']}"
    )
    assert state["viewerSheetCells"] > 0, "窗口里也应把 Excel 渲染成网格"
    assert state["cleanedUp"] is True, "收尾删除后树里不应再有该行"
    assert state["errors"] == [], f"/drive 有前端错误：{state['errors']}"


def test_space_detail_has_no_space_card(live_site, cdp_browser):
    """`/spaces/1` 顶部大卡与归属卡已删除，文件 tab 直接是 `.explorer`。"""

    async def run() -> dict:
        cdp, ws = await _open_page(cdp_browser)
        try:
            await cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
            )
            await cdp.set_cookies(live_site["base_url"], live_site["tokens"]["lin"])
            await cdp.goto(live_site["base_url"] + "/spaces/1")
            assert await cdp.wait_ready(), "/spaces/1 未就绪"
            await _wait_until(cdp, "document.querySelectorAll('.explorer').length === 1")

            files_tab = json.loads(
                await cdp.evaluate(
                    """JSON.stringify({
                         spaceCard: document.querySelectorAll('.space-card').length,
                         ownershipCard: document.querySelectorAll('.ownership-card').length,
                         explorer: document.querySelectorAll('.explorer').length
                       })"""
                )
            )

            await cdp.evaluate("document.querySelectorAll('.space-tabs__item')[1].click()")
            assert await _wait_until(
                cdp, "document.querySelectorAll('.invite-panel').length === 1"
            ), "成员与权限 tab 没有渲染邀请面板"
            members_tab = json.loads(
                await cdp.evaluate(
                    """JSON.stringify({
                         spaceCard: document.querySelectorAll('.space-card').length,
                         ownershipCard: document.querySelectorAll('.ownership-card').length,
                         invitePanel: document.querySelectorAll('.invite-panel').length,
                         explorer: document.querySelectorAll('.explorer').length
                       })"""
                )
            )
            return {
                "files": files_tab,
                "members": members_tab,
                "errors": json.loads(
                    await cdp.evaluate("JSON.stringify(window.__qaErrors || [])")
                ),
            }
        finally:
            await ws.close()

    state = asyncio.run(run())

    print("\n/spaces/1 顶部区块实测：" + json.dumps(state, ensure_ascii=False))

    assert state["files"]["spaceCard"] == 0, "顶部空间大卡应已删除（.space-card 不应存在）"
    assert state["files"]["ownershipCard"] == 0, "底部归属卡应已删除（.ownership-card 不应存在）"
    assert state["files"]["explorer"] == 1, "文件 tab 应直接渲染 .explorer"
    assert state["members"]["invitePanel"] == 1, "成员 tab 应有 .invite-panel"
    assert state["members"]["explorer"] == 0, "离开文件 tab 后 .explorer 应被卸载"
    assert state["members"]["spaceCard"] == 0, "成员 tab 也不应出现空间大卡"
    assert state["errors"] == [], f"/spaces/1 有前端错误：{state['errors']}"


# ---------------------------------------------------------------------------
# 5. 文件夹选中 / 右键菜单 / 复制粘贴（资源管理器语义）
# ---------------------------------------------------------------------------

FOLDER_FOR_CONTEXT = "备份"
FILE_TO_COPY = "周会纪要.md"


def _right_click_row_js(name: str) -> str:
    """在名字匹配的树行上派发一次 `contextmenu`（相当于用户右键）。"""
    return (
        "(() => {"
        f"  const name = {json.dumps(name, ensure_ascii=False)};"
        "  const rows = Array.from(document.querySelectorAll('.tree-row'));"
        "  const row = rows.find((item) => {"
        "    const node = item.querySelector('.tree-row__name');"
        "    return node && node.textContent.trim() === name;"
        "  });"
        "  if (!row) return false;"
        "  row.scrollIntoView({ block: 'center' });"
        "  const rect = row.getBoundingClientRect();"
        "  row.dispatchEvent(new MouseEvent('contextmenu', {"
        "    bubbles: true, cancelable: true,"
        "    clientX: rect.left + 60, clientY: rect.top + 10"
        "  }));"
        "  return true;"
        "})()"
    )


MENU_LABELS_JS = (
    "JSON.stringify(Array.from(document.querySelectorAll('.context-menu__item'))"
    ".map((item) => item.textContent.trim()))"
)


def _click_menu_item_js(label: str) -> str:
    """点菜单项（按前缀匹配，避开右侧的快捷键提示）。"""
    return (
        "(() => {"
        f"  const label = {json.dumps(label, ensure_ascii=False)};"
        "  const items = Array.from(document.querySelectorAll('.context-menu__item'));"
        "  const btn = items.find((item) => item.textContent.trim().startsWith(label));"
        "  if (!btn) return 'no-item';"
        "  btn.click();"
        "  return 'ok';"
        "})()"
    )


async def _context_menu_state(site: dict, browser: dict) -> dict:
    """走一遍「点文件夹 → 右键复制 → 右键粘贴 → 右键删除 → 点空白回根」。"""
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + "/drive")
        assert await cdp.wait_ready(), "/drive 未就绪"
        assert await _wait_until(cdp, "document.querySelectorAll('.tree-row').length >= 5")

        # ① 点文件夹 = 选中（右栏出现文件夹卡片，落点变成该目录）
        clicked = await cdp.evaluate(
            "(() => {"
            f"  const name = {json.dumps(FOLDER_FOR_CONTEXT, ensure_ascii=False)};"
            "  const rows = Array.from(document.querySelectorAll('.tree-row--dir'));"
            "  const row = rows.find((item) => {"
            "    const node = item.querySelector('.tree-row__name');"
            "    return node && node.textContent.trim() === name;"
            "  });"
            "  if (!row) return false;"
            "  row.click();"
            "  return true;"
            "})()"
        )
        assert clicked is True, f"树里找不到文件夹 {FOLDER_FOR_CONTEXT}"
        assert await _wait_until(
            cdp, "document.querySelectorAll('.explorer__folder-name').length === 1"
        ), "点文件夹后右栏没有显示文件夹卡片（说明没有真正「选中」）"
        selected = json.loads(
            await cdp.evaluate(
                """JSON.stringify({
                     folderName: ((document.querySelector('.explorer__folder-name') || {}).textContent || '').trim(),
                     target: ((document.querySelector('.explorer__target') || {}).textContent || '').trim(),
                     active: ((document.querySelector('.tree-row--active .tree-row__name') || {}).textContent || '').trim(),
                     hasDelete: Array.from(
                       document.querySelectorAll('.explorer__preview-actions button')
                     ).some((btn) => btn.textContent.trim() === '删除'),
                     canPaste: Boolean(document.querySelector('.explorer__folder'))
                   })"""
            )
        )

        # ② 新建弹窗的落点提示必须是这个文件夹
        await cdp.evaluate(
            "(() => {"
            "  const bar = document.querySelector('.explorer__preview-actions');"
            "  const btn = Array.from(bar.querySelectorAll('button'))"
            "    .find((item) => item.textContent.includes('新建'));"
            "  if (btn) btn.click();"
            "})()"
        )
        assert await _wait_until(
            cdp, "document.querySelectorAll('.new-doc__target').length === 1"
        ), "点「新建」后没有弹出新建弹窗"
        new_target = (
            await cdp.evaluate(
                "((document.querySelector('.new-doc__target') || {}).textContent || '').trim()"
            )
        ).strip()
        await cdp.evaluate(
            "(() => { const btn = document.querySelector('.modal-card__foot .btn--ghost'); if (btn) btn.click(); })()"
        )
        await asyncio.sleep(0.3)

        # ③ 右键文件 → 菜单里有 复制 / 粘贴 / 删除
        assert await cdp.evaluate(_right_click_row_js(FILE_TO_COPY)) is True, (
            f"树里找不到 {FILE_TO_COPY}"
        )
        assert await _wait_until(cdp, "document.querySelectorAll('.context-menu').length === 1"), (
            "右键后没有弹出菜单"
        )
        file_menu = json.loads(await cdp.evaluate(MENU_LABELS_JS))
        assert await cdp.evaluate(_click_menu_item_js("复制")) == "ok", "菜单里没有「复制」"
        await asyncio.sleep(0.3)

        # ④ 右键文件夹 → 粘贴到此处 → 副本落进该文件夹（同目录无重名，名字不变）
        assert await cdp.evaluate(_right_click_row_js(FOLDER_FOR_CONTEXT)) is True
        await _wait_until(cdp, "document.querySelectorAll('.context-menu').length === 1")
        folder_menu = json.loads(await cdp.evaluate(MENU_LABELS_JS))
        assert await cdp.evaluate(_click_menu_item_js("粘贴到此处")) == "ok", (
            "文件夹菜单里没有「粘贴到此处」"
        )
        await asyncio.sleep(1.2)
        in_folder = json.loads(
            await cdp.evaluate(
                """(() => {
                     const rows = Array.from(document.querySelectorAll('.tree-row'));
                     const idx = rows.findIndex((row) => {
                       const node = row.querySelector('.tree-row__name');
                       return node && node.textContent.trim() === '备份';
                     });
                     const hit = rows.some((row, index) => {
                       const node = row.querySelector('.tree-row__name');
                       return index > idx && idx >= 0 && node
                         && node.textContent.trim() === '周会纪要.md';
                     });
                     return JSON.stringify({ pastedUnderFolder: hit });
                   })()"""
            )
        )

        # ⑤ 右键空白 → 粘贴（目标回到根）→ 得到去重后的 `周会纪要(1).md`
        await cdp.evaluate(
            "(() => {"
            "  const box = document.querySelector('.explorer__scroll');"
            "  const rect = box.getBoundingClientRect();"
            "  box.dispatchEvent(new MouseEvent('contextmenu', {"
            "    bubbles: true, cancelable: true,"
            "    clientX: rect.left + 80, clientY: rect.bottom - 20"
            "  }));"
            "})()"
        )
        await _wait_until(cdp, "document.querySelectorAll('.context-menu').length === 1")
        empty_menu = json.loads(await cdp.evaluate(MENU_LABELS_JS))
        assert await cdp.evaluate(_click_menu_item_js("粘贴")) == "ok", "空白菜单里没有「粘贴」"
        copy_name = FILE_TO_COPY.replace(".md", "(1).md")
        pasted = await _wait_until(cdp, _row_exists_js(copy_name), timeout=20)

        # ⑥ 右键副本 → 删除（顺带验证右键删除）
        deleted = False
        if pasted:
            assert await cdp.evaluate(_right_click_row_js(copy_name)) is True
            await _wait_until(cdp, "document.querySelectorAll('.context-menu').length === 1")
            assert await cdp.evaluate(_click_menu_item_js("删除")) == "ok", (
                "菜单里没有「删除」"
            )
            assert await _wait_until(
                cdp, "document.querySelectorAll('.modal-card__foot .btn--danger').length === 1"
            ), "删除确认框没有出现"
            await cdp.evaluate(
                "document.querySelector('.modal-card__foot .btn--danger').click()"
            )
            deleted = await _wait_until(cdp, f"!{_row_exists_js(copy_name)}", timeout=20)

        # ⑦ 点空白 → 取消选中，落点回到根
        await cdp.evaluate(
            "(() => {"
            "  const box = document.querySelector('.explorer__scroll');"
            "  const rect = box.getBoundingClientRect();"
            "  box.dispatchEvent(new MouseEvent('click', {"
            "    bubbles: true, clientX: rect.left + 40, clientY: rect.bottom - 12"
            "  }));"
            "})()"
        )
        await asyncio.sleep(0.4)
        blank = json.loads(
            await cdp.evaluate(
                """JSON.stringify({
                     target: ((document.querySelector('.explorer__target') || {}).textContent || '').trim(),
                     active: document.querySelectorAll('.tree-row--active').length,
                     folderCard: document.querySelectorAll('.explorer__folder-name').length
                   })"""
            )
        )

        return {
            "selected": selected,
            "newTarget": new_target,
            "fileMenu": file_menu,
            "folderMenu": folder_menu,
            "inFolder": in_folder["pastedUnderFolder"],
            "pasted": pasted,
            "copyName": copy_name,
            "deleted": deleted,
            "blank": blank,
            "emptyMenu": empty_menu,
            "errors": json.loads(
                await cdp.evaluate("JSON.stringify(window.__qaErrors || [])")
            ),
        }
    finally:
        await ws.close()


def _cleanup_copied_file(site: dict) -> None:
    """把「粘贴到此处」留在文件夹里的副本删掉（临时库虽会销毁，也别留脏数据）。"""
    with httpx.Client(
        base_url=site["base_url"], cookies=site["tokens"]["lin"], timeout=10, trust_env=False
    ) as client:
        root = client.get("/api/files").json()["data"]["items"]
        folder = next(
            (item for item in root if item["name"] == FOLDER_FOR_CONTEXT and item["is_dir"]), None
        )
        if folder is None:
            return
        items = client.get(
            "/api/files", params={"folder": folder["id"]}
        ).json()["data"]["items"]
        for item in items:
            if item["name"] == FILE_TO_COPY:
                client.delete(f"/api/files/{item['id']}")


def test_folder_selection_and_context_menu(live_site, cdp_browser):
    """点文件夹=选中、右键删除/复制/粘贴、点空白回根目录。

    数据安全：只往 `live_site` 的临时库写一份副本，并当场右键删除（进回收站）。
    """
    state = asyncio.run(_context_menu_state(live_site, cdp_browser))
    _cleanup_copied_file(live_site)

    print("\n文件夹选中与右键菜单实测：" + json.dumps(state, ensure_ascii=False))

    # ① 选中态
    assert state["selected"]["folderName"] == FOLDER_FOR_CONTEXT, (
        f"右栏文件夹名应为 {FOLDER_FOR_CONTEXT}，实际 {state['selected']['folderName']!r}"
    )
    assert state["selected"]["active"] == FOLDER_FOR_CONTEXT, "树里该文件夹行应高亮"
    assert state["selected"]["target"].endswith(FOLDER_FOR_CONTEXT), (
        f"落点提示应指向该文件夹，实际 {state['selected']['target']!r}"
    )
    assert state["selected"]["hasDelete"] is True, "选中文件夹后动作条应能删除"
    assert FOLDER_FOR_CONTEXT in state["newTarget"], (
        f"新建弹窗的落点应是该文件夹，实际 {state['newTarget']!r}"
    )

    # ③ 右键菜单
    joined = " ".join(state["fileMenu"])
    assert "复制" in joined and "粘贴" in joined and "删除" in joined, (
        f"文件菜单应含 复制/粘贴/删除，实际 {state['fileMenu']}"
    )
    assert "粘贴到此处" in " ".join(state["folderMenu"]), (
        f"文件夹菜单应含「粘贴到此处」，实际 {state['folderMenu']}"
    )

    # ④⑤⑥ 复制粘贴与删除
    assert state["inFolder"] is True, (
        f"「粘贴到此处」后 {FOLDER_FOR_CONTEXT} 里没有出现副本"
    )
    assert state["pasted"] is True, f"粘贴到根后树里没有出现 {state['copyName']}"
    assert state["deleted"] is True, "右键删除后该行仍留在树里"

    # ⑥⑦ 空白
    assert state["blank"]["target"].endswith("云空间"), (
        f"点空白后落点应回到云空间，实际 {state['blank']['target']!r}"
    )
    assert state["blank"]["active"] == 0, "点空白后不应有高亮行"
    assert state["blank"]["folderCard"] == 0, "点空白后右栏应回到空态"
    assert "新建" in " ".join(state["emptyMenu"]) and "粘贴" in " ".join(state["emptyMenu"]), (
        f"空白菜单应含 新建/粘贴，实际 {state['emptyMenu']}"
    )
    assert state["errors"] == [], f"/drive 有前端错误：{state['errors']}"


# ---------------------------------------------------------------------------
# 5. Word 富文本工具栏（增量 A）：真的 execCommand 加粗 → 保存 → 后端 docx 带 bold
# ---------------------------------------------------------------------------

RICH_WORD_NAME = "QA富文本文档"
RICH_WORD_PARA_1 = "第一段加粗目标"
RICH_WORD_PARA_2 = "第二段保持原样"

# 选中 `.viewer__doc` 里第一个块级子节点的全部内容（range 必须落在可编辑区内，
# 否则工具栏的 `restoreSelection()` 找不到选区，`execCommand` 会静默无效）
SELECT_FIRST_BLOCK_JS = (
    "(() => {"
    "  const el = document.querySelector('.viewer__doc');"
    "  if (!el) return 'no-doc';"
    "  const block = el.firstElementChild || el.firstChild;"
    "  if (!block) return 'no-block';"
    "  const range = document.createRange();"
    "  range.selectNodeContents(block);"
    "  const sel = window.getSelection();"
    "  sel.removeAllRanges();"
    "  sel.addRange(range);"
    "  return 'ok';"
    "})()"
)

# 工具栏按钮只有 `title` / `aria-label` 两个稳定标识（按钮内容是一个字母 B）
CLICK_TOOL_JS = (
    "(() => {"
    "  const label = '加粗';"
    "  const bar = document.querySelector('.viewer__toolbar');"
    "  if (!bar) return 'no-toolbar';"
    "  const btn = Array.from(bar.querySelectorAll('button')).find("
    "    (item) => item.getAttribute('title') === label"
    "      || item.getAttribute('aria-label') === label"
    "      || item.textContent.trim() === label"
    "  );"
    "  if (!btn) return 'no-button';"
    "  btn.click();"
    "  return 'ok';"
    "})()"
)

# 加粗成功与否看 DOM：`exec('bold')` 先开 styleWithCSS，产出 `<span style="font-weight: bold;">`。
# 两个坑都记在这里：① 不能写成以 `/` 开头的正则字面量（`Runtime.evaluate` 求值整段
# 表达式时会静默返回 undefined，`_wait_until` 就永远等不到 true）；② 不用正则，
# 浏览器序列化可能带空格（`font-weight: bold;`）也可能不带，两种都认。
DOC_BOLDED_JS = (
    "(() => {"
    "  const doc = document.querySelector('.viewer__doc');"
    "  if (!doc) return false;"
    "  const html = (doc.innerHTML || '').toLowerCase();"
    "  return html.indexOf('font-weight: bold') >= 0"
    "    || html.indexOf('font-weight:bold') >= 0"
    "    || html.indexOf('<b>') >= 0"
    "    || html.indexOf('<strong>') >= 0;"
    "})()"
)

RICH_DOC_STATE_JS = (
    "JSON.stringify({"
    "  toolbar: document.querySelectorAll('.viewer__toolbar').length,"
    "  doc: document.querySelectorAll('.viewer__doc').length,"
    "  saveBtn: Array.from(document.querySelectorAll('.viewer__actions button'))"
    "    .some((btn) => btn.textContent.trim() === '保存'),"
    "  boldBtns: Array.from(document.querySelectorAll('.viewer__toolbar button'))"
    "    .filter((btn) => btn.getAttribute('title') === '加粗').length,"
    "  docHtml: ((document.querySelector('.viewer__doc') || {}).innerHTML || '')"
    "})"
)


def _create_rich_word(site: dict) -> int:
    """用接口造一份两段的 word 文档，返回 `node_id`。"""
    with httpx.Client(
        base_url=site["base_url"], cookies=site["tokens"]["lin"], timeout=15, trust_env=False
    ) as client:
        created = client.post(
            "/api/files/doc",
            json={"owner_type": "user", "kind": "word", "name": RICH_WORD_NAME},
        )
        assert created.status_code == 200, f"新建 word 失败：{created.text[:300]}"
        node_id = int(created.json()["data"]["node_id"])
        saved = client.put(
            f"/api/files/{node_id}/content",
            json={"text": f"{RICH_WORD_PARA_1}\n{RICH_WORD_PARA_2}"},
        )
        assert saved.status_code == 200, f"写入两段内容失败：{saved.text[:300]}"
    return node_id


def _content_of(site: dict, node_id: int, cookies: dict[str, str]) -> dict:
    with httpx.Client(
        base_url=site["base_url"], cookies=cookies, timeout=15, trust_env=False
    ) as client:
        response = client.get(f"/api/files/{node_id}/content")
        assert response.status_code == 200, f"读内容失败：{response.text[:300]}"
        return response.json()["data"]


def _cleanup_file(site: dict, node_id: int) -> None:
    """软删除清理（临时库虽然会销毁，也别把脏数据留在树里）。"""
    with httpx.Client(
        base_url=site["base_url"], cookies=site["tokens"]["lin"], timeout=15, trust_env=False
    ) as client:
        client.delete(f"/api/files/{node_id}")


async def _rich_word_state(site: dict, browser: dict) -> dict:
    """`?panel=` 深链 → 预览 → 在线编辑 → 选中首段加粗 → 保存 → 读回。"""
    node_id = _create_rich_word(site)
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + f"/drive?panel={node_id}")
        assert await cdp.wait_ready(), "/drive?panel= 未就绪"

        # ① 右栏已经预览该文件 → 点「预览」开窗
        assert await _wait_until(
            cdp,
            "Array.from(document.querySelectorAll('.explorer__preview-actions button'))"
            ".some((btn) => btn.textContent.trim() === '预览')",
        ), "右栏没有出现「预览」按钮（深链 ?panel= 未生效）"
        assert await cdp.evaluate(_click_in_actions_js("预览")) == "ok"
        assert await _wait_until(cdp, "document.querySelectorAll('.viewer').length === 1"), (
            "查看窗口没有打开"
        )

        # ② 进编辑态：工具栏必须真的渲染出来（富文本功能的主入口）
        assert await cdp.evaluate(_click_in_viewer_js("在线编辑")) == "ok", (
            "窗口里没有「在线编辑」按钮"
        )
        toolbar = await _wait_until(cdp, "document.querySelectorAll('.viewer__toolbar').length === 1")
        before = json.loads(await cdp.evaluate(RICH_DOC_STATE_JS))

        # ③ 选中第一段 → 点「加粗」
        selected = await cdp.evaluate(SELECT_FIRST_BLOCK_JS)
        bolded = await cdp.evaluate(CLICK_TOOL_JS)
        dom_bolded = False
        after_bold_dom = ""
        if bolded == "ok":
            dom_bolded = await _wait_until(cdp, DOC_BOLDED_JS)
            after_bold_dom = (
                await cdp.evaluate(
                    "JSON.stringify((document.querySelector('.viewer__doc') || {}).innerHTML)"
                )
                or ""
            )

        # ④ 保存 → 等编辑态退出（工具栏消失 = `editing=false`）
        saved_click = await cdp.evaluate(_click_in_viewer_js("保存"))
        exited = False
        if saved_click == "ok":
            exited = await _wait_until(
                cdp, "document.querySelectorAll('.viewer__toolbar').length === 0", timeout=20
            )
        after = _content_of(site, node_id, site["tokens"]["lin"])
        errors = json.loads(await cdp.evaluate("JSON.stringify(window.__qaErrors || [])"))
        return {
            "nodeId": node_id,
            "toolbar": toolbar,
            "before": before,
            "selected": selected,
            "bolded": bolded,
            "domBolded": dom_bolded,
            "afterBoldDom": after_bold_dom,
            "savedClick": saved_click,
            "exited": exited,
            "html": after.get("html", ""),
            "text": after.get("text", ""),
            "errors": errors,
        }
    finally:
        await ws.close()


def test_word_rich_toolbar_and_bold_save(live_site, cdp_browser):
    """Word 富文本：工具栏可用、加粗能落到 docx 的 html 里、第二段不丢、无前端报错。"""
    state = asyncio.run(_rich_word_state(live_site, cdp_browser))
    _cleanup_file(live_site, state["nodeId"])

    print("\nWord 富文本工具栏实测：" + json.dumps(
        {key: value for key, value in state.items() if key != "before"}, ensure_ascii=False
    ))

    # ① 工具栏（`.viewer__toolbar` 是实现的真实类名）
    assert state["toolbar"] is True, "编辑态没有渲染 `.viewer__toolbar` 工具栏"
    assert state["before"]["doc"] == 1, "编辑态没有 `.viewer__doc` 可编辑区"
    assert state["before"]["boldBtns"] == 1, (
        f"工具栏里应恰好有一个「加粗」按钮，实际 {state['before']['boldBtns']}"
    )
    assert state["before"]["saveBtn"] is True, "编辑态没有「保存」按钮"
    assert RICH_WORD_PARA_1 in state["before"]["docHtml"], (
        f"编辑区没带上第一段内容：{state['before']['docHtml'][:200]}"
    )
    assert RICH_WORD_PARA_2 in state["before"]["docHtml"], "编辑区没带上第二段内容"

    # ② 选中 + 加粗
    assert state["selected"] == "ok", f"选中第一段失败：{state['selected']}"
    assert state["bolded"] == "ok", f"工具栏里点不到「加粗」：{state['bolded']}"
    assert state["domBolded"] is True, "点「加粗」后编辑区 DOM 里没有加粗标记"

    # ③ 保存生效（后端规范化后是 `font-weight:bold`，不带空格）
    assert state["savedClick"] == "ok", f"窗口里点不到「保存」：{state['savedClick']}"
    assert state["exited"] is True, "保存后没有退出编辑态（工具栏仍在）"
    saved_html = state["html"].replace(" ", "").lower()
    assert any(
        marker in saved_html for marker in ("font-weight:bold", "<strong>", "<b>")
    ), f"保存后的 html 里没有加粗：{state['html']}"
    assert RICH_WORD_PARA_2 in state["text"], (
        f"第二段文字在保存后丢了：{state['text']!r}"
    )
    assert state["errors"] == [], f"/drive 有前端错误：{state['errors']}"


# ---------------------------------------------------------------------------
# 6. 共享空间「加入空间」入口（增量 B）
# ---------------------------------------------------------------------------

JOIN_GUEST_EMAIL = "admin@zhiyuan.dev"
JOIN_SPACE_ID = 1


def _session_of(site: dict, email: str) -> tuple[dict[str, str], int]:
    """登录一个账号，返回 (`zsid` Cookie 字典, user_id)。"""
    with httpx.Client(base_url=site["base_url"], timeout=15, trust_env=False) as client:
        login = client.post(
            "/api/auth/login", json={"email": email, "password": "zhiyuan2026"}
        )
        assert login.status_code == 200, f"{email} 登录失败：{login.text[:200]}"
        body = login.json()
        assert body["data"]["ok"] is True, body
        return {"zsid": login.cookies["zsid"]}, int(body["data"]["user"]["id"])


def _space_ids(site: dict, cookies: dict[str, str]) -> list[int]:
    with httpx.Client(
        base_url=site["base_url"], cookies=cookies, timeout=15, trust_env=False
    ) as client:
        response = client.get("/api/spaces")
        assert response.status_code == 200, response.text[:300]
        return [int(card["space"]["id"]) for card in response.json()["data"]["cards"]]


def _make_invite(site: dict) -> str:
    """lin（空间 1 的 owner）造一条 viewer 邀请，返回 `/join/<code>`。"""
    with httpx.Client(
        base_url=site["base_url"], cookies=site["tokens"]["lin"], timeout=15, trust_env=False
    ) as client:
        made = client.post(
            f"/api/spaces/{JOIN_SPACE_ID}/invites", json={"role": "viewer", "expires_in_days": 7}
        )
        assert made.status_code == 200, f"生成邀请失败：{made.text[:300]}"
        return made.json()["data"]["invite"]["url"]


def _drop_member(site: dict, user_id: int) -> None:
    """把测试加入的成员移除（临时库会销毁，但别让空间成员数虚高）。"""
    with httpx.Client(
        base_url=site["base_url"], cookies=site["tokens"]["lin"], timeout=15, trust_env=False
    ) as client:
        client.delete(f"/api/spaces/{JOIN_SPACE_ID}/members/{user_id}")


def _click_join_entry_js() -> str:
    """点空间列表页头部的「加入共享空间」按钮（`.page-head__actions` 里按文案匹配）。"""
    return _click_in_bar_js(".page-head__actions", "加入共享空间")


def _fill_invite_js(value: str) -> str:
    """给弹窗输入框赋值并派发 `input`（Vue 的 v-model 只认事件）。"""
    return (
        "(() => {"
        "  const el = document.querySelector('.join-modal__field .field__input');"
        "  if (!el) return 'no-input';"
        f"  el.value = {json.dumps(value, ensure_ascii=False)};"
        "  el.dispatchEvent(new Event('input', { bubbles: true }));"
        "  return 'ok';"
        "})()"
    )


JOIN_MODAL_STATE_JS = (
    "JSON.stringify({"
    "  modal: document.querySelectorAll('.join-modal__field').length,"
    "  card: document.querySelectorAll('.join-modal__card').length,"
    "  name: ((document.querySelector('.join-modal__name') || {}).textContent || '').trim(),"
    "  okLabel: ((document.querySelector('.modal-card__foot .btn--primary') || {})"
    "    .textContent || '').trim(),"
    "  error: ((document.querySelector('.field__error') || {}).textContent || '').trim(),"
    "  path: location.pathname"
    "})"
)


async def _wait_pathname(cdp: CDP, path: str, *, timeout: float = 20.0) -> str:
    """等 `location.pathname` 变成目标值。

    加入成功走的是 `window.location.assign()`（硬跳），导航瞬间 Runtime 执行上下文
    会被销毁，此时 `Runtime.evaluate` 报错属正常，忽略后继续轮询。
    """
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            value = await cdp.evaluate("location.pathname")
        except AssertionError:
            await asyncio.sleep(0.15)
            continue
        if isinstance(value, str):
            last = value
            if value == path:
                return last
        await asyncio.sleep(0.15)
    return last


async def _join_modal_state(site: dict, browser: dict) -> dict:
    """另一个账号在 `/spaces` 里粘贴邀请链接 → 查看 → 加入 → 落到详情页；再验反向用例。"""
    invite_url = _make_invite(site)
    guest_cookies, guest_id = _session_of(site, JOIN_GUEST_EMAIL)
    before_ids = _space_ids(site, guest_cookies)
    assert JOIN_SPACE_ID not in before_ids, (
        f"{JOIN_GUEST_EMAIL} 已经是空间 {JOIN_SPACE_ID} 的成员，无法验证「加入」"
    )

    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], guest_cookies)
        await cdp.goto(site["base_url"] + "/spaces")
        assert await cdp.wait_ready(), "/spaces 未就绪"

        # ① 入口按钮 → 弹窗
        clicked = await cdp.evaluate(_click_join_entry_js())
        opened = await _wait_until(cdp, "document.querySelectorAll('.join-modal__field').length === 1")
        initial = json.loads(await cdp.evaluate(JOIN_MODAL_STATE_JS))

        # ② 填链接 → 查看 → 出现空间名
        filled = await cdp.evaluate(_fill_invite_js(invite_url))
        preview_clicked = "skipped"
        preview = initial
        if filled == "ok":
            preview_clicked = await cdp.evaluate(_click_in_bar_js(".join-modal__field", "查看"))
            if preview_clicked == "ok":
                await _wait_until(cdp, "document.querySelectorAll('.join-modal__card').length === 1")
                preview = json.loads(await cdp.evaluate(JOIN_MODAL_STATE_JS))

        # ③ 加入 → 硬跳 /spaces/<id>
        accept_clicked = "skipped"
        landed = initial["path"]
        if preview["okLabel"] == "加入空间":
            accept_clicked = await cdp.evaluate(
                "(() => {"
                "  const btn = document.querySelector('.modal-card__foot .btn--primary');"
                "  if (!btn) return 'no-button';"
                "  btn.click();"
                "  return 'ok';"
                "})()"
            )
            if accept_clicked == "ok":
                landed = await _wait_pathname(cdp, f"/spaces/{JOIN_SPACE_ID}")
        after_ids = _space_ids(site, guest_cookies)

        # ④ 反向用例：不存在的邀请码 → 弹窗内报错、不跳转
        await cdp.set_cookies(site["base_url"], guest_cookies)
        await cdp.goto(site["base_url"] + "/spaces")
        assert await cdp.wait_ready(), "/spaces 二次打开未就绪"
        await cdp.evaluate(_click_join_entry_js())
        await _wait_until(cdp, "document.querySelectorAll('.join-modal__field').length === 1")
        await cdp.evaluate(_fill_invite_js("nope-404"))
        bad_clicked = await cdp.evaluate(_click_in_bar_js(".join-modal__field", "查看"))
        bad_error = ""
        if bad_clicked == "ok":
            await _wait_until(cdp, "document.querySelectorAll('.field__error').length === 1")
            bad_error = json.loads(await cdp.evaluate(JOIN_MODAL_STATE_JS))["error"]
        bad_path = await cdp.evaluate("location.pathname")
        errors = json.loads(await cdp.evaluate("JSON.stringify(window.__qaErrors || [])"))

        return {
            "inviteUrl": invite_url,
            "guestId": guest_id,
            "clicked": clicked,
            "opened": opened,
            "initial": initial,
            "filled": filled,
            "previewClicked": preview_clicked,
            "preview": preview,
            "acceptClicked": accept_clicked,
            "landed": landed,
            "beforeIds": before_ids,
            "afterIds": after_ids,
            "badClicked": bad_clicked,
            "badError": bad_error,
            "badPath": bad_path,
            "errors": errors,
        }
    finally:
        await ws.close()


def test_join_space_modal(live_site, cdp_browser):
    """粘贴邀请链接 → 预览空间名 → 加入 → 落到 `/spaces/<id>`；无效码在弹窗内报错。"""
    state = asyncio.run(_join_modal_state(live_site, cdp_browser))
    if JOIN_SPACE_ID in state["afterIds"]:
        _drop_member(live_site, state["guestId"])

    print("\n加入共享空间弹窗实测：" + json.dumps(state, ensure_ascii=False))

    # ① 入口与弹窗（真实类名是 `.join-modal__field` / `.join-modal__card`）
    assert state["clicked"] == "ok", f"页头没有「加入共享空间」按钮：{state['clicked']}"
    assert state["opened"] is True, "点入口后没有出现加入空间弹窗"
    assert state["filled"] == "ok", f"弹窗里找不到输入框：{state['filled']}"

    # ② 预览
    assert state["previewClicked"] == "ok", f"弹窗里点不到「查看」：{state['previewClicked']}"
    assert state["preview"]["card"] == 1, "查看后没有渲染邀请卡片"
    assert state["preview"]["name"] == "设计共建", (
        f"邀请卡片显示的空间名不对：{state['preview']['name']!r}"
    )
    assert state["preview"]["okLabel"] == "加入空间", (
        f"预览通过后主按钮文案应为「加入空间」，实际 {state['preview']['okLabel']!r}"
    )

    # ③ 加入后落到详情页，且确实进了成员列表
    assert state["acceptClicked"] == "ok", f"点不到主按钮：{state['acceptClicked']}"
    assert state["landed"] == f"/spaces/{JOIN_SPACE_ID}", (
        f"加入后应硬跳到 /spaces/{JOIN_SPACE_ID}，实际 {state['landed']!r}"
    )
    assert JOIN_SPACE_ID in state["afterIds"], (
        f"加入后 GET /api/spaces 里仍没有空间 {JOIN_SPACE_ID}：{state['afterIds']}"
    )

    # ④ 反向用例
    assert state["badClicked"] == "ok", f"无效邀请码没能触发查询：{state['badClicked']}"
    assert state["badError"], "无效邀请码没有在弹窗内给出错误文案"
    assert state["badPath"] == "/spaces", (
        f"无效邀请码不应跳转，实际落到 {state['badPath']!r}"
    )

    assert state["errors"] == [], f"/spaces 有前端错误：{state['errors']}"


# ---------------------------------------------------------------------------
# 4. D1 统计卡「共享空间 N 个」 == /spaces 页头「共 N 个空间」 == 侧栏条数
# ---------------------------------------------------------------------------

# 首页：读被点击跳到 /spaces 的那张卡（用 `href` 定位，不依赖卡片顺序）
HOME_SPACE_CARD_JS = """
(() => {
  const cards = Array.from(document.querySelectorAll('.stat-card'));
  const card = cards.find((el) => el.getAttribute('href') === '/spaces');
  const valueEl = card ? card.querySelector('.stat-card__value') : null;
  const value = valueEl ? valueEl.textContent.replace(/\\s+/g, '') : '';
  return JSON.stringify({
    path: location.pathname,
    cardCount: cards.length,
    label: card ? (card.querySelector('.stat-card__label') || {}).textContent : null,
    value: value,
    digits: (value.match(/\\d[\\d,]*/) || [''])[0],
    sidebar: document.querySelectorAll('.sidebar__switch-menu a[href^="/spaces/"]').length,
    errors: window.__qaErrors || [],
  });
})()
"""

# /spaces：页头文案里的「共 N 个空间」+ 卡片数 + 侧栏条数
SPACES_PAGE_COUNT_JS = """
(() => {
  const sub = ((document.querySelector('.page-head__sub') || {}).textContent || '')
    .replace(/\\s+/g, ' ').trim();
  const matched = sub.match(/共\\s*(\\d+)\\s*个空间/);
  return JSON.stringify({
    path: location.pathname,
    sub: sub,
    count: matched ? Number(matched[1]) : null,
    cards: document.querySelectorAll('.space-list-card').length,
    sidebar: document.querySelectorAll('.sidebar__switch-menu a[href^="/spaces/"]').length,
    errors: window.__qaErrors || [],
  });
})()
"""


async def _space_count_in_browser(site: dict, browser: dict) -> dict:
    """1440 视口下先后打开 `/` 与 `/spaces`，各自把「共享空间」数字读出来。

    同时用同一套 Cookie 直接打接口，做 DOM ↔ API 的对照（DOM 里的数字若不是接口
    下发的那个，就说明前端另算了一套）。
    """
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])

        await cdp.goto(site["base_url"] + "/")
        assert await cdp.wait_ready(), "首页 / 未就绪"
        home = json.loads(await cdp.evaluate(HOME_SPACE_CARD_JS))

        await cdp.goto(site["base_url"] + "/spaces")
        assert await cdp.wait_ready(), "/spaces 未就绪"
        spaces = json.loads(await cdp.evaluate(SPACES_PAGE_COUNT_JS))

        # 回到首页再读一次：排除「首帧还没渲染完」这类时序性假绿/假红
        await cdp.goto(site["base_url"] + "/")
        assert await cdp.wait_ready(), "首页 / 二次打开未就绪"
        home_again = json.loads(await cdp.evaluate(HOME_SPACE_CARD_JS))

        with httpx.Client(
            base_url=site["base_url"], timeout=10, cookies=site["tokens"]["lin"], trust_env=False
        ) as client:
            dashboard = client.get("/api/dashboard").json()["data"]
            spaces_api = client.get("/api/spaces").json()["data"]
            bootstrap = client.get("/api/bootstrap").json()["data"]

        card = next(item for item in dashboard["stats"] if item["key"] == "spaces")
        return {
            "home": home,
            "homeAgain": home_again,
            "spaces": spaces,
            "api": {
                "card": card["value"],
                "list": len(spaces_api["cards"]),
                "sidebar": len(bootstrap["nav"]["spaces"]),
                "names": [item["space"]["name"] for item in spaces_api["cards"]],
            },
        }
    finally:
        await ws.close()


async def _space_card_menu(cdp: CDP, name: str) -> dict:
    """打开某张空间卡的「更多」菜单，读出菜单项后收起。

    卡片本身是 `router-link`，菜单按钮必须挂在它**外面**（`<a>` 里不能再套
    `<button>`）；这里顺手断言弹层没有横向溢出卡片右边界。
    """
    script = (
        """
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const target = %s;
  const cards = Array.from(document.querySelectorAll('.space-list-card'));
  const titleOf = (card) => ((card.querySelector('.space-list-card__title') || {}).textContent || '').trim();
  const card = cards.find((item) => titleOf(item) === target);
  if (!card) return JSON.stringify({ error: 'card-not-found', names: cards.map(titleOf) });
  const trigger = card.querySelector('.space-list-card__menu button');
  if (!trigger) return JSON.stringify({ error: 'no-trigger' });
  trigger.click();
  await sleep(150);
  const pop = card.querySelector('.space-list-card__popover');
  const items = pop ? Array.from(pop.querySelectorAll('.popover__item')).map((el) => el.textContent.trim()) : [];
  // 必须在**收起之前**量：v-show 收起后 rect 全是 0，只读 DOM 的话
  // 「菜单根本没弹开」也会被读成"菜单项齐全"的假绿（已被真机抓到过一次）。
  const visible = pop ? getComputedStyle(pop).display !== 'none' : false;
  const popBox = pop ? pop.getBoundingClientRect() : null;
  const cardBox = card.getBoundingClientRect();
  trigger.click();
  await sleep(80);
  return JSON.stringify({
    name: target,
    items: items,
    visible: visible,
    width: popBox ? Math.round(popBox.width) : null,
    closed: !pop || getComputedStyle(pop).display === 'none',
    overflowRight: popBox && popBox.width ? Math.round(popBox.right - cardBox.right) : null,
    errors: window.__qaErrors || [],
  });
})()
"""
        % json.dumps(name, ensure_ascii=False)
    )
    return json.loads(await cdp.evaluate(script, await_promise=True))


async def _dissolve_via_menu(cdp: CDP, name: str) -> dict:
    """点「解散空间」→ 确认框 → 确认，返回删前删后的卡片标题与计数。"""
    script = (
        """
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const target = %s;
  const cards = Array.from(document.querySelectorAll('.space-list-card'));
  const titleOf = (card) => ((card.querySelector('.space-list-card__title') || {}).textContent || '').trim();
  const before = cards.map(titleOf);
  const card = cards.find((item) => titleOf(item) === target);
  if (!card) return JSON.stringify({ error: 'card-not-found', before: before });

  card.querySelector('.space-list-card__menu button').click();
  await sleep(150);
  const pop = card.querySelector('.space-list-card__popover');
  if (!pop || getComputedStyle(pop).display === 'none') return JSON.stringify({ error: 'menu-not-open' });
  const items = Array.from(pop.querySelectorAll('.popover__item'));
  const dissolve = items.find((el) => el.textContent.includes('解散空间'));
  if (!dissolve) return JSON.stringify({ error: 'no-dissolve-item' });
  dissolve.click();
  await sleep(250);

  const modal = document.querySelector('.modal__card');
  if (!modal) return JSON.stringify({ error: 'no-confirm-modal' });
  const dialogTitle = ((modal.querySelector('.modal-card__title') || {}).textContent || '').trim();
  const desc = ((modal.querySelector('.modal-card__body') || {}).textContent || '').trim();
  const buttons = Array.from(modal.querySelectorAll('.modal-card__foot button'));
  const ok = buttons[buttons.length - 1];
  ok.click();
  await sleep(1200);

  return JSON.stringify({
    before: before,
    after: Array.from(document.querySelectorAll('.space-list-card')).map(titleOf),
    dialogTitle: dialogTitle,
    desc: desc,
    okLabel: (ok.textContent || '').trim(),
    heading: ((document.querySelector('.page-head__sub') || {}).textContent || '').replace(/\\s+/g, ' ').trim(),
    sidebar: document.querySelectorAll('.sidebar__switch-menu a[href^="/spaces/"]').length,
    errors: window.__qaErrors || [],
  });
})()
"""
        % json.dumps(name, ensure_ascii=False)
    )
    return json.loads(await cdp.evaluate(script, await_promise=True))


def test_space_card_actions_follow_ownership(live_site, cdp_browser):
    """成员只看到「退出空间」，所有者只看到「转让 / 解散」——同一页两种身份。

    回归的是产品规则：空间不能无主，所以所有者没有"直接退出"这一项。
    """
    state = asyncio.run(_member_cards_menu(live_site, cdp_browser))
    print("\n空间卡菜单（陈舒视角）：" + json.dumps(state, ensure_ascii=False))

    menus = {item["name"]: item for item in state["cards"] if "items" in item}
    assert "设计共建" in menus and "作业投递箱" in menus, f"卡片解析失败：{state}"

    # 设计共建：陈舒是 editor（普通成员）
    assert menus["设计共建"]["items"] == ["退出空间"], menus["设计共建"]["items"]
    # 作业投递箱：陈舒是 owner
    assert menus["作业投递箱"]["items"] == ["转让所有权", "解散空间"], menus["作业投递箱"]["items"]

    for item in menus.values():
        assert item["visible"] is True, f"{item['name']} 的菜单没有弹开（读到的只是隐藏 DOM）：{item}"
        assert item["width"] and item["width"] >= 150, f"{item['name']} 的菜单宽度异常：{item['width']}"
        assert item["closed"] is True, f"{item['name']} 收起菜单失败：{item}"
        assert item["overflowRight"] is not None and item["overflowRight"] <= 2, (
            f"{item['name']} 的菜单溢出卡片右边界 {item['overflowRight']}px"
        )
        assert item["errors"] == [], f"/spaces 有前端错误：{item['errors']}"


def test_dissolve_space_from_card_menu(live_site, cdp_browser):
    """真实浏览器：创建 → 菜单里解散 → 二次确认 → 卡片与侧栏同时消失。"""
    state = asyncio.run(_create_then_dissolve(live_site, cdp_browser))
    print("\n解散空间（真实浏览器）：" + json.dumps(state, ensure_ascii=False))

    assert state["created"]["name"] == "浏览器解散测试"
    assert state["menu"]["items"] == ["转让所有权", "解散空间"], state["menu"]
    assert state["menu"]["visible"] is True, f"解散前菜单没弹开：{state['menu']}"

    result = state["dissolve"]
    assert result["dialogTitle"].startswith("解散「浏览器解散测试"), result["dialogTitle"]
    assert "不可恢复" in result["desc"], f"确认框没有危险提示：{result['desc']!r}"
    assert result["okLabel"] == "解散并删除", result["okLabel"]
    assert "浏览器解散测试" in result["before"], f"删前列表里没有该空间：{result['before']}"
    assert "浏览器解散测试" not in result["after"], f"删后卡片仍在：{result['after']}"
    assert len(result["after"]) == len(result["before"]) - 1, (result["before"], result["after"])
    assert "共 %d 个空间" % len(result["after"]) in result["heading"], result["heading"]
    # 侧栏也是同一份数据：删掉的空间不能还挂在左边
    assert result["sidebar"] == len(result["after"]), (result["sidebar"], result["after"])


async def _member_cards_menu(site: dict, browser: dict) -> dict:
    """以陈舒身份打开 `/spaces`，逐卡打开菜单读菜单项。"""
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["chen"])
        await cdp.goto(site["base_url"] + "/spaces")
        assert await cdp.wait_ready(), "/spaces 未就绪"
        names = json.loads(
            await cdp.evaluate(
                "JSON.stringify(Array.from(document.querySelectorAll('.space-list-card__title'))"
                ".map((el) => el.textContent.trim()))"
            )
        )
        cards = [await _space_card_menu(cdp, name) for name in names]
        return {"cards": cards, "names": names}
    finally:
        await ws.close()


async def _create_then_dissolve(site: dict, browser: dict) -> dict:
    """先用接口建一个临时空间（不动种子数据），再在浏览器里把它解散掉。"""
    with httpx.Client(
        base_url=site["base_url"],
        timeout=10,
        cookies=site["tokens"]["lin"],
        trust_env=False,
    ) as client:
        created = client.post(
            "/api/spaces",
            json={"name": "浏览器解散测试", "description": "验证解散入口", "quota_gb": 1},
            headers={"Origin": site["base_url"]},
        )
        assert created.status_code == 200, created.text[:200]
        payload = created.json()["data"]

    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + "/spaces")
        assert await cdp.wait_ready(), "/spaces 未就绪"
        menu = await _space_card_menu(cdp, "浏览器解散测试")
        dissolve = await _dissolve_via_menu(cdp, "浏览器解散测试")
        return {"created": payload, "menu": menu, "dissolve": dissolve}
    finally:
        await ws.close()


async def _transfer_via_menu(cdp: CDP, name: str, member_name: str) -> dict:
    """点「转让所有权」→ 弹窗里选中成员 → 确认，返回弹窗文案与前后卡片。"""
    script = (
        """
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const target = %s;
  const member = %s;
  const cards = Array.from(document.querySelectorAll('.space-list-card'));
  const titleOf = (card) => ((card.querySelector('.space-list-card__title') || {}).textContent || '').trim();
  const before = cards.map(titleOf);
  const card = cards.find((item) => titleOf(item) === target);
  if (!card) return JSON.stringify({ error: 'card-not-found', before: before });

  card.querySelector('.space-list-card__menu button').click();
  await sleep(150);
  const pop = card.querySelector('.space-list-card__popover');
  if (!pop || getComputedStyle(pop).display === 'none') return JSON.stringify({ error: 'menu-not-open' });
  const transfer = Array.from(pop.querySelectorAll('.popover__item')).find((el) => el.textContent.includes('转让所有权'));
  if (!transfer) return JSON.stringify({ error: 'no-transfer-item', items: pop.textContent });
  transfer.click();
  await sleep(500);   // 弹窗打开时会现拉一次详情（成员名册）

  const modal = document.querySelector('.modal__card');
  if (!modal) return JSON.stringify({ error: 'no-modal' });
  const title = ((modal.querySelector('.modal-card__title') || {}).textContent || '').trim();
  const foot = Array.from(modal.querySelectorAll('.modal-card__foot button'));
  const ok = foot[foot.length - 1];
  const okDisabledInitially = ok.disabled;

  const select = modal.querySelector('select');
  const options = select ? Array.from(select.options).map((o) => o.textContent.trim()) : [];
  const opt = select ? Array.from(select.options).find((o) => o.textContent.includes(member)) : null;
  if (!opt) return JSON.stringify({ error: 'member-option-missing', options: options });
  select.value = opt.value;
  select.dispatchEvent(new Event('change'));
  await sleep(120);
  const okDisabledAfterPick = ok.disabled;
  ok.click();
  await sleep(1500);

  return JSON.stringify({
    before: before,
    after: Array.from(document.querySelectorAll('.space-list-card')).map(titleOf),
    title: title,
    options: options,
    okDisabledInitially: okDisabledInitially,
    okDisabledAfterPick: okDisabledAfterPick,
    errors: window.__qaErrors || [],
  });
})()
"""
        % (json.dumps(name, ensure_ascii=False), json.dumps(member_name, ensure_ascii=False))
    )
    return json.loads(await cdp.evaluate(script, await_promise=True))


def test_transfer_ownership_from_card_menu(live_site, cdp_browser):
    """真实浏览器：建空间 → 拉一个成员 → 菜单里转让 → 自己退出。

    转让不是"降级成管理员"，而是**当场退出**：卡片从转出方列表里消失，
    接收方那边变成 `is_owner=true`。
    """
    state = asyncio.run(_create_then_transfer(live_site, cdp_browser))
    print("\n转让所有权（真实浏览器）：" + json.dumps(state, ensure_ascii=False))

    result = state["transfer"]
    assert result["title"] == "转让所有权", result["title"]
    assert result["okDisabledInitially"] is True, "没选成员前「转让并退出」应当是禁用的"
    assert result["okDisabledAfterPick"] is False, "选中成员后按钮应当可用"
    assert any("陈舒" in text for text in result["options"]), result["options"]
    assert "浏览器转让测试" in result["before"], result["before"]
    assert "浏览器转让测试" not in result["after"], f"转让后卡片仍在：{result['after']}"
    assert result["errors"] == [], f"/spaces 有前端错误：{result['errors']}"

    # 库里与接口：所有权确实换人了，转出方已不是成员
    with httpx.Client(
        base_url=live_site["base_url"],
        timeout=10,
        cookies=live_site["tokens"]["lin"],
        trust_env=False,
    ) as client:
        mine = client.get("/api/spaces").json()["data"]["cards"]
        assert state["space_id"] not in [item["space"]["id"] for item in mine]
    with httpx.Client(
        base_url=live_site["base_url"],
        timeout=10,
        cookies=live_site["tokens"]["chen"],
        trust_env=False,
    ) as client:
        theirs = client.get("/api/spaces").json()["data"]["cards"]
        card = next((item for item in theirs if item["space"]["id"] == state["space_id"]), None)
    assert card is not None, "接收方列表里没有这个空间"
    assert card["is_owner"] is True and card["role"] == "owner", card


async def _create_then_transfer(site: dict, browser: dict) -> dict:
    """建临时空间 → 发邀请给陈舒 → 浏览器里以林知远身份转让。"""
    with httpx.Client(
        base_url=site["base_url"], timeout=10, cookies=site["tokens"]["lin"], trust_env=False
    ) as client:
        created = client.post(
            "/api/spaces",
            json={"name": "浏览器转让测试", "description": "验证转让入口", "quota_gb": 1},
            headers={"Origin": site["base_url"]},
        )
        assert created.status_code == 200, created.text[:200]
        space_id = created.json()["data"]["space_id"]

        invite = client.post(
            f"/api/spaces/{space_id}/invites",
            json={"role": "editor"},
            headers={"Origin": site["base_url"]},
        )
        assert invite.status_code == 200, invite.text[:200]
        code = invite.json()["data"]["invite"]["code"]

    with httpx.Client(
        base_url=site["base_url"], timeout=10, cookies=site["tokens"]["chen"], trust_env=False
    ) as client:
        joined = client.post(f"/api/join/{code}", json={}, headers={"Origin": site["base_url"]})
        assert joined.status_code == 200, joined.text[:200]
        assert joined.json()["data"]["joined"] is True, joined.text[:200]

    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + "/spaces")
        assert await cdp.wait_ready(), "/spaces 未就绪"
        transfer = await _transfer_via_menu(cdp, "浏览器转让测试", "陈舒")
        return {"space_id": space_id, "transfer": transfer}
    finally:
        await ws.close()


def test_home_space_card_matches_spaces_page_count(live_site, cdp_browser):
    """真实浏览器：首页卡「共享空间 N 个」与 `/spaces` 页头「共 N 个空间」必须同值。

    这是唯一能证明「用户看到的两个数字一致」的一层：API 契约相等不代表页面上
    渲染出来的文案相等（模板可能写了别的字段，或前端自己又算了一遍）。
    """
    state = asyncio.run(_space_count_in_browser(live_site, cdp_browser))
    print("\n共享空间计数（真实浏览器）：" + json.dumps(state, ensure_ascii=False))

    home, spaces, api = state["home"], state["spaces"], state["api"]

    # 0) 前提：两张页面都真的渲染了对应元素，否则下面的相等是「两边都空」的假绿
    assert home["path"] == "/" or home["path"] == "/space", f"首页路径异常：{home['path']}"
    assert home["cardCount"] == 4, f"首页应有 4 张统计卡，实际 {home['cardCount']}"
    assert home["label"] == "共享空间", f"该卡标题应为「共享空间」，实际 {home['label']!r}"
    assert home["value"].endswith("个"), f"卡值应带「个」后缀，实际 {home['value']!r}"
    assert spaces["path"] == "/spaces", f"/spaces 路径异常：{spaces['path']}"
    assert spaces["count"] is not None, f"页头没读到「共 N 个空间」：{spaces['sub']!r}"
    assert spaces["cards"] == (spaces["count"] or 0), (
        f"页头写 {spaces['count']} 个，实际渲染 {spaces['cards']} 张卡：{spaces['sub']!r}"
    )

    # 1) 核心断言：两个页面上的数字必须相同（整数字面值比较，避免 "2" vs 2 的歧义）
    home_digits = home["digits"].replace(",", "")
    assert home_digits.isdigit(), f"首页卡值里没有数字：{home['value']!r}"
    assert int(home_digits) == spaces["count"], (
        "首页卡「共享空间 {0} 个」与 /spaces「共 {1} 个空间」不一致"
        "（用户报障的原始症状）".format(home_digits, spaces["count"])
    )

    # 2) 三处（卡 / 页头 / 侧栏）与接口下发值全部对齐
    assert int(home_digits) == int(api["card"].replace(",", "")), (
        f"DOM 卡值 {home_digits} ≠ /api/dashboard 下发 {api['card']}（前端另算了一套？）"
    )
    assert spaces["count"] == api["list"], (
        f"页头 {spaces['count']} ≠ /api/spaces 卡片数 {api['list']}"
    )
    assert home["sidebar"] == api["sidebar"] == spaces["sidebar"], (
        "侧栏空间条目数应与接口 nav.spaces 一致："
        f"首页 DOM={home['sidebar']} /spaces DOM={spaces['sidebar']} API={api['sidebar']}"
    )
    assert home["sidebar"] == api["list"], (
        f"侧栏 {home['sidebar']} 条 ≠ /spaces 列表 {api['list']} 张卡"
    )

    # 3) 二次打开仍然一致（排除首帧竞态）
    assert state["homeAgain"]["digits"] == home["digits"], (
        f"首页两次打开数字不同：{home['digits']} → {state['homeAgain']['digits']}"
    )

    # 4) lin 只参与 2 个空间：卡上不许出现「全库 4 个」
    assert int(home_digits) == 2, f"lin 的共享空间数应为 2，实际 {home_digits}"
    assert len(api["names"]) == 2, f"lin 的空间列表应为 2 张卡，实际 {api['names']}"

    # 5) 页面无前端报错
    assert home["errors"] == [], f"首页有前端错误：{home['errors']}"
    assert spaces["errors"] == [], f"/spaces 有前端错误：{spaces['errors']}"


# ---------------------------------------------------------------------------
# 7. 表单控件与外壳的几何关系（增量 C）
# ---------------------------------------------------------------------------

# 量每个 `.field__row` 里的控件是否**完整落在**外壳盒子内，并记录控件的边框宽度。
# 用几何而不是截图比对：错位的本质就是「控件比外壳高」，用数字说话才抓得准。
FIELD_GEOMETRY_JS = (
    "JSON.stringify((() => {"
    "  const rows = Array.from(document.querySelectorAll('.field__row'));"
    "  return rows.map((row) => {"
    "    const inner = row.querySelector('.field__input, .select, .textarea');"
    "    if (!inner) return null;"
    "    const r = row.getBoundingClientRect();"
    "    const i = inner.getBoundingClientRect();"
    "    const cs = getComputedStyle(inner);"
    "    return {"
    "      rowH: Math.round(r.height),"
    "      innerH: Math.round(i.height),"
    "      top: Math.round(i.top - r.top),"
    "      bottom: Math.round(r.bottom - i.bottom),"
    "      borderW: parseFloat(cs.borderTopWidth) || 0,"
    "      tag: inner.tagName.toLowerCase()"
    "    };"
    "  }).filter(Boolean);"
    "})())"
)

OPEN_NEW_SPACE_MODAL_JS = (
    "(() => {"
    "  const bar = document.querySelector('.page-head__actions');"
    "  if (!bar) return 'no-bar';"
    "  const btn = Array.from(bar.querySelectorAll('button')).find("
    "    (item) => item.textContent.trim() === '新建共享空间'"
    "  );"
    "  if (!btn) return 'no-button';"
    "  btn.click();"
    "  return 'ok';"
    "})()"
)


async def _new_space_modal_geometry(site: dict, browser: dict) -> dict:
    """打开「新建共享空间」弹窗，量所有 `.field__row` 与内部控件的几何关系。"""
    cdp, ws = await _open_page(browser)
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["lin"])
        await cdp.goto(site["base_url"] + "/spaces")
        assert await cdp.wait_ready(), "/spaces 未就绪"

        clicked = await cdp.evaluate(OPEN_NEW_SPACE_MODAL_JS)
        opened = await _wait_until(cdp, "document.querySelectorAll('.modal-card').length === 1")
        await asyncio.sleep(0.3)
        rows = json.loads(await cdp.evaluate(FIELD_GEOMETRY_JS))
        errors = json.loads(await cdp.evaluate("JSON.stringify(window.__qaErrors || [])"))
        return {"clicked": clicked, "opened": opened, "rows": rows, "errors": errors}
    finally:
        await ws.close()


def test_new_space_modal_fields_are_not_clipped(live_site, cdp_browser):
    """弹窗里每个输入控件都必须完整待在自己的外壳内，且不出现「框套框」。

    回归的是用户报障的错位：`.field__row` 固定 `height: 44px`，却包了
    `rows="3"` 的 textarea（约 100px），控件上下各溢出一截，placeholder
    第一行压在边框上；`.select` 自带边框塞进同样有边框的外壳，成了双层框。
    """
    state = asyncio.run(_new_space_modal_geometry(live_site, cdp_browser))
    print("\n新建空间弹窗控件几何：" + json.dumps(state, ensure_ascii=False))

    assert state["clicked"] == "ok", f"页头没有「新建共享空间」按钮：{state['clicked']}"
    assert state["opened"] is True, "点「新建共享空间」后没有出现弹窗"
    assert state["rows"], "弹窗里没有量到任何 .field__row"

    for index, row in enumerate(state["rows"]):
        assert row["top"] >= -1 and row["bottom"] >= -1, (
            f"第 {index + 1} 个字段（{row['tag']}）超出了外壳："
            f"上溢 {row['top']}px / 下溢 {row['bottom']}px，"
            f"外壳 {row['rowH']}px 装不下控件 {row['innerH']}px"
        )
        assert row["borderW"] == 0, (
            f"第 {index + 1} 个字段（{row['tag']}）自带 {row['borderW']}px 边框，"
            "和 .field__row 的边框叠成了双层框"
        )

    # 多行字段必须真的撑开了：外壳高度要明显大于单行的 44px 兜底
    textarea_rows = [row for row in state["rows"] if row["tag"] == "textarea"]
    assert textarea_rows, "弹窗里没找到 textarea（空间说明应该是多行输入）"
    assert textarea_rows[0]["rowH"] > 60, (
        f"多行输入的外壳只有 {textarea_rows[0]['rowH']}px，说明还在用单行的 44px 固定高度"
    )
    assert state["errors"] == [], f"/spaces 有前端错误：{state['errors']}"
