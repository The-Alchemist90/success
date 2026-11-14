import re
import uuid
from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

LANGUAGES = {"fr", "en"}
_CONTROL = re.compile(r"[\x00]")  # PostgreSQL JSONB refuses the NUL character


# ---------------------------------------------------------------- bilingual text
def _i18n_text(max_len: int, required: bool):
    """{"fr": "...", "en": "..."}: only fr and en allowed, trimmed, empty languages dropped."""

    def check(value: dict[str, str]) -> dict[str, str]:
        unknown = set(value) - LANGUAGES
        if unknown:
            raise ValueError(f"Unsupported language(s): {sorted(unknown)}. Use 'fr' and/or 'en'.")
        cleaned: dict[str, str] = {}
        for lang, text in value.items():
            text = _CONTROL.sub("", text).strip()
            if len(text) > max_len:
                raise ValueError(f"The '{lang}' text is too long (maximum {max_len} characters)")
            if text:
                cleaned[lang] = text
        if required and not cleaned:
            raise ValueError("Give the text in at least one language (fr or en)")
        return cleaned

    return check


def _objectives(value: dict[str, list[str]]) -> dict[str, list[str]]:
    unknown = set(value) - LANGUAGES
    if unknown:
        raise ValueError(f"Unsupported language(s): {sorted(unknown)}. Use 'fr' and/or 'en'.")
    cleaned: dict[str, list[str]] = {}
    for lang, items in value.items():
        lines = [_CONTROL.sub("", item).strip() for item in items]
        lines = [line for line in lines if line]
        if len(lines) > 10:
            raise ValueError("At most 10 objectives per language")
        if any(len(line) > 200 for line in lines):
            raise ValueError("An objective is too long (maximum 200 characters)")
        if lines:
            cleaned[lang] = lines
    return cleaned


Title = Annotated[dict[str, str], AfterValidator(_i18n_text(200, True))]
ShortText = Annotated[dict[str, str], AfterValidator(_i18n_text(2000, False))]
LessonText = Annotated[dict[str, str], AfterValidator(_i18n_text(100_000, False))]
Objectives = Annotated[dict[str, list[str]], AfterValidator(_objectives)]

CourseCode = Annotated[str, Field(min_length=2, max_length=20, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.\-]*$")]
MediaId = Annotated[str, Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9_\-./]+$")]
Teachers = Annotated[list[Annotated[str, Field(min_length=1, max_length=100)]], Field(max_length=10)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ------------------------------------------------------------------------ input
class CourseCreate(StrictModel):
    code: CourseCode
    title: Title
    description: ShortText | None = None
    category: str | None = Field(default=None, max_length=100)
    department: str | None = Field(default=None, max_length=100)
    level: int = Field(ge=1, le=8)
    semester: int | None = Field(default=None, ge=1, le=10)
    credits: int | None = Field(default=None, ge=0, le=60)
    hours: int | None = Field(default=None, ge=1, le=500)
    teachers: Teachers | None = None

    @field_validator("code")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class CourseUpdate(StrictModel):
    """Only the fields you send are changed. A course is published here, once it has a lesson."""

    code: CourseCode | None = None
    title: Title | None = None
    description: ShortText | None = None
    category: str | None = Field(default=None, max_length=100)
    department: str | None = Field(default=None, max_length=100)
    level: int | None = Field(default=None, ge=1, le=8)
    semester: int | None = Field(default=None, ge=1, le=10)
    credits: int | None = Field(default=None, ge=0, le=60)
    hours: int | None = Field(default=None, ge=1, le=500)
    teachers: Teachers | None = None
    is_published: bool | None = None

    @field_validator("code")
    @classmethod
    def _upper(cls, v: str | None) -> str | None:
        return v.upper() if v else v


class ModuleCreate(StrictModel):
    title: Title
    objectives: Objectives | None = None
    position: int | None = Field(default=None, ge=1, description="1 = first. Leave empty to add at the end.")


class ModuleUpdate(StrictModel):
    title: Title | None = None
    objectives: Objectives | None = None


class LessonCreate(StrictModel):
    title: Title
    summary: ShortText | None = None
    content: LessonText | None = None
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    video_fr: MediaId | None = None
    video_en: MediaId | None = None
    audio: MediaId | None = None
    position: int | None = Field(default=None, ge=1, description="1 = first. Leave empty to add at the end.")


class LessonUpdate(StrictModel):
    title: Title | None = None
    summary: ShortText | None = None
    content: LessonText | None = None
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    video_fr: MediaId | None = None
    video_en: MediaId | None = None
    audio: MediaId | None = None


class OrderIn(StrictModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


# ----------------------------------------------------------------------- output
class LessonOutline(BaseModel):
    id: uuid.UUID
    title: dict[str, str]
    order: int
    duration_minutes: int | None
    has_video: bool
    has_audio: bool


class ModuleOut(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    title: dict[str, str]
    objectives: dict[str, list[str]] | None
    order: int
    lessons: list[LessonOutline] = []


class LessonOut(BaseModel):
    id: uuid.UUID
    module_id: uuid.UUID
    course_id: uuid.UUID
    title: dict[str, str]
    summary: dict[str, str] | None
    content: dict[str, str] | None
    duration_minutes: int | None
    video_fr: str | None
    video_en: str | None
    audio: str | None
    order: int


class EnrollmentInfo(BaseModel):
    status: str
    progress_percent: int
    enrolled_at: datetime


class CourseSummary(BaseModel):
    id: uuid.UUID
    code: str | None
    title: dict[str, str]
    description: dict[str, str] | None
    category: str | None
    department: str | None
    level: int | None
    semester: int | None
    credits: int | None
    hours: int | None
    teachers: list[str] | None
    is_published: bool
    created_at: datetime
    modules_count: int
    lessons_count: int
    total_minutes: int
    enrollment: EnrollmentInfo | None = None  # the logged-in student's enrollment, if any


class CourseDetail(CourseSummary):
    modules: list[ModuleOut]


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


CourseStatusFilter = Literal["published", "draft", "all"]