"""应用配置：集中品牌常量、数据库与存储路径、演示时钟、上传上限等可调参数。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录（app/config.py 的上两级）
BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = BASE_DIR / "data"

# 演示用的默认密钥；生产未改它就直接上线时，`STRICT_CONFIG` 会拦住启动。
DEFAULT_SECRET_KEY = "demo-only-insecure-secret-key-change-me"


class Settings(BaseSettings):
    """全局配置。所有项均可通过 `PS_` 前缀的环境变量覆盖。"""

    # ---- 品牌常量（PRD Q1：收敛为三个常量，一行可切） ----
    APP_NAME: str = "共享空间"
    APP_NAME_LOGIN: str = "共享空间"
    APP_NAME_ADMIN: str = "共享空间 · 管理后台"
    APP_TAGLINE: str = "文件、笔记与共享空间，一个账号全部打通。"
    ICP_TEXT: str = "京ICP备00000000号-1"

    # ---- 安全 ----
    SECRET_KEY: str = DEFAULT_SECRET_KEY
    # True：当「关掉演示种子 + SECRET_KEY 仍是默认串」时直接拒绝启动，
    # 防止把演示密钥带到公网。默认 False（测试与本地演示零变化）。
    STRICT_CONFIG: bool = False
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

    # ---- 演示种子 ----
    # True（默认）：启动时幂等注入演示种子（36 个演示账号 / 12.4 GiB 假容量基线 /
    #   1,284 条审计链……），即"演示站"行为；
    # False：启动时**只建目录、只建表**，一行数据都不写。生产首次部署请设
    #   `PS_SEED_DEMO_DATA=false`，再用 `POST /api/admin/users` 建第一个真实账号 ——
    #   否则密码统一为演示口令的 36 个账号会被公开，且库里会凭空多出 12.4 GiB 假占用。
    SEED_DEMO_DATA: bool = True

    # ---- 首启管理员（生产空库的唯一入口）----
    # 关掉种子后库里没有任何账号，而建号接口 `POST /api/admin/users` 需要
    # **已登录的管理员** —— 首次部署只能靠这两个变量引导出一个超级管理员。
    # 规则：仅当 `admin_user` 表为空时生效（幂等，重复启动不会重复创建）；
    # 两个变量必须同时设置、密码至少 8 位，否则只打 ERROR 不阻断启动；
    # 两者都留空（默认）= 不启用，演示站行为零变化。
    # ⚠️ 创建成功后请立刻从 `.env` / compose 的 environment 里删掉
    # `PS_BOOTSTRAP_ADMIN_PASSWORD`，并登录后台改密。
    BOOTSTRAP_ADMIN_EMAIL: str = ""
    BOOTSTRAP_ADMIN_PASSWORD: str = ""

    # ---- 业务上限 ----
    # 单文件上传上限（MB）；0 = 不设上限（仍受空间配额与磁盘容量约束）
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

__all__ = ["Settings", "settings", "BASE_DIR", "DATA_DIR", "DEFAULT_SECRET_KEY"]
