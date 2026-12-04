import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user
from app.models import User
from app.routers.posts import user_key
from app.schemas.auth import MessageOut
from app.schemas.community import (
    CommunityCard,
    CommunityCreate,
    CommunityDetail,
    CommunityUpdate,
    CommunityMessageIn,
    CommunityMessageOut,
    CommunityMessagePage,
    SummaryOut,
    JoinPolicy,
    MemberOut,
    RoleIn,
)
from app.schemas.content import Page
from app.services import community_service as svc

router = APIRouter(prefix="/communities", tags=["Communities"])
NO_CONTENT = status.HTTP_204_NO_CONTENT


@router.post("", response_model=CommunityDetail, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/day", key_func=user_key)
def create_community(request: Request, data: CommunityCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.create(db, user, data)


@router.get("", response_model=Page[CommunityCard])
def discover_communities(
    scope: Literal["all", "mine", "pending", "managed"] = Query(default="all"),
    q: str | None = Query(default=None, max_length=100, description="Name, description or course"),
    course_id: uuid.UUID | None = Query(default=None),
    campus: str | None = Query(default=None, max_length=100),
    policy: JoinPolicy | None = Query(default=None),
    has_tutor: bool = Query(default=False),
    sort: Literal["relevance", "members", "newest"] = Query(default="relevance"),
    limit: int = Query(default=12, ge=1, le=30),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.discover(
        db, user, scope=scope, q=q.strip() if q else None, course_id=course_id, campus=campus,
        policy=policy, has_tutor=has_tutor, sort=sort, limit=limit, offset=offset,
    )
@router.get("/summary", response_model=SummaryOut)
def read_summary(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.summary(db, user)

@router.get("/{community_id}", response_model=CommunityDetail)
def read_community(community_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.detail(db, user, community_id)


@router.patch("/{community_id}", response_model=CommunityDetail)
def update_community(community_id: uuid.UUID, data: CommunityUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.update(db, user, community_id, data.model_dump(exclude_unset=True))


@router.delete("/{community_id}", status_code=NO_CONTENT)
def delete_community(community_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.delete(db, user, community_id)
    return Response(status_code=NO_CONTENT)


# ================================================================== membership
@router.post("/{community_id}/join", response_model=CommunityDetail)
@limiter.limit("60/hour", key_func=user_key)
def join_community(request: Request, community_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.join(db, user, community_id)


@router.delete("/{community_id}/membership", status_code=NO_CONTENT)
def leave_community(community_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Withdraws my pending request, or leaves the circle."""
    svc.leave(db, user, community_id)
    return Response(status_code=NO_CONTENT)


# ==================================================================== members
@router.get("/{community_id}/members", response_model=Page[MemberOut])
def read_members(
    community_id: uuid.UUID,
    status_filter: Literal["active", "pending"] = Query(default="active", alias="status"),
    q: str | None = Query(default=None, max_length=100),
    role: Literal["member", "moderator", "admin"] | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=60),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_members(db, user, community_id, status_filter=status_filter, q=q.strip() if q else None, role=role, limit=limit, offset=offset)


# fixed path first, then the paths with a user id
@router.post("/{community_id}/members/approve-all", response_model=MessageOut)
def approve_all(community_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    count = svc.approve_all(db, user, community_id)
    return MessageOut(message=f"{count} request(s) approved")


@router.post("/{community_id}/members/{user_id}/approve", response_model=MessageOut)
def approve_member(community_id: uuid.UUID, user_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.approve(db, user, community_id, user_id)
    return MessageOut(message="Request approved")


@router.post("/{community_id}/members/{user_id}/decline", response_model=MessageOut)
def decline_member(community_id: uuid.UUID, user_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.decline(db, user, community_id, user_id)
    return MessageOut(message="Request declined")


@router.patch("/{community_id}/members/{user_id}", response_model=MemberOut)
def change_role(community_id: uuid.UUID, user_id: uuid.UUID, data: RoleIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.set_role(db, user, community_id, user_id, data.role)


@router.delete("/{community_id}/members/{user_id}", status_code=NO_CONTENT)
def remove_member(community_id: uuid.UUID, user_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.remove(db, user, community_id, user_id)
    return Response(status_code=NO_CONTENT)


# ===================================================================== chat
@router.get("/{community_id}/messages", response_model=CommunityMessagePage)
def read_messages(
    community_id: uuid.UUID,
    limit: int = Query(default=30, ge=1, le=60),
    before: str | None = Query(default=None, max_length=200, description="load OLDER messages"),
    after: str | None = Query(default=None, max_length=200, description="load only NEWER messages (polling)"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_messages(db, user, community_id, limit, before, after)


@router.post("/{community_id}/messages", response_model=CommunityMessageOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("60/minute", key_func=user_key)
def send_message(
    request: Request,
    community_id: uuid.UUID,
    data: CommunityMessageIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.send_message(db, user, community_id, data.content)


@router.post("/{community_id}/read", status_code=NO_CONTENT)
def read_circle(community_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.mark_read(db, user, community_id)
    return Response(status_code=NO_CONTENT)


@router.post("/{community_id}/messages/{message_id}/pin", response_model=CommunityMessageOut)
def pin_message(community_id: uuid.UUID, message_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.set_pinned(db, user, community_id, message_id, True)


@router.delete("/{community_id}/messages/{message_id}/pin", response_model=CommunityMessageOut)
def unpin_message(community_id: uuid.UUID, message_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.set_pinned(db, user, community_id, message_id, False)


@router.delete("/{community_id}/messages/{message_id}", status_code=NO_CONTENT)
def remove_message(community_id: uuid.UUID, message_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.delete_message(db, user, community_id, message_id)
    return Response(status_code=NO_CONTENT)