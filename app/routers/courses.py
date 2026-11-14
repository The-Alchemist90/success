import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user, require_admin
from app.models import Course, Module, User
from app.schemas.content import (
    CourseCreate,
    CourseDetail,
    CourseStatusFilter,
    CourseSummary,
    CourseUpdate,
    ModuleCreate,
    ModuleOut,
    OrderIn,
    Page,
)
from app.services import content_service as svc
from app.services import enrollment_service as enrollments

router = APIRouter(prefix="/courses", tags=["Courses"])

CODE_TAKEN = HTTPException(status.HTTP_409_CONFLICT, "A course with this code already exists")


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# ------------------------------------------------------------------- READ
@router.get("", response_model=Page[CourseSummary])
def list_courses(
    q: str | None = Query(default=None, max_length=100, description="Search in the code and the title"),
    level: int | None = Query(default=None, ge=1, le=8),
    semester: int | None = Query(default=None, ge=1, le=10),
    department: str | None = Query(default=None, max_length=100),
    category: str | None = Query(default=None, max_length=100),
    status_filter: CourseStatusFilter = Query(default="published", alias="status", description="Admins only"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conditions = []
    wanted = status_filter if svc.is_admin(user) else "published"  # students never see drafts
    if wanted == "published":
        conditions.append(Course.is_published.is_(True))
    elif wanted == "draft":
        conditions.append(Course.is_published.is_(False))
    if q:
        pattern = _like(q.strip())
        conditions.append(
            or_(
                Course.code.ilike(pattern, escape="\\"),
                Course.title_json["fr"].as_string().ilike(pattern, escape="\\"),
                Course.title_json["en"].as_string().ilike(pattern, escape="\\"),
            )
        )
    if level is not None:
        conditions.append(Course.level == level)
    if semester is not None:
        conditions.append(Course.semester == semester)
    if department:
        conditions.append(Course.department.ilike(_like(department), escape="\\"))
    if category:
        conditions.append(Course.category.ilike(_like(category), escape="\\"))

    total = db.scalar(select(func.count()).select_from(Course).where(*conditions))
    courses = db.scalars(
        select(Course)
        .where(*conditions)
        .order_by(Course.level.asc().nulls_last(), Course.semester.asc().nulls_last(), Course.code.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    ids = [c.id for c in courses]
    stats = svc.course_stats(db, ids)
    mine = enrollments.enrollment_map(db, user.id, ids)
    return {
        "items": [svc.serialize_course(c, stats.get(c.id, (0, 0, 0)), mine.get(c.id)) for c in courses],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{course_id}", response_model=CourseDetail)
def read_course(course_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    course = svc.get_course(db, course_id, user)
    mine = enrollments.enrollment_map(db, user.id, [course.id]).get(course.id)
    return svc.serialize_course_detail(db, course, mine)


# ----------------------------------------------------------------- WRITE (admin)
@router.post("", response_model=CourseDetail, status_code=status.HTTP_201_CREATED)
def create_course(data: CourseCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if db.scalar(select(Course.id).where(Course.code == data.code)):
        raise CODE_TAKEN
    course = Course(
        code=data.code,
        title_json=data.title,
        description_json=data.description,
        category=data.category,
        department=data.department,
        level=data.level,
        semester=data.semester,
        credits=data.credits,
        hours=data.hours,
        teachers_json=data.teachers,
        created_by=admin.id,
        is_published=False,  # always starts as a draft
    )
    db.add(course)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise CODE_TAKEN
    return svc.serialize_course_detail(db, course)


@router.patch("/{course_id}", response_model=CourseDetail)
def update_course(
    course_id: uuid.UUID,
    data: CourseUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    course = svc.get_course(db, course_id, admin, lock=True)
    changes = data.model_dump(exclude_unset=True)
    if "code" in changes and changes["code"] != course.code:
        if db.scalar(select(Course.id).where(Course.code == changes["code"], Course.id != course.id)):
            raise CODE_TAKEN
    if changes.get("is_published") and not course.is_published:
        svc.ensure_publishable(db, course.id)
    svc.apply_changes(course, changes, svc.COURSE_COLUMNS, not_nullable=("code", "title", "is_published"))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise CODE_TAKEN
    return svc.serialize_course_detail(db, course)


@router.delete("/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_course(course_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    course = svc.get_course(db, course_id, admin, lock=True)
    svc.ensure_no_enrollments(db, course.id, "the course")
    db.delete(course)  # modules and lessons disappear with it (database cascade)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------ modules of a course
@router.post("/{course_id}/modules", response_model=ModuleOut, status_code=status.HTTP_201_CREATED)
def create_module(
    course_id: uuid.UUID,
    data: ModuleCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    course = svc.get_course(db, course_id, admin, lock=True)  # lock: two admins cannot take the same number
    module = Module(
        course_id=course.id,
        title_json=data.title,
        objectives_json=data.objectives,
        sequence_order=svc.next_order(db, Module, Module.course_id, course.id),
    )
    db.add(module)
    db.flush()
    svc.insert_at(db, Module, Module.course_id, course.id, module.id, data.position)
    db.commit()
    db.refresh(module)
    return svc.serialize_module(module)


@router.put("/{course_id}/modules/order", response_model=list[ModuleOut])
def reorder_modules(
    course_id: uuid.UUID,
    data: OrderIn,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    course = svc.get_course(db, course_id, admin, lock=True)
    svc.apply_new_order(db, Module, Module.course_id, course.id, data.ids)
    db.commit()
    tree = svc.course_with_tree(db, course.id)
    return [svc.serialize_module(m) for m in tree.modules]