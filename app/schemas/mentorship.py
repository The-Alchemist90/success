import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.social import PublicUser, Strict, clean_line, clean_multiline

# ------------------------------------------------------------------- input
class MentorProfileIn(Strict):
    """Sent in full each time (PUT): what is left out goes back to its default."""

    is_available: bool = True
    max_mentees: int | None = Field(default=None, ge=1, le=100, description="Empty = no limit")
    availability_text: str | None = Field(default=None, max_length=255)
    meeting_place: str | None = Field(default=None, max_length=150)
    bio: str | None = Field(default=None, max_length=1000)

    @field_validator("availability_text", "meeting_place")
    @classmethod
    def _line(cls, v):
        return clean_line(v)

    @field_validator("bio")
    @classmethod
    def _bio(cls, v):
        return clean_multiline(v)


class DeclareCourseIn(Strict):
    course_id: uuid.UUID


# ------------------------------------------------------------------ output
class MentorCourseOut(BaseModel):
    course_id: uuid.UUID
    code: str | None
    title: dict[str, str]
    level: int | None
    enrollment_status: str | None
    verified_score: float | None  # set when the course was completed with 15/20 or more: a badge, not a requirement
    declared_at: datetime


class MentorProfileOut(BaseModel):
    is_available: bool
    max_mentees: int | None
    availability_text: str | None
    meeting_place: str | None
    bio: str | None
    active_mentees: int
    created_at: datetime


class MentorMeOut(BaseModel):
    can_mentor: bool  # academic level 2 or higher
    mentees_unlocked: bool  # at least one declared course: the "My Mentees" tab opens
    profile: MentorProfileOut | None
    courses: list[MentorCourseOut]

class MentorCourseOption(BaseModel):
    """A course this mentor can mentor, and whether I can ask for it right now."""

    course_id: uuid.UUID
    code: str | None
    title: dict[str, str]
    verified_score: float | None
    request_id: uuid.UUID | None  # my pending or accepted request with this mentor for this course
    request_status: Literal["pending", "accepted"] | None
    can_request: bool = False
    blocked_reason: Literal["level", "not_enrolled"] | None = None


class MentorCard(BaseModel):
    user: PublicUser
    bio: str | None
    availability_text: str | None
    meeting_place: str | None
    max_mentees: int | None
    active_mentees: int
    free_spots: int | None  # None = no limit
    is_full: bool
    can_request: bool = False
    rating: float | None
    reviews_count: int
    courses: list[MentorCourseOption]
    # ---------------------------------------------------------------- requests
class MentorshipRequestIn(Strict):
    mentor_id: uuid.UUID
    course_id: uuid.UUID
    objectives: str | None = Field(default=None, max_length=1000)
    message: str | None = Field(default=None, max_length=1000)

    @field_validator("objectives", "message")
    @classmethod
    def _text(cls, v):
        return clean_multiline(v)


class EndIn(Strict):
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v):
        return clean_multiline(v)


class CourseRef(BaseModel):
    id: uuid.UUID
    code: str | None
    title: dict[str, str]


class MentorshipOut(BaseModel):
    id: uuid.UUID
    my_role: Literal["student", "mentor"]
    status: Literal["pending", "accepted", "rejected", "ended"]
    course: CourseRef
    mentor: PublicUser
    student: PublicUser
    objectives: str | None
    message: str | None
    requested_at: datetime
    responded_at: datetime | None
    ended_at: datetime | None
    ended_reason: str | None
    unread_messages: int = 0
    assignments_to_review: int = 0
    projects_to_review: int = 0
    milestones_total: int = 0
    milestones_done: int = 0

    # ------------------------------------------------------------------ workspace
