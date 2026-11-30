import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.social import PublicUser, clean_multiline

MESSAGE_MAX = 2000


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------- input
class UserIdIn(Strict):
    user_id: uuid.UUID


class MessageIn(Strict):
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def _content(cls, v):
        v = clean_multiline(v)
        if not v:
            raise ValueError("The message is empty")
        if len(v) > MESSAGE_MAX:
            raise ValueError(f"A message can have at most {MESSAGE_MAX} characters")
        return v


# ------------------------------------------------------------------ output
Relation = Literal["none", "friend", "request_sent", "request_received"]


class PersonOut(BaseModel):
    user: PublicUser
    relation: Relation
    request_id: uuid.UUID | None = None


class FriendOut(BaseModel):
    user: PublicUser
    friends_since: datetime


class RequestOut(BaseModel):
    id: uuid.UUID
    user: PublicUser
    direction: Literal["incoming", "outgoing"]
    created_at: datetime


class RequestResult(BaseModel):
    status: Literal["pending", "friends"]
    request: RequestOut | None = None


class BlockedOut(BaseModel):
    user: PublicUser
    blocked_at: datetime


class MessageOut(BaseModel):
    id: uuid.UUID
    mine: bool
    content: str | None
    sent_at: datetime
    read_at: datetime | None


class MessagePage(BaseModel):
    items: list[MessageOut]  # oldest first
    next_cursor: str | None  # to load OLDER messages
    latest_cursor: str | None  # to ask only for NEWER messages


class LastMessage(BaseModel):
    content: str | None
    sent_at: datetime
    mine: bool


class ConversationOut(BaseModel):
    user: PublicUser
    last_message: LastMessage
    unread: int


class SummaryOut(BaseModel):
    friends: int
    incoming_requests: int
    unread_messages: int

class SeenOut(BaseModel):
    seen_until: datetime | None  # the newest of MY messages that the other person has opened