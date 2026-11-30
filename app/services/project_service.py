import hashlib
import json
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Course, CourseProject, MentorshipRequest, Module, ModuleProject, ProjectSubmission, User
from app.services import activity_service as activity
from app.services import content_service as content
from app.services import enrollment_service as enrollments
from app.services import media_service
from app.services.enrollment_service import READER_STATES
from app.services.mentorship_service import _rule_message

EDITABLE = ("draft", "changes_requested")
MAX_FILES = 5


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fk(kind: str) -> str:
    return "module_project_id" if kind == "module" else "course_project_id"


# ===================================================================== briefs
def _parent(db: Session, me: User, kind: str, parent_id: uuid.UUID, lock: bool = False):
    """Returns (project or None, course, module or None). A draft course answers 404 for students."""
    if kind == "module":
        module, course = content.get_module(db, parent_id, me, lock=lock)
        project = db.scalar(select(ModuleProject).where(ModuleProject.module_id == module.id))
        return project, course, module
    course = content.get_course(db, parent_id, me, lock=lock)
    project = db.scalar(select(CourseProject).where(CourseProject.course_id == course.id))
    return project, course, None


def _brief(db: Session, me: User, kind: str, project, course: Course, module: Module | None) -> dict:
    column = ProjectSubmission.module_project_id if kind == "module" else ProjectSubmission.course_project_id
    mine = db.scalar(select(ProjectSubmission).where(ProjectSubmission.student_id == me.id, column == project.id))
    return {
        "id": project.id,
        "kind": kind,
        "module_id": module.id if module else None,
        "course_id": course.id,
        "course_code": course.code,
        "instructions": project.instructions_json,
        "deadline_at": project.deadline_at,
        "weight_percent": project.weight_percent,
        "created_at": project.created_at,
        "my_submission": serialize(db, [mine], me)[0] if mine else None,
    }


def read_brief(db: Session, me: User, kind: str, parent_id: uuid.UUID) -> dict:
    project, course, module = _parent(db, me, kind, parent_id)
    enrollments.require_reader(db, me, course.id)  # students must be enrolled
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no project here yet")
    return _brief(db, me, kind, project, course, module)


def put_brief(db: Session, admin: User, kind: str, parent_id: uuid.UUID, data) -> dict:
    project, course, module = _parent(db, admin, kind, parent_id, lock=True)
    if project is None:
        project = ModuleProject(module_id=module.id) if kind == "module" else CourseProject(course_id=course.id)
        db.add(project)
    project.instructions_json = data.instructions
    project.deadline_at = data.deadline_at
    project.weight_percent = data.weight_percent
    db.commit()
    db.refresh(project)
    return _brief(db, admin, kind, project, course, module)


def delete_brief(db: Session, admin: User, kind: str, parent_id: uuid.UUID) -> None:
    project, _, _ = _parent(db, admin, kind, parent_id, lock=True)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no project here")
    column = getattr(ProjectSubmission, _fk(kind))
    if db.scalar(select(func.count()).select_from(ProjectSubmission).where(column == project.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Students already started this project: it cannot be deleted")
    db.delete(project)
    db.commit()


# ============================================================== serialising
def serialize(db: Session, subs: list[ProjectSubmission], me: User) -> list[dict]:
    if not subs:
        return []
    module_ids = {s.module_project_id for s in subs if s.module_project_id}
    course_pids = {s.course_project_id for s in subs if s.course_project_id}
    module_projects = (
        {p.id: p for p in db.scalars(select(ModuleProject).where(ModuleProject.id.in_(module_ids)))} if module_ids else {}
    )
    course_projects = (
        {p.id: p for p in db.scalars(select(CourseProject).where(CourseProject.id.in_(course_pids)))} if course_pids else {}
    )
    modules = (
        {m.id: m for m in db.scalars(select(Module).where(Module.id.in_({p.module_id for p in module_projects.values()})))}
        if module_projects
        else {}
    )
    course_ids = {m.course_id for m in modules.values()} | {p.course_id for p in course_projects.values()}
    courses = {c.id: c for c in db.scalars(select(Course).where(Course.id.in_(course_ids)))}
    mentorship_ids = {s.mentorship_id for s in subs if s.mentorship_id}
    mentorships = (
        {r.id: r for r in db.scalars(select(MentorshipRequest).where(MentorshipRequest.id.in_(mentorship_ids)))}
        if mentorship_ids
        else {}
    )
    user_ids = {s.student_id for s in subs} | {s.partner_id for s in subs if s.partner_id}
    user_ids |= {r.mentor_id for r in mentorships.values()}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))}

    items = []
    for s in subs:
        if s.module_project_id:
            kind, project = "module", module_projects[s.module_project_id]
            module = modules[project.module_id]
            course = courses[module.course_id]
        else:
            kind, project, module = "course", course_projects[s.course_project_id], None
            course = courses[project.course_id]
        mentorship = mentorships.get(s.mentorship_id)
        items.append(
            {
                "id": s.id,
                "project": {
                    "kind": kind,
                    "id": project.id,
                    "module_id": module.id if module else None,
                    "module_title": module.title_json if module else None,
                    "course_id": course.id,
                    "course_code": course.code,
                    "course_title": course.title_json,
                    "deadline_at": project.deadline_at,
                },
                "status": s.status,
                "note": s.submission_note,
                "files": [
                    {
                        "id": f["id"],
                        "file_name": f["file_name"],
                        "size_bytes": f.get("size_bytes"),
                        "url": media_service.project_file_url(f["public_id"], f["version"]),
                    }
                    for f in (s.submitted_files or [])
                ],
                "student": users[s.student_id],
                "partner": users.get(s.partner_id),
                "mentorship_id": s.mentorship_id,
                "mentor": users.get(mentorship.mentor_id) if mentorship else None,
                "grade": float(s.grade) if s.grade is not None else None,
                "mentor_feedback": s.mentor_feedback,
                "submitted_at": s.submitted_at,
                "reviewed_at": s.reviewed_at,
                "receipt_hash": s.receipt_hash,
                "revision_count": s.revision_count,
                "charter_accepted": s.charter_accepted,
                "can_edit": s.student_id == me.id and s.status in EDITABLE,
            }
        )
    return items


