import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user, require_admin
from app.models import Lesson, Module, User
from app.schemas.content import LessonCreate, LessonOut, ModuleOut, ModuleUpdate, OrderIn
from app.services import content_service as svc
from app.services import enrollment_service as enrollments

router = APIRouter(prefix="/modules", tags=["Modules"])


@router.get("/{module_id}", response_model=ModuleOut)
def read_module(module_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    module, _ = svc.get_module(db, module_id, user)
    return svc.serialize_module(module)


@router.patch("/{module_id}", response_model=ModuleOut)
def update_module(
    module_id: uuid.UUID,
    data: ModuleUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    module, _ = svc.get_module(db, module_id, admin)
    svc.apply_changes(module, data.model_dump(exclude_unset=True), svc.MODULE_COLUMNS, not_nullable=("title",))
    db.commit()
    db.refresh(module)
    return svc.serialize_module(module)


@router.delete("/{module_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_module(module_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    module, course = svc.get_module(db, module_id, admin, lock=True)
    svc.ensure_no_enrollments(db, course.id, "a module")
    db.delete(module)
    db.flush()
    
    svc.renumber(db, Module, svc.ordered_ids(db, Module, Module.course_id, course.id))
    enrollments.recompute_progress(db, course.id) 
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------- lessons of a module
@router.post("/{module_id}/lessons", response_model=LessonOut, status_code=status.HTTP_201_CREATED)
def create_lesson(
    module_id: uuid.UUID,
    data: LessonCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    module, course = svc.get_module(db, module_id, admin, lock=True)
    lesson = Lesson(
        module_id=module.id,
        title_json=data.title,
        summary_json=data.summary,
        content_json=data.content,
        duration_minutes=data.duration_minutes,
        video_cloudinary_id_fr=data.video_fr,
        video_cloudinary_id_en=data.video_en,
        audio_cloudinary_id=data.audio,
        sequence_order=svc.next_order(db, Lesson, Lesson.module_id, module.id),
    )
    db.add(lesson)
    db.flush()
    svc.insert_at(db, Lesson, Lesson.module_id, module.id, lesson.id, data.position)
    enrollments.recompute_progress(db, course.id)  # one more lesson: every student's percentage changes
    db.commit()
    db.refresh(lesson)
    return svc.serialize_lesson(lesson, course.id)


@router.put("/{module_id}/lessons/order", response_model=ModuleOut)
def reorder_lessons(
    module_id: uuid.UUID,
    data: OrderIn,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    module, _ = svc.get_module(db, module_id, admin, lock=True)
    svc.apply_new_order(db, Lesson, Lesson.module_id, module.id, data.ids)
    db.commit()
    db.refresh(module)
    return svc.serialize_module(module)