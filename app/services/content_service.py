import uuid

from fastapi import HTTPException, status
from sqlalchemy import distinct, func, select, update
from sqlalchemy.orm import Session, selectinload

from app.models import Course, Enrollment, Lesson, Module, User

NOT_FOUND_COURSE = HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")
NOT_FOUND_MODULE = HTTPException(status.HTTP_404_NOT_FOUND, "Module not found")
NOT_FOUND_LESSON = HTTPException(status.HTTP_404_NOT_FOUND, "Lesson not found")


def is_admin(user: User) -> bool:
    return user.role == "admin"


# ============================================================== finding things
def get_course(db: Session, course_id: uuid.UUID, user: User, *, lock: bool = False) -> Course:
    """A student only ever sees PUBLISHED courses (a draft answers 404, it does not even 'exist' for them)."""
    stmt = select(Course).where(Course.id == course_id)
    if lock:
        stmt = stmt.with_for_update()
    course = db.scalar(stmt)
    if course is None or (not course.is_published and not is_admin(user)):
        raise NOT_FOUND_COURSE
    return course


def get_module(db: Session, module_id: uuid.UUID, user: User, *, lock: bool = False) -> tuple[Module, Course]:
    module = db.get(Module, module_id)
    if module is None:
        raise NOT_FOUND_MODULE
    try:
        course = get_course(db, module.course_id, user, lock=lock)
    except HTTPException:
        raise NOT_FOUND_MODULE
    return module, course


def get_lesson(db: Session, lesson_id: uuid.UUID, user: User) -> tuple[Lesson, Module, Course]:
    lesson = db.get(Lesson, lesson_id)
    if lesson is None:
        raise NOT_FOUND_LESSON
    module = db.get(Module, lesson.module_id)
    try:
        course = get_course(db, module.course_id, user)
    except HTTPException:
        raise NOT_FOUND_LESSON
    return lesson, module, course


def course_with_tree(db: Session, course_id: uuid.UUID) -> Course:
    return db.scalar(
        select(Course)
        .where(Course.id == course_id)
        .options(selectinload(Course.modules).selectinload(Module.lessons))
    )


def ensure_no_enrollments(db: Session, course_id: uuid.UUID, what: str) -> None:
    """Deleting content that students are following would destroy their progress.
    A student who LEFT the course (dropped) no longer counts."""
    count = db.scalar(
        select(func.count())
        .select_from(Enrollment)
        .where(Enrollment.course_id == course_id, Enrollment.status != "dropped")
    )
    if count:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{count} student(s) are enrolled in this course: {what} cannot be deleted. "
            "Unpublish the course instead.",
        )


def ensure_publishable(db: Session, course_id: uuid.UUID) -> None:
    lessons = db.scalar(
        select(func.count(Lesson.id)).join(Module, Module.id == Lesson.module_id).where(Module.course_id == course_id)
    )
    if not lessons:
        raise HTTPException(status.HTTP_409_CONFLICT, "Add at least one lesson before publishing the course")


# ================================================================== ordering
def next_order(db: Session, model, parent_column, parent_id: uuid.UUID) -> int:
    current = db.scalar(select(func.max(model.sequence_order)).where(parent_column == parent_id))
    return (current or 0) + 1


def ordered_ids(db: Session, model, parent_column, parent_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(select(model.id).where(parent_column == parent_id).order_by(model.sequence_order)))


def renumber(db: Session, model, ids_in_order: list[uuid.UUID]) -> None:
    """Gives the rows the numbers 1, 2, 3... in this order.
    The database forbids two siblings with the same number, even for a split second,
    so every row is first parked on a negative number."""
    for position, row_id in enumerate(ids_in_order, start=1):
        db.execute(update(model).where(model.id == row_id).values(sequence_order=-position))
    for position, row_id in enumerate(ids_in_order, start=1):
        db.execute(update(model).where(model.id == row_id).values(sequence_order=position))


def apply_new_order(db: Session, model, parent_column, parent_id: uuid.UUID, wanted: list[uuid.UUID]) -> None:
    existing = ordered_ids(db, model, parent_column, parent_id)
    if len(wanted) != len(set(wanted)) or set(wanted) != set(existing):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "ids must list every item of the parent exactly once",
        )
    renumber(db, model, wanted)