def _project_of(db: Session, sub: ProjectSubmission):
    if sub.module_project_id:
        return "module", db.get(ModuleProject, sub.module_project_id)
    return "course", db.get(CourseProject, sub.course_project_id)


def _course_of(db: Session, kind: str, project) -> Course:
    if kind == "module":
        return db.get(Course, db.get(Module, project.module_id).course_id)
    return db.get(Course, project.course_id)


# ============================================================ reading submissions
def get_one(db: Session, me: User, submission_id: uuid.UUID) -> dict:
    """The student sees his own work. The mentor sees it once it is submitted. Anyone else: 404."""
    sub = db.get(ProjectSubmission, submission_id)
    if sub is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Submission not found")
    if sub.student_id != me.id:
        is_mentor = (
            sub.mentorship_id is not None
            and sub.status != "draft"
            and db.scalar(
                select(MentorshipRequest.id).where(
                    MentorshipRequest.id == sub.mentorship_id, MentorshipRequest.mentor_id == me.id
                )
            )
            is not None
        )
        if not is_mentor:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Submission not found")
    return serialize(db, [sub], me)[0]


def list_mine(db: Session, me: User, role: str, status_filter: str, limit: int, offset: int) -> dict:
    """role 'student' = my own projects. role 'mentor' = the projects my mentees handed in."""
    S = ProjectSubmission
    if role == "mentor":
        base = (
            select(S)
            .join(MentorshipRequest, MentorshipRequest.id == S.mentorship_id)
            .where(MentorshipRequest.mentor_id == me.id, S.status != "draft")
        )
    else:
        base = select(S).where(S.student_id == me.id)
    if status_filter != "all":
        base = base.where(S.status == status_filter)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(base.order_by(S.submitted_at.desc().nulls_last(), S.id).limit(limit).offset(offset)).all()
    return {"items": serialize(db, list(rows), me), "total": total, "limit": limit, "offset": offset}


# ================================================================== draft
def _open_project(db: Session, me: User, kind: str, project_id: uuid.UUID):
    project = db.get(ModuleProject if kind == "module" else CourseProject, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    course = _course_of(db, kind, project)
    if not course.is_published and me.role != "admin":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    enrollments.require_reader(db, me, course.id)
    return project, course


def _check_partner(db: Session, me: User, course: Course, partner_id: uuid.UUID | None) -> uuid.UUID | None:
    if partner_id is None:
        return None
    if partner_id == me.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "You cannot be your own partner")
    partner = db.get(User, partner_id)
    enrollment = enrollments.get_enrollment(db, partner_id, course.id)
    if partner is None or not partner.is_active or enrollment is None or enrollment.status not in READER_STATES:
        raise HTTPException(status.HTTP_409_CONFLICT, "Your partner must be enrolled in this course")
    return partner_id


