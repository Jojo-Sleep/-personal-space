"""数据库引擎与会话：SQLite(WAL) + aiosqlite，create_all 建表，无迁移工具。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

engine = create_async_engine(
    settings.DB_URL,
    echo=False,
    future=True,
    pool_pre_ping=True,
)


@event.listens_for(engine.sync_engine, "connect")
def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
    """连接级 PRAGMA：WAL 日志、外键约束、忙等超时。"""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


# expire_on_commit=False：提交后对象仍可读，避免模板渲染时二次查询
SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：一请求一会话。"""
    async with SessionLocal() as session:
        yield session


def ensure_schema(sync_conn: Any) -> None:
    """轻量补偿迁移：`create_all` 只建新表，不会给已存在的表补列。

    当前只有 `todo` 需要补偿（日常标记与归属日期）。SQLite 的
    `ADD COLUMN ... NOT NULL DEFAULT` 是常量默认值，可安全重复执行前先查列。
    """
    if sync_conn.dialect.name != "sqlite":
        return
    columns = {row[1] for row in sync_conn.exec_driver_sql("PRAGMA table_info(todo)")}
    if not columns:
        return
    if "routine" not in columns:
        sync_conn.exec_driver_sql(
            "ALTER TABLE todo ADD COLUMN routine BOOLEAN NOT NULL DEFAULT 0"
        )
    if "day" not in columns:
        sync_conn.exec_driver_sql(
            "ALTER TABLE todo ADD COLUMN day VARCHAR(10) NOT NULL DEFAULT ''"
        )
    if "source_note_id" not in columns:
        sync_conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN source_note_id INTEGER")
    if "source_line" not in columns:
        sync_conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN source_line INTEGER")
    if "source_text" not in columns:
        sync_conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN source_text VARCHAR(200)")


async def ping() -> bool:
    """轻量连通性检查（/healthz 使用）。"""
    try:
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - 健康检查不应抛出
        return False


__all__ = ["engine", "SessionLocal", "get_session", "ensure_schema", "ping"]
