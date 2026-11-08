"""B 类 · 构建冒烟：产物是否就位、fallback 是否只吞页面而不吞接口/资源。

这组用例守的是迁移设计 §10 的四条高频风险：
- 风险 1：SPA fallback 吞掉一切（接口打错字拿到 200 的 index.html）→ 断言 `/api/nope` 是 404 JSON；
- 风险 6：忘记 build / 改了绝对 CSS 路径 → 断言 dist 产物、3 个 CSS link、503 提示；
- 风险 2：`base` 与 Router base 冲突 → 断言产物里资源前缀是 `/static/dist/`；
- 开发服务器地址被打进生产包 → 断言产物里没有 `localhost:5173`。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = PROJECT_ROOT / "app" / "static" / "dist"
INDEX_FILE = DIST_DIR / "index.html"
CSS_DIR = PROJECT_ROOT / "app" / "static" / "css"


def test_dist_index_exists():
    """`app/static/dist/index.html` 存在且非空（B1 起就必须有）。"""
    assert INDEX_FILE.is_file(), "前端产物缺失：请先 npm --prefix frontend run build"
    assert INDEX_FILE.stat().st_size > 1024, "index.html 过小，疑似占位文件"


def test_dist_has_hashed_entry_js_and_spa_css():
    """`dist/assets/` 至少有 1 个带 hash 的入口 JS 与 1 个 SPA 自有 CSS。"""
    assets = DIST_DIR / "assets"

    assert assets.is_dir(), "缺少 dist/assets 目录"
    js_files = list(assets.glob("*.js"))
    css_files = list(assets.glob("*.css"))
    assert js_files, "缺少入口 JS（Vite 未构建）"
    assert css_files, "缺少 SPA 自有 CSS（spa.css 未进构建链）"
    assert all(re.search(r"-[A-Za-z0-9_]{8}\.js$", path.name) for path in js_files), (
        f"入口 JS 未带 hash，长缓存会失效：{[path.name for path in js_files]}"
    )


def test_index_references_three_design_system_css():
    """三份设计系统 CSS 用绝对路径引入，且 Vite 不改写（§4.3 决定成败的一步）。"""
    body = INDEX_FILE.read_text(encoding="utf-8")

    design_links = re.findall(r'href="(/static/css/[a-z]+\.css)"', body)
    assert design_links == ["/static/css/tokens.css", "/static/css/app.css", "/static/css/admin.css"], (
        f"设计系统 CSS 的引用顺序/数量不对：{design_links}"
    )
    # 反过来：SPA 自有样式必须走构建链（少一份则 <Transition>/#boot 样式丢失）
    spa_links = re.findall(r'href="(/static/dist/assets/[^"]+\.css)"', body)
    assert len(spa_links) == 1, f"SPA 自有 CSS 应恰好 1 份（构建产物），实际 {spa_links}"


def test_index_has_mount_point_and_inline_boot_skeleton():
    """空壳挂载点 + 纯内联 loading 骨架（不依赖任何外部文件）。"""
    body = INDEX_FILE.read_text(encoding="utf-8")

    assert 'id="app"' in body
    assert 'id="boot"' in body, "缺少首屏 loading 骨架"
    assert "<noscript>" in body, "缺少无 JS 兜底说明（分享页在无 JS 时至少能读到一句话）"


def test_build_contains_no_dev_server_address():
    """产物里不得出现 `localhost:5173` / `127.0.0.1:5173`（防止把 dev 地址打进生产）。"""
    offenders: list[str] = []
    for path in list(DIST_DIR.rglob("*.js")) + list(DIST_DIR.rglob("*.css")) + [INDEX_FILE]:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in ("localhost:5173", "127.0.0.1:5173", ":5173"):
            if pattern in text:
                offenders.append(f"{path.name} 含 {pattern}")

    assert offenders == [], "构建产物包含开发服务器地址：" + "; ".join(offenders)


async def test_absolute_css_paths_are_really_served(client):
    """index.html 里写的绝对路径必须真的能取到 200（改错前缀时页面仍 200，但全站无样式）。"""
    for name in ("tokens", "app", "admin"):
        response = await client.get(f"/static/css/{name}.css")
        assert response.status_code == 200, f"/static/css/{name}.css 取不到"
        assert len(response.text) > 200


async def test_unknown_api_returns_json_404_not_html(client):
    """`/api/*` 打错字必须 404 JSON，绝不能返回 200 的 index.html（风险 1）。"""
    response = await client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert set(payload) == {"code", "data", "message"}
    assert payload["code"] == "NOT_FOUND"
    assert payload["data"] is None


@pytest.mark.parametrize(
    "path",
    ("/static/dist/assets/does-not-exist.js", "/static/css/nope.css", "/foo.png", "/a/b/c.js"),
)
async def test_missing_assets_and_extension_paths_are_404(client, path):
    """缺失静态资源与带扩展名的路径一律 404（不返回 HTML，避免"资源 404 却拿到页面"）。"""
    response = await client.get(path)

    assert response.status_code == 404, f"{path} 应 404，实际 {response.status_code}"


async def test_spa_fallback_only_handles_get(client):
    """catch-all 只注册了 GET：非 GET 的未知路径得到 405，写接口打错字能立刻发现。"""
    response = await client.post("/no-such-page")

    assert response.status_code == 405


async def test_missing_dist_returns_503_app_not_built(client, monkeypatch):
    """`dist/` 缺失时 → 503 + `code=APP_NOT_BUILT`（新人第一次跑最容易踩的坑）。"""
    backup = DIST_DIR.with_name("dist__qa_backup")
    assert not backup.exists(), f"临时备份目录已存在，上一次测试可能没清理干净：{backup}"
    DIST_DIR.rename(backup)
    try:
        response = await client.get("/space")
    finally:
        backup.rename(DIST_DIR)

    assert response.status_code == 503
    payload = response.json()
    assert payload["code"] == "APP_NOT_BUILT"
    assert "npm run build" in payload["message"]
    assert DIST_DIR.is_dir(), "dist 目录必须被恢复"


async def test_healthz_reports_seed_ready(client):
    """健康检查：进程 + 数据库 + 种子版本（部署探活用）。"""
    response = await client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["db"] is True
    assert payload["seed"]


def test_no_template_directory_left():
    """SSR 残根必须为 0：`app/templates` 与 `app/static/js` 目录都不该存在（§7.6）。"""
    assert not (PROJECT_ROOT / "app" / "templates").exists(), "app/templates 未删除"
    assert not (PROJECT_ROOT / "app" / "static" / "js").exists(), "app/static/js 岛屿未删除"


def test_css_design_system_is_untouched():
    """三份设计系统 CSS 仍在 `app/static/css/`（不能被搬进 frontend/src）。"""
    for name in ("tokens.css", "app.css", "admin.css"):
        assert (CSS_DIR / name).is_file(), f"设计系统样式 {name} 不见了"
    lines = len((CSS_DIR / "app.css").read_text(encoding="utf-8").splitlines())
    assert lines > 3000, f"app.css 行数明显缩水：{lines} 行（改造前约 4,328 行）"


def test_route_matrix_expectation_is_documented():
    """把「页面路由全部 200」这条新契约钉成可读的常量，防止有人重新加 302。"""
    from app.main import ASSET_EXT, RESERVED_PREFIXES

    assert RESERVED_PREFIXES == {"api", "static", "thumb"}
    assert ASSET_EXT.search("/static/dist/assets/index-abc123.js")


def test_migration_doc_exists():
    """设计文档在仓库里（QA 报告的每个判定都能回溯到章节）。"""
    doc = PROJECT_ROOT / "docs" / "04-VUE-MIGRATION.md"
    assert doc.is_file()
    assert "测试策略调整" in doc.read_text(encoding="utf-8")
