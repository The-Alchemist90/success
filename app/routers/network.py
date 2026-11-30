import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user
from app.models import User
from app.routers.posts import user_key
from app.schemas.network import (
    BlockedOut,
    ConversationOut,
    FriendOut,
    MessageIn,
    MessageOut,
    MessagePage,
    PersonOut,
    RequestOut,
    RequestResult,
    SeenOut,
    SummaryOut,
    UserIdIn,
)
from app.services import network_service as svc

connections = APIRouter(prefix="/connections", tags=["Friends"])
chat = APIRouter(prefix="/chat", tags=["Chat"])

NO_CONTENT = status.HTTP_204_NO_CONTENT


# ================================================================ friends
@connections.get("/summary", response_model=SummaryOut)
def read_summary(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.summary(db, user)


@connections.get("/friends", response_model=list[FriendOut])
def read_friends(
    q: str | None = Query(default=None, max_length=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_friends(db, user, q.strip() if q else None)


@connections.delete("/friends/{user_id}", status_code=NO_CONTENT)
def remove_friend(user_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.unfriend(db, user, user_id)
    return Response(status_code=NO_CONTENT)


@connections.get("/people", response_model=list[PersonOut])
@limiter.limit("120/minute", key_func=user_key)
def read_people(
    request: Request,
    q: str | None = Query(default=None, min_length=2, max_length=100, description="Name search; empty = suggestions"),
    limit: int = Query(default=12, ge=1, le=30),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.find_people(db, user, q.strip() if q else None, limit, offset)


# ======================================================== friend requests
@connections.get("/requests", response_model=list[RequestOut])
def read_requests(
    direction: Literal["incoming", "outgoing"] = Query(default="incoming"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_requests(db, user, direction)


@connections.post("/requests", response_model=RequestResult, status_code=status.HTTP_201_CREATED)
@limiter.limit("40/hour", key_func=user_key)
def create_request(request: Request, data: UserIdIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.send_request(db, user, data.user_id)


@connections.post("/requests/{request_id}/accept", status_code=NO_CONTENT)
def accept(request_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.accept_request(db, user, request_id)
    return Response(status_code=NO_CONTENT)


@connections.post("/requests/{request_id}/reject", status_code=NO_CONTENT)
def reject(request_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.reject_request(db, user, request_id)
    return Response(status_code=NO_CONTENT)


@connections.delete("/requests/{request_id}", status_code=NO_CONTENT)
def cancel(request_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.cancel_request(db, user, request_id)
    return Response(status_code=NO_CONTENT)


# ================================================================ blocking
@connections.get("/blocks", response_model=list[BlockedOut])
def read_blocks(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.list_blocks(db, user)


@connections.post("/blocks", status_code=NO_CONTENT)
@limiter.limit("30/hour", key_func=user_key)
def create_block(request: Request, data: UserIdIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.block(db, user, data.user_id)
    return Response(status_code=NO_CONTENT)


@connections.delete("/blocks/{user_id}", status_code=NO_CONTENT)
def remove_block(user_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.unblock(db, user, user_id)
    return Response(status_code=NO_CONTENT)


# ===================================================================== chat
@chat.get("/conversations", response_model=list[ConversationOut])
def read_conversations(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.conversations(db, user)


@chat.get("/{user_id}/messages", response_model=MessagePage)
def read_messages(
    user_id: uuid.UUID,
    limit: int = Query(default=30, ge=1, le=60),
    before: str | None = Query(default=None, max_length=200, description="load OLDER messages"),
    after: str | None = Query(default=None, max_length=200, description="load only NEWER messages (polling)"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_messages(db, user, user_id, limit=limit, before=before, after=after)


@chat.post("/{user_id}/messages", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("60/minute", key_func=user_key)
def send_message(request: Request, user_id: uuid.UUID, data: MessageIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.send_message(db, user, user_id, data.content)


@chat.post("/{user_id}/read", status_code=NO_CONTENT)
def read_thread(user_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.mark_read(db, user, user_id)
    return Response(status_code=NO_CONTENT)

@chat.get("/{user_id}/seen", response_model=SeenOut)
def read_seen(user_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.seen_until(db, user, user_id)