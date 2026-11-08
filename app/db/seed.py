"""幂等种子：建 23 张表的演示数据，并在末尾做容量 / 目录树 / 哈希链自检。

设计要点：
1. **幂等**：`app_meta.seed_version` 等于当前版本即整体跳过；逐表再判 `count == 0`，
   任何已存在的行都不删除、不更新，保证不覆盖用户改动。
2. **容量校准**：文件体积全部伪造（不落地真实字节），最后把差值平摊到生成式文件上，
   使「林知远个人空间未删文件合计 = 13,314,004,992」与「回收站合计 = 1,932,735,283」精确成立。
3. **哈希链**：1,276 条生成 + 8 条逐字审计按 seq 串成 SHA-256 链，seq=1 的 prev_hash 全 0。
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import seed_content as C
from app.db.base import app_time
from app.models import (
    ActivityLog,
    AdminUser,
    AppMeta,
    AuditLog,
    FileNode,
    LoginLog,
    Note,
    Notebook,
    NoteTag,
    Outbox,
    Permission,
    QuotaUsage,
    ReviewItem,
    RiskEvent,
    ShareLink,
    Space,
    SpaceMember,
    StatSnapshot,
    Tag,
    Todo,
    User,
    UserRiskStat,
    UserSession,
)
from app.security import hash_password
from app.services import audit as auditsvc
from app.services import file as filesvc
from app.services import quota as quotasvc

SEED_VERSION = "v2"

LIN_ID = 1
TARGET_LIVE_BYTES = 13_314_004_992  # 12.4 GiB
TARGET_TRASH_BYTES = 1_932_735_283  # ≈1.8 GiB
TOTAL_USERS = 36
# 个人空间 328 未删 + 12 回收站；共享空间（设计共建）另加 40 个节点 → 共 380
PERSONAL_LIVE_NODES = 328
TRASH_FILE_NODES = 12
SPACE_FILE_NODES = 40
LIVE_FILE_NODES = PERSONAL_LIVE_NODES + SPACE_FILE_NODES
TOTAL_FILE_NODES = LIVE_FILE_NODES + TRASH_FILE_NODES
TOTAL_NOTES = 96
TOTAL_REVIEWS = 17
TOTAL_AUDIT = 1284
GENERATED_AUDIT = TOTAL_AUDIT - len(C.AUDIT_VERBATIM)
TOTAL_SHARE_LINKS = 8

GB = 1024 * 1024 * 1024
# 设计共建 6.2 GiB —— 与 SPACES 里 used_gb 同一个算式，保证节点体积与配额账本一致
SPACE_TARGET_BYTES = int(6.2 * GB)
MB = 1024 * 1024
KB = 1024

_ZERO_HASH = auditsvc.ZERO_HASH
_DEMO_DATE = settings.demo_now.date()


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _at(clock: str, day_offset: int = 0) -> datetime:
    """按演示日（2026-10-18）的本地时刻构造 naive UTC 时间。"""
    hh, mm, ss = (int(part) for part in clock.split(":"))
    local = datetime(
        _DEMO_DATE.year,
        _DEMO_DATE.month,
        _DEMO_DATE.day,
        hh,
        mm,
        ss,
        tzinfo=settings.tz,
    )
    return local.astimezone(timezone.utc).replace(tzinfo=None) + timedelta(days=day_offset)


def _mime_for(name: str) -> str:
    """按扩展名推断 MIME（够用即可）。"""
    if "." not in name:
        return "application/octet-stream"
    ext = name.rsplit(".", 1)[-1].lower()
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "svg": "image/svg+xml",
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "doc": "application/msword",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "csv": "text/csv",
        "mp4": "video/mp4",
        "mov": "video/quicktime",
        "css": "text/css",
        "js": "text/javascript",
        "md": "text/markdown",
        "txt": "text/plain",
        "json": "application/json",
        "zip": "application/zip",
        "psd": "image/vnd.adobe.photoshop",
        "sketch": "application/octet-stream",
        "py": "text/x-python",
    }.get(ext, "application/octet-stream")


def _plain_text(markdown: str) -> str:
    """去掉 Markdown 标记，用于生成摘要与字数统计。"""
    text = re.sub(r"```.*?```", " ", markdown, flags=re.S)
    text = re.sub(r"^#+\s*", "", text, flags=re.M)
    text = re.sub(r"^[-*]\s*(\[[ xX]\]\s*)?", "", text, flags=re.M)
    text = text.replace("`", "").replace("*", "").replace(">", "")
    return re.sub(r"\s+", " ", text).strip()


def _char_count(markdown: str) -> int:
    """字数口径与服务层完全一致（`notesvc.word_count`），避免 seed 与 PUT 给出两个数。"""
    from app.services import note as notesvc

    return notesvc.word_count(markdown)


def _excerpt(markdown: str, limit: int = 120) -> str:
    """列表两行摘要。"""
    plain = _plain_text(markdown)
    return plain[:limit]


def _extend(titles: tuple[str, ...], count: int) -> list[str]:
    """把标题池补齐到 count 条（用（二）（三）后缀区分）。"""
    pool = list(titles)
    index = 0
    while len(pool) < count:
        pool.append(f"{titles[index % len(titles)]}（{index // len(titles) + 2}）")
        index += 1
    return pool[:count]


async def _count(db: AsyncSession, model: type[Any]) -> int:
    """统计表行数（幂等判断用）。"""
    total = await db.execute(select(func.count()).select_from(model))
    return int(total.scalar_one() or 0)


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class SeedReport:
    """种子执行结果，供 lifespan 打印启动摘要。"""

    skipped: bool = False
    counts: dict[str, int] = field(default_factory=dict)
    checks: list[str] = field(default_factory=list)
    thumbnails: int = 0

    def summary(self) -> str:
        """一行摘要。"""
        if self.skipped:
            tail = f"，补缩略图 {self.thumbnails} 张" if self.thumbnails else ""
            return f"seed: 已存在（版本一致，跳过{tail}）"
        parts = ", ".join(f"{key}={value}" for key, value in self.counts.items())
        tail = f" · 缩略图 {self.thumbnails} 张" if self.thumbnails else ""
        return f"seed: 完成（{parts}）{tail}"


# ---------------------------------------------------------------------------
# 文件树
# ---------------------------------------------------------------------------


class _TreeBuilder:
    """按显式 id 逐层构建文件树，保证父节点先于子节点。"""

    def __init__(
        self,
        owner_id: int,
        rng: random.Random,
        anchor: datetime,
        start_id: int = 1,
        owner_type: str = "user",
    ) -> None:
        self.owner_id = owner_id
        self.owner_type = owner_type
        self.rng = rng
        self.anchor = anchor
        self.nodes: list[dict[str, Any]] = []
        self._next_id = start_id

    def add(
        self,
        name: str,
        *,
        parent: int | None = None,
        is_dir: bool = False,
        size: int = 0,
        **extra: Any,
    ) -> int:
        """插入一个节点并返回其 id。"""
        node_id = self._next_id
        self._next_id += 1
        age_days = extra.pop("age_days", self.rng.randint(3, 200))
        created = extra.pop("created_at", self.anchor - timedelta(days=age_days))
        # 注意：两个 rng 调用必须保持「先 age_days 后 gap」的顺序，
        # 否则整棵树的体积 / 名称都会重排（种子可重复性会被破坏）。
        explicit_updated = extra.pop("updated_at", None)
        update_gap = timedelta(hours=self.rng.randint(0, 40))
        updated = explicit_updated if explicit_updated is not None else created + update_gap
        if explicit_updated is None:
            # 生成式文件的 updated_at 一律不晚于「昨天 17:00（本地 09:00）」，
            # 保证 D1「最近文件」永远由 7 个具名文件占满（PRD §7.3）。
            floor = self.anchor - timedelta(hours=32)
            if updated > floor:
                updated = floor
        self.nodes.append(
            {
                "id": node_id,
                "owner_type": self.owner_type,
                "owner_id": self.owner_id,
                "parent_id": parent,
                "is_dir": is_dir,
                "name": name,
                "mime": "inode/directory" if is_dir else _mime_for(name),
                "size": 0 if is_dir else size,
                "sha256": None,
                "storage_key": extra.pop("storage_key", None),
                "thumb_key": None,
                "image_w": extra.pop("image_w", None),
                "image_h": extra.pop("image_h", None),
                "is_shared": extra.pop("is_shared", False),
                "shared_label": extra.pop("shared_label", None),
                "deleted_at": extra.pop("deleted_at", None),
                "deleted_from": extra.pop("deleted_from", None),
                "created_by": self.owner_id,
                "created_at": created,
                "updated_at": updated,
            }
        )
        return node_id

    def add_filler(
        self,
        parent: int | None,
        count: int,
        prefix: str,
        *,
        min_mb: int = 1,
        max_mb: int = 60,
        start_index: int = 1,
    ) -> list[int]:
        """批量生成式文件。"""
        exts = ("png", "jpg", "pdf", "docx", "zip", "mp4", "md", "xlsx")
        ids: list[int] = []
        for index in range(count):
            ext = exts[(start_index + index) % len(exts)]
            size = self.rng.randint(min_mb * MB, max_mb * MB)
            ids.append(
                self.add(f"{prefix}_{start_index + index:03d}.{ext}", parent=parent, size=size)
            )
        return ids


# 逐字还原的 2026-Q4 六个文件：(名称, 体积, 是否共享, 图片尺寸)
_Q4_FILES: tuple[tuple[str, int, bool, tuple[int, int] | None], ...] = (
    ("首页_深色模式.png", int(2.4 * MB), True, (2400, 1600)),
    ("首页_浅色模式.png", int(2.1 * MB), True, None),
    ("交互说明.docx", 480 * KB, False, None),
    ("演示录屏.mp4", 96 * MB, True, None),
    ("theme.css", 8 * KB, True, None),
    ("切图资源.zip", 64 * MB, False, None),
)

# 只落地占位字节的 8 个文件
_STORAGE_FILES = (
    "首页_深色模式.png",
    "首页_浅色模式.png",
    "交互说明.docx",
    "演示录屏.mp4",
    "theme.css",
    "切图资源.zip",
    "周会纪要.md",
    "年度计划.docx",
)


def _build_live_nodes(
    rng: random.Random, anchor: datetime, shared_label: str = "设计共建 · 5 人"
) -> list[dict[str, Any]]:
    """构建 328 个未删除节点（7 个文件夹 + 321 个文件）。"""
    tree = _TreeBuilder(LIN_ID, rng, anchor)
    shared_label_main = shared_label

    # 根目录 4 个文件夹
    design_dir = tree.add("设计稿", is_dir=True, is_shared=True, shared_label="共享中")
    docs_dir = tree.add("文档", is_dir=True, is_shared=True, shared_label="共享中")
    video_dir = tree.add("视频", is_dir=True, is_shared=True, shared_label="共享中")
    backup_dir = tree.add("备份", is_dir=True, is_shared=True, shared_label="共享中")

    # 根目录 20 个文件（周会纪要.md 为 D1 最近文件之一）
    tree.add(
        "周会纪要.md",
        parent=None,
        size=6 * KB,
        is_shared=False,
        storage_key="u1/weekly.md",
        updated_at=anchor - timedelta(minutes=312),  # 今天 11:48
    )
    tree.add(
        "年度计划.docx",
        parent=None,
        size=240 * KB,
        is_shared=False,
        storage_key="u1/annual.docx",
        updated_at=anchor - timedelta(days=12),
    )
    tree.add_filler(None, 18, "root", min_mb=1, max_mb=12, start_index=1)

    # 设计稿 / 2026-Q4（面包屑主角）
    q4_dir = tree.add(
        "2026-Q4",
        parent=design_dir,
        is_dir=True,
        is_shared=True,
        shared_label="共享中",
        updated_at=anchor - timedelta(minutes=430),
    )
    tree.add_filler(design_dir, 12, "设计稿", min_mb=2, max_mb=30, start_index=1)

    home_dir = tree.add(
        "首页改版",
        parent=q4_dir,
        is_dir=True,
        is_shared=True,
        shared_label=shared_label_main,
        updated_at=anchor - timedelta(minutes=80),
    )
    lib_dir = tree.add(
        "组件库",
        parent=q4_dir,
        is_dir=True,
        is_shared=True,
        shared_label=shared_label_main,
        updated_at=anchor - timedelta(minutes=398),
    )

    recent_offsets = {
        "首页_深色模式.png": timedelta(minutes=154),  # 今天 14:26
        "首页_浅色模式.png": timedelta(minutes=465),  # 今天 09:15
        "交互说明.docx": timedelta(minutes=190),      # 今天 13:50
        "演示录屏.mp4": timedelta(minutes=265),       # 今天 12:35
        "theme.css": timedelta(minutes=350),          # 今天 11:10
        "切图资源.zip": timedelta(minutes=380),       # 今天 10:40
    }
    for name, size, shared, dims in _Q4_FILES:
        tree.add(
            name,
            parent=q4_dir,
            size=size,
            is_shared=shared,
            shared_label=shared_label_main if shared else None,
            image_w=dims[0] if dims else None,
            image_h=dims[1] if dims else None,
            storage_key=f"u1/{name}" if name in _STORAGE_FILES else None,
            updated_at=anchor - recent_offsets.get(name, timedelta(days=9)),
        )

    tree.add_filler(home_dir, 32, "首页改版", min_mb=1, max_mb=24, start_index=1)
    tree.add_filler(lib_dir, 56, "components", min_mb=1, max_mb=8, start_index=1)
    tree.add_filler(docs_dir, 60, "文档", min_mb=1, max_mb=20, start_index=1)
    tree.add_filler(video_dir, 24, "录屏", min_mb=20, max_mb=120, start_index=1)
    tree.add_filler(backup_dir, 40, "备份", min_mb=10, max_mb=80, start_index=1)

    # 补到 328 个未删节点
    filler_cycle = (docs_dir, backup_dir, video_dir, design_dir)
    index = 0
    while len(tree.nodes) < PERSONAL_LIVE_NODES:
        parent = filler_cycle[index % len(filler_cycle)]
        tree.add_filler(parent, 1, f"素材_{index:02d}", min_mb=2, max_mb=40, start_index=1)
        index += 1

    # 共享状态分布：96 条共享 / 232 条仅自己
    explicit_unshared = {"交互说明.docx", "切图资源.zip"}
    shared_target = 96
    shared_now = sum(1 for node in tree.nodes if node["is_shared"])
    for node in tree.nodes:
        if shared_now >= shared_target:
            break
        if node["is_dir"] or node["is_shared"] or node["name"] in explicit_unshared:
            continue
        node["is_shared"] = True
        node["shared_label"] = shared_label_main
        shared_now += 1

    _calibrate_live(tree.nodes)
    return tree.nodes


def _calibrate_live(nodes: list[dict[str, Any]]) -> None:
    """把文件体积平摊校准到目标总量（12.4 GiB 精确值）。"""
    fixed_names = {name for name, _size, _shared, _dims in _Q4_FILES}
    fixed_names.update({"周会纪要.md", "年度计划.docx"})
    files = [node for node in nodes if not node["is_dir"]]
    fixed_total = sum(node["size"] for node in files if node["name"] in fixed_names)
    adjustable = [node for node in files if node["name"] not in fixed_names]
    current = sum(node["size"] for node in adjustable)
    remainder = TARGET_LIVE_BYTES - fixed_total - current
    per, extra = divmod(remainder, len(adjustable))
    for position, node in enumerate(adjustable):
        node["size"] = max(KB, node["size"] + per + (1 if position < extra else 0))
    total = sum(node["size"] for node in files)
    if total != TARGET_LIVE_BYTES:
        raise RuntimeError(f"容量校准失败：{total} != {TARGET_LIVE_BYTES}")


def _build_space_nodes(
    rng: random.Random,
    anchor: datetime,
    *,
    space_id: int,
    label: str,
    start_id: int,
) -> list[dict[str, Any]]:
    """构建「设计共建」空间下的 40 个节点（4 目录 + 36 文件）。

    结构复用个人空间的 `设计稿 / 2026-Q4`：Q4 下仍是 `首页改版` + `组件库` + 6 个文件，
    让 `/s/design-a7f3` 与 D4 的「存放首页改版的设计稿、切图与演示录屏」有实体支撑。
    体积校准到 `SPACE_TARGET_BYTES`（= 空间配额 6.2 GiB），使空间配额不是空口数字。
    """
    tree = _TreeBuilder(space_id, rng, anchor, start_id=start_id, owner_type="space")

    design = tree.add("设计稿", is_dir=True, is_shared=True, shared_label=label)
    q4 = tree.add(
        "2026-Q4", parent=design, is_dir=True, is_shared=True, shared_label=label
    )
    home = tree.add(
        "首页改版", parent=q4, is_dir=True, is_shared=True, shared_label=label
    )
    lib = tree.add(
        "组件库", parent=q4, is_dir=True, is_shared=True, shared_label=label
    )
    for name, size, _shared, dims in _Q4_FILES:
        tree.add(
            name,
            parent=q4,
            size=size,
            is_shared=True,
            shared_label=label,
            image_w=dims[0] if dims else None,
            image_h=dims[1] if dims else None,
        )
    tree.add_filler(home, 12, "首页改版", min_mb=2, max_mb=40, start_index=1)
    tree.add_filler(lib, 12, "components", min_mb=1, max_mb=12, start_index=1)
    tree.add_filler(design, 6, "设计稿", min_mb=3, max_mb=50, start_index=1)

    _calibrate_space(tree.nodes)
    return tree.nodes


def _calibrate_space(nodes: list[dict[str, Any]]) -> None:
    """把空间节点体积校准到 6.2 GiB（与 quota_usage.used_bytes 同值）。"""
    fixed_names = {name for name, _size, _shared, _dims in _Q4_FILES}
    files = [node for node in nodes if not node["is_dir"]]
    fixed_total = sum(node["size"] for node in files if node["name"] in fixed_names)
    adjustable = [node for node in files if node["name"] not in fixed_names]
    remainder = SPACE_TARGET_BYTES - fixed_total - sum(node["size"] for node in adjustable)
    per, extra = divmod(remainder, len(adjustable))
    for position, node in enumerate(adjustable):
        node["size"] = max(KB, node["size"] + per + (1 if position < extra else 0))
    total = sum(node["size"] for node in files)
    if total != SPACE_TARGET_BYTES:
        raise RuntimeError(f"空间容量校准失败：{total} != {SPACE_TARGET_BYTES}")


def _build_trash_nodes(
    rng: random.Random, anchor: datetime, start_id: int
) -> list[dict[str, Any]]:
    """构建 12 个回收站节点，合计 1.8 GB。"""
    tree = _TreeBuilder(LIN_ID, rng, anchor, start_id=start_id)
    names = (
        "演示录屏_1080p.mp4",
        "首页改版_旧版.fig",
        "切图资源_过期.zip",
        "IMG_3188.jpg",
        "IMG_3204.jpg",
        "会议录音_0912.m4a",
        "报价单_草稿.xlsx",
        "旧版组件库.zip",
        "临时导出.pdf",
        "banner_废弃.psd",
        "截图_20260930.png",
        "备份_归档.zip",
    )
    sizes = [rng.randint(60 * MB, 260 * MB) for _ in names]
    deficit = TARGET_TRASH_BYTES - sum(sizes)
    sizes[-1] = max(KB, sizes[-1] + deficit)
    for name, size in zip(names, sizes, strict=True):
        tree.add(
            name,
            size=size,
            deleted_at=anchor - timedelta(days=rng.randint(1, 25)),
            deleted_from="云空间 / 备份",
        )
    total = sum(node["size"] for node in tree.nodes)
    if total != TARGET_TRASH_BYTES:
        raise RuntimeError(f"回收站校准失败：{total} != {TARGET_TRASH_BYTES}")
    return tree.nodes


async def _seed_thumbnails(db: AsyncSession) -> int:
    """给全部图片节点生成 160px 真实缩略图（PRD §6.4 / 架构 R6）。

    - 没有对象键的图片节点：先用 Pillow 生成一张 480×320 的中性底图落到 `u1/`；
    - 统一走 `LocalDiskStorage.make_thumbnail()` 生成 `thumbs/node-{id}.png`；
    - 成功后写回 `file_node.thumb_key`，抽屉即可渲染真实 `<img>`。
    幂等：已有 `thumb_key` 的节点跳过。
    """
    from app.services.storage import get_storage

    nodes = await filesvc.image_nodes(db)
    if not nodes:
        return 0
    store = get_storage()
    root = Path(settings.STORAGE_DIR) / "u1"
    root.mkdir(parents=True, exist_ok=True)
    made = 0
    pending: list[dict[str, Any]] = []
    for node in nodes:
        if node.thumb_key:
            continue
        key = node.storage_key
        if not key:
            key = f"u1/node-{node.id}{Path(node.name).suffix.lower() or '.png'}"
            try:
                from PIL import Image  # 延迟导入，缺依赖时降级

                if not (root / Path(key).name).exists():
                    Image.new("RGB", (480, 320), (222, 226, 232)).save(root / Path(key).name)
            except Exception:  # noqa: BLE001 - 缩略图失败不影响主流程
                continue
        dst = f"thumbs/node-{node.id}.png"
        width, height = store.make_thumbnail(key, dst, 160)
        if width and height:
            pending.append(
                {
                    "id": node.id,
                    "storage_key": key,
                    "thumb_key": dst,
                    # 关键：把原来的 updated_at 一起写回。
                    # `TimestampMixin.updated_at` 带 `onupdate=app_time`，如果这里走 ORM 赋值
                    # （node.thumb_key = dst）触发 UPDATE，146 个图片节点的 updated_at 会被
                    # 全部冲成锚点（17:00），D1「最近文件」就被生成式文件挤占了。
                    "updated_at": node.updated_at,
                }
            )
            made += 1

    for item in pending:
        await db.execute(
            update(FileNode)
            .where(FileNode.id == item["id"])
            .values(
                storage_key=item["storage_key"],
                thumb_key=item["thumb_key"],
                updated_at=item["updated_at"],
            )
        )
    await db.flush()
    return made


def _write_placeholder_files(nodes: list[dict[str, Any]]) -> int:
    """只落地少量占位文件（8 个），不写真实 GB 级字节。"""
    root: Path = Path(settings.STORAGE_DIR) / "u1"
    root.mkdir(parents=True, exist_ok=True)
    written = 0
    for node in nodes:
        key = node.get("storage_key")
        if not key:
            continue
        target = root / Path(key).name
        if target.exists():
            written += 1
            continue
        try:
            if target.suffix.lower() == ".png":
                from PIL import Image  # 延迟导入，缺依赖时降级

                image = Image.new("RGB", (32, 32), (247, 248, 250))
                image.save(target)
            else:
                target.write_bytes("演示文件 · 内容为占位，下载时按元数据返回。".encode("utf-8"))
            written += 1
        except Exception:  # noqa: BLE001 - 占位失败不应阻断启动
            target.write_bytes(b"DEMO FILE")
            written += 1
    return written


# ---------------------------------------------------------------------------
# 各表写入
# ---------------------------------------------------------------------------


async def _seed_users(db: AsyncSession, rng: random.Random, anchor: datetime) -> dict[str, int]:
    """36 个账号：12 个具名 + 24 个分页补充，密码统一哈希一次复用。"""
    if await _count(db, User) > 0:
        return {}
    password_hash = hash_password(C.DEMO_PASSWORD)
    users: list[User] = []
    mapping: dict[str, int] = {}

    for index, row in enumerate(C.NAMED_USERS, start=1):
        quota = int(row["quota_gb"]) * GB
        user = User(
            id=index,
            username=row["username"],
            email=row["email"],
            password_hash=password_hash,
            display_name=row["display_name"],
            avatar_color=C.AVATAR_COLORS[(index - 1) % len(C.AVATAR_COLORS)],
            quota_bytes=quota,
            group_name=row["group_name"],
            status=row["status"],
            theme="light",
            last_login_at=anchor - timedelta(hours=rng.randint(1, 60)),
            created_at=anchor - timedelta(days=200 - index),
            updated_at=anchor - timedelta(hours=index),
        )
        users.append(user)
        mapping[row["username"]] = index

    surnames = ("赵", "钱", "孙", "李", "周", "吴", "郑", "王", "冯", "陈", "褚", "卫")
    given = ("明", "欣", "宇", "航", "悦", "晨", "宁", "然", "嘉", "和", "珊", "舟")
    for offset in range(24):
        index = 13 + offset
        name = f"{surnames[offset % len(surnames)]}{given[(offset * 5) % len(given)]}"
        username = f"u_{1000 + offset}"
        user = User(
            id=index,
            username=username,
            email=f"{username}@team.dev",
            password_hash=password_hash,
            display_name=name,
            avatar_color=C.AVATAR_COLORS[index % len(C.AVATAR_COLORS)],
            quota_bytes=20 * GB,
            group_name=rng.choice((None, "设计共建", "只读访客", "低额配额")),
            status="active",
            theme="light",
            last_login_at=anchor - timedelta(days=rng.randint(1, 20)),
            created_at=anchor - timedelta(days=rng.randint(30, 120)),
            updated_at=anchor - timedelta(days=rng.randint(1, 20)),
        )
        users.append(user)
        mapping[username] = index

    db.add_all(users)
    await db.flush()
    return mapping


async def _seed_admins(db: AsyncSession, users: dict[str, int], anchor: datetime) -> None:
    """3 个后台身份（复用前台账号做认证）。"""
    if await _count(db, AdminUser) > 0 or not users:
        return
    rows = (
        AdminUser(
            user_id=users["admin"],
            role="superadmin",
            group_name=None,
            last_login_at=anchor - timedelta(hours=2),
            created_at=anchor - timedelta(days=180),
        ),
        AdminUser(
            user_id=users["ops"],
            role="group_admin",
            group_name="设计共建",
            last_login_at=anchor - timedelta(hours=5),
            created_at=anchor - timedelta(days=150),
        ),
        AdminUser(
            user_id=users["auditor"],
            role="readonly_auditor",
            group_name="合规组",
            last_login_at=anchor - timedelta(days=1),
            created_at=anchor - timedelta(days=120),
        ),
    )
    db.add_all(rows)
    await db.flush()


async def _seed_login_logs(
    db: AsyncSession, users: dict[str, int], rng: random.Random, anchor: datetime
) -> None:
    """40 条登录尝试记录（成功为主，含少量失败供失败计数演示）。"""
    if await _count(db, LoginLog) > 0 or not users:
        return
    rows: list[LoginLog] = []
    email_of = {index: row["email"] for index, row in enumerate(C.NAMED_USERS, start=1)}
    for index in range(40):
        user_id = (index % 12) + 1
        email_input = email_of.get(user_id, "lin@zhiyuan.dev")
        success = index % 7 != 3
        rows.append(
            LoginLog(
                user_id=user_id,
                email_input=email_input,
                success=success,
                ip=f"10.12.{index % 8}.{20 + index}",
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) DemoShell/1.0",
                created_at=anchor - timedelta(hours=index * 3 + 1),
            )
        )
    db.add_all(rows)
    await db.flush()


async def _seed_spaces(
    db: AsyncSession, users: dict[str, int], anchor: datetime
) -> dict[int, int]:
    """4 个共享空间，返回 name → id。"""
    if await _count(db, Space) > 0:
        existing = await db.execute(select(Space.id, Space.name))
        return {name: sid for sid, name in existing.all()}
    rows: list[Space] = []
    mapping: dict[int, int] = {}
    for index, row in enumerate(C.SPACES, start=1):
        rows.append(
            Space(
                id=index,
                name=row["name"],
                description=row["description"],
                owner_id=users[row["owner"]],
                quota_bytes=int(row["quota_gb"]) * GB,
                used_bytes=int(row["used_gb"] * GB),
                member_count=0,  # 下面按成员表回填
                status="active",
                created_at=anchor - timedelta(days=180 - index * 20),
            )
        )
        mapping[index] = index
    db.add_all(rows)
    await db.flush()
    return mapping


async def _seed_members(
    db: AsyncSession, users: dict[str, int], anchor: datetime
) -> None:
    """16 条成员记录 + 回填 space.member_count。"""
    if await _count(db, SpaceMember) > 0 or not users:
        return
    rows: list[SpaceMember] = []
    for space_index, username, role, is_shadow in C.SPACE_MEMBERS:
        if username not in users:
            continue
        rows.append(
            SpaceMember(
                space_id=space_index + 1,
                user_id=users[username],
                role=role,
                is_shadow=is_shadow,
                invited_by=users["lin"],
                joined_at=anchor - timedelta(days=160 - space_index * 12 - len(rows) % 7),
            )
        )
    db.add_all(rows)
    await db.flush()

    counts: dict[int, int] = {}
    for row in rows:
        counts[row.space_id] = counts.get(row.space_id, 0) + 1
    for space_id, total in counts.items():
        space = await db.get(Space, space_id)
        if space is not None:
            space.member_count = total
    await db.flush()


async def _seed_permissions(db: AsyncSession, anchor: datetime) -> None:
    """4 条 ACL 收窄记录（只收窄不授予）。"""
    if await _count(db, Permission) > 0:
        return
    rows: list[Permission] = []
    for space_index, subject_type, subject_key, actions in C.PERMISSIONS:
        rows.append(
            Permission(
                space_id=space_index + 1,
                node_id=None,
                subject_type=subject_type,
                subject_key=subject_key,
                actions=actions,
                created_at=anchor - timedelta(days=90),
            )
        )
    db.add_all(rows)
    await db.flush()


async def _seed_notes(
    db: AsyncSession, users: dict[str, int], rng: random.Random, anchor: datetime
) -> None:
    """96 篇笔记：工作 44 / 读书 28 / 生活 24，含 D3 主角与 D1 最近 3 篇。"""
    if await _count(db, Note) > 0 or not users:
        return
    user_id = users["lin"]
    notebooks: list[Notebook] = []
    for order, name in enumerate(C.NOTEBOOK_NAMES, start=1):
        notebooks.append(
            Notebook(
                id=order,
                user_id=user_id,
                name=name,
                sort_order=order,
                created_at=anchor - timedelta(days=200),
            )
        )
    db.add_all(notebooks)
    await db.flush()

    tags: list[Tag] = []
    for index, name in enumerate(C.TAG_NAMES, start=1):
        tags.append(Tag(id=index, user_id=user_id, name=name, created_at=anchor - timedelta(days=200)))
    db.add_all(tags)
    await db.flush()

    tag_id = {tag.name: tag.id for tag in tags}
    notebook_id = {book.name: book.id for book in notebooks}

    work_titles = [C.MAIN_NOTE_TITLE, "深色模式设计要点"] + _extend(C.WORK_TITLES[2:], 42)
    read_titles = ["读书笔记 ·《置身事内》"] + _extend(C.READ_TITLES[1:], 27)
    life_titles = _extend(C.LIFE_TITLES, 24)

    plan: list[tuple[str, str, int]] = []
    plan.extend((title, "工作", 1) for title in work_titles)
    plan.extend((title, "读书", 2) for title in read_titles)
    plan.extend((title, "生活", 3) for title in life_titles)

    # 更新时间：主角 2 天前、深色模式 4 小时前、读书 1 天前，其余 3–90 天随机
    fixed_offsets = {
        # 主角笔记：2026-10-16 19:20 → 元信息行「2026-10-16 19:20 · 更新于 2 天前」
        C.MAIN_NOTE_TITLE: timedelta(days=1, hours=21, minutes=40),
        "深色模式设计要点": timedelta(hours=4),
        "读书笔记 ·《置身事内》": timedelta(days=1),
    }

    notes: list[Note] = []
    links: list[NoteTag] = []
    for index, (title, notebook_name, _order) in enumerate(plan, start=1):
        if title == C.MAIN_NOTE_TITLE:
            content = C.MAIN_NOTE_MD
            word_count = 328
        else:
            body = "\n\n".join(
                rng.sample(C.BODY_PARAGRAPHS, k=min(3, len(C.BODY_PARAGRAPHS)))
            )
            content = (
                f"# {title}\n\n{body}\n\n"
                "- [x] 先记下当前判断\n- [ ] 下次评审再确认\n\n"
                "暂时没有结论的部分留白，等有数据了再补。\n"
            )
            word_count = _char_count(content)
        offset = fixed_offsets.get(title) or timedelta(
            days=rng.randint(3, 90), minutes=rng.randint(0, 600)
        )
        updated = anchor - offset
        notes.append(
            Note(
                id=index,
                user_id=user_id,
                notebook_id=notebook_id[notebook_name],
                title=title[:200],
                content_md=content,
                excerpt=_excerpt(content),
                word_count=word_count,
                deleted_at=None,
                created_at=(
                    updated
                    if title == C.MAIN_NOTE_TITLE
                    else updated - timedelta(hours=rng.randint(1, 30))
                ),
                updated_at=updated,
            )
        )
        base_tag = tag_id[notebook_name]
        links.append(NoteTag(note_id=index, tag_id=base_tag))
        if notebook_name == "工作" and index % 3 == 0:
            links.append(NoteTag(note_id=index, tag_id=tag_id["会议"]))
        if notebook_name == "工作" and index % 4 == 0:
            links.append(NoteTag(note_id=index, tag_id=tag_id["设计"]))
        if notebook_name == "生活" and index % 5 == 0:
            links.append(NoteTag(note_id=index, tag_id=tag_id["灵感"]))
        if notebook_name == "读书" and index % 6 == 0:
            links.append(NoteTag(note_id=index, tag_id=tag_id["生活"]))

    db.add_all(notes)
    await db.flush()
    db.add_all(links)
    await db.flush()


async def _seed_todos(db: AsyncSession, users: dict[str, int], anchor: datetime) -> None:
    """4 条待办（3 条已完成）。"""
    if await _count(db, Todo) > 0 or not users:
        return
    rows: list[Todo] = []
    for order, (title, done) in enumerate(C.TODO_TITLES, start=1):
        rows.append(
            Todo(
                id=order,
                user_id=users["lin"],
                title=title,
                done=done,
                sort_order=order,
                due_date=anchor,
                completed_at=anchor - timedelta(hours=order * 2) if done else None,
                created_at=anchor - timedelta(days=1),
            )
        )
    db.add_all(rows)
    await db.flush()


async def _seed_files(
    db: AsyncSession, users: dict[str, int], rng: random.Random, anchor: datetime
) -> None:
    """340 个文件节点（328 未删 + 12 回收站），并落地 8 个占位文件。"""
    if await _count(db, FileNode) > 0:
        return
    # 共享标签与头像组同口径：min(成员总数, 5)，避免「5 人」引用不存在的成员
    member_total = sum(1 for space_index, *_rest in C.SPACE_MEMBERS if space_index == 0)
    label = f"设计共建 · {min(member_total, 5)} 人"

    live = _build_live_nodes(rng, anchor, shared_label=label)
    trash = _build_trash_nodes(rng, anchor, start_id=len(live) + 1)
    space_nodes = _build_space_nodes(
        rng,
        anchor,
        space_id=1,
        label=label,
        start_id=len(live) + len(trash) + 1,
    )
    nodes = live + trash + space_nodes
    if len(nodes) != TOTAL_FILE_NODES:
        raise RuntimeError(f"文件节点数不是 {TOTAL_FILE_NODES}：{len(nodes)}")

    db.add_all([FileNode(**node) for node in nodes])
    await db.flush()
    _write_placeholder_files(live)


async def _seed_quota(
    db: AsyncSession,
    users: dict[str, int],
    spaces: dict[int, int],
    anchor: datetime,
    rng: random.Random,
) -> None:
    """40 行配额账本（36 用户 + 4 空间），个人水位对齐 G2 示例。"""
    if await _count(db, QuotaUsage) > 0 or not users:
        return

    # 个人：username → (used 比例或固定值, trash)
    fixed = {
        "lin": (TARGET_LIVE_BYTES, TARGET_TRASH_BYTES),
        "chen": (int(0.62 * 20 * GB), 0),
        "zhou": (int(0.95 * 20 * GB), 0),
        "li": (int(0.16 * 20 * GB), 0),
        "wangxiao": (20 * GB, 0),
        "suxu": (int(0.02 * 20 * GB), 0),
        "u_4821": (20 * GB, 0),
    }
    rows: list[QuotaUsage] = []
    for username, user_id in users.items():
        if username in fixed:
            used, trash = fixed[username]
        else:
            used = int(rng.uniform(0.05, 0.45) * 20 * GB)
            trash = rng.randint(0, 60) * MB
        rows.append(
            QuotaUsage(
                owner_type="user",
                owner_id=user_id,
                # used_bytes 含回收站（配额判定口径）；展示口径 = used_bytes - trash_bytes
                used_bytes=used + trash,
                trash_bytes=trash,
                file_count=328 if username == "lin" else rng.randint(4, 60),
                folder_count=7 if username == "lin" else rng.randint(0, 6),
                capacity_bytes=20 * GB,
                reconciled_at=anchor,
            )
        )

    for index, row in enumerate(C.SPACES, start=1):
        rows.append(
            QuotaUsage(
                owner_type="space",
                owner_id=spaces.get(index, index),
                used_bytes=int(row["used_gb"] * GB),
                trash_bytes=0,
                file_count=max(1, int(row["used_gb"] * 8)),
                folder_count=6,
                capacity_bytes=int(row["quota_gb"]) * GB,
                reconciled_at=anchor,
            )
        )

    db.add_all(rows)
    await db.flush()


async def _seed_shares(
    db: AsyncSession, users: dict[str, int], spaces: dict[int, int], anchor: datetime
) -> None:
    """8 条分享链接：2 条核心 + 6 条补充。"""
    if await _count(db, ShareLink) > 0 or not users:
        return
    rows: list[ShareLink] = []
    for index, row in enumerate(C.SHARE_LINKS, start=1):
        expires_days = row["expires_in_days"]
        expires_at = (
            None if expires_days is None else anchor + timedelta(days=int(expires_days))
        )
        rows.append(
            ShareLink(
                id=index,
                code=row["code"],
                title=row["title"],
                space_id=spaces.get(row["space"] + 1),
                node_id=None,
                created_by=users["lin"],
                mode=row["mode"],
                need_code=bool(row["need_code"]),
                access_code=row["access_code"],
                expires_at=expires_at,
                max_downloads=None,
                download_count=index * 3,
                access_count=index * 17,
                status=row["status"],
                last_access_at=anchor - timedelta(hours=index * 2),
                created_at=anchor - timedelta(days=20 - index),
            )
        )
    db.add_all(rows)
    await db.flush()


async def _seed_activity(
    db: AsyncSession,
    users: dict[str, int],
    file_nodes: dict[str, int],
    anchor: datetime,
    rng: random.Random,
) -> None:
    """44 条活动流：3 条 D1 逐字 + 41 条生成。"""
    if await _count(db, ActivityLog) > 0 or not users:
        return
    rows: list[ActivityLog] = []
    for row in C.ACTIVITY_SEED:
        target_id = row["target_id"] or None
        if row["action"] == "COMMENT_ADDED":
            target_id = file_nodes.get("交互说明.docx")
        rows.append(
            ActivityLog(
                space_id=row["space"] + 1 if row["space"] is not None else None,
                actor_id=users[row["actor"]],
                actor_name=next(
                    (item["display_name"] for item in C.NAMED_USERS if item["username"] == row["actor"]),
                    row["actor"],
                ),
                action=row["action"],
                target_type=row["target_type"],
                target_id=target_id,
                title=row["title"],
                detail=None,
                created_at=anchor - timedelta(minutes=row["minutes_ago"]),
            )
        )

    actors = ("chen", "zhou", "li", "wang", "gao", "lin")
    action_pool = (
        ("FILE_UPLOAD", "上传 2 个文件到 设计共建"),
        ("FILE_DELETE", "从 设计共建 移除了 1 个文件"),
        ("NOTE_UPDATE", "更新了笔记 深色模式设计要点"),
        ("MEMBER_ROLE_CHANGED", "把 李潇 改为 只读"),
        ("SHARE_CREATED", "创建了共享链接 首页改版 · 可下载"),
        ("COMMENT_ADDED", "评论了 首页_深色模式.png"),
    )
    for index in range(41):
        actor = actors[index % len(actors)]
        action, title = action_pool[index % len(action_pool)]
        rows.append(
            ActivityLog(
                space_id=1 if index % 2 == 0 else None,
                actor_id=users[actor],
                actor_name=next(
                    (item["display_name"] for item in C.NAMED_USERS if item["username"] == actor),
                    actor,
                ),
                action=action,
                target_type="space",
                target_id=1,
                title=title,
                detail=None,
                # 生成条目的时间必须早于 3 条逐字动态，否则 D1 的「共享动态 3 条」会被挤掉
                created_at=anchor - timedelta(hours=9 + index * 6),
            )
        )
    db.add_all(rows)
    await db.flush()


async def _seed_stats(db: AsyncSession, anchor: datetime) -> None:
    """统计口径快照（G1 KPI / 队列健康度 / 7 天柱状）。"""
    if await _count(db, StatSnapshot) > 0:
        return
    snapshot = {
        "active_users": (1286, None, "↑4.2% 较上周", "人"),
        "active_users_delta": (None, "↑4.2% 较上周", None, None),
        "files_total": (84532, None, "↑1.1% 较上周", "个"),
        "files_total_delta": (None, "↑1.1% 较上周", None, None),
        "storage_used_text": (None, "1.42 TB", None, "TB"),
        "storage_pct": (71, None, None, "%"),
        "storage_delta": (None, "↑8.6% 需扩容评估", None, None),
        "pending_reports": (17, None, "↓32% 今日已处理 214", "条"),
        "pending_delta": (None, "↓32% 今日已处理 214", None, None),
        "processed_today": (214, None, None, "条"),
        "sla_rate": (None, "96.2%", None, "%"),
        "avg_first_review_min": (24, None, None, "分钟"),
        "sla_risk_count": (3, None, None, "条"),
        "queue_depth_ip": (8, None, None, "条"),
        "queue_depth_report": (5, None, None, "条"),
        "queue_depth_machine": (3, None, None, "条"),
        "queue_depth_appeal": (1, None, None, "条"),
        "queue_sla_ip": (None, "1h 12m", None, None),
        "queue_sla_report": (None, "2h 40m", None, None),
        "queue_sla_machine": (None, "3h 05m", None, None),
        "queue_sla_appeal": (None, "5h 30m", None, None),
        "chart_7d": (None, "214,186,203,241,198,176,214", None, "条"),
        "snapshot_at": (None, "2026-10-18 17:00", None, None),
        "storage_capacity_text": (None, "2 TB", None, "TB"),
        "files_new_7d": (1204, None, "↑1.1%", "个"),
        # G2 chips 用的统计口径（真实库里只有 1 个禁用账号）
        "disabled_users": (12, None, None, "个"),
    }
    rows = [
        StatSnapshot(
            key=key,
            value_num=num,
            value_text=text_value,
            delta_text=delta,
            unit=unit,
            captured_at=anchor,
        )
        for key, (num, text_value, delta, unit) in snapshot.items()
    ]
    db.add_all(rows)
    await db.flush()


async def _seed_risk(db: AsyncSession, anchor: datetime) -> None:
    """3 条风险事件（G1 右列）。"""
    if await _count(db, RiskEvent) > 0:
        return
    rows: list[RiskEvent] = []
    for index, row in enumerate(C.RISK_EVENTS, start=1):
        rows.append(
            RiskEvent(
                id=index,
                level=row["level"],
                title=row["title"],
                detail=row["detail"],
                suggestion=row["suggestion"],
                related_url=row["related_url"],
                actor_text=row.get("actor_text", "自动标记"),
                occurred_at=_at(row["clock"]),
            )
        )
    db.add_all(rows)
    await db.flush()


async def _seed_review(
    db: AsyncSession, users: dict[str, int], anchor: datetime
) -> None:
    """17 条审核条目：8 侵权 / 5 举报 / 3 机审 / 1 申诉。"""
    if await _count(db, ReviewItem) > 0 or not users:
        return
    rows: list[ReviewItem] = []
    payload = list(C.REVIEW_VERBATIM) + list(C.REVIEW_GENERATED)
    for index, row in enumerate(payload, start=1):
        uploader = row.get("uploader")
        rows.append(
            ReviewItem(
                id=index,
                queue=row["queue"],
                file_name=row["file_name"],
                mime=row["mime"],
                size_bytes=row["size_bytes"],
                owner_label=row["owner_label"],
                uploader_id=users.get(uploader) if uploader else None,
                uploader_label=row["uploader_label"],
                signals=json.dumps(row["signals"], ensure_ascii=False),
                risk_score=row["risk_score"],
                source=row["source"],
                content_excerpt=row["excerpt"],
                wait_started_at=anchor - timedelta(minutes=row["wait_minutes"]),
                status="pending",
                reason_code=None,
                note=None,
                decided_by=None,
                decided_at=None,
                hide_media=True,
                created_at=anchor - timedelta(minutes=row["wait_minutes"] + 30),
            )
        )
    db.add_all(rows)
    await db.flush()


async def _seed_user_risk(
    db: AsyncSession, users: dict[str, int], anchor: datetime
) -> None:
    """12 行上传者 90 天历史统计。"""
    if await _count(db, UserRiskStat) > 0 or not users:
        return
    rows: list[UserRiskStat] = []
    for row in C.USER_RISK:
        user_id = users.get(row["username"])
        if not user_id:
            continue
        rows.append(
            UserRiskStat(
                user_id=user_id,
                warnings=row["warnings"],
                removed=row["removed"],
                appeal_revoke_rate=row["rate"],
                history_note=row["note"],
                updated_at=anchor,
            )
        )
    db.add_all(rows)
    await db.flush()


def _audit_drafts(anchor: datetime, rng: random.Random) -> list[auditsvc.AuditDraft]:
    """生成 1,276 条 + 8 条逐字审计草稿（时间升序）。"""
    drafts: list[auditsvc.AuditDraft] = []
    start = _at("09:00:00", day_offset=-7)
    # 生成条目必须在 8 条逐字条目（09:31 起）之前结束，保证「最新 8 条」就是逐字那 8 条
    end = _at("09:00:00")
    span_seconds = (end - start).total_seconds()

    actor_ids = {"齐活林": 10, "运营小陈": 11, "审计老周": 12, "SYSTEM": None}

    for index in range(GENERATED_AUDIT):
        ratio = index / max(1, GENERATED_AUDIT - 1)
        created = start + timedelta(seconds=span_seconds * ratio)
        action = rng.choice(C.AUDIT_GENERATED_ACTIONS)
        actor_name, actor_role = C.AUDIT_ACTORS[rng.randrange(len(C.AUDIT_ACTORS))]
        label = rng.choice(C.AUDIT_TARGET_LABELS[action])
        before_status, after_status, reason = C.AUDIT_STATUS[action]
        drafts.append(
            auditsvc.AuditDraft(
                seq=0,  # 由 build_row 之前的循环填
                actor_id=actor_ids.get(actor_name),
                actor_name=actor_name,
                actor_role=actor_role,
                action=action,
                target_type="review_item" if "CONTENT" in action or "DECISION" in action else "object",
                target_id=rng.randint(1, 320),
                target_label=label,
                status_before=before_status,
                status_after=after_status,
                reason_code=reason,
                before={"status": before_status},
                after={"status": after_status},
                created_at=created,
            )
        )

    # 逐字 8 条按时间升序追加（seq 越大时间越晚，符合 append-only 语义）
    for row in reversed(C.AUDIT_VERBATIM):
        drafts.append(
            auditsvc.AuditDraft(
                seq=0,
                actor_id=actor_ids.get(row["actor_name"]),
                actor_name=row["actor_name"],
                actor_role=row["actor_role"],
                action=row["action"],
                target_type=row["target_type"],
                target_id=row["target_id"],
                target_label=row["target_label"],
                status_before=row["status_before"],
                status_after=row["status_after"],
                reason_code=row["reason_code"],
                before=row["before"],
                after=row["after"],
                created_at=_at(row["clock"]),
            )
        )
    return drafts


async def _seed_audit(db: AsyncSession, anchor: datetime, rng: random.Random) -> None:
    """1,284 条审计日志，prev_hash → hash 串成闭合链。"""
    if await _count(db, AuditLog) > 0:
        return
    drafts = _audit_drafts(anchor, rng)
    if len(drafts) != TOTAL_AUDIT:
        raise RuntimeError(f"审计条数不是 {TOTAL_AUDIT}：{len(drafts)}")

    rows: list[AuditLog] = []
    prev_hash = _ZERO_HASH
    for seq, draft in enumerate(drafts, start=1):
        draft.seq = seq
        row = auditsvc.build_row(draft, prev_hash)
        prev_hash = row.hash
        rows.append(row)
    db.add_all(rows)
    await db.flush()


async def _seed_outbox(db: AsyncSession, anchor: datetime) -> None:
    """3 条待发通知（不发信，只落表）。"""
    if await _count(db, Outbox) > 0:
        return
    rows = [
        Outbox(
            channel="email",
            to_addr="lin@zhiyuan.dev",
            subject="新设备登录通知",
            body="你的账号在一台新设备上登录，若非本人操作请立即修改密码。",
            status="queued",
            created_at=anchor - timedelta(hours=6),
        ),
        Outbox(
            channel="email",
            to_addr="wang.yan@team.dev",
            subject="内容处理通知 · IP.3",
            body="你上传的《2026_品牌视觉提案.pdf》因涉嫌侵权被限制可见。",
            status="queued",
            created_at=anchor - timedelta(hours=4),
        ),
        Outbox(
            channel="sms",
            to_addr="138****2048",
            subject="配额提醒",
            body="你的空间已用 20.0 / 20 GB，上传已暂停。",
            status="queued",
            created_at=anchor - timedelta(hours=2),
        ),
    ]
    db.add_all(rows)
    await db.flush()


async def _seed_meta(db: AsyncSession, anchor: datetime, report: SeedReport) -> None:
    """写 app_meta（seed_version / demo_anchor）并汇总行数。"""
    meta_rows = (
        AppMeta(key="seed_version", value=SEED_VERSION, updated_at=anchor),
        AppMeta(
            key="demo_anchor",
            value=anchor.strftime("%Y-%m-%dT%H:%M:%SZ"),
            updated_at=anchor,
        ),
        AppMeta(key="seeded_at", value=anchor.strftime("%Y-%m-%d %H:%M"), updated_at=anchor),
    )
    for row in meta_rows:
        existing = await db.get(AppMeta, row.key)
        if existing is None:
            db.add(row)
        else:
            existing.value = row.value
            existing.updated_at = row.updated_at
    await db.flush()


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------


async def _assert_integrity(db: AsyncSession) -> list[str]:
    """B02 验收 3/4/5 的自检；任何一条不成立直接抛错，避免带病启动。"""
    checks: list[str] = []

    async def scalar(sql: str, **params: Any) -> int:
        result = await db.execute(text(sql), params)
        return int(result.scalar() or 0)

    counts = {
        "user": await _count(db, User),
        "space": await _count(db, Space),
        "file_node": await _count(db, FileNode),
        "note": await _count(db, Note),
        "review_item": await _count(db, ReviewItem),
        "audit_log": await _count(db, AuditLog),
        "share_link": await _count(db, ShareLink),
        "stat_snapshot": await _count(db, StatSnapshot),
    }
    expected = {
        "user": TOTAL_USERS,
        "space": 4,
        "file_node": TOTAL_FILE_NODES,
        "note": TOTAL_NOTES,
        "review_item": TOTAL_REVIEWS,
        "audit_log": TOTAL_AUDIT,
        "share_link": TOTAL_SHARE_LINKS,
    }
    for key, want in expected.items():
        if counts[key] != want:
            raise RuntimeError(f"种子行数校验失败：{key}={counts[key]}，期望 {want}")
        checks.append(f"{key}={counts[key]}")
    if counts["stat_snapshot"] < 24:
        raise RuntimeError(f"stat_snapshot 不足 24 行：{counts['stat_snapshot']}")
    checks.append(f"stat_snapshot={counts['stat_snapshot']}")

    live_bytes = await scalar(
        "SELECT COALESCE(SUM(size), 0) FROM file_node "
        "WHERE owner_type='user' AND owner_id=:oid AND deleted_at IS NULL AND is_dir=0",
        oid=LIN_ID,
    )
    if live_bytes != TARGET_LIVE_BYTES:
        raise RuntimeError(f"容量校准失败：未删文件合计 {live_bytes} != {TARGET_LIVE_BYTES}")
    checks.append(f"live_bytes={live_bytes}")

    trash_bytes = await scalar(
        "SELECT COALESCE(SUM(size), 0) FROM file_node "
        "WHERE owner_type='user' AND owner_id=:oid AND deleted_at IS NOT NULL AND is_dir=0",
        oid=LIN_ID,
    )
    if trash_bytes != TARGET_TRASH_BYTES:
        raise RuntimeError(f"回收站校准失败：{trash_bytes} != {TARGET_TRASH_BYTES}")
    checks.append(f"trash_bytes={trash_bytes}")

    live_nodes = await scalar(
        "SELECT COUNT(*) FROM file_node WHERE deleted_at IS NULL"
    )
    trash_nodes = await scalar("SELECT COUNT(*) FROM file_node WHERE deleted_at IS NOT NULL")
    if (live_nodes, trash_nodes) != (LIVE_FILE_NODES, TRASH_FILE_NODES):
        raise RuntimeError(f"节点分组失败：{live_nodes} 未删 / {trash_nodes} 回收站")
    checks.append(f"nodes={live_nodes}+{trash_nodes}")

    q4_id = await scalar(
        "SELECT id FROM file_node WHERE name='2026-Q4' AND is_dir=1 "
        "AND owner_type='user' AND owner_id=:oid LIMIT 1",
        oid=LIN_ID,
    )
    if not q4_id:
        raise RuntimeError("目录树校验失败：找不到 2026-Q4")
    q4_dirs = await scalar(
        "SELECT COUNT(*) FROM file_node WHERE parent_id=:pid AND is_dir=1 AND deleted_at IS NULL",
        pid=q4_id,
    )
    q4_files = await scalar(
        "SELECT COUNT(*) FROM file_node WHERE parent_id=:pid AND is_dir=0 AND deleted_at IS NULL",
        pid=q4_id,
    )
    if (q4_dirs, q4_files) != (2, 6):
        raise RuntimeError(f"2026-Q4 直属子节点不是 2+6：{q4_dirs}+{q4_files}")
    checks.append(f"2026-Q4={q4_dirs}dir+{q4_files}file")

    for name, want in (("首页改版", 32), ("组件库", 56)):
        parent = await scalar(
            "SELECT id FROM file_node WHERE name=:n AND is_dir=1 "
            "AND owner_type='user' AND owner_id=:oid LIMIT 1",
            n=name,
            oid=LIN_ID,
        )
        got = await scalar(
            "SELECT COUNT(*) FROM file_node WHERE parent_id=:pid AND deleted_at IS NULL",
            pid=parent,
        )
        if got != want:
            raise RuntimeError(f"{name} 子节点数 {got} != {want}")
        checks.append(f"{name}={got}")

    # ---- 共享空间节点（v2 新增）----
    space_nodes = await scalar(
        "SELECT COUNT(*) FROM file_node WHERE owner_type='space' AND owner_id=1"
    )
    if space_nodes != SPACE_FILE_NODES:
        raise RuntimeError(f"设计共建节点数 {space_nodes} != {SPACE_FILE_NODES}")
    space_bytes = await scalar(
        "SELECT COALESCE(SUM(size),0) FROM file_node WHERE owner_type='space' "
        "AND owner_id=1 AND is_dir=0 AND deleted_at IS NULL"
    )
    if space_bytes != SPACE_TARGET_BYTES:
        raise RuntimeError(f"空间节点体积 {space_bytes} != {SPACE_TARGET_BYTES}")
    space_q4 = await scalar(
        "SELECT id FROM file_node WHERE name='2026-Q4' AND is_dir=1 "
        "AND owner_type='space' AND owner_id=1 LIMIT 1"
    )
    if not space_q4:
        raise RuntimeError("目录树校验失败：设计共建下找不到 2026-Q4")
    space_q4_dirs = await scalar(
        "SELECT COUNT(*) FROM file_node WHERE parent_id=:pid AND is_dir=1", pid=space_q4
    )
    space_q4_files = await scalar(
        "SELECT COUNT(*) FROM file_node WHERE parent_id=:pid AND is_dir=0", pid=space_q4
    )
    if (space_q4_dirs, space_q4_files) != (2, 6):
        raise RuntimeError(
            f"空间 2026-Q4 直属子节点不是 2+6：{space_q4_dirs}+{space_q4_files}"
        )
    checks.append(
        f"space_nodes={space_nodes}/{space_bytes}B · space-Q4={space_q4_dirs}dir+{space_q4_files}file"
    )

    broken = await scalar(
        "SELECT COUNT(*) FROM audit_log a JOIN audit_log b "
        "ON b.seq = a.seq + 1 WHERE a.hash <> b.prev_hash"
    )
    if broken:
        raise RuntimeError(f"哈希链断裂：{broken} 处")
    first_prev = await db.execute(text("SELECT prev_hash FROM audit_log WHERE seq = 1"))
    first_value = first_prev.scalar()
    if first_value != _ZERO_HASH:
        raise RuntimeError("哈希链首行 prev_hash 不是全 0")
    chain = await auditsvc.verify_chain(db)
    if not chain.ok:
        raise RuntimeError(f"哈希链重算失败：seq={chain.broken_seq}")
    checks.append(f"chain={chain.count}条完整")

    # 配额账本口径：used_bytes 含回收站；展示口径（used - trash）= 12.4 GB / 62%
    quota_row = await db.execute(
        select(QuotaUsage).where(
            QuotaUsage.owner_type == "user", QuotaUsage.owner_id == LIN_ID
        )
    )
    quota_entity = quota_row.scalar_one_or_none()
    if quota_entity is None:
        raise RuntimeError("配额账本校验失败：找不到林知远的 quota_usage")
    view = quotasvc.view_of(quota_entity)
    if quota_entity.used_bytes != TARGET_LIVE_BYTES + TARGET_TRASH_BYTES:
        raise RuntimeError(
            f"配额总量不是 12.4GB+1.8GB：{quota_entity.used_bytes}"
        )
    if view.used != TARGET_LIVE_BYTES or view.percent != 62:
        raise RuntimeError(f"展示口径不对：used={view.used} pct={view.percent}")
    checks.append(
        f"quota=occupied {quota_entity.used_bytes} / display {view.used_text} · {view.percent}%"
    )
    return checks


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


async def ensure_seed(db: AsyncSession) -> SeedReport:
    """幂等注入演示数据；返回执行报告（已存在则 skipped=True）。

    即使 seed 版本一致（v2 已跑过的库），也会做一次**缩略图补齐**：
    扫 `is_dir=0 AND mime LIKE 'image/%' AND thumb_key IS NULL` 的节点补生成，
    不重建、不覆盖任何既有数据。
    """
    report = SeedReport()
    meta = await db.get(AppMeta, "seed_version")
    if meta is not None and meta.value == SEED_VERSION:
        report.skipped = True
        made = await _seed_thumbnails(db)
        report.thumbnails = made
        if made:
            await db.commit()
        return report

    rng = random.Random(20261018)
    anchor = app_time()

    users = await _seed_users(db, rng, anchor)
    if not users:
        # 表里已有用户但 meta 缺失：以现有数据为准，只补 meta，不覆盖
        existing = await db.execute(select(User.username, User.id))
        users = {username: user_id for username, user_id in existing.all()}

    await _seed_admins(db, users, anchor)
    await _seed_login_logs(db, users, rng, anchor)
    spaces = await _seed_spaces(db, users, anchor)
    await _seed_members(db, users, anchor)
    await _seed_permissions(db, anchor)
    await _seed_notes(db, users, rng, anchor)
    await _seed_todos(db, users, anchor)
    await _seed_files(db, users, rng, anchor)
    report.thumbnails = await _seed_thumbnails(db)

    file_rows = await db.execute(select(FileNode.name, FileNode.id))
    file_nodes = {name: node_id for name, node_id in file_rows.all()}

    await _seed_quota(db, users, spaces, anchor, rng)
    await _seed_shares(db, users, spaces, anchor)
    await _seed_activity(db, users, file_nodes, anchor, rng)
    await _seed_stats(db, anchor)
    await _seed_risk(db, anchor)
    await _seed_review(db, users, anchor)
    await _seed_user_risk(db, users, anchor)
    await _seed_audit(db, anchor, rng)
    await _seed_outbox(db, anchor)
    await _seed_meta(db, anchor, report)

    await db.commit()

    report.checks = await _assert_integrity(db)
    await db.commit()

    report.counts = {
        "user": await _count(db, User),
        "space": await _count(db, Space),
        "file_node": await _count(db, FileNode),
        "note": await _count(db, Note),
        "review_item": await _count(db, ReviewItem),
        "audit_log": await _count(db, AuditLog),
        "share_link": await _count(db, ShareLink),
        "stat_snapshot": await _count(db, StatSnapshot),
        "todo": await _count(db, Todo),
        "activity_log": await _count(db, ActivityLog),
        "outbox": await _count(db, Outbox),
    }
    return report


async def reset_seed_version(db: AsyncSession) -> None:
    """重置 seed 版本号（仅供本地调试脚本使用）。"""
    meta = await db.get(AppMeta, "seed_version")
    if meta is not None:
        meta.value = ""
        await db.commit()


__all__ = [
    "SEED_VERSION",
    "SeedReport",
    "ensure_seed",
    "reset_seed_version",
    "TARGET_LIVE_BYTES",
    "TARGET_TRASH_BYTES",
    "TOTAL_FILE_NODES",
    "TOTAL_USERS",
    "TOTAL_NOTES",
    "TOTAL_REVIEWS",
    "TOTAL_AUDIT",
    "UserSession",
]
