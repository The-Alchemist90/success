import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from app.services.media_service import avatar_url

POST_MAX = 2000
COMMENT_MAX = 1000

Category = Literal["general", "announcement", "question", "summary"]
REPORT_REASONS = ("spam", "harassment", "inappropriate", "cheating", "other")

_BAD_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_multiline(value: str | None) -> str | None:
    """Keeps line breaks, removes control characters and extra blank lines."""
    if value is None:
        return None
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = _BAD_CHARS.sub("", value)
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    return value or None


def clean_line(value: str | None) -> str | None:
    if value is None:
        return None
    value = re.sub(r"\s+", " ", _BAD_CHARS.sub("", value)).strip()
    return value or None


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------- input
class AttachmentIn(Strict):
    kind: Literal["image", "video"]
    public_id: str = Field(min_length=10, max_length=200)
    version: int = Field(gt=0)
    signature: str = Field(min_length=10, max_length=200)
    size_bytes: int | None = Field(default=None, gt=0, le=500 * 1024 * 1024)
    file_name: str | None = Field(default=None, max_length=255)

    @field_validator("file_name")
    @classmethod
    def _name(cls, v):
        return clean_line(v)


class PostCreate(Strict):
    content: str | None = Field(default=None, max_length=5000)
    category: Category = "general"
    subject: str | None = Field(default=None, max_length=120)
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=4)

    @field_validator("content")
    @classmethod
    def _content(cls, v):
        v = clean_multiline(v)
        if v is not None and len(v) > POST_MAX:
            raise ValueError(f"A post can have at most {POST_MAX} characters")
        return v

    @field_validator("subject")
    @classmethod
    def _subject(cls, v):
        v = clean_line(v)
        if v is not None and len(v) > 60:
            raise ValueError("The subject can have at most 60 characters")
        return v

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.content and not self.attachments:
            raise ValueError("A post needs some text or a file")
        return self


class CommentCreate(Strict):
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def _content(cls, v):
        v = clean_multiline(v)
        if not v:
            raise ValueError("The comment is empty")
        if len(v) > COMMENT_MAX:
            raise ValueError(f"A comment can have at most {COMMENT_MAX} characters")
        return v


class MediaSignatureIn(Strict):
    kind: Literal["image", "video"]


class ReportIn(Strict):
    target_type: Literal["post", "comment", "user"]
    target_id: uuid.UUID
    reason: Literal["spam", "harassment", "inappropriate", "cheating", "other"]
    details: str | None = Field(default=None, max_length=500)

    @field_validator("details")
    @classmethod
    def _details(cls, v):
        return clean_multiline(v)


# ------------------------------------------------------------------ output
class PublicUser(BaseModel):
    """What OTHER students may see. Never email, phone, birth date or matricule."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    first_name: str
    last_name: str
    university: str | None = None
    faculty: str | None = None
    specialty: str | None = None
    academic_level: int | None = None
    profile_pic_cloudinary_id: str | None = Field(default=None, exclude=True)
    role: str = Field(default="student", exclude=True)

    @computed_field
    @property
    def profile_pic_url(self) -> str | None:
        return avatar_url(self.profile_pic_cloudinary_id)

    @computed_field
    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class AttachmentOut(BaseModel):
    id: uuid.UUID
    kind: str
    url: str | None
    poster_url: str | None
    file_name: str | None
    size_bytes: int | None


class PostOut(BaseModel):
    id: uuid.UUID
    author: PublicUser
    content: str | None
    subject: str | None
    category: str
    created_at: datetime
    attachments: list[AttachmentOut]
    likes_count: int
    comments_count: int
    liked_by_me: bool
    can_delete: bool


class FeedOut(BaseModel):
    items: list[PostOut]
    next_cursor: str | None


class CommentOut(BaseModel):
    id: uuid.UUID
    post_id: uuid.UUID
    author: PublicUser
    content: str
    created_at: datetime
    likes_count: int
    liked_by_me: bool
    can_delete: bool


class CommentPage(BaseModel):
    items: list[CommentOut]
    next_cursor: str | None


class LikeOut(BaseModel):
    liked: bool
    likes_count: int


class CampusOut(BaseModel):
    university: str
    students: int


class MediaSignatureOut(BaseModel):
    upload_url: str
    fields: dict[str, str]