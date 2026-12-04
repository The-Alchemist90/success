import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.social import PublicUser, Strict, clean_line, clean_multiline

JoinPolicy = Literal["open", "approval"]
Role = Literal["member", "moderator", "admin"]


def _name(v: str | None) -> str | None:
    v = clean_line(v)
    if not v or len(v) < 3:
        raise ValueError("The name must have at least 3 characters")
    return v


# ------------------------------------------------------------------- input
class CommunityCreate(Strict):
    name: str = Field(min_length=3, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    course_ids: list[uuid.UUID] = Field(min_length=1, max_length=5)
    join_policy: JoinPolicy = "open"
    is_inter_campus: bool = False
    campus: str | None = Field(default=None, max_length=100)
    sessions_per_week: int | None = Field(default=None, ge=0, le=14)
    tutor_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def _n(cls, v):
        return _name(v)

    @field_validator("description")
    @classmethod
    def _d(cls, v):
        return clean_multiline(v)

    @field_validator("campus")
    @classmethod
    def _c(cls, v):
        return clean_line(v)

    @field_validator("course_ids")
    @classmethod
    def _unique(cls, v):
        if len(set(v)) != len(v):
            raise ValueError("Each course can only be listed once")
        return v


class CommunityUpdate(Strict):
    """Only the fields you send are changed. Send tutor_id: null to remove the tutor."""

    name: str | None = Field(default=None, min_length=3, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    course_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=5)
    join_policy: JoinPolicy | None = None
    is_inter_campus: bool | None = None
    campus: str | None = Field(default=None, max_length=100)
    sessions_per_week: int | None = Field(default=None, ge=0, le=14)
    tutor_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def _n(cls, v):
        return _name(v) if v is not None else v

    @field_validator("description")
    @classmethod
    def _d(cls, v):
        return clean_multiline(v)

    @field_validator("campus")
    @classmethod
    def _c(cls, v):
        return clean_line(v)

    @field_validator("course_ids")
    @classmethod
    def _unique(cls, v):
        if v is not None and len(set(v)) != len(v):
            raise ValueError("Each course can only be listed once")
        return v


class RoleIn(Strict):
    role: Role


# ------------------------------------------------------------------ output
class CourseRef(BaseModel):
    id: uuid.UUID
    code: str | None
    title: dict[str, str]

class CommunityMessageIn(Strict):
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def _content(cls, v):
        v = clean_multiline(v)
        if not v:
            raise ValueError("The message is empty")
        if len(v) > 2000:
            raise ValueError("A message can have at most 2000 characters")
        return v


class CommunityMessageOut(BaseModel):
    id: uuid.UUID
    sender: PublicUser
    mine: bool
    content: str | None
    sent_at: datetime
    is_pinned: bool


class CommunityMessagePage(BaseModel):
    items: list[CommunityMessageOut]  # oldest first
    next_cursor: str | None  # to load OLDER messages
    latest_cursor: str | None  # to ask only for NEWER messages


class SummaryOut(BaseModel):
    unread_messages: int
    pending_requests: int  # waiting for me in the circles I manage    


class CommunityCard(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    campus: str | None
    is_inter_campus: bool
    join_policy: JoinPolicy
    sessions_per_week: int | None
    created_at: datetime
    members_count: int
    tutor: PublicUser | None
    courses: list[CourseRef]
    my_status: Literal["none", "pending", "active"]
    my_role: Role | None  # only for active members
    can_join: bool
    join_blocked: Literal["not_enrolled"] | None
    unread_messages: int = 0


class CommunityDetail(CommunityCard):
    pending_count: int = 0  # only filled for managers
    created_by: PublicUser | None = None
    pinned_messages: list[CommunityMessageOut] = []


class MemberOut(BaseModel):
    user: PublicUser
    role: Role
    status: Literal["pending", "active"]
    joined_at: datetime
    is_tutor: bool