import base64
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    MentorChatMessage,
    MentorReview,
    MentorshipAssignment,
    MentorshipMilestone,
    MentorshipRequest,
    MentorshipSession,
    User,
)
from app.services import activity_service as activity
from app.services.mentorship_service import _blocked, get_for_participant


def _now() -> datetime:
    return datetime.now(timezone.utc)


def open_space(
    db: Session,
    me: User,
    mentorship_id: uuid.UUID,
    *,
    write: bool = False,
    role: str | None = None,
    lock: bool = False,
) -> MentorshipRequest:
    """The workspace belongs to the two people of an ACCEPTED mentorship (read-only once it ended)."""
    request = get_for_participant(db, me, mentorship_id, lock=lock)
    if request.status in ("pending", "rejected"):
        raise HTTPException(status.HTTP_409_CONFLICT, "The workspace opens once the mentor accepts the request")
    if role == "mentor" and request.mentor_id != me.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the mentor can do this")
    if role == "student" and request.student_id != me.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the student can do this")
    if write and request.status != "accepted":
        raise HTTPException(status.HTTP_409_CONFLICT, "This mentorship has ended: its workspace is now read-only")
    return request


def _apply(obj, changes: dict, required: tuple[str, ...]) -> None:
    for name, value in changes.items():
        if value is None and name in required:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"'{name}' cannot be empty")
        setattr(obj, name, value)


# ======================================================================== chat
def _cursor(message: MentorChatMessage) -> str:
    return base64.urlsafe_b64encode(f"{message.sent_at.isoformat()}|{message.id}".encode()).decode()


