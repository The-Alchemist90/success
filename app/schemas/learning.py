import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.content import CourseSummary, EnrollmentInfo


class EnrollmentOut(BaseModel):
    course_id: uuid.UUID
    status: str
    progress_percent: int
    enrolled_at: datetime


class ProgressIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["in_progress", "completed"] = "in_progress"
    last_position_seconds: int = Field(default=0, ge=0, le=86_400, description="Where the student stopped (video/audio)")


class LessonProgressOut(BaseModel):
    lesson_id: uuid.UUID
    status: str
    last_position_seconds: int
    completed_at: datetime | None
    course_progress_percent: int
    next_lesson_id: uuid.UUID | None


class LessonStatus(BaseModel):
    lesson_id: uuid.UUID
    module_id: uuid.UUID
    status: Literal["not_started", "in_progress", "completed"]
    last_position_seconds: int
    completed_at: datetime | None


class CourseProgressOut(BaseModel):
    course_id: uuid.UUID
    enrollment: EnrollmentInfo
    completed_lessons: int
    total_lessons: int
    next_lesson_id: uuid.UUID | None
    lessons: list[LessonStatus]


class MyCourse(CourseSummary):
    next_lesson_id: uuid.UUID | None