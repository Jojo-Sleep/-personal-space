"""B 类 · 前后端分离后的两条边界契约。

1. **前端产物自持**：`frontend/dist` 里的 HTML 只引用自己目录下的资源
   （`/assets/*`、`/css/*`、`/favicon.svg`），**不含任何 `/static/` 前缀**，
   也不再出现开发服务器地址 —— 这份产物可以直接丢给 nginx / 任一静态服务器。
2. **后端只回 JSON**：`/` 回一段 JSON 指路牌，页面路径、`/static/*` 一律 404 JSON，
   而且 `app/main.py` 源码里不允许再出现 `StaticFiles` / `spa_fallback`
   （防止有人"顺手"把静态托管加回来）。

跑这组用例前需要先构建一次：`cd frontend && npm run build`。
"""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
INDEX_FILE = DIST_DIR / "index.html"
CSS_DIR = PROJECT_ROOT / "frontend" / "public" / "css"
MAIN_PY = PROJECT_ROOT / "app" / "main.py"


# ---------------------------------------------------------------------------
# 1. 前端产物
# ---------------------------------------------------------------------------


def test_dist_index_exists():
    """`frontend/dist/index.html` 存在且非空（前端独立构建的产物）。"""
    assert INDEX_FILE.is_file(), "前端产物缺失：请先 cd frontend && npm run build"
    assert INDEX_FILE.stat().st_size > 1024, "index.html 过小，疑似占位文件"


def test_dist_has_hashed_entry_js_and_spa_css():
    """`dist/assets/` 至少有 1 个带 hash 的入口 JS 与 1 个 SPA 自有 CSS。"""
    assets = DIST_DIR / "assets"

    assert assets.is_dir(), "缺少 dist/assets 目录"
    js_files = list(assets.glob("*.js"))
    css_files = list(assets.glob("*.css"))
    assert js_files, "缺少入口 JS（Vite 未构建）"
    assert css_files, "缺少 SPA 自有 CSS（spa.css 未进构建链）"
    assert all(re.search(r"-[A-Za-z0-9_-]{8}\.js$", path.name) for path in js_files), (
        f"入口 JS 未带 hash，长缓存会失效：{[path.name for path in js_files]}"
    )


def test_index_references_self_owned_css():
    """三份设计系统 CSS 走 public 原样拷贝（`/css/*`），SPA 自有样式走构建链。"""
    body = INDEX_FILE.read_text(encoding="utf-8")

    design_links = re.findall(r'href="(/css/[a-z]+\.css)"', body)
    assert design_links == ["/css/tokens.css", "/css/app.css", "/css/admin.css"], (
        f"设计系统 CSS 的引用顺序/数量不对：{design_links}"
    )
    spa_links = re.findall(r'href="(/assets/[^"]+\.css)"', body)
    assert len(spa_links) == 1, f"SPA 自有 CSS 应恰好 1 份（构建产物），实际 {spa_links}"
    assert 'href="/favicon.svg"' in body, "favicon 应由前端自己提供"


def test_public_assets_are_copied_into_dist():
    """`public/` 下的文件必须原样落到 dist（否则线上整站无样式）。"""
    for name in ("tokens", "app", "admin"):
        built = DIST_DIR / "css" / f"{name}.css"
        assert built.is_file(), f"dist/css/{name}.css 缺失：public 目录未被拷贝"
        assert built.stat().st_size > 200
    assert (DIST_DIR / "favicon.svg").is_file(), "dist/favicon.svg 缺失"


def test_index_has_mount_point_and_inline_boot_skeleton():
    """空壳挂载点 + 纯内联 loading 骨架（不依赖任何外部文件）。"""
    body = INDEX_FILE.read_text(encoding="utf-8")

    assert 'id="app"' in body
    assert 'id="boot"' in body, "缺少首屏 loading 骨架"
    assert "<noscript>" in body, "缺少无 JS 兜底说明"


