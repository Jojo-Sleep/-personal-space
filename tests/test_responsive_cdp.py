"""390 / 360 两档（真实浏览器排版）不横向溢出的测量。

为什么不用 `--window-size`：Windows 上 Edge/Chrome 会把窗口宽钳到约 481px，
`innerWidth` 拿到 481，`scrollWidth=481` 会被误读成"越界"。这里统一走 CDP
`Emulation.setDeviceMetricsOverride` 真正把视口设成 390 / 360 再量。

依赖（本机已具备，缺失则整文件 skip，不会拖红别的用例）：
- `websockets`（CDP 客户端，venv 内已有）
- Edge 或 Chrome 可执行文件（headless）

被测站点是**另起的真实 uvicorn 进程**（临时种子库 + 临时存储），
与其余用例的 ASGI 内存调用互补：这里量的是真实排版，不是字符串匹配。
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


def _free_port() -> int:
    """取一个空闲端口。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_browser() -> Path:
    """找本机浏览器；找不到则 skip。"""
    for candidate in BROWSER_CANDIDATES:
        if candidate.exists():
            return candidate
    pytest.skip("本机没有可用的 Edge/Chrome，跳过真实排版测量")


def _wait_http(url: str, *, timeout: float = 30.0) -> dict:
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


@pytest.fixture(scope="module")
def live_site(seed_template: Path, tmp_path_factory: pytest.TempPathFactory):
    """另起一个真实 uvicorn（独立种子库 + 独立存储），产出页面清单。"""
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
        cookies = {}
        for email in ("lin@zhiyuan.dev", "admin@zhiyuan.dev"):
            with httpx.Client(base_url=base_url, timeout=10) as client:
                login = client.post(
                    "/login", data={"email": email, "password": "zhiyuan2026"}
                )
                assert login.status_code == 303, f"{email} 登录失败"
                cookies[email] = login.cookies["zsid"]

        # 用真实接口解析 2026-Q4 的 id，避免把种子主键写死在用例里
        with httpx.Client(base_url=base_url, timeout=10) as client:
            client.post("/login", data={"email": "lin@zhiyuan.dev", "password": "zhiyuan2026"})
            parent = None
            for name in ("设计稿", "2026-Q4"):
                params = {} if parent is None else {"folder": parent}
                items = client.get("/api/files", params=params).json()["data"]["items"]
                hit = next(item for item in items if item["name"] == name and item["is_dir"])
                parent = hit["id"]
            folder_id = parent

        yield {
            "base_url": base_url,
            "cookies": cookies,
            "pages": (
                ("/space", "lin@zhiyuan.dev"),
                (f"/drive?folder={folder_id}", "lin@zhiyuan.dev"),
                ("/notes", "lin@zhiyuan.dev"),
                ("/spaces/1", "lin@zhiyuan.dev"),
                ("/admin", "admin@zhiyuan.dev"),
            ),
        }
    finally:
        process.kill()
        process.wait(timeout=10)
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.fixture(scope="module")
def cdp_browser(tmp_path_factory: pytest.TempPathFactory):
    """起一个 headless 浏览器，返回它的 CDP HTTP 端点。"""
    browser = _find_browser()
    port = _free_port()
    profile = tmp_path_factory.mktemp("browser-profile")
    process = subprocess.Popen(
        [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-sync",
            f"--user-data-dir={profile}",
            f"--remote-debugging-port={port}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cdp = f"http://127.0.0.1:{port}"
    try:
        _wait_http(f"{cdp}/json/version")
        yield {"http": cdp}
    finally:
        # Edge 会派生子进程，按进程树杀，避免留下后台进程
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
        process.wait(timeout=10) if process.poll() is None else None


async def _measure(site: dict, browser: dict) -> list[dict]:
    """对 5 个页面 × 2 档宽度逐个测量 scrollWidth 与越界元素。"""
    target = httpx.put(f"{browser['http']}/json/new?about:blank", timeout=10).json()
    message_id = 0
    results: list[dict] = []

    async with websockets.connect(target["webSocketDebuggerUrl"], max_size=8 * 1024 * 1024) as ws:
        async def call(method: str, params: dict | None = None) -> dict:
            nonlocal message_id
            message_id += 1
            await ws.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
            while True:
                message = json.loads(await ws.recv())
                if message.get("id") == message_id:
                    return message

        await call("Page.enable")
        await call("Network.enable")
        await call("Runtime.enable")

        for width in VIEWPORTS:
            await call(
                "Emulation.setDeviceMetricsOverride",
                {
                    "width": width,
                    "height": VIEWPORT_HEIGHT,
                    "deviceScaleFactor": 1,
                    "mobile": False,
                },
            )
            for path, email in site["pages"]:
                await call(
                    "Network.setCookie",
                    {
                        "name": "zsid",
                        "value": site["cookies"][email],
                        "domain": "127.0.0.1",
                        "path": "/",
                    },
                )
                await call("Page.navigate", {"url": site["base_url"] + path})
                for _ in range(60):
                    ready = await call(
                        "Runtime.evaluate",
                        {"expression": "document.readyState", "returnByValue": True},
                    )
                    if ready["result"]["result"].get("value") == "complete":
                        break
                    await asyncio.sleep(0.1)
                await asyncio.sleep(0.2)  # 等字体/图片回流
                measured = await call(
                    "Runtime.evaluate", {"expression": MEASURE_EXPR, "returnByValue": True}
                )
                payload = json.loads(measured["result"]["result"]["value"])
                results.append(
                    {
                        "width": width,
                        "path": path,
                        "viewport": payload["viewport"],
                        "scroll": payload["scroll"],
                        "offenders": payload["offenders"],
                    }
                )
    return results


def test_no_horizontal_overflow_at_390_and_360(live_site, cdp_browser):
    """390 / 360 两档下 5 个页面均不得横向溢出，且没有越过右边的元素。"""
    results = asyncio.run(_measure(live_site, cdp_browser))

    table = "\n".join(
        f"{row['width']:>4}px  {row['path']:<22} "
        f"viewport={row['viewport']:<4} scrollWidth={row['scroll']:<4} "
        f"offenders={row['offenders']}"
        for row in results
    )
    print("\n真实排版测量结果：\n" + table)

    assert len(results) == len(VIEWPORTS) * 5, "测量覆盖应为 5 页面 × 2 档"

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


def test_thumb_route_serves_image(live_site):
    """F-02 补强：/thumb/{id} 返回真实 PNG，且越权访问 404。"""
    base_url = live_site["base_url"]
    with httpx.Client(base_url=base_url, timeout=10) as lin:
        lin.post("/login", data={"email": "lin@zhiyuan.dev", "password": "zhiyuan2026"})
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
        chen.post("/login", data={"email": "chen.shu@team.dev", "password": "zhiyuan2026"})
        forbidden = chen.get(f"/thumb/{image['id']}")

    assert forbidden.status_code == 404, "他人私有图片的缩略图必须 404（不泄露存在性）"
