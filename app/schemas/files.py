import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.resource import safe_url
from app.schemas.social import Strict, clean_line

Source = Literal["resource", "project", "post", "other"]


class FileContext(BaseModel):
    type: Literal["circle", "course"]
    id: uuid.UUID
    name: str


class FileItem(BaseModel):
    key: str
    source: Source
    ref_id: str | None
    title: str
    name: str | None
    size_bytes: int | None
    kind: str | None
    is_official: bool = False
    created_at: datetime  # for the history: when it was last opened
    context: FileContext | None = None
    context_label: str | None = None  # the folder name remembered by the history
    link: str | None = None
    url: str | None = None
    saved_by_me: bool = False
    open_count: int | None = None


class OpenIn(Strict):
    source: Source
    ref_id: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    url: str = Field(min_length=8, max_length=600)
    size_bytes: int | None = Field(default=None, gt=0)
    context: str | None = Field(default=None, max_length=200)

    @field_validator("name", "context")
    @classmethod
    def _clean(cls, v):
        return clean_line(v) if v is not None else v

    @field_validator("url")
    @classmethod
    def _url(cls, v):
        return safe_url(v)