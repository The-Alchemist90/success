import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Course,
    Enrollment,
    MentorChatMessage,
    MentorCourse,
    MentorProfile,
    MentorshipAssignment,
    MentorshipMilestone,
    MentorshipRequest,
    ProjectSubmission,
    User,
    UserBlock,
)
from app.services import activity_service as activity
from app.services.enrollment_service import READER_STATES

NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Mentorship not found")
STATUS_GROUPS = {"pending": ("pending",), "accepted": ("accepted",), "history": ("rejected", "ended")}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rule_message(exc: DBAPIError) -> str:
    """When the database trigger refuses, it explains in plain English which rule was broken."""
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diag, "message_primary", None) or "This request breaks a mentoring rule"


def _enrolled(db: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> bool:
    current = db.scalar(
        select(Enrollment.status).where(Enrollment.student_id == user_id, Enrollment.course_id == course_id)
    )
    return current in READER_STATES


def _blocked(db: Session, a: uuid.UUID, b: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(UserBlock.blocker_id)
            .where(
                or_(
                    and_(UserBlock.blocker_id == a, UserBlock.blocked_id == b),
                    and_(UserBlock.blocker_id == b, UserBlock.blocked_id == a),
                )
            )
            .limit(1)
        )
        is not None
    )


# ================================================================ finding / showing
def get_for_participant(db: Session, me: User, request_id: uuid.UUID, *, lock: bool = False) -> MentorshipRequest:
    """Only the two people of a mentorship can see it. Anyone else gets a plain 404."""
    stmt = select(MentorshipRequest).where(MentorshipRequest.id == request_id)
    if lock:
        stmt = stmt.with_for_update()
    request = db.scalar(stmt)
    if request is None or me.id not in (request.student_id, request.mentor_id):
        raise NOT_FOUND
    return request


def serialize(db: Session, requests: list[MentorshipRequest], me: User) -> list[dict]:
    if not requests:
        return []
    user_ids = {r.student_id for r in requests} | {r.mentor_id for r in requests}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))}
    courses = {c.id: c for c in db.scalars(select(Course).where(Course.id.in_({r.course_id for r in requests})))}
    unread = dict(
        db.execute(
            select(MentorChatMessage.mentorship_id, func.count())
            .where(
                MentorChatMessage.mentorship_id.in_([r.id for r in requests]),
                MentorChatMessage.sender_id != me.id,
                MentorChatMessage.read_at.is_(None),
            )
            .group_by(MentorChatMessage.mentorship_id)
        ).all()
    )
    ids = [r.id for r in requests]
    to_review = dict(
        db.execute(
            select(MentorshipAssignment.mentorship_id, func.count())
            .where(MentorshipAssignment.mentorship_id.in_(ids), MentorshipAssignment.status == "submitted")
            .group_by(MentorshipAssignment.mentorship_id)
        ).all()
    )
    projects = dict(
        db.execute(
            select(ProjectSubmission.mentorship_id, func.count())
            .where(ProjectSubmission.mentorship_id.in_(ids), ProjectSubmission.status == "pending")
            .group_by(ProjectSubmission.mentorship_id)
        ).all()
    )
    progress = {
        row[0]: (row[1], row[2])
        for row in db.execute(
            select(
                MentorshipMilestone.mentorship_id,
                func.count(),
                func.count().filter(MentorshipMilestone.status == "validated"),
            )
            .where(MentorshipMilestone.mentorship_id.in_(ids))
            .group_by(MentorshipMilestone.mentorship_id)
        ).all()
    }
    items = []
    for r in requests:
        course = courses[r.course_id]
        items.append(
            {
                "id": r.id,
                "my_role": "mentor" if r.mentor_id == me.id else "student",
                "status": r.status,
                "course": {"id": course.id, "code": course.code, "title": course.title_json},
                "mentor": users[r.mentor_id],
                "student": users[r.student_id],
                "objectives": r.objectives_text,
                "message": r.message_text,
                "requested_at": r.requested_at,
                "responded_at": r.responded_at,
                "ended_at": r.ended_at,
                "ended_reason": r.ended_reason,
                "unread_messages": unread.get(r.id, 0),
                "assignments_to_review": to_review.get(r.id, 0),
                "projects_to_review": projects.get(r.id, 0),
                "milestones_total": progress.get(r.id, (0, 0))[0],
                "milestones_done": progress.get(r.id, (0, 0))[1],
            }
        )
    return items


def get_one(db: Session, me: User, request_id: uuid.UUID) -> dict:
    return serialize(db, [get_for_participant(db, me, request_id)], me)[0]


