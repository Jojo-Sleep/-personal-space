"""存储服务：StorageService 协议 + 本地磁盘实现 + 缩略图 + 元数据占位内容。

服务层只依赖 `StorageService` 协议，替换 S3 只需新增一个实现类；
`file_node` 只存 `storage_key`，从不存绝对路径。
"""

from __future__ import annotations

import hashlib
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol, runtime_checkable

from fastapi import UploadFile

from app.config import settings

CHUNK_SIZE = 256 * 1024  # 256KB


@runtime_checkable
class StorageService(Protocol):
    """对象存储抽象（本地磁盘 / S3 / MinIO 均可实现）。"""

    def save(self, data: bytes, key: str) -> int:
        """写入对象，返回字节数。"""

    def open_stream(self, key: str) -> Iterator[bytes]:
        """按块读取对象。"""

    def size_of(self, key: str) -> int:
        """对象字节数。"""

    def open_range(self, key: str, start: int, end: int) -> Iterator[bytes]:
        """按块读取 `[start, end]`（闭区间），供 HTTP Range 分段使用。"""

    def size_of(self, key: str) -> int:
        """对象字节数。"""

    def delete(self, key: str) -> None:
        """删除对象（不存在时静默）。"""

    def exists(self, key: str) -> bool:
        """对象是否存在。"""

    def sha256(self, key: str) -> str:
        """对象内容的 SHA-256。"""


class LocalDiskStorage:
    """本地目录实现：`data/files/{key}`。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or settings.STORAGE_DIR)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_of(self, key: str) -> Path:
        """key → 绝对路径（防目录穿越）。"""
        safe = Path(str(key).replace("\\", "/")).as_posix().lstrip("/")
        target = (self.root / safe).resolve()
        root = self.root.resolve()
        if root not in target.parents and target != root:
            raise ValueError("非法的存储键")
        return target

    def save(self, data: bytes, key: str) -> int:
        """原子写入（先写 .part 再替换）。"""
        target = self.path_of(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(target.suffix + ".part")
        with open(temp, "wb") as handle:
            handle.write(data)
        shutil.move(str(temp), str(target))
        return len(data)

    def open_stream(self, key: str) -> Iterator[bytes]:
        """按块读取。"""
        target = self.path_of(key)
        with open(target, "rb") as handle:
            while True:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk

    def size_of(self, key: str) -> int:
        """对象字节数。"""
        return self.path_of(key).stat().st_size

    def open_range(self, key: str, start: int, end: int) -> Iterator[bytes]:
        """按块读取 `[start, end]`（闭区间）。"""
        target = self.path_of(key)
        remaining = end - start + 1
        with open(target, "rb") as handle:
            handle.seek(start)
            while remaining > 0:
                chunk = handle.read(min(CHUNK_SIZE, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    def delete(self, key: str) -> None:
        """删除文件与空目录。"""
        target = self.path_of(key)
        if target.exists():
            target.unlink()
        parent = target.parent
        root = self.root.resolve()
        if parent != root and parent.exists() and not any(parent.iterdir()):
            parent.rmdir()

    def exists(self, key: str) -> bool:
        """存在性判断。"""
        try:
            return self.path_of(key).is_file()
        except ValueError:
            return False

    def sha256(self, key: str) -> str:
        """流式计算 SHA-256。"""
        digest = hashlib.sha256()
        for chunk in self.open_stream(key):
            digest.update(chunk)
        return digest.hexdigest()

    def make_thumbnail(self, src_key: str, dst_key: str, max_height: int = 160) -> tuple[int, int]:
        """用 Pillow 生成等比缩略图，返回 (宽, 高)；失败返回 (0, 0)。"""
        try:
            from PIL import Image  # 延迟导入，缺依赖时降级

            source = self.path_of(src_key)
            if not source.is_file():
                return (0, 0)
            target = self.path_of(dst_key)
            target.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(source) as image:
                image = image.convert("RGB")
                width, height = image.size
                if height > max_height:
                    ratio = max_height / float(height)
                    image = image.resize((max(1, int(width * ratio)), max_height))
                image.save(target, format="PNG")
                return image.size
        except Exception:  # noqa: BLE001 - 缩略图失败不影响主流程
            return (0, 0)


_storage: LocalDiskStorage | None = None


def get_storage() -> LocalDiskStorage:
    """进程内单例（首次调用时建目录）。"""
    global _storage
    if _storage is None:
        _storage = LocalDiskStorage()
    return _storage


def new_key(owner_type: str, owner_id: int, filename: str) -> str:
    """生成 `{owner}/{id}/{uuid}{ext}` 形式的对象键。"""
    suffix = ""
    if "." in filename:
        suffix = "." + filename.rsplit(".", 1)[-1].lower()[:12]
    prefix = "u" if owner_type == "user" else "s"
    return f"{prefix}{owner_id}/{uuid.uuid4().hex}{suffix}"


def placeholder_bytes(name: str, size: int, mime: str) -> bytes:
    """元数据文件的占位内容（演示版不存真实 GB 级字节）。"""
    text = (
        "演示文件（占位内容）\n"
        f"文件名：{name}\n"
        f"声明大小：{size} 字节\n"
        f"类型：{mime}\n"
        "说明：下载时按元数据返回本占位内容，未存储真实数据。\n"
    )
    return text.encode("utf-8")


async def save_upload(
    upload: UploadFile, key: str, limit: int | None = None
) -> tuple[int, str]:
    """把上传流直接写入存储，边写边算 SHA-256（内存占用与文件大小无关）。

    `limit` 为 `None` = 不限单文件大小（仍受空间配额约束）。超限或写入失败时
    会清掉 `.part` 半成品，不留垃圾文件。
    """
    from app.errors import AppError

    store = get_storage()
    target = store.path_of(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".part")
    digest = hashlib.sha256()
    total = 0
    try:
        with open(temp, "wb") as handle:
            while True:
                chunk = await upload.read(CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if limit is not None and total > limit:
                    raise AppError(
                        "FILE_TOO_LARGE",
                        f"单文件上限 {settings.UPLOAD_MAX_MB}MB",
                        413,
                    )
                digest.update(chunk)
                handle.write(chunk)
        shutil.move(str(temp), str(target))
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return total, digest.hexdigest()


__all__ = [
    "StorageService",
    "LocalDiskStorage",
    "get_storage",
    "new_key",
    "placeholder_bytes",
    "save_upload",
    "CHUNK_SIZE",
]