def _parse(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        stamp, ident = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
        return datetime.fromisoformat(stamp), uuid.UUID(ident)
    except Exception:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Invalid cursor")


def _message(message: MentorChatMessage, me: User) -> dict:
    return {
        "id": message.id,
        "mine": message.sender_id == me.id,
        "content": message.content_text,
        "sent_at": message.sent_at,
        "read_at": message.read_at,
    }

def list_messages(db: Session, me: User, mentorship_id: uuid.UUID, limit: int, before: str | None, after: str | None) -> dict:
    open_space(db, me, mentorship_id)
    M = MentorChatMessage
    base = select(M).where(M.mentorship_id == mentorship_id)
    more_older = False
    if after:  # polling: only what is NEWER than the last message the page already has
        stamp, ident = _parse(after)
        items = list(
            db.scalars(base.where(tuple_(M.sent_at, M.id) > (stamp, ident)).order_by(M.sent_at, M.id).limit(limit))
        )
    else:  # first load, or "load older"
        query = base
        if before:
            stamp, ident = _parse(before)
            query = query.where(tuple_(M.sent_at, M.id) < (stamp, ident))
        rows = list(db.scalars(query.order_by(M.sent_at.desc(), M.id.desc()).limit(limit + 1)))
        more_older = len(rows) > limit
        items = list(reversed(rows[:limit]))
    return {
        "items": [_message(m, me) for m in items],
        "next_cursor": _cursor(items[0]) if more_older and items else None,
        "latest_cursor": _cursor(items[-1]) if items else None,
    }


def send_message(db: Session, me: User, mentorship_id: uuid.UUID, content: str) -> dict:
    request = open_space(db, me, mentorship_id, write=True)
    other = request.student_id if request.mentor_id == me.id else request.mentor_id
    if _blocked(db, me.id, other):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot message this person")
    message = MentorChatMessage(mentorship_id=request.id, sender_id=me.id, content_text=content)
    db.add(message)
    db.commit()
    db.refresh(message)
    return _message(message, me)

def mark_read(db: Session, me: User, mentorship_id: uuid.UUID) -> None:
    """Everything the other person wrote is now 'seen'. Allowed even after the mentorship ended."""
    request = open_space(db, me, mentorship_id)
    db.execute(
        update(MentorChatMessage)
        .where(
            MentorChatMessage.mentorship_id == request.id,
            MentorChatMessage.sender_id != me.id,
            MentorChatMessage.read_at.is_(None),
        )
        .values(read_at=func.now())
    )
    db.commit()

def seen_until(db: Session, me: User, mentorship_id: uuid.UUID) -> dict:
    """The date of my newest message that the other person has opened (None = nothing seen yet)."""
    request = open_space(db, me, mentorship_id)
    latest = db.scalar(
        select(func.max(MentorChatMessage.sent_at)).where(
            MentorChatMessage.mentorship_id == request.id,
            MentorChatMessage.sender_id == me.id,
            MentorChatMessage.read_at.is_not(None),
        )
    )
    return {"seen_until": latest}


# ===================================================================== sessions
def _session(s: MentorshipSession) -> dict:
    return {
        "id": s.id,
        "scheduled_at": s.scheduled_at,
        "duration_minutes": s.duration_minutes,
        "location": s.location,
        "notes": s.notes,
        "status": s.status,
        "created_at": s.created_at,
    }


def _get_session(db: Session, request: MentorshipRequest, session_id: uuid.UUID) -> MentorshipSession:
    session = db.get(MentorshipSession, session_id)
    if session is None or session.mentorship_id != request.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    return session


def list_sessions(db: Session, me: User, mentorship_id: uuid.UUID) -> list[dict]:
    open_space(db, me, mentorship_id)
    rows = db.scalars(
        select(MentorshipSession)
        .where(MentorshipSession.mentorship_id == mentorship_id)
        .order_by(MentorshipSession.scheduled_at, MentorshipSession.id)
    )
    return [_session(s) for s in rows]


def create_session(db: Session, me: User, mentorship_id: uuid.UUID, data) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    session = MentorshipSession(
        mentorship_id=request.id,
        scheduled_at=data.scheduled_at,
        duration_minutes=data.duration_minutes,
        location=data.location,
        notes=data.notes,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return _session(session)


def update_session(db: Session, me: User, mentorship_id: uuid.UUID, session_id: uuid.UUID, changes: dict) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    session = _get_session(db, request, session_id)
    _apply(session, changes, ("scheduled_at", "duration_minutes", "status"))
    if session.status == "done" and session.scheduled_at > _now():
        raise HTTPException(status.HTTP_409_CONFLICT, "A session can only be marked done once it has started")
    db.commit()
    db.refresh(session)
    return _session(session)


def delete_session(db: Session, me: User, mentorship_id: uuid.UUID, session_id: uuid.UUID) -> None:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    session = _get_session(db, request, session_id)
    if session.status == "done":
        raise HTTPException(status.HTTP_409_CONFLICT, "A completed session counts in your volunteer hours and cannot be deleted")
    db.delete(session)
    db.commit()


def volunteer_hours(db: Session, me: User) -> dict:
    """Total of the sessions the mentor marked as done (for a civic attestation)."""
    minutes, count = db.execute(
        select(func.coalesce(func.sum(MentorshipSession.duration_minutes), 0), func.count(MentorshipSession.id))
        .select_from(MentorshipSession)
        .join(MentorshipRequest, MentorshipRequest.id == MentorshipSession.mentorship_id)
        .where(MentorshipRequest.mentor_id == me.id, MentorshipSession.status == "done")
    ).one()
    minutes = int(minutes)
    return {"minutes": minutes, "hours": round(minutes / 60, 1), "sessions": count}


# =================================================================== assignments
def _assignment(a: MentorshipAssignment) -> dict:
    return {
        "id": a.id,
        "title": a.title,
        "instructions": a.instructions,
        "due_at": a.due_at,
        "status": a.status,
        "submission_text": a.submission_text,
        "submitted_at": a.submitted_at,
        "grade": float(a.grade) if a.grade is not None else None,
        "feedback": a.feedback,
        "reviewed_at": a.reviewed_at,
        "created_at": a.created_at,
    }


def _get_assignment(db: Session, request: MentorshipRequest, assignment_id: uuid.UUID) -> MentorshipAssignment:
    assignment = db.get(MentorshipAssignment, assignment_id)
    if assignment is None or assignment.mentorship_id != request.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Assignment not found")
    return assignment


def list_assignments(db: Session, me: User, mentorship_id: uuid.UUID) -> list[dict]:
    open_space(db, me, mentorship_id)
    rows = db.scalars(
        select(MentorshipAssignment)
        .where(MentorshipAssignment.mentorship_id == mentorship_id)
        .order_by(MentorshipAssignment.created_at.desc(), MentorshipAssignment.id)
    )
    return [_assignment(a) for a in rows]


def create_assignment(db: Session, me: User, mentorship_id: uuid.UUID, data) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    assignment = MentorshipAssignment(
        mentorship_id=request.id, title=data.title, instructions=data.instructions, due_at=data.due_at
    )
    db.add(assignment)
    db.commit()
    db.refresh(assignment)
    activity.notify_mentorship(db, "assignment", request.student_id, me, request.id, assignment.title, event="assignment_created")
    return _assignment(assignment)


def update_assignment(db: Session, me: User, mentorship_id: uuid.UUID, assignment_id: uuid.UUID, changes: dict) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    assignment = _get_assignment(db, request, assignment_id)
    if assignment.status != "assigned":
        raise HTTPException(status.HTTP_409_CONFLICT, "The student already answered: this assignment can no longer be edited")
    _apply(assignment, changes, ("title",))
    db.commit()
    db.refresh(assignment)
    return _assignment(assignment)


def delete_assignment(db: Session, me: User, mentorship_id: uuid.UUID, assignment_id: uuid.UUID) -> None:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    assignment = _get_assignment(db, request, assignment_id)
    if assignment.status != "assigned":
        raise HTTPException(status.HTTP_409_CONFLICT, "The student already answered: this assignment cannot be deleted")
    db.delete(assignment)
    db.commit()


def submit_assignment(db: Session, me: User, mentorship_id: uuid.UUID, assignment_id: uuid.UUID, text: str) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="student")
    assignment = _get_assignment(db, request, assignment_id)
    if assignment.status == "reviewed":
        raise HTTPException(status.HTTP_409_CONFLICT, "This assignment was already graded")
    if assignment.due_at is not None and assignment.due_at < _now():
        raise HTTPException(status.HTTP_409_CONFLICT, "The deadline has passed")
    assignment.submission_text = text  # the student may improve his answer until it is graded
    assignment.status = "submitted"
    assignment.submitted_at = _now()
    db.commit()
    db.refresh(assignment)
    activity.notify_mentorship(db, "assignment", request.mentor_id, me, request.id, assignment.title, event="assignment_submitted")
    return _assignment(assignment)


def review_assignment(db: Session, me: User, mentorship_id: uuid.UUID, assignment_id: uuid.UUID, data) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    assignment = _get_assignment(db, request, assignment_id)
    if assignment.status == "assigned":
        raise HTTPException(status.HTTP_409_CONFLICT, "The student has not answered yet")
    if assignment.status == "reviewed":
        raise HTTPException(status.HTTP_409_CONFLICT, "This assignment was already graded")
    assignment.grade = data.grade
    assignment.feedback = data.feedback
    assignment.status = "reviewed"
    assignment.reviewed_at = _now()
    db.commit()
    db.refresh(assignment)
    activity.notify_mentorship(db, "assignment", request.student_id, me, request.id, assignment.title, event="assignment_reviewed")
    return _assignment(assignment)


# ==================================================================== milestones
def _milestone(m: MentorshipMilestone) -> dict:
    return {
        "id": m.id,
        "title": m.title,
        "description": m.description,
        "position": m.position,
        "status": m.status,
        "due_at": m.due_at,
        "validated_at": m.validated_at,
        "created_at": m.created_at,
    }


def _get_milestone(db: Session, request: MentorshipRequest, milestone_id: uuid.UUID) -> MentorshipMilestone:
    milestone = db.get(MentorshipMilestone, milestone_id)
    if milestone is None or milestone.mentorship_id != request.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Milestone not found")
    return milestone


def list_milestones(db: Session, me: User, mentorship_id: uuid.UUID) -> list[dict]:
    open_space(db, me, mentorship_id)
    rows = db.scalars(
        select(MentorshipMilestone)
        .where(MentorshipMilestone.mentorship_id == mentorship_id)
        .order_by(MentorshipMilestone.position, MentorshipMilestone.created_at)
    )
    return [_milestone(m) for m in rows]


def create_milestone(db: Session, me: User, mentorship_id: uuid.UUID, data) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="mentor", lock=True)
    last = db.scalar(select(func.max(MentorshipMilestone.position)).where(MentorshipMilestone.mentorship_id == request.id))
    milestone = MentorshipMilestone(
        mentorship_id=request.id,
        title=data.title,
        description=data.description,
        due_at=data.due_at,
        position=(last or 0) + 1,
    )
    db.add(milestone)
    db.commit()
    db.refresh(milestone)
    return _milestone(milestone)


