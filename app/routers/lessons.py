import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user, require_admin
from app.models import Lesson, User
from app.schemas.content import LessonOut, LessonUpdate
from app.services import content_service as svc
from app.services import enrollment_service as enrollments

router = APIRouter(prefix="/lessons", tags=["Lessons"])


@router.get("/{lesson_id}", response_model=LessonOut)
def read_lesson(lesson_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lesson, _, course = svc.get_lesson(db, lesson_id, user)
    enrollments.require_reader(db, user, course.id)  # students must be enrolled (admins always can read)
    return svc.serialize_lesson(lesson, course.id)


@router.patch("/{lesson_id}", response_model=LessonOut)
def update_lesson(
    lesson_id: uuid.UUID,
    data: LessonUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    lesson, _, course = svc.get_lesson(db, lesson_id, admin)
    svc.apply_changes(lesson, data.model_dump(exclude_unset=True), svc.LESSON_COLUMNS, not_nullable=("title",))
    db.commit()
    db.refresh(lesson)
    return svc.serialize_lesson(lesson, course.id)


@router.delete("/{lesson_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lesson(lesson_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    lesson, module, course = svc.get_lesson(db, lesson_id, admin)
    svc.ensure_no_enrollments(db, course.id, "a lesson")
    db.delete(lesson)
    db.flush()
    svc.renumber(db, Lesson, svc.ordered_ids(db, Lesson, Lesson.module_id, module.id))
    enrollments.recompute_progress(db, course.id)  # the total changed: students who left keep a correct percentage
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)