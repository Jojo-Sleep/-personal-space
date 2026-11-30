"""生产模式独立验收：空库启动 / 首启 bootstrap / 建号 / 真实容量 / 演示零回归。

与 `tests/test_prod_bootstrap.py`（工程师自测，进程内 monkeypatch lifespan）的分工：
**本文件一律起真实 uvicorn 子进程**，每个进程指向一份独立的临时 SQLite 库与临时存储
目录。理由很简单 —— 这三件改动全部发生在 **进程启动期**（lifespan 里的 seed 开关 /
`_bootstrap_admin`），进程内替换 `SessionLocal` 无法证明"重启一次不会多建一个管理员"，
也无法证明启动日志里真的有那句跳过提示。

七条链路（对应任务 #2 的验收标准）：

1. `test_empty_database_startup_creates_only_schema` —— 关种子 + 空库：表结构齐全、
   六张核心表 0 行、`/healthz.seed == "disabled"`、有跳过提示。
2. `test_bootstrap_admin_is_idempotent_across_three_real_restarts` —— 三次真实重启，
   第二次**换一套完全不同的凭据**，行数与邮箱都不变；`audit/verify` 仍 `ok`。
3. `test_bootstrap_admin_incomplete_config_does_not_block_startup` —— 只配一个 /
   密码 7 位：ERROR 日志、不建行、进程照样起得来。
4. `test_quota_starts_at_zero_and_tracks_exact_bytes` —— 0 B → 上传已知字节 → 软删 →
   清空回收站，每一跳都对**真实字节**做断言。
5. `test_upload_beyond_one_gb_quota_is_rejected` —— 1 GB 配额填到临界再传，409
   `QUOTA_EXCEEDED`，且账本一个字节都没动。
6. `test_create_user_validation_matrix` / `test_demo_library_permission_matrix` ——
   409/422 矩阵与 403 权限矩阵。
7. `test_canonical_demo_seed_baseline` / `test_real_demo_library_is_untouched` ——
   演示站零回归（前者跑标准种子，后者跑 `data/app.db` 的副本）。
   外加两条真实浏览器用例（新建用户弹窗：能不能建出来 + 几何上有没有被截断）。

约定：断言"关系"与**实测字节**，不把 12.4 GB 之类的魔数当唯一真值 ——
12.4 GB 只作为"演示模式的期望展示值"出现，且同时用库里 `used_bytes - trash_bytes`
算出的值做交叉验证。整个文件不修改 `app/` 与 `frontend/src/` 下任何源码。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import math
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.db.seed import SEED_VERSION
from app.security import humanize_bytes
from conftest import data_of, err_of

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

DEMO_PASSWORD = "zhiyuan2026"
LIN_EMAIL = "lin@zhiyuan.dev"
ADMIN_EMAIL = "admin@zhiyuan.dev"
AUDITOR_EMAIL = "auditor@zhiyuan.dev"

GB = 1024**3
MB = 1024**2

CORE_TABLES = ("user", "space", "file_node", "quota_usage", "admin_user", "audit_log")

BOOTSTRAP_EMAIL = "root@example.com"
BOOTSTRAP_PASSWORD = "root-pass-2026"

# 新建真实用户用的固定夹具数据（每个用例自己挑唯一的名字，避免互相污染）
REAL_USER = {
    "username": "qa_real_user",
    "email": "qa.real.user@example.com",
    "display_name": "第一个真实用户",
    "password": "qa-real-pass-2026",
    "quota_gb": 20,
}


# ---------------------------------------------------------------------------
# 基础设施：真实 uvicorn 子进程 + 直接读 SQLite
# ---------------------------------------------------------------------------


def _free_port() -> int:
    """取一个空闲端口（与 CDP 用例一致的做法）。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _server_env(db_path: Path, workdir: Path, overrides: dict[str, Any]) -> dict[str, str]:
    """构造子进程环境：**先剥掉所有继承来的 `PS_*`**，再按用例显式给值。

    `conftest.py` 在导入期就把 `PS_DB_URL/PS_STORAGE_DIR/...` 指向了本进程的临时库，
    如果原样透传给子进程，子进程会连到测试进程的库上 —— 那就不是"独立临时库"了。
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("PS_")}
    env.update(
        {
            "PS_DB_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
            "PS_STORAGE_DIR": str(workdir / "files"),
            "PS_THUMB_DIR": str(workdir / "thumbs"),
            "PS_EXPORT_DIR": str(workdir / "exports"),
            "PYTHONUNBUFFERED": "1",
        }
    )
    env.update({key: str(value) for key, value in overrides.items()})
    return env


def _wait_health(base_url: str, process: subprocess.Popen, *, timeout: float = 90.0) -> dict:
    """轮询 `/healthz` 直到 200；进程提前退出则立刻失败（而不是干等超时）。"""
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"uvicorn 提前退出，exit={process.returncode}")
        try:
            response = httpx.get(f"{base_url}/healthz", timeout=3.0, trust_env=False)
            if response.status_code == 200:
                return response.json()
        except Exception as exc:  # noqa: BLE001 - 启动期连不上属正常
            last_error = exc
        time.sleep(0.15)
    raise AssertionError(f"等待 {base_url}/healthz 超时：{last_error}")


class LiveServer:
    """一个真实 uvicorn 子进程：独立临时库 + 独立存储目录 + 随机端口。

    同一个 `workdir` 上可以反复 `start()/stop()` —— 这正是"三次启动"用例要的形态。
    """

    def __init__(
        self,
        workdir: Path,
        *,
        overrides: dict[str, Any] | None = None,
        db_path: Path | None = None,
        log_name: str = "server.log",
    ) -> None:
        self.workdir = Path(workdir)
        self.db_path = Path(db_path) if db_path else self.workdir / "app.db"
        self.log_path = self.workdir / log_name
        self.env = _server_env(self.db_path, self.workdir, overrides or {})
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.process: subprocess.Popen | None = None
        self.health: dict = {}
        self._log: Any = None

    # -- 生命周期 ---------------------------------------------------------
    def start(self) -> LiveServer:
        self._log = self.log_path.open("a", encoding="utf-8")
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "info",
                "--no-access-log",
            ],
            cwd=str(PROJECT_ROOT),
            env=self.env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        self.health = _wait_health(self.base_url, self.process)
        return self

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:  # pragma: no cover - 兜底
                self.process.kill()
                self.process.wait(timeout=15)
        if self._log is not None:
            self._log.close()
            self._log = None

    def __enter__(self) -> LiveServer:
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    # -- 读取 -------------------------------------------------------------
    @property
    def log_text(self) -> str:
        """本进程的完整 stdout/stderr（uvicorn 的 INFO 与业务 print 都在里面）。"""
        if not self.log_path.exists():
            return ""
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def client(self, *, timeout: float = 120.0) -> httpx.Client:
        """指向本进程的客户端；带上同源 `Origin`，写接口才不会被跨源守卫拦掉。"""
        return httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            headers={"Origin": self.base_url},
        )


def _login(server: LiveServer, email: str, password: str) -> httpx.Client:
    """登录并返回带 Cookie 的客户端（登录失败直接抛断言）。"""
    client = server.client()
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    payload = response.json()
    assert payload.get("code") == "OK", f"{email} 登录失败：{payload}"
    assert payload["data"]["ok"] is True, f"{email} 登录未通过：{payload['data']}"
    assert "zsid" in client.cookies, f"{email} 登录后没有会话 Cookie"
    return client


def _login_fails(server: LiveServer, email: str, password: str) -> dict:
    """尝试登录并返回失败载荷（断言"登不进去"）。"""
    with server.client() as client:
        response = client.post("/api/auth/login", json={"email": email, "password": password})
    payload = response.json()
    assert payload.get("code") != "OK" or payload["data"]["ok"] is False, (
        f"{email} 本不该登录成功，却成功了：{payload}"
    )
    return payload


# ---- 直读 SQLite ---------------------------------------------------------


def _query(db_path: Path, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    """只读查询，返回 dict 行（服务已停，WAL 里未合并的数据也能读到）。

    Windows 上子进程刚 `terminate()` 时，SQLite 的 `-wal/-shm` 句柄可能还没完全释放，
    紧接着打开会偶发 `disk I/O error`。`stop()` 里的 `wait()` 之后仍可能撞上这一瞬，
    所以这里对**文件级**的瞬时错误做短暂重试（不掩盖任何断言失败）。
    """
    last_error: sqlite3.OperationalError | None = None
    for _ in range(40):
        try:
            with closing(sqlite3.connect(str(db_path))) as conn:
                conn.row_factory = sqlite3.Row
                return [dict(row) for row in conn.execute(sql, params).fetchall()]
        except sqlite3.OperationalError as exc:  # pragma: no cover - 依赖进程收尾时序
            last_error = exc
            time.sleep(0.05)
    raise AssertionError(f"读取 {db_path} 失败：{last_error}")


def _scalar(db_path: Path, sql: str, params: tuple = ()) -> Any:
    rows = _query(db_path, sql, params)
    assert rows, f"查询没有返回任何行：{sql}"
    return next(iter(rows[0].values()))


def _set_capacity(db_path: Path, user_id: Any, capacity: int) -> None:
    """直接改配额上限（`quota_usage.capacity_bytes` 是上限的唯一载体）。

    为什么需要它：`adminsvc.set_quota` 收敛 1–1024 GB，接口层根本传不进更小的容量，
    而配额用例要验证的是"累积到墙前 → 撞墙 → 被拒后账本不动"这组**关系**，
    与容量绝对值无关。用 1 GB 真实容量意味着每跑一次写 960 MB 临时文件，
    C 盘写满时接口返 500 会被误读成代码回归，所以这里压到 9 MiB。

    服务是独立进程、每次请求都重读账本行，提交后立即生效；WAL 下这个短写事务
    与请求的读并发是安全的。瞬时锁冲突做短暂重试，但不掩盖真实失败。
    """
    last_error: sqlite3.OperationalError | None = None
    for _ in range(40):
        try:
            with closing(sqlite3.connect(str(db_path), timeout=5)) as conn:
                cursor = conn.execute(
                    "UPDATE quota_usage SET capacity_bytes = ? "
                    "WHERE owner_type = 'user' AND owner_id = ?",
                    (capacity, user_id),
                )
                assert cursor.rowcount == 1, f"配额账本行没被改到：rowcount={cursor.rowcount}"
                conn.commit()
            return
        except sqlite3.OperationalError as exc:  # pragma: no cover - 瞬时锁
            last_error = exc
            time.sleep(0.05)
    raise AssertionError(f"改容量失败：{last_error}")


def _table_counts(db_path: Path) -> dict[str, int]:
    """六张核心表的行数。"""
    return {
        table: int(_scalar(db_path, f'SELECT COUNT(*) FROM "{table}"'))
        for table in CORE_TABLES
    }


def _table_names(db_path: Path) -> set[str]:
    rows = _query(db_path, "SELECT name FROM sqlite_master WHERE type='table'")
    return {str(row["name"]) for row in rows}


def _data_db_fingerprint() -> tuple[str, int, int]:
    """`data/app.db` 的指纹（md5 / mtime_ns / 字节数）：用来证明整个测试没碰真库。"""
    path = DATA_DIR / "app.db"
    digest = hashlib.md5(path.read_bytes()).hexdigest()  # noqa: S324 - 只做完整性指纹
    stat = path.stat()
    return digest, stat.st_mtime_ns, stat.st_size


DATA_DB_BEFORE = _data_db_fingerprint()
DATA_DB_USER_COUNT = int(_scalar(DATA_DIR / "app.db", "SELECT COUNT(*) FROM user"))
DATA_DB_ADMIN_COUNT = int(_scalar(DATA_DIR / "app.db", "SELECT COUNT(*) FROM admin_user"))
DATA_DB_AUDIT_COUNT = int(_scalar(DATA_DIR / "app.db", "SELECT COUNT(*) FROM audit_log"))


# ---------------------------------------------------------------------------
# 1. 空库启动：建目录建表，不写一行数据
# ---------------------------------------------------------------------------


def test_empty_database_startup_creates_only_schema(tmp_path: Path) -> None:
    """`PS_SEED_DEMO_DATA=false` + `PS_DEMO_MODE=false` + 全新空库。

    判别性在于"两条都要成立"：表**必须**建出来（否则第一个账号都建不了），
    而六张核心表**必须**是 0 行（否则生产的容量基线就是假的 12.4 GB）。
    """
    server = LiveServer(tmp_path, overrides={"PS_SEED_DEMO_DATA": "false", "PS_DEMO_MODE": "false"})

    with server:
        health = server.health
        assert health["ok"] is True
        assert health["db"] is True, "空库启动后数据库必须连通"
        assert health["seed"] == "disabled", f"关掉种子后 /healthz 仍报 {health['seed']!r}"

        # 空库没有任何账号：登录入口必须干净地拒绝，而不是抛 500
        payload = _login_fails(server, ADMIN_EMAIL, DEMO_PASSWORD)
        assert payload["data"]["ok"] is False

    counts = _table_counts(server.db_path)
    assert counts == dict.fromkeys(CORE_TABLES, 0), f"空库启动后仍有数据：{counts}"

    # 表结构必须齐全（不是"起不来"）
    names = _table_names(server.db_path)
    assert set(CORE_TABLES).issubset(names), f"缺表：{set(CORE_TABLES) - names}"
    assert len(names) >= 20, f"只建出了 {len(names)} 张表，schema 明显不完整"

    # 目录必须建好（上传/缩略图/导出都要用）
    for name in ("files", "thumbs", "exports"):
        directory = tmp_path / name
        assert directory.is_dir(), f"缺少目录 {name}"
        assert not list(directory.iterdir()), f"{name} 里被写入了东西"

    log = server.log_text
    assert "已跳过演示种子（PS_SEED_DEMO_DATA=false），当前为空库" in log, (
        f"启动日志没有跳过提示：\n{log[-2000:]}"
    )
    assert "WARNING" not in log, "PS_DEMO_MODE=false 时不该再打「空库+冻结时钟」的 WARNING"
    assert "ERROR" not in log, f"空库启动不该有 ERROR：\n{log[-2000:]}"


# ---------------------------------------------------------------------------
# 2. bootstrap 三次启动幂等（判别性：第二次换一套完全不同的凭据）
# ---------------------------------------------------------------------------


def test_bootstrap_admin_is_idempotent_across_three_real_restarts(tmp_path: Path) -> None:
    """同一份库连起三次：1/1/1 行不变、邮箱不变、审计链仍可校验。

    第二次**故意换一套完全不同的 email/password**：如果实现是"每次启动都建"，
    这个用例会立刻看到 2 个管理员 / 2 条审计 / 两个不同的邮箱。
    """
    second_email = "someone.else@example.com"
    second_password = "someone-else-pass-2026"

    # --- 第一次：空库 + 配好变量 → 应建出超管 ---
    first = LiveServer(
        tmp_path,
        log_name="boot-1.log",
        overrides={
            "PS_SEED_DEMO_DATA": "false",
            "PS_DEMO_MODE": "false",
            "PS_BOOTSTRAP_ADMIN_EMAIL": BOOTSTRAP_EMAIL,
            "PS_BOOTSTRAP_ADMIN_PASSWORD": BOOTSTRAP_PASSWORD,
        },
    )
    with first:
        with closing(_login(first, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)) as root:
            login_payload = data_of(
                root.post(
                    "/api/auth/login",
                    json={"email": BOOTSTRAP_EMAIL, "password": BOOTSTRAP_PASSWORD},
                )
            )
            assert login_payload["admin"] is not None, "首启超管登录后没有后台身份"
            assert login_payload["admin"]["role"] == "superadmin"
            assert {"users:write", "audit:verify"}.issubset(set(login_payload["admin"]["caps"]))

            verified = data_of(root.post("/api/admin/audit/verify"))
            assert verified["ok"] is True, f"引导后哈希链就断了：{verified}"
            assert verified["count"] == 1, f"引导应只写 1 条审计，实际 {verified['count']}"

    counts = _table_counts(tmp_path / "app.db")
    assert counts == {
        "user": 1,
        "space": 0,
        "file_node": 0,
        "quota_usage": 1,
        "admin_user": 1,
        "audit_log": 1,
    }, f"首启行数不对：{counts}"

    admin_rows = _query(
        tmp_path / "app.db",
        "SELECT u.email, u.username, u.status, u.quota_bytes, u.display_name, a.role "
        "FROM admin_user a JOIN user u ON u.id = a.user_id",
    )
    assert len(admin_rows) == 1
    admin_row = admin_rows[0]
    assert admin_row["role"] == "superadmin"
    assert admin_row["email"] == BOOTSTRAP_EMAIL
    assert admin_row["status"] == "active"
    assert admin_row["quota_bytes"] == 20 * GB, "首启超管的配额上限应是默认 20 GB"
    assert admin_row["username"].isascii() and 3 <= len(admin_row["username"]) <= 32

    ledger = _query(
        tmp_path / "app.db",
        "SELECT * FROM quota_usage WHERE owner_type = 'user'",
    )
    assert len(ledger) == 1, "首启超管必须同时建出一行配额账本"
    assert (ledger[0]["used_bytes"], ledger[0]["trash_bytes"]) == (0, 0)
    assert ledger[0]["capacity_bytes"] == 20 * GB

    audit_row = _query(tmp_path / "app.db", "SELECT * FROM audit_log")
    assert len(audit_row) == 1
    assert audit_row[0]["action"] == "ADMIN_BOOTSTRAPPED"
    assert audit_row[0]["actor_name"] == "SYSTEM"
    assert audit_row[0]["seq"] == 1

    # --- 第二次：同一份库，换一套完全不同的凭据 ---
    second = LiveServer(
        tmp_path,
        log_name="boot-2.log",
        overrides={
            "PS_SEED_DEMO_DATA": "false",
            "PS_DEMO_MODE": "false",
            "PS_BOOTSTRAP_ADMIN_EMAIL": second_email,
            "PS_BOOTSTRAP_ADMIN_PASSWORD": second_password,
        },
    )
    with second:
        # 第二套凭据必须登不进去（它根本没被创建）
        _login_fails(second, second_email, second_password)
        # 第一套凭据仍然有效（库没被重置）
        with closing(_login(second, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)) as root:
            assert data_of(root.post("/api/admin/audit/verify"))["ok"] is True

    counts_after_second = _table_counts(tmp_path / "app.db")
    assert counts_after_second == counts, f"第二次启动多建了行：{counts_after_second} != {counts}"
    emails = [
        row["email"]
        for row in _query(tmp_path / "app.db", "SELECT email FROM user ORDER BY id")
    ]
    assert emails == [BOOTSTRAP_EMAIL], f"邮箱被第二次的变量覆盖了：{emails}"

    # --- 第三次：清空变量再启一次 ---
    third = LiveServer(
        tmp_path,
        log_name="boot-3.log",
        overrides={"PS_SEED_DEMO_DATA": "false", "PS_DEMO_MODE": "false"},
    )
    with third:
        assert third.health["ok"] is True and third.health["db"] is True
        with closing(_login(third, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)) as root:
            verified = data_of(root.post("/api/admin/audit/verify"))
            assert verified["ok"] is True and verified["count"] == 1

    counts_after_third = _table_counts(tmp_path / "app.db")
    assert counts_after_third == counts, f"第三次启动改变了行数：{counts_after_third}"
    third_log = third.log_text
    assert "ERROR" not in third_log, f"已引导过的库不该再报错：\n{third_log[-1500:]}"
    assert "已按环境变量创建初始超级管理员" not in third_log, "已引导过的库不该再建一次"


@pytest.mark.parametrize(
    ("overrides", "expected_message"),
    (
        ({"PS_BOOTSTRAP_ADMIN_EMAIL": BOOTSTRAP_EMAIL}, "必须同时设置"),
        ({"PS_BOOTSTRAP_ADMIN_PASSWORD": BOOTSTRAP_PASSWORD}, "必须同时设置"),
        (
            {
                "PS_BOOTSTRAP_ADMIN_EMAIL": BOOTSTRAP_EMAIL,
                "PS_BOOTSTRAP_ADMIN_PASSWORD": "1234567",  # 7 位，差 1 位
            },
            "至少 8 位",
        ),
    ),
    ids=["email-only", "password-only", "password-7-chars"],
)
def test_bootstrap_admin_incomplete_config_does_not_block_startup(
    tmp_path: Path, overrides: dict[str, str], expected_message: str
) -> None:
    """变量残缺 / 密码过短：只打 ERROR，不建行、不抛异常、服务照起。"""
    server = LiveServer(
        tmp_path,
        overrides={"PS_SEED_DEMO_DATA": "false", "PS_DEMO_MODE": "false", **overrides},
    )

    with server:
        assert server.health["ok"] is True, "引导失败不得阻断启动"
        assert server.health["db"] is True
        # 库里没人：任何凭据都登不进去
        _login_fails(server, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)

    counts = _table_counts(server.db_path)
    assert counts == dict.fromkeys(CORE_TABLES, 0), f"配置不全却建出了数据：{counts}"

    log = server.log_text
    assert "ERROR: 首启管理员未创建" in log, f"缺少 ERROR 日志：\n{log[-1500:]}"
    assert expected_message in log, f"ERROR 文案不含「{expected_message}」：\n{log[-1500:]}"
    assert "服务继续启动" in log, "日志应明确说明「服务继续启动，但没有后台管理员」"


# ---------------------------------------------------------------------------
# 3. 从 0 到真实容量：每一步都对着真实字节断言
# ---------------------------------------------------------------------------


def test_quota_starts_at_zero_and_tracks_exact_bytes(tmp_path: Path) -> None:
    """空库 → 超管建号 → 0 B / 20 GB → 上传 2,097,152 B → 软删 → 清空回收站。

    这里最要紧的是**反向证明**：新账号的展示值绝不能出现 12.4 GB ——
    那是种子注入的假基线，关掉种子后不该有任何来源能产生它。
    """
    server = LiveServer(
        tmp_path,
        overrides={
            "PS_SEED_DEMO_DATA": "false",
            "PS_DEMO_MODE": "false",
            "PS_BOOTSTRAP_ADMIN_EMAIL": BOOTSTRAP_EMAIL,
            "PS_BOOTSTRAP_ADMIN_PASSWORD": BOOTSTRAP_PASSWORD,
        },
    )
    # 自造的已知大小：2,097,152 B = 2 MiB；内容不是全 0，避免"大小靠压缩凑"的误判
    payload = bytes(range(256)) * (2 * MB // 256)
    size = len(payload)
    assert size == 2_097_152, "自造样本大小必须精确等于 2 MiB"

    with server:
        with closing(_login(server, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)) as admin:
            created = data_of(admin.post("/api/admin/users", json=REAL_USER))
            created_user = created["user"]
            assert created_user["quota"]["summary"] == "0 B / 20 GB · 0%", created_user["quota"]
            user_id = created_user["id"]

        with closing(_login(server, REAL_USER["email"], REAL_USER["password"])) as user:
            # ---- 第一步：0 B / 20 GB ----
            listing = data_of(user.get("/api/files"))
            quota = listing["quota"]
            assert listing["items"] == [], "新账号的云空间应为空"
            assert (quota["used"], quota["trash"], quota["occupied"]) == (0, 0, 0)
            assert quota["cap"] == 20 * GB, f"容量上限不是 20 GB：{quota['cap']}"
            assert (quota["used_text"], quota["cap_text"], quota["pct"]) == ("0 B", "20 GB", 0)
            assert "12.4" not in json.dumps(listing, ensure_ascii=False), (
                "新账号的响应里出现了 12.4 —— 假基线漏进了生产库"
            )

            # ---- 第二步：上传已知字节，账本精确等于字节数 ----
            upload = data_of(
                user.post(
                    "/api/files/upload",
                    files={"file": ("known-2mb.bin", payload, "application/octet-stream")},
                    data={"owner_type": "user"},
                )
            )
            node_id = upload["node_id"]
            assert upload["size"] == size, f"落盘大小 {upload['size']} != 样本 {size}"
            uploaded = upload["quota"]
            assert uploaded["used"] == size, f"记账 {uploaded['used']} != 真实字节 {size}"
            assert uploaded["occupied"] == size
            assert uploaded["trash"] == 0

            # 重新拉一次列表：确认不是"响应里的瞬时值"
            again = data_of(user.get("/api/files"))["quota"]
            assert again["used"] == size and again["occupied"] == size
            assert again["used_text"] == humanize_bytes(size) == "2 MB"
            # `app.security.pct` 是**向上取整**（有任何占用至少 1%），断言关系而不是 0
            assert again["pct"] == math.ceil(size * 100 / (20 * GB)) == 1

            # ---- 第三步：软删 → 展示值减、trash 加、occupied 不变 ----
            deleted = data_of(user.delete(f"/api/files/{node_id}"))["quota"]
            assert deleted["used"] == 0, "软删后展示口径（不含回收站）应归零"
            assert deleted["trash"] == size, "软删后回收站占用应等于文件大小"
            assert deleted["occupied"] == size, "软删不释放容量：occupied 必须不变"
            assert deleted["occupied"] == again["occupied"]

            trash_listing = data_of(user.get("/api/files", params={"trash": 1}))
            assert [item["name"] for item in trash_listing["items"]] == ["known-2mb.bin"]
            assert trash_listing["quota"]["trash"] == size
            assert trash_listing["trash_banner"] == (
                f"回收站内文件仍占用配额 {humanize_bytes(size)}，清空后释放"
            ), trash_listing["trash_banner"]

            # ---- 第四步：清空回收站 → trash 归零、occupied 真减 ----
            emptied = data_of(user.post("/api/files/trash/empty", json={"owner_type": "user"}))
            assert emptied["freed_bytes"] == size, f"释放字节 {emptied['freed_bytes']} != {size}"
            after = emptied["quota"]
            assert (after["used"], after["trash"], after["occupied"]) == (0, 0, 0)
            assert after["used_text"] == "0 B"

        # 账本与文件表都要回到 0（不只是响应好看）
        ledger = _query(
            server.db_path,
            "SELECT used_bytes, trash_bytes, file_count FROM quota_usage "
            "WHERE owner_type = 'user' AND owner_id = ?",
            (user_id,),
        )
        assert len(ledger) == 1
        assert (ledger[0]["used_bytes"], ledger[0]["trash_bytes"]) == (0, 0)
        assert ledger[0]["file_count"] == 0
        assert int(_scalar(server.db_path, "SELECT COUNT(*) FROM file_node")) == 0

    # 账号本身仍在（清空回收站不该把账号一起删掉）
    assert int(_scalar(server.db_path, "SELECT COUNT(*) FROM user")) == 2


def test_upload_beyond_one_gb_quota_is_rejected(tmp_path: Path) -> None:
    """配额撞墙 → 409 `QUOTA_EXCEEDED`，且账本一个字节都不动。

    （函数名沿用历史 `one_gb`，容量已压到 9 MiB；改名的收益不抵它作为稳定用例
    ID 的价值——QA 报告与 CI 日志里都按这个名字引用。）

    **容量为什么是 9 MiB 而不是真的 1 GB**（2026-11-28 改）：
    撞墙的前提是"多次上传累积"——单文件上限 `PS_UPLOAD_MAX_MB` 只有 10 MB，所以
    必须多次填。真用 1 GB 容量就要往临时目录写 960 MB，跑一轮几乎吃满 C 盘；磁盘
    写不进去时 `/api/files/upload` 返回 500，会被读成"代码回归"（今天真发生过，
    见 QA 报告 run3）。这条用例断言的是**关系**：逐次累积记账 → 撞墙 → 409 →
    被拒后账本与文件树都不变。这些性质与容量绝对值无关，等比压缩后完全同构。

    接口层下限是 1 GB（`adminsvc.set_quota` 收敛 1–1024 GB），传 `0.008` 会被拒，
    所以先用真实接口建一个 1 GB 的用户（顺带覆盖接口契约），再把
    `quota_usage.capacity_bytes` 直接改成 9 MiB —— 它是容量上限的**唯一载体**。
    """
    chunk_mb = 1
    chunk = chunk_mb * MB
    capacity = 9 * MB
    server = LiveServer(
        tmp_path,
        overrides={
            "PS_SEED_DEMO_DATA": "false",
            "PS_DEMO_MODE": "false",
            "PS_BOOTSTRAP_ADMIN_EMAIL": BOOTSTRAP_EMAIL,
            "PS_BOOTSTRAP_ADMIN_PASSWORD": BOOTSTRAP_PASSWORD,
            "PS_UPLOAD_MAX_MB": 2,
        },
    )

    with server:
        with closing(_login(server, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)) as admin:
            created = data_of(
                admin.post("/api/admin/users", json={**REAL_USER, "quota_gb": 1})
            )["user"]
            assert created["quota"]["capacity"] == 1 * GB
            assert created["quota"]["summary"] == "0 B / 1 GB · 0%"

            # 通过公开接口把配额再确认一次（UI 里"调整配额"走的就是这个端点）
            updated = data_of(
                admin.post(f"/api/admin/users/{created['id']}", json={"quota_gb": 1})
            )["user"]
            assert updated["quota_gb"] == 1
            user_id = created["id"]

        # 把容量压到 9 MiB（`capacity_bytes` 是上限唯一载体；接口层下限 1 GB，
        # 只能在这里改）。服务是独立进程、每次请求都重读账本，改完立刻生效。
        _set_capacity(server.db_path, user_id, capacity)

        with closing(_login(server, REAL_USER["email"], REAL_USER["password"])) as user:
            # 先确认压缩真的生效了，别在 1 GB 上跑完再说"测试通过了"
            assert data_of(user.get("/api/files"))["quota"]["cap"] == capacity

            for index in range(8):
                upload = data_of(
                    user.post(
                        "/api/files/upload",
                        files={
                            "file": (
                                f"fill-{index}.bin",
                                io.BytesIO(b"\xa5" * chunk),
                                "application/octet-stream",
                            )
                        },
                        data={"owner_type": "user"},
                    )
                )
                expected = (index + 1) * chunk
                assert upload["quota"]["used"] == expected, (
                    f"第 {index + 1} 个文件后记账 {upload['quota']['used']} != {expected}"
                )

            filled = data_of(user.get("/api/files"))["quota"]
            assert filled["used"] == 8 * chunk == 8 * MB
            assert filled["cap"] == capacity
            remaining = filled["cap"] - filled["occupied"]
            assert 0 < remaining <= 1 * MB, f"剩余空间 {remaining} 不在预期区间"

            # 最后一次：1.5 MiB 放不进剩下的 1 MiB（单文件上限 2 MiB，能过大小校验）
            overflow = user.post(
                "/api/files/upload",
                files={
                    "file": (
                        "overflow.bin",
                        io.BytesIO(b"\xa5" * (3 * MB // 2)),
                        "application/octet-stream",
                    )
                },
                data={"owner_type": "user"},
            )

            assert overflow.status_code == 409, f"超配额应 409，实际 {overflow.status_code}"
            body = err_of(overflow)
            assert body["code"] == "QUOTA_EXCEEDED", body
            assert "已满" in body["message"]

            # 被拒的那次上传不得改动账本，也不得留下半个文件节点
            after = data_of(user.get("/api/files"))["quota"]
            assert after["used"] == filled["used"], "被拒的上传改动了账本"
            assert after["occupied"] == filled["occupied"]
            listing = data_of(user.get("/api/files"))
            assert len(listing["items"]) == 8, f"被拒的上传留下了节点：{len(listing['items'])}"

        ledger = _query(
            server.db_path,
            "SELECT used_bytes, trash_bytes, file_count, capacity_bytes FROM quota_usage "
            "WHERE owner_type = 'user' AND owner_id = ?",
            (user_id,),
        )
        assert len(ledger) == 1
        assert ledger[0]["used_bytes"] == 8 * chunk
        assert ledger[0]["trash_bytes"] == 0
        assert ledger[0]["file_count"] == 8
        assert ledger[0]["capacity_bytes"] == capacity
        assert int(_scalar(server.db_path, "SELECT COUNT(*) FROM file_node")) == 8

    shutil.rmtree(tmp_path, ignore_errors=True)


# ---------------------------------------------------------------------------
# 4. 建号的校验矩阵与权限矩阵
# ---------------------------------------------------------------------------


def test_create_user_validation_matrix(tmp_path: Path) -> None:
    """409 / 422 矩阵：两条唯一性冲突都要单独验，且失败不得写库。"""
    server = LiveServer(
        tmp_path,
        overrides={
            "PS_SEED_DEMO_DATA": "false",
            "PS_DEMO_MODE": "false",
            "PS_BOOTSTRAP_ADMIN_EMAIL": BOOTSTRAP_EMAIL,
            "PS_BOOTSTRAP_ADMIN_PASSWORD": BOOTSTRAP_PASSWORD,
        },
    )

    base = {
        "username": "qa_matrix_user",
        "email": "qa.matrix@example.com",
        "display_name": "矩阵账号",
        "password": "qa-matrix-pass-2026",
        "quota_gb": 20,
    }

    with server:
        with closing(_login(server, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)) as admin:
            created = data_of(admin.post("/api/admin/users", json=base))["user"]
            assert created["username"] == base["username"]
            users_before = int(_scalar(server.db_path, "SELECT COUNT(*) FROM user"))

            # ---- 409：用户名重复 ----
            duplicate_username = admin.post(
                "/api/admin/users", json={**base, "email": "qa.other@example.com"}
            )
            assert duplicate_username.status_code == 409, duplicate_username.text[:300]
            assert err_of(duplicate_username)["code"] == "USERNAME_TAKEN"

            # ---- 409：邮箱重复（另一条独立分支）----
            duplicate_email = admin.post(
                "/api/admin/users", json={**base, "username": "qa_other_name"}
            )
            assert duplicate_email.status_code == 409, duplicate_email.text[:300]
            assert err_of(duplicate_email)["code"] == "EMAIL_TAKEN"

            # ---- 409：大小写不敏感唯一（先 Bob 再 bob）----
            data_of(
                admin.post(
                    "/api/admin/users",
                    json={**base, "username": "Bob", "email": "bob@example.com"},
                )
            )
            lower_bob = admin.post(
                "/api/admin/users",
                json={**base, "username": "bob", "email": "bob.other@example.com"},
            )
            assert lower_bob.status_code == 409, "`bob` 与 `Bob` 应视为同一个用户名"
            assert err_of(lower_bob)["code"] == "USERNAME_TAKEN"

            upper_email = admin.post(
                "/api/admin/users",
                json={**base, "username": "bob_2", "email": "BOB@Example.com"},
            )
            assert upper_email.status_code == 409, "邮箱唯一性应大小写不敏感"
            assert err_of(upper_email)["code"] == "EMAIL_TAKEN"

            # ---- 422：字段不合法 ----
            invalid_cases = (
                ({"password": "1234567"}, "密码 7 位"),
                ({"username": "ab"}, "用户名过短"),
                ({"username": "张三同学"}, "用户名含非法字符"),
                ({"username": "a" * 33}, "用户名过长"),
                ({"email": "not-an-email"}, "邮箱格式"),
                ({"quota_gb": 0}, "配额下界"),
                ({"quota_gb": 1025}, "配额上界"),
                ({"display_name": ""}, "展示名为空"),
            )
            for override, label in invalid_cases:
                response = admin.post(
                    "/api/admin/users",
                    json={**base, "username": "qa_valid_probe", "email": "probe@example.com", **override},
                )
                assert response.status_code == 422, f"{label} 应 422，实际 {response.status_code}"
                assert err_of(response)["code"] == "VALIDATION_ERROR", f"{label} 的 code 不对"

            users_after = int(_scalar(server.db_path, "SELECT COUNT(*) FROM user"))
            assert users_after == users_before + 1, (
                f"失败的请求写进了库：{users_before} → {users_after}（只应 +1 个 Bob）"
            )

            # 每次失败都不得留下半行账本
            orphan = int(
                _scalar(
                    server.db_path,
                    "SELECT COUNT(*) FROM quota_usage q "
                    "LEFT JOIN user u ON u.id = q.owner_id "
                    "WHERE q.owner_type = 'user' AND u.id IS NULL",
                )
            )
            assert orphan == 0, "存在没有对应账号的配额账本行"


@pytest.fixture(scope="module")
def demo_copy(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """`data/app.db` 的**副本** + 默认配置（不设任何新变量）跑真实 uvicorn。

    这是"改完别把演示站改坏"的现场证据：用的是仓库里那份真实的演示库，
    只是复制一份，绝不写回原库。
    """
    workdir = tmp_path_factory.mktemp("demo-copy")
    db_path = workdir / "app.db"
    shutil.copyfile(DATA_DIR / "app.db", db_path)
    for name in ("files", "thumbs"):
        source = DATA_DIR / name
        if source.is_dir():
            shutil.copytree(source, workdir / name, dirs_exist_ok=True)

    server = LiveServer(workdir, db_path=db_path, log_name="demo.log")
    with server:
        yield {"server": server, "db_path": db_path}


def test_real_demo_library_is_untouched(demo_copy: dict[str, Any]) -> None:
    """演示库副本：lin 仍是 12.4 GB / 20 GB、回收站 1.8 GB、seed 仍是 v2、3 个管理员。"""
    server: LiveServer = demo_copy["server"]
    db_path: Path = demo_copy["db_path"]

    # /healthz 仍报种子版本（不是 disabled）
    assert server.health["seed"] == SEED_VERSION, (
        f"演示模式的 seed 应仍是 {SEED_VERSION!r}，实际 {server.health['seed']!r}"
    )
    assert server.health["db"] is True

    with closing(_login(server, LIN_EMAIL, DEMO_PASSWORD)) as lin:
        listing = data_of(lin.get("/api/files"))
        quota = listing["quota"]
        assert listing["items"], "演示库的云空间不该是空的"

        # 用库里的真实字节算出期望文本，再与接口给的值对齐（不把 12.4 当唯一真值）
        ledger = _query(
            db_path,
            "SELECT q.used_bytes, q.trash_bytes, q.capacity_bytes FROM quota_usage q "
            "JOIN user u ON u.id = q.owner_id "
            "WHERE q.owner_type = 'user' AND u.email = ?",
            (LIN_EMAIL,),
        )
        assert len(ledger) == 1, f"lin 的配额账本行数异常：{ledger}"
        used = ledger[0]["used_bytes"] - ledger[0]["trash_bytes"]
        assert quota["used"] == used, f"展示口径 {quota['used']} != 账本 {used}"
        assert quota["trash"] == ledger[0]["trash_bytes"]
        assert quota["cap"] == ledger[0]["capacity_bytes"]

        assert quota["cap_text"] == "20 GB"
        assert quota["used_text"] == humanize_bytes(used) == "12.4 GB"
        assert quota["trash_text"] == "1.8 GB"
        assert quota["pct"] == 62

        # /spaces：只算"我参与的"空间，不是全库
        spaces = data_of(lin.get("/api/spaces"))
        member_count = int(
            _scalar(
                db_path,
                "SELECT COUNT(*) FROM space_member sm JOIN user u ON u.id = sm.user_id "
                "JOIN space s ON s.id = sm.space_id "
                "WHERE u.email = ? AND s.status = 'active'",
                (LIN_EMAIL,),
            )
        )
        total_spaces = int(_scalar(db_path, "SELECT COUNT(*) FROM space"))
        assert len(spaces["cards"]) == member_count, (
            f"/spaces 卡片数 {len(spaces['cards'])} != 我参与的空间数 {member_count}"
        )
        assert member_count < total_spaces, "演示库里应存在 lin 未参与的空间（口径才可判别）"

    # admin_user 仍是 3 行：默认启动（seed 命中 skipped）不该多插后台身份
    assert int(_scalar(db_path, "SELECT COUNT(*) FROM admin_user")) == DATA_DB_ADMIN_COUNT == 3
    assert int(_scalar(db_path, "SELECT COUNT(*) FROM user")) == DATA_DB_USER_COUNT
    assert int(_scalar(db_path, "SELECT COUNT(*) FROM audit_log")) == DATA_DB_AUDIT_COUNT

    # 启动日志应是"种子已就绪（skipped）"，而不是重新注入
    assert "已跳过演示种子" not in server.log_text, "默认配置不该走关种子的分支"


def test_demo_library_permission_matrix(demo_copy: dict[str, Any]) -> None:
    """普通前台用户 403、只读审计员 403、管理员 200（同一条接口上的三档权限）。"""
    server: LiveServer = demo_copy["server"]
    payload = {
        "username": "qa_perm_probe",
        "email": "qa.perm.probe@example.com",
        "display_name": "权限探针",
        "password": "qa-perm-pass-2026",
        "quota_gb": 20,
    }

    with closing(_login(server, LIN_EMAIL, DEMO_PASSWORD)) as lin:
        response = lin.post("/api/admin/users", json=payload)
        assert response.status_code == 403, f"普通用户应 403，实际 {response.status_code}"
        assert err_of(response)["code"] == "FORBIDDEN"

    with closing(_login(server, AUDITOR_EMAIL, DEMO_PASSWORD)) as auditor:
        response = auditor.post("/api/admin/users", json=payload)
        assert response.status_code == 403, f"只读审计员应 403，实际 {response.status_code}"
        assert err_of(response)["code"] == "FORBIDDEN"

    # 匿名：401（前端据此跳登录页）
    with server.client() as anonymous:
        response = anonymous.post("/api/admin/users", json=payload)
        assert response.status_code == 401
        assert err_of(response)["code"] == "UNAUTHORIZED"

    # 超管：200（证明 403 不是因为接口坏了）
    with closing(_login(server, ADMIN_EMAIL, DEMO_PASSWORD)) as admin:
        created = data_of(admin.post("/api/admin/users", json=payload))["user"]
        assert created["quota"]["summary"] == "0 B / 20 GB · 0%"
        assert created["quota"]["capacity"] == 20 * GB


@pytest.fixture(scope="module")
def fresh_seed_site(tmp_path_factory: pytest.TempPathFactory, seed_template: Path) -> LiveServer:
    """标准种子库（conftest 的会话级模板副本）+ 默认配置：演示站的标准形态。"""
    workdir = tmp_path_factory.mktemp("fresh-seed")
    db_path = workdir / "app.db"
    shutil.copyfile(seed_template, db_path)
    source = Path(os.environ["PS_STORAGE_DIR"])
    if source.is_dir():
        shutil.copytree(source, workdir / "files", dirs_exist_ok=True)

    server = LiveServer(workdir, db_path=db_path, log_name="fresh.log")
    with server:
        yield server


def test_canonical_demo_seed_baseline(fresh_seed_site: LiveServer) -> None:
    """标准种子的演示形态：lin 12.4 GB / 20 GB、回收站 1.8 GB、2 个空间、seed=v2。

    与上一个用例的分工：那个证明"仓库里那份真实库没被改坏"，这个证明"重新部署时
    种子仍然是设计里的那套基线"（`/spaces` 的 2 张卡就是上一轮修的计数口径）。
    """
    server = fresh_seed_site
    assert server.health["seed"] == SEED_VERSION

    with closing(_login(server, LIN_EMAIL, DEMO_PASSWORD)) as lin:
        quota = data_of(lin.get("/api/files"))["quota"]
        assert quota["used_text"] == "12.4 GB"
        assert quota["cap_text"] == "20 GB"
        assert quota["trash_text"] == "1.8 GB"
        assert quota["pct"] == 62

        spaces = data_of(lin.get("/api/spaces"))
        assert len(spaces["cards"]) == 2, (
            f"标准种子下 lin 应只看到 2 个空间，实际 {len(spaces['cards'])}"
        )
        expected_names = {
            row["name"]
            for row in _query(
                server.db_path,
                "SELECT s.name FROM space_member sm JOIN user u ON u.id = sm.user_id "
                "JOIN space s ON s.id = sm.space_id "
                "WHERE u.email = ? AND s.status = 'active'",
                (LIN_EMAIL,),
            )
        }
        assert {card["space"]["name"] for card in spaces["cards"]} == expected_names
        total_spaces = int(_scalar(server.db_path, "SELECT COUNT(*) FROM space"))
        assert total_spaces > len(expected_names), "标准种子里应存在 lin 未参与的空间"

    assert int(_scalar(server.db_path, "SELECT COUNT(*) FROM admin_user")) == 3
    assert int(_scalar(server.db_path, "SELECT COUNT(*) FROM user")) == 36


def test_bootstrap_vars_do_not_add_admin_to_demo_library(
    tmp_path: Path,
) -> None:
    """演示库副本 + 配了 bootstrap 变量：`admin_user` 仍是 3 行，不插第 4 个。"""
    workdir = tmp_path
    db_path = workdir / "app.db"
    shutil.copyfile(DATA_DIR / "app.db", db_path)

    server = LiveServer(
        workdir,
        db_path=db_path,
        log_name="demo-bootstrap.log",
        overrides={
            "PS_BOOTSTRAP_ADMIN_EMAIL": BOOTSTRAP_EMAIL,
            "PS_BOOTSTRAP_ADMIN_PASSWORD": BOOTSTRAP_PASSWORD,
        },
    )

    with server:
        assert server.health["seed"] == SEED_VERSION
        _login_fails(server, BOOTSTRAP_EMAIL, BOOTSTRAP_PASSWORD)
        # 原有的演示管理员照样能登录
        with closing(_login(server, ADMIN_EMAIL, DEMO_PASSWORD)):
            pass

    assert int(_scalar(db_path, "SELECT COUNT(*) FROM admin_user")) == 3
    emails = {row["email"] for row in _query(db_path, "SELECT email FROM user")}
    assert BOOTSTRAP_EMAIL not in emails, "bootstrap 不该往演示库里插账号"
    assert "已按环境变量创建初始超级管理员" not in server.log_text


# ---------------------------------------------------------------------------
# 5. 真实浏览器：新建用户弹窗（能不能建 + 几何有没有被截断）
# ---------------------------------------------------------------------------

# 复用 `tests/test_responsive_cdp.py` 的现成脚手架（live_site / cdp_browser /
# _open_page / _wait_until）。它依赖 websockets + 本机 Edge/Chrome，缺任一则优雅跳过，
# 且**不能让这个 import 把整个文件的其它用例一起跳掉**（所以用 try/except 兜住）。
try:  # pragma: no cover - 环境相关
    from test_responsive_cdp import BROWSER, CDP, _open_page, _wait_until, cdp_browser, live_site

    CDP_READY = BROWSER is not None
except BaseException:  # noqa: BLE001 - pytest.skip 抛的是 BaseException 子类
    BROWSER = None
    CDP = None
    cdp_browser = None
    live_site = None
    _open_page = None
    _wait_until = None
    CDP_READY = False

BROWSER_USER = {
    "username": "qa_browser_user",
    "email": "qa.browser.user@example.com",
    "display_name": "浏览器建的号",
    "password": "qa-browser-pass-2026",
    "quota_gb": 20,
}

OPEN_CREATE_MODAL_JS = (
    "(() => {"
    "  const btn = Array.from(document.querySelectorAll('.admin-page-head__actions button'))"
    "    .find((item) => item.textContent.trim() === '新建用户');"
    "  if (!btn) return 'no-button';"
    "  if (btn.disabled) return 'disabled';"
    "  btn.click();"
    "  return 'ok';"
    "})()"
)

# 量「新建用户」弹窗里每个 .field__row 与内部控件的几何关系。
# 上一轮的 bug 是 `.field__row` 固定 44px 却包了更高的控件（上下溢出），
# 以及 `.select` 自带边框塞进同样有边框的外壳（框套框）。这里按数字验。
MODAL_GEOMETRY_JS = (
    "JSON.stringify((() => {"
    "  const card = document.querySelector('.modal-card');"
    "  if (!card) return null;"
    "  const fields = Array.from(card.querySelectorAll('.field__row')).map((row) => {"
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
    "  const box = card.getBoundingClientRect();"
    "  return {"
    "    fields: fields,"
    "    card: {w: Math.round(box.width), h: Math.round(box.height),"
    "           top: Math.round(box.top), bottom: Math.round(box.bottom)},"
    "    viewport: {w: document.documentElement.clientWidth,"
    "               h: document.documentElement.clientHeight},"
    "    title: (card.querySelector('.modal-card__title') || {}).textContent || '',"
    "    errors: JSON.parse(JSON.stringify(window.__qaErrors || []))"
    "  };"
    "})())"
)

FILL_CREATE_FORM_JS = (
    "(() => {"
    "  const card = document.querySelector('.modal-card');"
    "  if (!card) return 'no-modal';"
    "  const inputs = Array.from(card.querySelectorAll('.field__input'));"
    "  const values = %s;"
    "  if (inputs.length !== values.length) {"
    "    return JSON.stringify({count: inputs.length, expected: values.length});"
    "  }"
    "  const setValue = (el, value) => {"
    "    const proto = el instanceof HTMLTextAreaElement"
    "      ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;"
    "    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;"
    "    setter.call(el, value);"
    "    el.dispatchEvent(new Event('input', {bubbles: true}));"
    "    el.dispatchEvent(new Event('change', {bubbles: true}));"
    "  };"
    "  inputs.forEach((el, index) => setValue(el, values[index]));"
    "  return JSON.stringify({count: inputs.length, values: inputs.map((i) => i.value)});"
    "})()"
)

SUBMIT_CREATE_JS = (
    "(() => {"
    "  const btn = document.querySelector('.modal-card__foot .btn--primary');"
    "  if (!btn) return 'no-ok';"
    "  if (btn.disabled) return 'disabled';"
    "  btn.click();"
    "  return 'ok';"
    "})()"
)


async def _open_create_user_modal(site: dict, browser: dict) -> tuple[Any, Any, dict]:
    """以管理员身份打开 `/admin/users`，点「新建用户」并量弹窗几何。

    Returns:
        `(cdp, ws, info)`：`info` 只放可 JSON 序列化的观测值，便于直接打印进报告。
    """
    cdp, ws = await _open_page(browser)  # noqa: SLF001 - 复用现成脚手架
    try:
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
        )
        await cdp.set_cookies(site["base_url"], site["tokens"]["admin"])
        await cdp.goto(site["base_url"] + "/admin/users")
        assert await cdp.wait_ready(), "/admin/users 未就绪（__APP_READY__ 未置位）"

        clicked = await cdp.evaluate(OPEN_CREATE_MODAL_JS)
        opened = await _wait_until(  # noqa: SLF001
            cdp, "document.querySelectorAll('.modal-card').length === 1"
        )
        await asyncio.sleep(0.3)  # 给弹层过渡动画留一帧
        geometry = json.loads(await cdp.evaluate(MODAL_GEOMETRY_JS))
        return cdp, ws, {"clicked": clicked, "opened": opened, "geometry": geometry}
    except Exception:
        await ws.close()
        raise


@pytest.mark.skipif(not CDP_READY, reason="需要 websockets + 本机 Edge/Chrome")
def test_browser_admin_creates_user_with_zero_quota(live_site, cdp_browser) -> None:
    """真实浏览器：`/admin/users` 点「新建用户」→ 填表 → 提交 → 列表出现 0 B / 20 GB。"""

    async def _run() -> dict:
        cdp, ws, info = await _open_create_user_modal(live_site, cdp_browser)
        try:
            state: dict[str, Any] = {"open": info}
            if not info["opened"]:
                return state

            filled = await cdp.evaluate(
                FILL_CREATE_FORM_JS
                % json.dumps(
                    [
                        BROWSER_USER["username"],
                        BROWSER_USER["email"],
                        BROWSER_USER["display_name"],
                        BROWSER_USER["password"],
                        str(BROWSER_USER["quota_gb"]),
                        "浏览器验收",
                    ],
                    ensure_ascii=False,
                )
            )
            state["filled"] = json.loads(filled)

            submitted = await cdp.evaluate(SUBMIT_CREATE_JS)
            state["submitted"] = submitted
            state["closed"] = await _wait_until(
                cdp, "document.querySelectorAll('.modal-card').length === 0", timeout=20.0
            )
            # 失败时弹窗里会有红字，把它带回来便于定位
            state["error_text"] = await cdp.evaluate(
                "(document.querySelector('.field__error') || {}).textContent || ''"
            )
            if not state["closed"]:
                return state

            # 列表按 id 排序分页，新号在最后一页：用搜索路由精确定位这一行
            await cdp.goto(
                live_site["base_url"] + "/admin/users?q=" + BROWSER_USER["username"]
            )
            await _wait_until(
                cdp, "document.querySelectorAll('.admin-user-row').length >= 1", timeout=20.0
            )
            state["rows"] = json.loads(
                await cdp.evaluate(
                    "JSON.stringify(Array.from(document.querySelectorAll('.admin-user-row'))"
                    ".map((row) => row.innerText.replace(/\\s+/g, ' ').trim()))"
                )
            )
            state["errors"] = json.loads(
                await cdp.evaluate("JSON.stringify(window.__qaErrors || [])")
            )
            return state
        finally:
            await ws.close()

    state = asyncio.run(_run())
    print("\n浏览器新建用户结果：" + json.dumps(state, ensure_ascii=False))

    assert state["open"]["clicked"] == "ok", f"页头没有可点的「新建用户」：{state}"
    assert state["open"]["opened"] is True, "点「新建用户」后没有出现弹窗"
    assert state.get("filled", {}).get("count") == 6, f"弹窗字段数不对：{state.get('filled')}"
    assert state.get("submitted") == "ok", "弹窗里没有可点的「创建」按钮"
    assert state.get("closed") is True, f"提交后弹窗没关闭：{state.get('error_text')!r}"
    assert state.get("error_text", "") == "", f"表单报错：{state.get('error_text')}"

    rows = state.get("rows", [])
    assert rows, "搜索列表里没有出现新建的账号"
    row_text = rows[0]
    assert BROWSER_USER["display_name"] in row_text
    assert BROWSER_USER["email"] in row_text
    assert "0 B / 20 GB" in row_text, f"新账号的配额列不是 0 B / 20 GB：{row_text}"
    assert "12.4" not in row_text, f"新账号显示出了假基线：{row_text}"
    assert state.get("errors") == [], f"页面有前端错误：{state.get('errors')}"


@pytest.mark.skipif(not CDP_READY, reason="需要 websockets + 本机 Edge/Chrome")
def test_browser_create_user_modal_fields_are_not_clipped(live_site, cdp_browser) -> None:
    """新弹窗不得复现「框套框 / 44px 截断」：控件完整落在外壳内、无自带边框。"""

    async def _run() -> dict:
        cdp, ws, info = await _open_create_user_modal(live_site, cdp_browser)
        try:
            return {"opened": info["opened"], "geometry": info["geometry"]}
        finally:
            await ws.close()

    state = asyncio.run(_run())
    print("\n新建用户弹窗几何：" + json.dumps(state["geometry"], ensure_ascii=False))

    assert state["opened"] is True, "点「新建用户」后没有出现弹窗"
    geometry = state["geometry"]
    assert geometry is not None, "弹窗里量不到 .modal-card"
    assert geometry["title"] == "新建用户", f"量到的不是新建用户弹窗：{geometry['title']}"

    fields = geometry["fields"]
    assert len(fields) == 6, f"弹窗字段数 {len(fields)}，期望 6"
    for index, field in enumerate(fields):
        assert field["top"] >= -1 and field["bottom"] >= -1, (
            f"第 {index + 1} 个字段（{field['tag']}）超出外壳："
            f"上溢 {field['top']}px / 下溢 {field['bottom']}px，"
            f"外壳 {field['rowH']}px 装不下控件 {field['innerH']}px"
        )
        assert field["borderW"] == 0, (
            f"第 {index + 1} 个字段（{field['tag']}）自带 {field['borderW']}px 边框，"
            "和 .field__row 的边框叠成了双层框"
        )

    card, viewport = geometry["card"], geometry["viewport"]
    assert card["top"] >= 0 and card["bottom"] <= viewport["h"] + 1, (
        f"弹窗超出视口高度：{card} vs {viewport}"
    )
    assert card["w"] <= viewport["w"], f"弹窗比视口还宽：{card} vs {viewport}"
    assert geometry["errors"] == [], f"/admin/users 有前端错误：{geometry['errors']}"


# ---------------------------------------------------------------------------
# 6. 收尾：真实演示库一个字节都没被改动
# ---------------------------------------------------------------------------


def test_real_demo_database_was_not_modified() -> None:
    """整份测试跑下来，`data/app.db` 的 md5 / mtime / 大小必须与开始时完全一致。"""
    assert _data_db_fingerprint() == DATA_DB_BEFORE, (
        "data/app.db 被改动了！测试必须使用副本，绝不能写仓库里的演示库"
    )
