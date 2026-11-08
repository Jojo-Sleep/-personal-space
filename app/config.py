"""应用配置：集中品牌常量、数据库与存储路径、演示时钟、上传上限等可调参数。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录（app/config.py 的上两级）
BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = BASE_DIR / "data"


class Settings(BaseSettings):
    """全局配置。所有项均可通过 `PS_` 前缀的环境变量覆盖。"""

    # ---- 品牌常量（PRD Q1：收敛为三个常量，一行可切） ----
    APP_NAME: str = "知远空间"
    APP_NAME_LOGIN: str = "纸间"
    APP_NAME_ADMIN: str = "纸间 · 管理后台"
    APP_TAGLINE: str = "文件、笔记与共享空间，一个账号全部打通。"
    ICP_TEXT: str = "京ICP备00000000号-1"

    # ---- 安全 ----
    SECRET_KEY: str = "demo-only-insecure-secret-key-change-me"
    SESSION_COOKIE: str = "zsid"
    THEME_COOKIE: str = "zs_theme"
    SESSION_MAX_AGE_DAYS: int = 7
    SESSION_REMEMBER_DAYS: int = 30
    COOKIE_SECURE: bool = False

    # ---- 数据 ----
    DB_URL: str = f"sqlite+aiosqlite:///{(DATA_DIR / 'app.db').as_posix()}"
    STORAGE_DIR: Path = DATA_DIR / "files"
    THUMB_DIR: Path = DATA_DIR / "thumbs"
    EXPORT_DIR: Path = DATA_DIR / "exports"

    # ---- 业务上限 ----
    UPLOAD_MAX_MB: int = 10
    TRASH_RETENTION_DAYS: int = 30

    # ---- 演示时钟（PRD：2026-10-18 17:00 +08:00 固定锚点） ----
    DEMO_MODE: bool = True
    DEMO_NOW: str = "2026-10-18T17:00:00+08:00"
    TZ_OFFSET: int = 8

    model_config = SettingsConfigDict(
        env_prefix="PS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- 派生属性 ----
    @property
    def tz(self) -> timezone:
        """展示时区（固定 UTC+8）。"""
        return timezone(timedelta(hours=self.TZ_OFFSET))

    @property
    def demo_now(self) -> datetime:
        """解析演示锚点时间（带时区）。"""
        parsed = datetime.fromisoformat(self.DEMO_NOW)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self.tz)
        return parsed

    @property
    def data_dirs(self) -> tuple[Path, ...]:
        """启动时必须存在的目录集合。"""
        return (DATA_DIR, self.STORAGE_DIR, self.THUMB_DIR, self.EXPORT_DIR)


settings = Settings()

__all__ = ["Settings", "settings", "BASE_DIR", "DATA_DIR"]
