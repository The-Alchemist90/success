import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user
from app.models import Course, Enrollment, User
from app.schemas.content import Page
from app.schemas.learning import (
    CourseProgressOut,
    EnrollmentOut,
    LessonProgressOut,
    MyCourse,
    ProgressIn,
)
from app.services import content_service as content
from app.services import enrollment_service as svc

router = APIRouter(tags=["Learning"])


# ------------------------------------------------------------------ enroll / leave
@router.post("/courses/{course_id}/enroll", response_model=EnrollmentOut, status_code=status.HTTP_201_CREATED)
def enroll(course_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    course = content.get_course(db, course_id, user)
    return svc.enrollment_out(svc.enroll(db, user, course))


@router.delete("/courses/{course_id}/enroll", response_model=EnrollmentOut)
def leave(course_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.enrollment_out(svc.leave(db, user, course_id))


# ----------------------------------------------------------------------- progress
@router.get("/courses/{course_id}/progress", response_model=CourseProgressOut)
def read_progress(course_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.course_progress(db, user, course_id)


@router.put("/lessons/{lesson_id}/progress", response_model=LessonProgressOut)
def save_lesson_progress(
    lesson_id: uuid.UUID,
    data: ProgressIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lesson, _, course = content.get_lesson(db, lesson_id, user)
    return svc.set_lesson_progress(db, user, lesson, course.id, data.status, data.last_position_seconds)


# ------------------------------------------------------------------- my courses
@router.get("/users/me/courses", response_model=Page[MyCourse])
def my_courses(
    status_filter: Literal["active", "completed", "dropped", "all"] = Query(default="active", alias="status"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conditions = [Enrollment.student_id == user.id, Course.is_published.is_(True)]
    if status_filter != "all":
        conditions.append(Enrollment.status == status_filter)
    base = select(Course, Enrollment).join(Enrollment, Enrollment.course_id == Course.id).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.execute(base.order_by(Enrollment.enrolled_at.desc()).limit(limit).offset(offset)).all()
    stats = content.course_stats(db, [course.id for course, _ in rows])
    items = []
    for course, enrollment in rows:
        data = content.serialize_course(course, stats.get(course.id, (0, 0, 0)), svc.enrollment_info(enrollment))
        data["next_lesson_id"] = svc.next_lesson_id(db, user.id, course.id)
        items.append(data)
    return {"items": items, "total": total, "limit": limit, "offset": offset}