def _utc(value: datetime | None) -> datetime | None:
    """A date sent without a time zone is read as UTC."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class MentorMessageIn(Strict):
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

class MentorMessageOut(BaseModel):
    id: uuid.UUID
    mine: bool
    content: str | None
    sent_at: datetime
    read_at: datetime | None


class MentorMessagePage(BaseModel):
    items: list[MentorMessageOut]  # oldest first
    next_cursor: str | None  # to load OLDER messages
    latest_cursor: str | None  # to ask only for NEWER messages


class SessionIn(Strict):
    scheduled_at: datetime
    duration_minutes: int = Field(default=60, ge=5, le=480)
    location: str | None = Field(default=None, max_length=150)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("scheduled_at")
    @classmethod
    def _when(cls, v):
        return _utc(v)

    @field_validator("location")
    @classmethod
    def _place(cls, v):
        return clean_line(v)

    @field_validator("notes")
    @classmethod
    def _notes(cls, v):
        return clean_multiline(v)


class SessionUpdate(Strict):
    scheduled_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    location: str | None = Field(default=None, max_length=150)
    notes: str | None = Field(default=None, max_length=1000)
    status: Literal["planned", "done", "cancelled"] | None = None

    @field_validator("scheduled_at")
    @classmethod
    def _when(cls, v):
        return _utc(v)

    @field_validator("location")
    @classmethod
    def _place(cls, v):
        return clean_line(v)

    @field_validator("notes")
    @classmethod
    def _notes(cls, v):
        return clean_multiline(v)


class SessionOut(BaseModel):
    id: uuid.UUID
    scheduled_at: datetime
    duration_minutes: int
    location: str | None
    notes: str | None
    status: Literal["planned", "done", "cancelled"]
    created_at: datetime


class HoursOut(BaseModel):
    minutes: int
    hours: float
    sessions: int


class AssignmentIn(Strict):
    title: str = Field(min_length=1, max_length=200)
    instructions: str | None = Field(default=None, max_length=4000)
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v):
        v = clean_line(v)
        if not v:
            raise ValueError("The title is empty")
        return v

    @field_validator("instructions")
    @classmethod
    def _instructions(cls, v):
        return clean_multiline(v)

    @field_validator("due_at")
    @classmethod
    def _due(cls, v):
        return _utc(v)


class AssignmentUpdate(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    instructions: str | None = Field(default=None, max_length=4000)
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v):
        return clean_line(v)

    @field_validator("instructions")
    @classmethod
    def _instructions(cls, v):
        return clean_multiline(v)

    @field_validator("due_at")
    @classmethod
    def _due(cls, v):
        return _utc(v)


class AssignmentSubmitIn(Strict):
    text: str = Field(min_length=1, max_length=8000)

    @field_validator("text")
    @classmethod
    def _text(cls, v):
        v = clean_multiline(v)
        if not v:
            raise ValueError("The answer is empty")
        return v


class AssignmentReviewIn(Strict):
    grade: float = Field(ge=0, le=20)
    feedback: str | None = Field(default=None, max_length=4000)

    @field_validator("feedback")
    @classmethod
    def _feedback(cls, v):
        return clean_multiline(v)


class AssignmentOut(BaseModel):
    id: uuid.UUID
    title: str
    instructions: str | None
    due_at: datetime | None
    status: Literal["assigned", "submitted", "reviewed"]
    submission_text: str | None
    submitted_at: datetime | None
    grade: float | None
    feedback: str | None
    reviewed_at: datetime | None
    created_at: datetime


class MilestoneIn(Strict):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v):
        v = clean_line(v)
        if not v:
            raise ValueError("The title is empty")
        return v

    @field_validator("description")
    @classmethod
    def _description(cls, v):
        return clean_multiline(v)

    @field_validator("due_at")
    @classmethod
    def _due(cls, v):
        return _utc(v)


class MilestoneUpdate(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    due_at: datetime | None = None
    status: Literal["todo", "in_progress", "validated"] | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v):
        return clean_line(v)

    @field_validator("description")
    @classmethod
    def _description(cls, v):
        return clean_multiline(v)

    @field_validator("due_at")
    @classmethod
    def _due(cls, v):
        return _utc(v)


class MilestoneOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    position: int
    status: Literal["todo", "in_progress", "validated"]
    due_at: datetime | None
    validated_at: datetime | None
    created_at: datetime


class ReviewIn(Strict):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment")
    @classmethod
    def _comment(cls, v):
        return clean_multiline(v)


class ReviewOut(BaseModel):
    rating: int
    comment: str | None
    created_at: datetime

class SeenOut(BaseModel):
    seen_until: datetime | None