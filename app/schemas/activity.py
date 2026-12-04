import uuid
from datetime import datetime

from pydantic import BaseModel

from app.schemas.social import PublicUser


class NotificationOut(BaseModel):
    id: uuid.UUID
    type: str
    created_at: datetime
    is_read: bool
    post_id: uuid.UUID | None
    mentorship_id: uuid.UUID | None = None
    community_id: uuid.UUID | None = None
    event: str | None = None
    category: str | None
    snippet: str | None
    actor: PublicUser | None


class NotificationList(BaseModel):
    items: list[NotificationOut]
    unread_count: int
    total: int = 0


class MyStats(BaseModel):
    posts: int
    helpful: int
    answers: int