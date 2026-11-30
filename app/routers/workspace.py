import uuid

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user
from app.models import User
from app.routers.posts import user_key
from app.schemas.mentorship import (
    AssignmentIn,
    AssignmentOut,
    AssignmentReviewIn,
    AssignmentSubmitIn,
    AssignmentUpdate,
    MentorMessageIn,
    MentorMessageOut,
    MentorMessagePage,
    MilestoneIn,
    MilestoneOut,
    MilestoneUpdate,
    ReviewIn,
    ReviewOut,
    SeenOut,
    SessionIn,
    SessionOut,
    SessionUpdate,
)
from app.services import workspace_service as svc

router = APIRouter(prefix="/mentorships", tags=["Mentorship workspace"])
NO_CONTENT = status.HTTP_204_NO_CONTENT


# ================================================================== chat
@router.get("/{mentorship_id}/messages", response_model=MentorMessagePage)
def read_messages(
    mentorship_id: uuid.UUID,
    limit: int = Query(default=30, ge=1, le=60),
    before: str | None = Query(default=None, max_length=200, description="load OLDER messages"),
    after: str | None = Query(default=None, max_length=200, description="load only NEWER messages (polling)"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_messages(db, user, mentorship_id, limit, before, after)


@router.post("/{mentorship_id}/messages", response_model=MentorMessageOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("60/minute", key_func=user_key)
def send_message(
    request: Request,
    mentorship_id: uuid.UUID,
    data: MentorMessageIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.send_message(db, user, mentorship_id, data.content)

@router.post("/{mentorship_id}/read", status_code=NO_CONTENT)
def read_thread(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.mark_read(db, user, mentorship_id)
    return Response(status_code=NO_CONTENT)

@router.get("/{mentorship_id}/seen", response_model=SeenOut)
def read_seen(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.seen_until(db, user, mentorship_id)


# ============================================================== sessions
@router.get("/{mentorship_id}/sessions", response_model=list[SessionOut])
def read_sessions(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.list_sessions(db, user, mentorship_id)


@router.post("/{mentorship_id}/sessions", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def add_session(mentorship_id: uuid.UUID, data: SessionIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.create_session(db, user, mentorship_id, data)


@router.patch("/{mentorship_id}/sessions/{session_id}", response_model=SessionOut)
def edit_session(
    mentorship_id: uuid.UUID,
    session_id: uuid.UUID,
    data: SessionUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.update_session(db, user, mentorship_id, session_id, data.model_dump(exclude_unset=True))


@router.delete("/{mentorship_id}/sessions/{session_id}", status_code=NO_CONTENT)
def remove_session(
    mentorship_id: uuid.UUID, session_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    svc.delete_session(db, user, mentorship_id, session_id)
    return Response(status_code=NO_CONTENT)


# ============================================================ assignments
@router.get("/{mentorship_id}/assignments", response_model=list[AssignmentOut])
def read_assignments(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.list_assignments(db, user, mentorship_id)


@router.post("/{mentorship_id}/assignments", response_model=AssignmentOut, status_code=status.HTTP_201_CREATED)
def add_assignment(
    mentorship_id: uuid.UUID, data: AssignmentIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    return svc.create_assignment(db, user, mentorship_id, data)


@router.patch("/{mentorship_id}/assignments/{assignment_id}", response_model=AssignmentOut)
def edit_assignment(
    mentorship_id: uuid.UUID,
    assignment_id: uuid.UUID,
    data: AssignmentUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.update_assignment(db, user, mentorship_id, assignment_id, data.model_dump(exclude_unset=True))


@router.delete("/{mentorship_id}/assignments/{assignment_id}", status_code=NO_CONTENT)
def remove_assignment(
    mentorship_id: uuid.UUID, assignment_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    svc.delete_assignment(db, user, mentorship_id, assignment_id)
    return Response(status_code=NO_CONTENT)


@router.post("/{mentorship_id}/assignments/{assignment_id}/submit", response_model=AssignmentOut)
def submit_assignment(
    mentorship_id: uuid.UUID,
    assignment_id: uuid.UUID,
    data: AssignmentSubmitIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.submit_assignment(db, user, mentorship_id, assignment_id, data.text)


@router.post("/{mentorship_id}/assignments/{assignment_id}/review", response_model=AssignmentOut)
def review_assignment(
    mentorship_id: uuid.UUID,
    assignment_id: uuid.UUID,
    data: AssignmentReviewIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.review_assignment(db, user, mentorship_id, assignment_id, data)


# ============================================================= milestones
@router.get("/{mentorship_id}/milestones", response_model=list[MilestoneOut])
def read_milestones(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.list_milestones(db, user, mentorship_id)


@router.post("/{mentorship_id}/milestones", response_model=MilestoneOut, status_code=status.HTTP_201_CREATED)
def add_milestone(
    mentorship_id: uuid.UUID, data: MilestoneIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    return svc.create_milestone(db, user, mentorship_id, data)


@router.patch("/{mentorship_id}/milestones/{milestone_id}", response_model=MilestoneOut)
def edit_milestone(
    mentorship_id: uuid.UUID,
    milestone_id: uuid.UUID,
    data: MilestoneUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.update_milestone(db, user, mentorship_id, milestone_id, data.model_dump(exclude_unset=True))


@router.delete("/{mentorship_id}/milestones/{milestone_id}", status_code=NO_CONTENT)
def remove_milestone(
    mentorship_id: uuid.UUID, milestone_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    svc.delete_milestone(db, user, mentorship_id, milestone_id)
    return Response(status_code=NO_CONTENT)


# ================================================================= review
@router.get("/{mentorship_id}/review", response_model=ReviewOut | None)
def read_review(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.read_review(db, user, mentorship_id)


@router.post("/{mentorship_id}/review", response_model=ReviewOut, status_code=status.HTTP_201_CREATED)
def rate_mentor(mentorship_id: uuid.UUID, data: ReviewIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.rate_mentor(db, user, mentorship_id, data)