def update_milestone(db: Session, me: User, mentorship_id: uuid.UUID, milestone_id: uuid.UUID, changes: dict) -> dict:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    milestone = _get_milestone(db, request, milestone_id)
    _apply(milestone, changes, ("title", "status"))
    if "status" in changes:  # the database wants a date as soon as a milestone is validated
        milestone.validated_at = (milestone.validated_at or _now()) if milestone.status == "validated" else None
    db.commit()
    db.refresh(milestone)
    return _milestone(milestone)


def delete_milestone(db: Session, me: User, mentorship_id: uuid.UUID, milestone_id: uuid.UUID) -> None:
    request = open_space(db, me, mentorship_id, write=True, role="mentor")
    db.delete(_get_milestone(db, request, milestone_id))
    db.commit()


# ======================================================================= review
def _review(r: MentorReview) -> dict:
    return {"rating": r.rating, "comment": r.comment, "created_at": r.created_at}


def rate_mentor(db: Session, me: User, mentorship_id: uuid.UUID, data) -> dict:
    request = open_space(db, me, mentorship_id, role="student")
    if request.status != "ended":
        raise HTTPException(status.HTTP_409_CONFLICT, "You can rate your mentor once the mentorship has ended")
    review = MentorReview(mentorship_id=request.id, rating=data.rating, comment=data.comment)
    db.add(review)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You already rated this mentor")
    db.refresh(review)
    return _review(review)


def read_review(db: Session, me: User, mentorship_id: uuid.UUID) -> dict | None:
    request = open_space(db, me, mentorship_id)
    review = db.scalar(select(MentorReview).where(MentorReview.mentorship_id == request.id))
    return _review(review) if review else None