def save_draft(db: Session, me: User, kind: str, project_id: uuid.UUID, data) -> tuple[dict, list[str]]:
    """Creates the draft on first save, then updates it. Returns (submission, files removed from Cloudinary)."""
    project, course = _open_project(db, me, kind, project_id)
    if data.new_files and not settings.cloudinary_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File upload is not configured")
    column = getattr(ProjectSubmission, _fk(kind))
    sub = db.scalar(
        select(ProjectSubmission).where(ProjectSubmission.student_id == me.id, column == project.id).with_for_update()
    )
    if sub is None:
        sub = ProjectSubmission(student_id=me.id, **{_fk(kind): project.id})
        db.add(sub)
        try:
            db.flush()
        except IntegrityError:  # two first saves at the same moment
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Please try again")
    elif sub.status not in EDITABLE:
        raise HTTPException(status.HTTP_409_CONFLICT, "This project was already submitted: it can no longer be edited")

    sub.submission_note = data.note
    sub.partner_id = _check_partner(db, me, course, data.partner_id)

    current = list(sub.submitted_files or [])
    to_remove = {str(i) for i in data.remove_file_ids}
    removed = [f["public_id"] for f in current if f["id"] in to_remove]
    kept = [f for f in current if f["id"] not in to_remove]
    known = {f["public_id"] for f in kept}
    prefix = media_service.project_prefix(me.id)
    for item in data.new_files:
        if not item.public_id.startswith(prefix) or not media_service.verify_upload_response(
            item.public_id, item.version, item.signature
        ):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid upload")
        if item.public_id in known:
            raise HTTPException(status.HTTP_409_CONFLICT, "This file is already attached")
        known.add(item.public_id)
        kept.append(
            {
                "id": str(uuid.uuid4()),
                "public_id": item.public_id,
                "version": item.version,
                "file_name": item.file_name,
                "size_bytes": item.size_bytes,
            }
        )
    if len(kept) > MAX_FILES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"At most {MAX_FILES} files per project")
    sub.submitted_files = kept  # a NEW list, so the database notices the change
    db.commit()
    db.refresh(sub)
    return serialize(db, [sub], me)[0], removed


# ================================================================= submit
def _receipt(sub: ProjectSubmission, kind: str, project_id: uuid.UUID, at: datetime) -> str:
    """SHA-256 of what was handed in + the SERVER time: proof of the date and the content."""
    payload = {
        "student": str(sub.student_id),
        "kind": kind,
        "project": str(project_id),
        "revision": sub.revision_count,
        "note": sub.submission_note or "",
        "files": [[f["public_id"], f["version"], f["size_bytes"], f["file_name"]] for f in (sub.submitted_files or [])],
        "at": at.isoformat(),
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def submit(db: Session, me: User, submission_id: uuid.UUID, mentorship_id: uuid.UUID) -> dict:
    sub = db.scalar(
        select(ProjectSubmission)
        .where(ProjectSubmission.id == submission_id, ProjectSubmission.student_id == me.id)
        .with_for_update()
    )
    if sub is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Submission not found")
    if sub.status not in EDITABLE:
        raise HTTPException(status.HTTP_409_CONFLICT, "This project was already submitted")
    kind, project = _project_of(db, sub)
    course = _course_of(db, kind, project)
    first = sub.status == "draft"
    now = _now()
    # the deadline applies to the first hand-in: a revision asked by the mentor is always allowed
    if first and project.deadline_at is not None and project.deadline_at < now:
        raise HTTPException(status.HTTP_409_CONFLICT, "The deadline has passed")
    if not first and sub.revision_count >= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only one revision is allowed")
    if not sub.submission_note and not sub.submitted_files:
        raise HTTPException(status.HTTP_409_CONFLICT, "Add a note or a file before submitting")
    mentorship = db.scalar(
        select(MentorshipRequest).where(
            MentorshipRequest.id == mentorship_id,
            MentorshipRequest.student_id == me.id,
            MentorshipRequest.course_id == course.id,
            MentorshipRequest.status == "accepted",
        )
    )
    if mentorship is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Choose one of your active mentors for this course")

    sub.mentorship_id = mentorship.id
    sub.charter_accepted = True
    sub.status = "pending"
    sub.submitted_at = now
    sub.reviewed_at = None
    sub.grade = None  # the previous review (if any) is replaced by the next one
    if not first:
        sub.revision_count += 1
    sub.receipt_hash = _receipt(sub, kind, project.id, now)
    try:
        db.commit()
    except DBAPIError as exc:  # the database trigger refused
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _rule_message(exc))
    db.refresh(sub)
    activity.notify_mentorship(db, "assignment", mentorship.mentor_id, me, mentorship.id, course.code, event="project_submitted")
    return serialize(db, [sub], me)[0]


# ================================================================== review
def review(db: Session, me: User, submission_id: uuid.UUID, data) -> dict:
    sub = db.scalar(select(ProjectSubmission).where(ProjectSubmission.id == submission_id).with_for_update())
    mentorship = db.get(MentorshipRequest, sub.mentorship_id) if sub is not None and sub.mentorship_id else None
    if sub is None or mentorship is None or mentorship.mentor_id != me.id or sub.status == "draft":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Submission not found")
    if sub.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "This project is not waiting for a review")
    if data.decision == "changes_requested" and sub.revision_count >= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "The student already revised once: approve or reject this project")
    # a project handed in before the mentorship ended is still owed its review
    sub.status = data.decision
    sub.grade = data.grade
    sub.mentor_feedback = data.feedback
    sub.reviewed_at = _now()
    db.commit()
    db.refresh(sub)
    kind, project = _project_of(db, sub)
    course = _course_of(db, kind, project)
    activity.notify_mentorship(db, "project_reviewed", sub.student_id, me, mentorship.id, course.code, event="project_reviewed")
    return serialize(db, [sub], me)[0]