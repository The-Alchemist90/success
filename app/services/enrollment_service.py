import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from app.models import Course, Enrollment, Lesson, LessonProgress, Module, User

READER_STATES = ("active", "completed") 


def get_enrollment(db: Session, student_id: uuid.UUID, course_id: uuid.UUID) -> Enrollment | None:
    return db.scalar(select(Enrollment).where(Enrollment.student_id == student_id, Enrollment.course_id == course_id))


def enrollment_info(enrollment: Enrollment | None) -> dict | None:
    if enrollment is None:
        return None
    return {
        "status": enrollment.status,
        "progress_percent": enrollment.progress_percent,
        "enrolled_at": enrollment.enrolled_at,
    }


def enrollment_map(db: Session, student_id: uuid.UUID, course_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """course id -> enrollment info of this student (only the courses he is/was enrolled in)."""
    if not course_ids:
        return {}
    rows = db.scalars(
        select(Enrollment).where(Enrollment.student_id == student_id, Enrollment.course_id.in_(course_ids))
    ).all()
    return {row.course_id: enrollment_info(row) for row in rows}


def enrollment_out(enrollment: Enrollment) -> dict:
    return {
        "course_id": enrollment.course_id,
        "status": enrollment.status,
        "progress_percent": enrollment.progress_percent,
        "enrolled_at": enrollment.enrolled_at,
    }


# ===================================================================== enroll / leave
def enroll(db: Session, user: User, course: Course) -> Enrollment:
    if not course.is_published:
        raise HTTPException(status.HTTP_409_CONFLICT, "This course is not open for enrollment")
    existing = get_enrollment(db, user.id, course.id)
    if existing is not None:
        if existing.status == "dropped":  # coming back: the old progress is kept
            existing.status = "active"
            recompute_progress(db, course.id, user.id)
            db.commit()
            db.refresh(existing)
            return existing
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already enrolled in this course")
    enrollment = Enrollment(student_id=user.id, course_id=course.id)
    db.add(enrollment)
    try:
        db.commit()
    except IntegrityError:  # two clicks at the same moment
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already enrolled in this course")
    db.refresh(enrollment)
    return enrollment


def leave(db: Session, user: User, course_id: uuid.UUID) -> Enrollment:
    enrollment = get_enrollment(db, user.id, course_id)
    if enrollment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You are not enrolled in this course")
    if enrollment.status == "dropped":
        raise HTTPException(status.HTTP_409_CONFLICT, "You already left this course")
    if enrollment.status == "completed":
        raise HTTPException(status.HTTP_409_CONFLICT, "A completed course cannot be left")
    enrollment.status = "dropped"  # nothing is deleted: the progress stays if he comes back
    db.commit()
    db.refresh(enrollment)
    return enrollment


def require_reader(db: Session, user: User, course_id: uuid.UUID) -> Enrollment | None:
    """Lessons are for enrolled students. Admins can always read (they write the content)."""
    enrollment = get_enrollment(db, user.id, course_id)
    if user.role == "admin":
        return enrollment
    if enrollment is None or enrollment.status not in READER_STATES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Enroll in this course to read its lessons")
    return enrollment


def require_active_enrollment(db: Session, user: User, course_id: uuid.UUID) -> Enrollment:
    enrollment = get_enrollment(db, user.id, course_id)
    if enrollment is None or enrollment.status not in READER_STATES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Enroll in this course first")
    return enrollment


# ======================================================================== progress
def recompute_progress(db: Session, course_id: uuid.UUID, student_id: uuid.UUID | None = None) -> None:
    """progress_percent = completed lessons / all lessons of the course (rounded down).
    Called after a student's progress changes AND after an admin adds a lesson (the total changed)."""
    db.execute(
        text(
            """
            WITH total AS (
                SELECT count(l.id) AS n
                FROM lessons l JOIN modules m ON m.id = l.module_id
                WHERE m.course_id = :course
            )
            UPDATE enrollments e
            SET progress_percent = CASE
                WHEN (SELECT n FROM total) = 0 THEN 0
                ELSE LEAST(100, (100 * (
                    SELECT count(*)
                    FROM lesson_progress lp
                    JOIN lessons l ON l.id = lp.lesson_id
                    JOIN modules m ON m.id = l.module_id
                    WHERE m.course_id = :course AND lp.student_id = e.student_id AND lp.status = 'completed'
                )) / (SELECT n FROM total))
            END
            WHERE e.course_id = :course AND (CAST(:student AS uuid) IS NULL OR e.student_id = CAST(:student AS uuid))
            """
        ),
        {"course": course_id, "student": student_id},
    )


def next_lesson_id(db: Session, student_id: uuid.UUID, course_id: uuid.UUID) -> uuid.UUID | None:
    """The first lesson (in course order) that is not completed yet."""
    return db.scalar(
        select(Lesson.id)
        .join(Module, Module.id == Lesson.module_id)
        .outerjoin(LessonProgress, and_(LessonProgress.lesson_id == Lesson.id, LessonProgress.student_id == student_id))
        .where(Module.course_id == course_id, or_(LessonProgress.status.is_(None), LessonProgress.status != "completed"))
        .order_by(Module.sequence_order, Lesson.sequence_order)
        .limit(1)
    )


def set_lesson_progress(
    db: Session, user: User, lesson: Lesson, course_id: uuid.UUID, new_status: str, position: int
) -> dict:
    require_active_enrollment(db, user, course_id)
    completed_at = func.coalesce(LessonProgress.completed_at, func.now()) if new_status == "completed" else None
    stmt = (
        pg_insert(LessonProgress)
        .values(
            student_id=user.id,
            lesson_id=lesson.id,
            status=new_status,
            last_position_seconds=position,
            completed_at=func.now() if new_status == "completed" else None,
        )
        .on_conflict_do_update(
            index_elements=[LessonProgress.student_id, LessonProgress.lesson_id],
            set_={
                "status": new_status,
                "last_position_seconds": position,
                "completed_at": completed_at,
                "updated_at": func.now(),
            },
        )
    )
    db.execute(stmt)  # one atomic statement: two quick clicks cannot clash
    recompute_progress(db, course_id, user.id)
    db.commit()
    row = db.get(LessonProgress, (user.id, lesson.id), populate_existing=True)
    enrollment = get_enrollment(db, user.id, course_id)
    return {
        "lesson_id": lesson.id,
        "status": row.status,
        "last_position_seconds": row.last_position_seconds,
        "completed_at": row.completed_at,
        "course_progress_percent": enrollment.progress_percent,
        "next_lesson_id": next_lesson_id(db, user.id, course_id),
    }


def course_progress(db: Session, user: User, course_id: uuid.UUID) -> dict:
    enrollment = get_enrollment(db, user.id, course_id)
    if enrollment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You are not enrolled in this course")
    rows = db.execute(
        select(
            Lesson.id,
            Module.id,
            LessonProgress.status,
            LessonProgress.last_position_seconds,
            LessonProgress.completed_at,
        )
        .select_from(Lesson)
        .join(Module, Module.id == Lesson.module_id)
        .outerjoin(LessonProgress, and_(LessonProgress.lesson_id == Lesson.id, LessonProgress.student_id == user.id))
        .where(Module.course_id == course_id)
        .order_by(Module.sequence_order, Lesson.sequence_order)
    ).all()
    lessons = [
        {
            "lesson_id": r[0],
            "module_id": r[1],
            "status": r[2] or "not_started",
            "last_position_seconds": r[3] or 0,
            "completed_at": r[4],
        }
        for r in rows
    ]
    first_open = next((item["lesson_id"] for item in lessons if item["status"] != "completed"), None)
    return {
        "course_id": course_id,
        "enrollment": enrollment_info(enrollment),
        "completed_lessons": sum(1 for item in lessons if item["status"] == "completed"),
        "total_lessons": len(lessons),
        "next_lesson_id": first_open,
        "lessons": lessons,
    }