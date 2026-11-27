import uuid
from datetime import datetime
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
    """A course I can ask this mentor about."""

    course_id: uuid.UUID
    code: str | None
    title: dict[str, str]
    verified_score: float | None
    request_id: uuid.UUID | None  # my pending or accepted request with this mentor for this course
    request_status: Literal["pending", "accepted"] | None


class MentorCard(BaseModel):
    user: PublicUser
    bio: str | None
    availability_text: str | None
    meeting_place: str | None
    max_mentees: int | None
    active_mentees: int
    free_spots: int | None  # None = no limit
    is_full: bool
    rating: float | None
    reviews_count: int
    courses: list[MentorCourseOption]