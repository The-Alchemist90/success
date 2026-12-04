import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FileOpen(Base):
    """A file the student opened or downloaded, remembered with a snapshot (name, address, folder)."""

    __tablename__ = "file_opens"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    file_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(20))
    ref_id: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(600))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    context: Mapped[str | None] = mapped_column(String(200))
    first_opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    open_count: Mapped[int] = mapped_column(Integer, server_default=text("1"))