import uuid
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.community import CourseRef
from app.schemas.social import PublicUser, Strict, clean_line
from app.services.media_service import MAX_PROJECT_FILE_BYTES

MAX_RESOURCE_BYTES = MAX_PROJECT_FILE_BYTES  # 10 MB
RESOURCE_EXTENSIONS = {
    "pdf", "doc", "docx", "txt", "md", "sql", "zip", "csv", "xls", "xlsx", "ppt", "pptx",
    "py", "js", "java", "c", "cpp", "json", "png", "jpg", "jpeg", "webp",
}
Kind = Literal["summary", "script", "past_exam", "official", "link"]


def extension_of(file_name: str) -> str:
    return file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""


def clean_file_name(value: str) -> str:
    name = clean_line(value.replace("\\", "/").split("/")[-1]) or ""
    if extension_of(name) not in RESOURCE_EXTENSIONS:
        raise ValueError("This file type is not allowed")
    return name


def safe_url(value: str | None) -> str | None:
    """Only http(s) addresses, no credentials."""
    if value is None:
        return None
    value = value.strip()
    if not value or any(ch.isspace() for ch in value):
        raise ValueError("Invalid link")
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or "." not in parsed.hostname:
        raise ValueError("Invalid link")
    if parsed.username or parsed.password:
        raise ValueError("Invalid link")
    return parsed.geturl()


def _title(v: str | None) -> str | None:
    if v is None:
        return v
    v = clean_line(v)
    if not v or len(v) < 3:
        raise ValueError("The title must have at least 3 characters")
    return v


# ------------------------------------------------------------------- input
class SignatureIn(Strict):
    file_name: str = Field(min_length=1, max_length=255)

    @field_validator("file_name")
    @classmethod
    def _name(cls, v):
        return clean_file_name(v)


class ResourceFileIn(Strict):
    """A file the browser already sent to Cloudinary."""

    public_id: str = Field(min_length=10, max_length=255)
    version: int = Field(gt=0)
    signature: str = Field(min_length=10, max_length=200)
    file_name: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=MAX_RESOURCE_BYTES)

    @field_validator("file_name")
    @classmethod
    def _name(cls, v):
        return clean_file_name(v)


class ResourceCreate(Strict):
    title: str = Field(min_length=3, max_length=200)
    kind: Kind
    course_id: uuid.UUID | None = None
    file: ResourceFileIn | None = None
    url: str | None = Field(default=None, max_length=500)

    @field_validator("title")
    @classmethod
    def _t(cls, v):
        return _title(v)

    @field_validator("url")
    @classmethod
    def _u(cls, v):
        return safe_url(v)

    @model_validator(mode="after")
    def _one_of(self):
        if self.kind == "link":
            if not self.url or self.file:
                raise ValueError("A link needs a web address and no file")
        elif not self.file or self.url:
            raise ValueError("Attach a file")
        return self


class ResourceUpdate(Strict):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    kind: Kind | None = None
    course_id: uuid.UUID | None = None
    is_official: bool | None = None

    @field_validator("title")
    @classmethod
    def _t(cls, v):
        return _title(v)


# ------------------------------------------------------------------ output
class ResourceFileOut(BaseModel):
    name: str | None
    size_bytes: int | None
    url: str | None

class CircleRefOut(BaseModel):
    id: uuid.UUID
    name: str

class ResourceOut(BaseModel):
    id: uuid.UUID
    title: str
    kind: Kind
    is_official: bool
    created_at: datetime
    file: ResourceFileOut | None
    link: str | None
    course: CourseRef | None
    uploaded_by: PublicUser | None
    saved_by_me: bool
    saves_count: int
    can_edit: bool
    can_delete: bool
    can_mark_official: bool
    circle: CircleRefOut | None = None  # filled in the library, where resources come from many circles


class SaveOut(BaseModel):
    saved: bool
    saves_count: int