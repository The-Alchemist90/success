import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, func, text
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

NotificationType = ENUM(
    "friend_request", "friend_accepted", "mentorship_request", "mentorship_accepted", "mentorship_rejected",
    "assignment", "project_reviewed", "quiz_result", "deadline", "message", "community_invite",
    "community_join_request", "points", "system", "post_comment", "post_like",
    name="notification_type",
    create_type=False,
)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(NotificationType)
    data: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    is_read: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))