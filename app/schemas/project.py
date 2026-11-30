import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.content import LessonText
from app.schemas.social import PublicUser, Strict, clean_line, clean_multiline
from app.services.media_service import MAX_PROJECT_FILE_BYTES

ALLOWED_EXTENSIONS = {
    "pdf", "doc", "docx", "txt", "md", "sql", "zip", "csv", "xls", "xlsx", "ppt", "pptx",
    "py", "js", "java", "c", "cpp", "json", "png", "jpg", "jpeg",
}
Status = Literal["draft", "pending", "changes_requested", "approved", "rejected", "reviewed"]


def _utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# ------------------------------------------------------------------- input
class ProjectBriefIn(Strict):
    instructions: LessonText
    deadline_at: datetime | None = None
    weight_percent: int | None = Field(default=None, ge=0, le=100)

    @field_validator("instructions")
    @classmethod
    def _not_empty(cls, v):
        if not v:
            raise ValueError("Give the instructions in at least one language (fr or en)")
        return v

    @field_validator("deadline_at")
    @classmethod
    def _deadline(cls, v):
        return _utc(v)


class FileIn(Strict):
    """A file the browser already sent to Cloudinary (see POST /submissions/files/signature)."""

    public_id: str = Field(min_length=10, max_length=200)
    version: int = Field(gt=0)
    signature: str = Field(min_length=10, max_length=200)
    file_name: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=MAX_PROJECT_FILE_BYTES)

    @field_validator("file_name")
    @classmethod
    def _name(cls, v):
        v = clean_line(v.replace("\\", "/").split("/")[-1]) or ""
        extension = v.rsplit(".", 1)[-1].lower() if "." in v else ""
        if extension not in ALLOWED_EXTENSIONS:
            raise ValueError("This file type is not allowed")
        return v


class DraftIn(Strict):
    """Sent in full each time: the note and the partner are replaced, files are added or removed."""

    note: str | None = Field(default=None, max_length=8000)
    partner_id: uuid.UUID | None = None
    new_files: list[FileIn] = Field(default_factory=list, max_length=5)
    remove_file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)

    @field_validator("note")
    @classmethod
    def _note(cls, v):
        return clean_multiline(v)


class SubmitIn(Strict):
    mentorship_id: uuid.UUID
    charter_accepted: bool

    @field_validator("charter_accepted")
    @classmethod
    def _charter(cls, v):
        if v is not True:
            raise ValueError("The academic integrity charter must be accepted")
        return v


class ReviewIn(Strict):
    decision: Literal["approved", "rejected", "changes_requested"]
    grade: float | None = Field(default=None, ge=0, le=20)
    feedback: str | None = Field(default=None, max_length=4000)

    @field_validator("feedback")
    @classmethod
    def _feedback(cls, v):
        return clean_multiline(v)

    @model_validator(mode="after")
    def _rules(self):
        if self.decision in ("approved", "rejected") and self.grade is None:
            raise ValueError("A grade between 0 and 20 is required")
        if self.decision == "changes_requested" and not self.feedback:
            raise ValueError("Explain what the student must change")
        return self


# ------------------------------------------------------------------ output
class ProjectRef(BaseModel):
    kind: Literal["module", "course"]
    id: uuid.UUID
    module_id: uuid.UUID | None
    module_title: dict[str, str] | None
    course_id: uuid.UUID
    course_code: str | None
    course_title: dict[str, str]
    deadline_at: datetime | None


class FileOut(BaseModel):
    id: uuid.UUID
    file_name: str
    size_bytes: int | None
    url: str | None


class SubmissionOut(BaseModel):
    id: uuid.UUID
    project: ProjectRef
    status: Status
    note: str | None
    files: list[FileOut]
    student: PublicUser
    partner: PublicUser | None
    mentorship_id: uuid.UUID | None
    mentor: PublicUser | None
    grade: float | None
    mentor_feedback: str | None
    submitted_at: datetime | None
    reviewed_at: datetime | None
    receipt_hash: str | None
    revision_count: int
    charter_accepted: bool
    can_edit: bool  # the logged-in student may still change it (draft, or changes requested)


class ProjectBriefOut(BaseModel):
    id: uuid.UUID
    kind: Literal["module", "course"]
    module_id: uuid.UUID | None
    course_id: uuid.UUID
    course_code: str | None
    instructions: dict[str, str]
    deadline_at: datetime | None
    weight_percent: int | None
    created_at: datetime
    my_submission: SubmissionOut | None