def insert_at(db: Session, model, parent_column, parent_id: uuid.UUID, new_id: uuid.UUID, position: int | None) -> None:
    """The new row was saved at the end; move it to `position` (1 = first) if asked."""
    if position is None:
        return
    others = [i for i in ordered_ids(db, model, parent_column, parent_id) if i != new_id]
    others.insert(min(position - 1, len(others)), new_id)
    renumber(db, model, others)


# ================================================================ serialising
def course_stats(db: Session, course_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int, int]]:
    """course id -> (modules, lessons, total minutes)"""
    if not course_ids:
        return {}
    rows = db.execute(
        select(
            Module.course_id,
            func.count(distinct(Module.id)),
            func.count(Lesson.id),
            func.coalesce(func.sum(Lesson.duration_minutes), 0),
        )
        .select_from(Module)
        .outerjoin(Lesson, Lesson.module_id == Module.id)
        .where(Module.course_id.in_(course_ids))
        .group_by(Module.course_id)
    ).all()
    return {row[0]: (row[1], row[2], int(row[3])) for row in rows}


def serialize_course(course: Course, stats: tuple[int, int, int] = (0, 0, 0), enrollment: dict | None = None) -> dict:
    modules, lessons, minutes = stats
    return {
        "id": course.id,
        "code": course.code,
        "title": course.title_json,
        "description": course.description_json,
        "category": course.category,
        "department": course.department,
        "level": course.level,
        "semester": course.semester,
        "credits": course.credits,
        "hours": course.hours,
        "teachers": course.teachers_json,
        "is_published": course.is_published,
        "created_at": course.created_at,
        "modules_count": modules,
        "lessons_count": lessons,
        "total_minutes": minutes,
        "enrollment": enrollment,
    }


def serialize_lesson_outline(lesson: Lesson) -> dict:
    return {
        "id": lesson.id,
        "title": lesson.title_json,
        "order": lesson.sequence_order,
        "duration_minutes": lesson.duration_minutes,
        "has_video": bool(lesson.video_cloudinary_id_fr or lesson.video_cloudinary_id_en),
        "has_audio": bool(lesson.audio_cloudinary_id),
    }


def serialize_module(module: Module, with_lessons: bool = True) -> dict:
    return {
        "id": module.id,
        "course_id": module.course_id,
        "title": module.title_json,
        "objectives": module.objectives_json,
        "order": module.sequence_order,
        "lessons": [serialize_lesson_outline(lesson) for lesson in module.lessons] if with_lessons else [],
    }


def serialize_lesson(lesson: Lesson, course_id: uuid.UUID) -> dict:
    return {
        "id": lesson.id,
        "module_id": lesson.module_id,
        "course_id": course_id,
        "title": lesson.title_json,
        "summary": lesson.summary_json,
        "content": lesson.content_json,
        "duration_minutes": lesson.duration_minutes,
        "video_fr": lesson.video_cloudinary_id_fr,
        "video_en": lesson.video_cloudinary_id_en,
        "audio": lesson.audio_cloudinary_id,
        "order": lesson.sequence_order,
    }


def serialize_course_detail(db: Session, course: Course, enrollment: dict | None = None) -> dict:
    tree = course_with_tree(db, course.id)
    data = serialize_course(tree, course_stats(db, [course.id]).get(course.id, (0, 0, 0)), enrollment)
    data["modules"] = [serialize_module(module) for module in tree.modules]
    return data


# column names behind the API names (only used when applying a PATCH)
COURSE_COLUMNS = {"title": "title_json", "description": "description_json", "teachers": "teachers_json"}
MODULE_COLUMNS = {"title": "title_json", "objectives": "objectives_json"}
LESSON_COLUMNS = {
    "title": "title_json",
    "summary": "summary_json",
    "content": "content_json",
    "video_fr": "video_cloudinary_id_fr",
    "video_en": "video_cloudinary_id_en",
    "audio": "audio_cloudinary_id",
}


def apply_changes(instance, changes: dict, column_names: dict[str, str], *, not_nullable: tuple[str, ...] = ()) -> None:
    """Copies the fields of a PATCH onto the row. Sending null clears an optional field."""
    for name, value in changes.items():
        if value is None and name in not_nullable:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"'{name}' cannot be empty")
        setattr(instance, column_names.get(name, name), value)