def test_build_has_no_backend_static_prefix():
    """产物里不允许出现 `/static/`：那是后端托管的旧形态，分离后必须彻底断掉。"""
    offenders: list[str] = []
    for path in [INDEX_FILE, *DIST_DIR.rglob("*.css"), *DIST_DIR.rglob("*.js")]:
        if path.is_file() and "/static/" in path.read_text(encoding="utf-8", errors="ignore"):
            offenders.append(path.name)

    assert offenders == [], "产物仍引用后端静态前缀 /static/：" + ", ".join(offenders)


def test_build_contains_no_dev_server_address():
    """产物里不得出现 `:5173`（防止把 dev 地址打进生产）。"""
    offenders: list[str] = []
    for path in list(DIST_DIR.rglob("*.js")) + list(DIST_DIR.rglob("*.css")) + [INDEX_FILE]:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in ("localhost:5173", "127.0.0.1:5173", ":5173"):
            if pattern in text:
                offenders.append(f"{path.name} 含 {pattern}")

    assert offenders == [], "构建产物包含开发服务器地址：" + "; ".join(offenders)


def test_design_system_css_lives_in_frontend():
    """三份设计系统 CSS 归前端所有（`frontend/public/css/`），后端目录里不许有副本。"""
    for name in ("tokens.css", "app.css", "admin.css"):
        assert (CSS_DIR / name).is_file(), f"设计系统样式 {name} 不见了"
    lines = len((CSS_DIR / "app.css").read_text(encoding="utf-8").splitlines())
    assert lines > 3000, f"app.css 行数明显缩水：{lines} 行"

    assert not (PROJECT_ROOT / "app" / "static").exists(), "app/static 应已整目录删除"


# ---------------------------------------------------------------------------
# 2. 后端边界
# ---------------------------------------------------------------------------


def test_backend_still_has_no_static_hosting():
    """源码级护栏：`app/main.py` 不许再出现静态托管或 SPA fallback。"""
    source = MAIN_PY.read_text(encoding="utf-8")

    for forbidden in ("StaticFiles", "spa_fallback", "index.html", "FileResponse"):
        assert forbidden not in source, f"app/main.py 仍包含 {forbidden}，前后端没有真正分离"


async def test_root_returns_api_hint(client):
    """`/` 不是页面：返回 **JSON 指路牌**（不是 HTML，也不是白屏 404）。

    分离后最容易踩的坑就是"打开 8000 一片 404，以为服务挂了"。
    根路径给一段纯 JSON 说明前端在哪，既保住"后端不渲染 HTML"的边界，
    又不至于让人靠 README 才能找到界面。
    """
    response = await client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert payload["code"] == "API_ONLY"
    assert payload["data"]["health"] == "/healthz"
    assert "5173" in payload["data"]["frontend"]["dev"]
    assert "<" not in response.text, "根路径不许吐 HTML"


async def test_page_paths_are_404_json(client):
    """所有前端路由（`/space`、`/admin`…）都不该在后端存在。"""
    for path in ("/space", "/drive", "/notes", "/login", "/admin/audit", "/s/design-a7f3"):
        response = await client.get(path)
        assert response.status_code == 404, f"{path} 仍被后端接管"
        assert response.headers["content-type"].startswith("application/json")


async def test_unknown_api_returns_json_404(client):
    """`/api/*` 打错字 → 404 JSON（统一错误结构）。"""
    response = await client.get("/api/does-not-exist")

    assert response.status_code == 404
    payload = response.json()
    assert set(payload) == {"code", "data", "message"}
    assert payload["code"] == "NOT_FOUND"
    assert payload["data"] is None


async def test_static_prefix_is_gone(client):
    """`/static/*` 已随 app/static 一起删除，一律 404。"""
    for path in ("/static/css/tokens.css", "/static/dist/assets/index-abc.js", "/foo.png"):
        response = await client.get(path)
        assert response.status_code == 404, f"{path} 仍能取到，静态托管未摘干净"


async def test_healthz_reports_seed_ready(client):
    """健康检查：进程 + 数据库 + 种子版本（部署探活用）。"""
    response = await client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["db"] is True
    assert payload["seed"]
