import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Numeric, SmallInteger, String, Text, func, text
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

SubmissionStatus = ENUM(
    "pending", "reviewed", "approved", "rejected", "draft", "changes_requested",
    name="submission_status",
    create_type=False,
)


class ModuleProject(Base):
    __tablename__ = "module_projects"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    module_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("modules.id", ondelete="CASCADE"), unique=True)
    instructions_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    weight_percent: Mapped[int | None] = mapped_column(SmallInteger)


class CourseProject(Base):
    __tablename__ = "course_projects"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    course_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), unique=True)
    instructions_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    weight_percent: Mapped[int | None] = mapped_column(SmallInteger)


class ProjectSubmission(Base):
    __tablename__ = "project_submissions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    module_project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("module_projects.id", ondelete="CASCADE"))
    course_project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("course_projects.id", ondelete="CASCADE"))
    submission_note: Mapped[str | None] = mapped_column(Text)
    mentor_feedback: Mapped[str | None] = mapped_column(Text)
    grade: Mapped[float | None] = mapped_column(Numeric(5, 2))
    status: Mapped[str] = mapped_column(SubmissionStatus, server_default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mentorship_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mentorship_requests.id", ondelete="SET NULL"))
    partner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    receipt_hash: Mapped[str | None] = mapped_column(String(64))
    submitted_files: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    ai_pre_evaluation_text: Mapped[str | None] = mapped_column(Text)
    revision_count: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    charter_accepted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    ai_grade: Mapped[float | None] = mapped_column(Numeric(5, 2))
    ai_feedback: Mapped[str | None] = mapped_column(Text)