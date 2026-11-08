"""路由矩阵：17 条页面路由 × 3 种身份 + 关键 API × 3 种身份。

用法（项目根目录）：
    .venv/Scripts/python.exe tests/route_matrix.py

脚本复用 conftest 的临时库与引擎工具，输出 Markdown 表格，供 QA 报告直接粘贴。
命名不以 test_ 开头，pytest 不会收集它。

改造后的预期（与 SSR 版最大的差别）：
- **页面路由一律 200 + text/html + 含 `id="app"`**，不再有 302；
- **API 按身份 200 / 401 / 403**，未登录永远是 401 JSON（不是跳转）。
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import conftest as H  # noqa: E402  （会自动把 PS_* 指向临时目录）

# (序号, 路径, 说明)
PAGE_ROUTES: tuple[tuple[int, str, str], ...] = (
    (1, "/", "站点根（前端守卫分流）"),
    (2, "/login", "登录页"),
    (3, "/space", "D1/M1 个人空间首页"),
    (4, "/drive", "D2 云空间"),
    (5, "/drive/trash", "回收站"),
    (6, "/notes", "D3 备忘录"),
    (7, "/spaces", "共享空间列表"),
    (8, "/spaces/1", "D4 设计共建"),
    (9, "/s/design-a7f3", "公开分享（提取码）"),
    (10, "/admin", "G1 运营总览"),
    (11, "/admin/users", "G2 用户与配额"),
    (12, "/admin/review", "G3 内容审核"),
    (13, "/admin/review/1", "G5 审核处理"),
    (14, "/admin/audit", "G4 审计日志"),
    (15, "/admin/settings", "系统设置"),
    (16, "/tokens", "T1 设计令牌"),
    (17, "/no-such-page", "catch-all → NotFoundView"),
)

# (路径, 说明, 各身份期望：anonymous / lin / admin)
API_ROUTES: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("/healthz", "健康检查", (200, 200, 200)),
    ("/api/bootstrap", "外壳上下文（公开）", (200, 200, 200)),
    ("/api/dashboard", "D1 聚合", (401, 200, 200)),
    ("/api/files", "D2 目录列举", (401, 200, 200)),
    ("/api/notes", "D3 笔记列表", (401, 200, 200)),
    ("/api/spaces", "D4 空间列表", (401, 200, 200)),
    ("/api/spaces/1", "D4 空间详情", (401, 200, 200)),
    ("/api/share/design-a7f3", "分享页四态（公开）", (200, 200, 200)),
    ("/api/admin/stats", "G1 KPI", (401, 403, 200)),
    ("/api/admin/users", "G2 用户列表", (401, 403, 200)),
    ("/api/review", "G3 队列", (401, 403, 200)),
    ("/api/audit", "G4 审计", (401, 403, 200)),
    ("/api/does-not-exist", "未知接口（404 JSON）", (404, 404, 404)),
)

IDENTITIES = ("anonymous", "lin", "admin")
EMAILS = {"lin": "lin@zhiyuan.dev", "admin": "admin@zhiyuan.dev"}


async def _prepare(tmp: Path):
    """建一份种子库并把全局会话工厂切过去。"""
    db_path = tmp / "matrix.db"
    await H._build_template(db_path)
    engine = H._new_engine(db_path)
    H.session_module.SessionLocal = H._new_sessionmaker(engine)
    H.session_module.engine = engine
    H.settings.STORAGE_DIR = tmp / "files"
    H.settings.THUMB_DIR = tmp / "thumbs"
    H.settings.EXPORT_DIR = tmp / "exports"
    H.storage_service._storage = None
    H.stats_service.cache.clear()
    return engine


async def _login(email: str):
    """登录并返回带 Cookie 的客户端（走 `/api/auth/login` JSON）。"""
    client = H._make_client()
    response = await client.post(
        "/api/auth/login", json={"email": email, "password": H.DEMO_PASSWORD}
    )
    assert response.status_code == 200, f"{email} 登录失败：{response.status_code}"
    assert response.json()["data"]["ok"] is True, f"{email} 登录未通过：{response.text[:200]}"
    return client


async def main() -> None:
    """跑完整矩阵并打印两张 Markdown 表格。"""
    tmp = Path(tempfile.mkdtemp(prefix="zhispace-matrix-"))
    engine = await _prepare(tmp)
    clients = {"anonymous": H._make_client(), "lin": await _login(EMAILS["lin"]),
               "admin": await _login(EMAILS["admin"])}

    try:
        # 1) 页面路由：一律 200 + HTML 壳
        print("\n### 页面路由（17 条 × 3 身份）\n")
        print("| # | 路径 | 说明 | " + " | ".join(IDENTITIES) + " |")
        print("|---|---|---|" + "---|" * len(IDENTITIES))
        for index, path, label in PAGE_ROUTES:
            cells = []
            for identity in IDENTITIES:
                response = await clients[identity].get(path)
                shell = 'id="app"' in response.text
                cells.append(f"{response.status_code} {'壳' if shell else '非壳'}")
            print(f"| {index} | `{path}` | {label} | " + " | ".join(cells) + " |")

        # 2) API 路由：按身份 200 / 401 / 403
        print("\n### 接口路由（关键 13 条 × 3 身份）\n")
        print("| 路径 | 说明 | " + " | ".join(IDENTITIES) + " | 符合预期 |")
        print("|---|---|" + "---|" * len(IDENTITIES) + "---|")
        for path, label, expected in API_ROUTES:
            cells = []
            actual = []
            for identity in IDENTITIES:
                response = await clients[identity].get(path)
                actual.append(response.status_code)
                cells.append(str(response.status_code))
            ok = tuple(actual) == expected
            print(f"| `{path}` | {label} | " + " | ".join(cells) + f" | {'✅' if ok else '❌'} |")
    finally:
        for client in clients.values():
            await client.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
