import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, SmallInteger, String, func, text
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

EnrollmentStatus = ENUM("active", "completed", "dropped", name="enrollment_status", create_type=False)
ProgressStatus = ENUM("in_progress", "completed", name="progress_status", create_type=False)


class Course(Base):
    __tablename__ = "courses"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    title_json: Mapped[dict] = mapped_column(JSONB)
    description_json: Mapped[dict | None] = mapped_column(JSONB)
    category: Mapped[str | None] = mapped_column(String(100))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    code: Mapped[str | None] = mapped_column(String(20), unique=True)
    semester: Mapped[int | None] = mapped_column(SmallInteger)
    credits: Mapped[int | None] = mapped_column(SmallInteger)
    hours: Mapped[int | None] = mapped_column(SmallInteger)
    department: Mapped[str | None] = mapped_column(String(100))
    level: Mapped[int | None] = mapped_column(SmallInteger)
    teachers_json: Mapped[list | None] = mapped_column(JSONB)
    is_published: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    modules: Mapped[list["Module"]] = relationship(
        back_populates="course", order_by="Module.sequence_order", passive_deletes=True
    )


class Module(Base):
    __tablename__ = "modules"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    course_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    title_json: Mapped[dict] = mapped_column(JSONB)
    sequence_order: Mapped[int] = mapped_column(Integer)
    objectives_json: Mapped[dict | None] = mapped_column(JSONB)

    course: Mapped["Course"] = relationship(back_populates="modules")
    lessons: Mapped[list["Lesson"]] = relationship(
        back_populates="module", order_by="Lesson.sequence_order", passive_deletes=True
    )


class Lesson(Base):
    __tablename__ = "lessons"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    module_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("modules.id", ondelete="CASCADE"))
    title_json: Mapped[dict] = mapped_column(JSONB)
    video_cloudinary_id_fr: Mapped[str | None] = mapped_column(String(255))
    video_cloudinary_id_en: Mapped[str | None] = mapped_column(String(255))
    summary_json: Mapped[dict | None] = mapped_column(JSONB)
    sequence_order: Mapped[int] = mapped_column(Integer)
    content_json: Mapped[dict | None] = mapped_column(JSONB)
    duration_minutes: Mapped[int | None] = mapped_column(SmallInteger)
    audio_cloudinary_id: Mapped[str | None] = mapped_column(String(255))

    module: Mapped["Module"] = relationship(back_populates="lessons")


class Enrollment(Base):
    __tablename__ = "enrollments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    progress_percent: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    status: Mapped[str] = mapped_column(EnrollmentStatus, server_default="active")
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    final_score: Mapped[float | None] = mapped_column(Numeric(4, 2))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LessonProgress(Base):
    __tablename__ = "lesson_progress"

    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    lesson_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lessons.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(ProgressStatus, server_default="in_progress")
    last_position_seconds: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())