"""17 条页面路由 × 3 种身份（未登录 / lin / admin）的 HTTP 状态码矩阵。

用法（项目根目录）：
    .venv/Scripts/python.exe tests/route_matrix.py

脚本复用 conftest 的临时库与引擎工具，输出 Markdown 表格，供 QA 报告直接粘贴。
命名不以 test_ 开头，pytest 不会收集它。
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

# (序号, 方法, 路径, 说明)
ROUTES: tuple[tuple[int, str, str, str], ...] = (
    (1, "GET", "/", "站点根（已登录分流）"),
    (2, "GET", "/login", "登录页"),
    (3, "POST", "/logout", "登出"),
    (4, "GET", "/space", "D1 个人空间首页"),
    (5, "GET", "/drive", "D2 云空间"),
    (6, "GET", "/drive/trash", "回收站"),
    (7, "GET", "/notes", "D3 备忘录"),
    (8, "GET", "/spaces", "共享空间列表"),
    (9, "GET", "/spaces/1", "D4 设计共建"),
    (10, "GET", "/s/design-a7f3", "公开分享（提取码）"),
    (11, "GET", "/admin", "G1 运营总览"),
    (12, "GET", "/admin/users", "G2 用户与配额"),
    (13, "GET", "/admin/review", "G3 内容审核"),
    (14, "GET", "/admin/review/1", "G5 审核处理"),
    (15, "GET", "/admin/audit", "G4 审计日志"),
    (16, "GET", "/admin/settings", "系统设置"),
    (17, "GET", "/tokens", "T1 设计令牌"),
)

IDENTITIES = ("未登录", "lin", "admin")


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
    """登录并返回带 Cookie 的客户端。"""
    client = H._make_client()
    response = await client.post(
        "/login", data={"email": email, "password": H.DEMO_PASSWORD}
    )
    assert response.status_code == 303, f"{email} 登录失败：{response.status_code}"
    return client


def _cell(status: int, location: str) -> str:
    """把状态码渲染成表格单元格（302 附带跳转目标）。"""
    if status in (301, 302, 303, 307, 308):
        return f"{status} → `{location}`"
    return str(status)


EMAILS = {"lin": "lin@zhiyuan.dev", "admin": "admin@zhiyuan.dev"}


async def _post_once(identity: str, path: str):
    """写操作用一次性客户端，避免登出把矩阵其它请求的会话撤掉。"""
    client = H._make_client()
    try:
        if identity in EMAILS:
            await client.post(
                "/login",
                data={"email": EMAILS[identity], "password": H.DEMO_PASSWORD},
            )
        return await client.post(path)
    finally:
        await client.aclose()


async def main() -> None:
    """跑完整矩阵并打印 Markdown 表格。"""
    tmp = Path(tempfile.mkdtemp(prefix="zhispace-matrix-"))
    engine = await _prepare(tmp)
    clients = {
        "未登录": H._make_client(),
        "lin": await _login("lin@zhiyuan.dev"),
        "admin": await _login("admin@zhiyuan.dev"),
    }

    rows: list[str] = []
    try:
        header = "| # | 方法 | 路径 | 说明 | " + " | ".join(IDENTITIES) + " |"
        divider = "|---|---|---|---|" + "---|" * len(IDENTITIES)
        rows.extend((header, divider))
        for index, method, path, label in ROUTES:
            cells: list[str] = []
            for identity in IDENTITIES:
                if method == "POST":
                    response = await _post_once(identity, path)
                else:
                    response = await clients[identity].get(path)
                cells.append(
                    _cell(response.status_code, response.headers.get("location", ""))
                )
            rows.append(f"| {index} | {method} | `{path}` | {label} | " + " | ".join(cells) + " |")
    finally:
        for client in clients.values():
            await client.aclose()
        await engine.dispose()

    print("\n".join(rows))


if __name__ == "__main__":
    asyncio.run(main())
