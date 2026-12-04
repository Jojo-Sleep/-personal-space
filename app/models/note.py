"""内容域模型：Notebook / Note / Tag / NoteTag。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin, TimestampMixin

DEFAULT_NOTE_TITLE = "无标题笔记"


class Notebook(Base, CreatedMixin):
    """笔记分类（工作 / 读书 / 生活 / 灵感）。"""

    __tablename__ = "notebook"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Note(Base, TimestampMixin):
    """笔记主体：Markdown 源，HTML 由服务层渲染，不落库。"""

    __tablename__ = "note"
    __table_args__ = (
        Index("ix_note_user_deleted_updated", "user_id", "deleted_at", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    notebook_id: Mapped[int | None] = mapped_column(
        ForeignKey("notebook.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False, default=DEFAULT_NOTE_TITLE)
    content_md: Mapped[str] = mapped_column(Text, nullable=False, default="")
    excerpt: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def is_deleted(self) -> bool:
        """是否在回收站。"""
        return self.deleted_at is not None

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Note {self.id} {self.title[:16]!r}>"


class Tag(Base, CreatedMixin):
    """标签（每用户独立命名空间）。"""

    __tablename__ = "tag"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_tag_user_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(32), nullable=False)


class NoteTag(Base):
    """笔记-标签多对多（复合主键）。"""

    __tablename__ = "note_tag"

    note_id: Mapped[int] = mapped_column(
        ForeignKey("note.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True
    )


class Todo(Base, CreatedMixin):
    """首页今日待办。"""

    __tablename__ = "todo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    due_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 日常任务：每日 00:00 刷新后保留；普通任务刷新后清空
    routine: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # 待办归属的本地日期（YYYY-MM-DD，UTC+8），用于判断是否跨天
    day: Mapped[str] = mapped_column(String(10), nullable=False, default="")


__all__ = ["Notebook", "Note", "Tag", "NoteTag", "Todo", "DEFAULT_NOTE_TITLE"]