def list_mine(db: Session, me: User, role: str, status_filter: str, limit: int, offset: int) -> dict:
    """role 'student' = my mentors (I asked). role 'mentor' = my mentees (they asked me)."""
    column = MentorshipRequest.mentor_id if role == "mentor" else MentorshipRequest.student_id
    conditions = [column == me.id]
    if status_filter != "all":
        conditions.append(MentorshipRequest.status.in_(STATUS_GROUPS[status_filter]))
    total = db.scalar(select(func.count()).select_from(MentorshipRequest).where(*conditions)) or 0
    rows = db.scalars(
        select(MentorshipRequest)
        .where(*conditions)
        .order_by(MentorshipRequest.requested_at.desc(), MentorshipRequest.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {"items": serialize(db, list(rows), me), "total": total, "limit": limit, "offset": offset}


# ====================================================================== create
def create_request(db: Session, me: User, data) -> dict:
    if data.mentor_id == me.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot ask yourself to mentor you")
    mentor = db.get(User, data.mentor_id)
    if mentor is None or not mentor.is_active or _blocked(db, me.id, mentor.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mentor not found")
    course = db.get(Course, data.course_id)
    if course is None or not course.is_published:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")
    if not _enrolled(db, me.id, course.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Enroll in this course first")
    if (mentor.academic_level or 0) <= (me.academic_level or 0):
        raise HTTPException(status.HTTP_409_CONFLICT, "A mentor must be at a higher level than you")
    if db.get(MentorCourse, (mentor.id, course.id)) is None or not _enrolled(db, mentor.id, course.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "This student does not mentor this course")
    profile = db.get(MentorProfile, mentor.id)
    if profile is not None and not profile.is_available:
        raise HTTPException(status.HTTP_409_CONFLICT, "This mentor is not accepting requests")
    already = db.scalar(
        select(MentorshipRequest.id).where(
            MentorshipRequest.student_id == me.id,
            MentorshipRequest.mentor_id == mentor.id,
            MentorshipRequest.course_id == course.id,
            MentorshipRequest.status.in_(("pending", "accepted")),
        )
    )
    if already:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You already have a pending or active request with this mentor for this course"
        )

    request = MentorshipRequest(
        student_id=me.id,
        mentor_id=mentor.id,
        course_id=course.id,
        objectives_text=data.objectives,
        message_text=data.message,
    )
    db.add(request)
    try:
        db.commit()
    except IntegrityError:  # two clicks at the same moment
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You already have a request with this mentor for this course")
    except DBAPIError as exc:  # the database trigger refused
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _rule_message(exc))
    db.refresh(request)
    activity.notify_mentorship(db, "mentorship_request", mentor.id, me, request.id, course.code)
    return serialize(db, [request], me)[0]


# ============================================================== answer / end / cancel
def accept(db: Session, me: User, request_id: uuid.UUID) -> dict:
    request = get_for_participant(db, me, request_id, lock=True)
    if request.mentor_id != me.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the mentor can accept a request")
    if request.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "This request was already answered")
    if not _enrolled(db, me.id, request.course_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "You are no longer enrolled in this course")
    if not _enrolled(db, request.student_id, request.course_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "The student left this course")
    request.status = "accepted"
    request.responded_at = _now()
    try:
        db.commit()  # the trigger re-checks everything, including the mentor's optional limit
    except DBAPIError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _rule_message(exc))
    db.refresh(request)
    course = db.get(Course, request.course_id)
    activity.notify_mentorship(db, "mentorship_accepted", request.student_id, me, request.id, course.code)
    return serialize(db, [request], me)[0]


def reject(db: Session, me: User, request_id: uuid.UUID) -> dict:
    request = get_for_participant(db, me, request_id, lock=True)
    if request.mentor_id != me.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the mentor can reject a request")
    if request.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "This request was already answered")
    request.status = "rejected"
    request.responded_at = _now()
    db.commit()
    db.refresh(request)
    course = db.get(Course, request.course_id)
    activity.notify_mentorship(db, "mentorship_rejected", request.student_id, me, request.id, course.code)
    return serialize(db, [request], me)[0]


def end(db: Session, me: User, request_id: uuid.UUID, reason: str | None) -> dict:
    """Either side can end an accepted mentorship."""
    request = get_for_participant(db, me, request_id, lock=True)
    if request.status != "accepted":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an active mentorship can be ended")
    request.status = "ended"
    request.ended_at = _now()
    request.ended_reason = reason
    db.commit()
    db.refresh(request)
    other = request.student_id if request.mentor_id == me.id else request.mentor_id
    course = db.get(Course, request.course_id)
    activity.notify_mentorship(db, "system", other, me, request.id, course.code, event="mentorship_ended")
    return serialize(db, [request], me)[0]


def cancel(db: Session, me: User, request_id: uuid.UUID) -> None:
    """The student withdraws a request that is still pending."""
    request = get_for_participant(db, me, request_id, lock=True)
    if request.student_id != me.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the student can withdraw a request")
    if request.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a pending request can be withdrawn")
    db.delete(request)
    db.commit()