import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user
from app.models import User
from app.routers.posts import user_key
from app.schemas.content import Page
from app.schemas.mentorship import EndIn, MentorshipOut, MentorshipRequestIn
from app.services import mentorship_service as svc

router = APIRouter(prefix="/mentorships", tags=["Mentorships"])


@router.post("", response_model=MentorshipOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("20/hour", key_func=user_key)
def create_request(
    request: Request,
    data: MentorshipRequestIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.create_request(db, user, data)


@router.get("", response_model=Page[MentorshipOut])
def list_mine(
    role: Literal["student", "mentor"] = Query(default="student", description="student = my mentors, mentor = my mentees"),
    status_filter: Literal["pending", "accepted", "history", "all"] = Query(default="all", alias="status"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_mine(db, user, role, status_filter, limit, offset)


@router.get("/{mentorship_id}", response_model=MentorshipOut)
def read_one(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.get_one(db, user, mentorship_id)


@router.post("/{mentorship_id}/accept", response_model=MentorshipOut)
def accept(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.accept(db, user, mentorship_id)


@router.post("/{mentorship_id}/reject", response_model=MentorshipOut)
def reject(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.reject(db, user, mentorship_id)


@router.post("/{mentorship_id}/end", response_model=MentorshipOut)
def end(
    mentorship_id: uuid.UUID,
    data: EndIn | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.end(db, user, mentorship_id, data.reason if data else None)


@router.delete("/{mentorship_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel(mentorship_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.cancel(db, user, mentorship_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)