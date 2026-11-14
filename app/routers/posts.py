import uuid

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.limiter import limiter
from app.core.security import decode_access_token
from app.deps import get_current_user
from app.models import User
from app.schemas.auth import MessageOut
from app.schemas.social import (
    CampusOut,
    Category,
    CommentCreate,
    CommentOut,
    CommentPage,
    FeedOut,
    LikeOut,
    MediaSignatureIn,
    MediaSignatureOut,
    PostCreate,
    PostOut,
    ReportIn,
)
from app.services import activity_service as activity
from app.services import social_service as svc

router = APIRouter(tags=["Feed"])


def user_key(request: Request) -> str:
    """Rate limits count PER STUDENT, not per IP address: on a campus Wi-Fi or a shared mobile
    network many students share one IP and must not block each other."""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        try:
            return "user:" + decode_access_token(header[7:])["sub"]
        except jwt.PyJWTError:
            pass
    return get_remote_address(request)


# NOTE: fixed paths (/posts/campuses, /posts/media-signature) come BEFORE /posts/{post_id}.
@router.get("/posts/campuses", response_model=list[CampusOut])
def list_campuses(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.campuses(db)


@router.post("/posts/media-signature", response_model=MediaSignatureOut)
@limiter.limit("40/hour", key_func=user_key)
def media_signature(request: Request, data: MediaSignatureIn, user: User = Depends(get_current_user)):
    """Step 1 of attaching a photo or video: permission to upload ONE file to Cloudinary."""
    return svc.build_media_upload(user, data.kind)


@router.get("/posts", response_model=FeedOut)
def read_feed(
    category: Category | None = Query(default=None),
    campus: str | None = Query(default=None, max_length=150, description="Only students of this university"),
    limit: int = Query(default=10, ge=1, le=30),
    cursor: str | None = Query(default=None, max_length=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_feed(db, user, limit=limit, cursor=cursor, category=category, campus=campus)


@router.post("/posts", response_model=PostOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/hour", key_func=user_key)
def create_post(
    request: Request, data: PostCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    post = svc.create_post(db, user, data)
    return svc.serialize_posts(db, [post], user)[0]


@router.get("/posts/{post_id}", response_model=PostOut)
def read_post(post_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    post = svc.get_visible_post(db, user, post_id)
    return svc.serialize_posts(db, [post], user)[0]


@router.delete("/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_post(
    post_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    files = svc.delete_post(db, user, post_id)
    if settings.cloudinary_configured:
        for stored, kind in files:
            background_tasks.add_task(svc.delete_remote_asset, stored, kind)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ likes
@router.post("/posts/{post_id}/like", response_model=LikeOut)
@limiter.limit("120/minute", key_func=user_key)
def like_post(request: Request, post_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    post = svc.get_visible_post(db, user, post_id)
    result = svc.set_like(db, user, post_id=post_id, liked=True)
    activity.notify_like(db, user, post)
    return result


@router.delete("/posts/{post_id}/like", response_model=LikeOut)
@limiter.limit("120/minute", key_func=user_key)
def unlike_post(request: Request, post_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.get_visible_post(db, user, post_id)
    return svc.set_like(db, user, post_id=post_id, liked=False)


@router.post("/comments/{comment_id}/like", response_model=LikeOut)
@limiter.limit("120/minute", key_func=user_key)
def like_comment(request: Request, comment_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.get_visible_comment(db, user, comment_id)
    return svc.set_like(db, user, comment_id=comment_id, liked=True)


@router.delete("/comments/{comment_id}/like", response_model=LikeOut)
@limiter.limit("120/minute", key_func=user_key)
def unlike_comment(request: Request, comment_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.get_visible_comment(db, user, comment_id)
    return svc.set_like(db, user, comment_id=comment_id, liked=False)


# --------------------------------------------------------------- comments
@router.get("/posts/{post_id}/comments", response_model=CommentPage)
def read_comments(
    post_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_comments(db, user, post_id, limit=limit, cursor=cursor)


@router.post("/posts/{post_id}/comments", response_model=CommentOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("60/hour", key_func=user_key)
def add_comment(
    request: Request,
    post_id: uuid.UUID,
    data: CommentCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    post = svc.get_visible_post(db, user, post_id)
    comment = svc.create_comment(db, user, post_id, data.content)
    activity.notify_comment(db, user, post, comment)
    return svc.serialize_comments(db, [comment], user)[0]


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_comment(comment_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.delete_comment(db, user, comment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- reports
@router.post("/reports", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("20/hour", key_func=user_key)
def report(request: Request, data: ReportIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.create_report(db, user, data.target_type, data.target_id, data.reason, data.details)
    return MessageOut(message="Report received. Thank you.")