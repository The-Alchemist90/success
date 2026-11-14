import base64
import logging
import re
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, contains_eager, selectinload

from app.core.config import settings
from app.models import Comment, Like, Post, Report, User, UserBlock
from app.models.social import PostAttachment
from app.schemas.social import PostCreate
from app.services.media_service import sign_params, verify_upload_response

logger = logging.getLogger("success.social")

NOT_FOUND_POST = HTTPException(status.HTTP_404_NOT_FOUND, "Post not found")
NOT_FOUND_COMMENT = HTTPException(status.HTTP_404_NOT_FOUND, "Comment not found")
BAD_UPLOAD = HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid upload")

IMAGE_FORMATS = "jpg,png,webp"
VIDEO_FORMATS = "mp4,mov,webm"
_PUBLIC_ID = re.compile(r"^posts/[0-9a-f\-]{36}/[0-9a-f]{32}$")


def is_admin(user: User) -> bool:
    return user.role == "admin"


# ============================================================ media (Cloudinary)
def build_media_upload(user: User, kind: str) -> dict:
    """Like the profile photo: the SERVER chooses the place, the browser uploads straight to Cloudinary."""
    if not settings.cloudinary_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Media service is not configured")
    params = {
        "allowed_formats": IMAGE_FORMATS if kind == "image" else VIDEO_FORMATS,
        "public_id": f"posts/{user.id}/{uuid.uuid4().hex}",
        "timestamp": str(int(time.time())),
    }
    return {
        "upload_url": f"https://api.cloudinary.com/v1_1/{settings.cloudinary_cloud_name}/{kind}/upload",
        "fields": {**params, "api_key": settings.cloudinary_api_key, "signature": sign_params(params)},
    }


def _urls(att: PostAttachment) -> tuple[str | None, str | None]:
    if not settings.cloudinary_cloud_name:
        return None, None
    base = f"https://res.cloudinary.com/{settings.cloudinary_cloud_name}"
    stored = att.cloudinary_public_id
    if att.file_type == "image":
        return f"{base}/image/upload/c_limit,w_900,q_auto,f_auto/{stored}", None
    if att.file_type == "video":
        return (
            f"{base}/video/upload/c_limit,w_720,q_auto,f_auto/{stored}",
            f"{base}/video/upload/so_0,c_limit,w_720,q_auto/{stored}.jpg",
        )
    return None, None


def _check_attachments(user: User, items) -> None:
    if not items:
        return
    if not settings.cloudinary_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Media service is not configured")
    kinds = {a.kind for a in items}
    if len(kinds) > 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose photos or one video, not both")
    if "video" in kinds and len(items) > 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Only one video per post")
    prefix = f"posts/{user.id}/"
    seen: set[str] = set()
    for a in items:
        ok = (
            a.public_id.startswith(prefix)
            and _PUBLIC_ID.match(a.public_id)
            and a.public_id not in seen
            and verify_upload_response(a.public_id, a.version, a.signature)
        )
        if not ok:
            raise BAD_UPLOAD
        seen.add(a.public_id)


def delete_remote_asset(stored: str, kind: str) -> None:
    """Best effort, in the background: removes a deleted post's file from Cloudinary. Never raises."""
    try:
        params = {
            "invalidate": "true",
            "public_id": re.sub(r"^v\d+/", "", stored),
            "timestamp": str(int(time.time())),
        }
        form = {**params, "api_key": settings.cloudinary_api_key, "signature": sign_params(params)}
        request = urllib.request.Request(
            f"https://api.cloudinary.com/v1_1/{settings.cloudinary_cloud_name}/{kind}/destroy",
            data=urllib.parse.urlencode(form).encode("utf-8"),
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            logger.info("Cloudinary delete answered %s", response.status)
    except Exception:
        logger.exception("Could not delete %s from Cloudinary", stored)


# ================================================================== cursors
def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{row_id}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        stamp, row_id = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8").split("|")
        return datetime.fromisoformat(stamp), uuid.UUID(row_id)
    except Exception:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor")


# ============================================================ small helpers
def _not_blocked(me_id: uuid.UUID, author_column):
    """Hides people I blocked AND people who blocked me."""
    i_blocked = select(UserBlock.blocked_id).where(UserBlock.blocker_id == me_id)
    blocked_me = select(UserBlock.blocker_id).where(UserBlock.blocked_id == me_id)
    return ~author_column.in_(i_blocked) & ~author_column.in_(blocked_me)


def _count_map(db: Session, column, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = db.execute(select(column, func.count()).where(column.in_(ids)).group_by(column)).all()
    return {row[0]: row[1] for row in rows}


def serialize_posts(db: Session, posts: list[Post], me: User) -> list[dict]:
    ids = [p.id for p in posts]
    likes = _count_map(db, Like.post_id, ids)
    comments = _count_map(db, Comment.post_id, ids)
    mine = set(db.scalars(select(Like.post_id).where(Like.user_id == me.id, Like.post_id.in_(ids)))) if ids else set()
    items = []
    for post in posts:
        attachments = []
        for att in post.attachments:
            url, poster = _urls(att)
            attachments.append(
                {
                    "id": att.id,
                    "kind": att.file_type,
                    "url": url,
                    "poster_url": poster,
                    "file_name": att.file_name,
                    "size_bytes": att.size_bytes,
                }
            )
        items.append(
            {
                "id": post.id,
                "author": post.author,
                "content": post.content_text,
                "subject": post.subject,
                "category": post.category,
                "created_at": post.created_at,
                "attachments": attachments,
                "likes_count": likes.get(post.id, 0),
                "comments_count": comments.get(post.id, 0),
                "liked_by_me": post.id in mine,
                "can_delete": post.author_id == me.id or is_admin(me),
            }
        )
    return items


# ====================================================================== posts
def get_visible_post(db: Session, me: User, post_id: uuid.UUID) -> Post:
    post = db.scalar(
        select(Post).where(Post.id == post_id, Post.community_id.is_(None), _not_blocked(me.id, Post.author_id))
    )
    if post is None:
        raise NOT_FOUND_POST
    return post


def create_post(db: Session, user: User, data: PostCreate) -> Post:
    if data.category == "announcement" and not is_admin(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only administrators can publish announcements")
    _check_attachments(user, data.attachments)
    post = Post(author_id=user.id, content_text=data.content, category=data.category, subject=data.subject)
    for a in data.attachments:
        post.attachments.append(
            PostAttachment(
                cloudinary_public_id=f"v{a.version}/{a.public_id}",
                file_type=a.kind,
                file_name=a.file_name,
                size_bytes=a.size_bytes,
            )
        )
    db.add(post)
    db.commit()
    db.refresh(post)
    return post


def list_feed(
    db: Session, me: User, *, limit: int, cursor: str | None, category: str | None, campus: str | None
) -> dict:
    conditions = [Post.community_id.is_(None), _not_blocked(me.id, Post.author_id)]
    if category:
        conditions.append(Post.category == category)
    if campus:
        conditions.append(func.lower(User.university) == campus.strip().lower())
    if cursor:
        stamp, row_id = decode_cursor(cursor)
        conditions.append(tuple_(Post.created_at, Post.id) < tuple_(stamp, row_id))
    rows = db.scalars(
        select(Post)
        .join(Post.author)
        .options(contains_eager(Post.author), selectinload(Post.attachments))
        .where(*conditions)
        .order_by(Post.created_at.desc(), Post.id.desc())
        .limit(limit + 1)
    ).all()
    page = list(rows[:limit])
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return {"items": serialize_posts(db, page, me), "next_cursor": next_cursor}


def delete_post(db: Session, me: User, post_id: uuid.UUID) -> list[tuple[str, str]]:
    post = get_visible_post(db, me, post_id) if not is_admin(me) else db.get(Post, post_id)
    if post is None:
        raise NOT_FOUND_POST
    if post.author_id != me.id and not is_admin(me):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own posts")
    files = [(a.cloudinary_public_id, a.file_type) for a in post.attachments]
    db.delete(post)  # comments, likes and attachment rows disappear with it (database cascade)
    db.commit()
    return files


def campuses(db: Session) -> list[dict]:
    rows = db.execute(
        select(func.min(User.university), func.count())
        .where(User.university.is_not(None), User.is_active.is_(True))
        .group_by(func.lower(User.university))
        .order_by(func.count().desc())
        .limit(8)
    ).all()
    return [{"university": r[0], "students": r[1]} for r in rows]


# ====================================================================== likes
def _like_count(db: Session, *, post_id=None, comment_id=None) -> int:
    column = Like.post_id if post_id else Like.comment_id
    return db.scalar(select(func.count()).select_from(Like).where(column == (post_id or comment_id))) or 0


def set_like(db: Session, me: User, *, post_id=None, comment_id=None, liked: bool) -> dict:
    if liked:
        db.execute(pg_insert(Like).values(user_id=me.id, post_id=post_id, comment_id=comment_id).on_conflict_do_nothing())
    else:
        column = Like.post_id if post_id else Like.comment_id
        db.execute(delete(Like).where(Like.user_id == me.id, column == (post_id or comment_id)))
    db.commit()
    return {"liked": liked, "likes_count": _like_count(db, post_id=post_id, comment_id=comment_id)}


# ================================================================== comments
def get_visible_comment(db: Session, me: User, comment_id: uuid.UUID) -> Comment:
    comment = db.get(Comment, comment_id)
    if comment is None or not db.scalar(
        select(Post.id).where(Post.id == comment.post_id, Post.community_id.is_(None), _not_blocked(me.id, Post.author_id))
    ):
        raise NOT_FOUND_COMMENT
    return comment


def create_comment(db: Session, me: User, post_id: uuid.UUID, content: str) -> Comment:
    post = get_visible_post(db, me, post_id)
    comment = Comment(post_id=post.id, author_id=me.id, content_text=content)
    db.add(comment)
    db.commit()
    db.refresh(comment)
    return comment


def serialize_comments(db: Session, comments: list[Comment], me: User) -> list[dict]:
    ids = [c.id for c in comments]
    likes = _count_map(db, Like.comment_id, ids)
    mine = set(db.scalars(select(Like.comment_id).where(Like.user_id == me.id, Like.comment_id.in_(ids)))) if ids else set()
    post_authors = {}
    if comments:
        post_ids = {c.post_id for c in comments}
        post_authors = dict(db.execute(select(Post.id, Post.author_id).where(Post.id.in_(post_ids))).all())
    return [
        {
            "id": c.id,
            "post_id": c.post_id,
            "author": c.author,
            "content": c.content_text,
            "created_at": c.created_at,
            "likes_count": likes.get(c.id, 0),
            "liked_by_me": c.id in mine,
            "can_delete": c.author_id == me.id or post_authors.get(c.post_id) == me.id or is_admin(me),
        }
        for c in comments
    ]


def list_comments(db: Session, me: User, post_id: uuid.UUID, *, limit: int, cursor: str | None) -> dict:
    post = get_visible_post(db, me, post_id)
    conditions = [Comment.post_id == post.id, _not_blocked(me.id, Comment.author_id)]
    if cursor:
        stamp, row_id = decode_cursor(cursor)
        conditions.append(tuple_(Comment.created_at, Comment.id) > tuple_(stamp, row_id))
    rows = db.scalars(
        select(Comment)
        .join(Comment.author)
        .options(contains_eager(Comment.author))
        .where(*conditions)
        .order_by(Comment.created_at.asc(), Comment.id.asc())
        .limit(limit + 1)
    ).all()
    page = list(rows[:limit])
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return {"items": serialize_comments(db, page, me), "next_cursor": next_cursor}


def delete_comment(db: Session, me: User, comment_id: uuid.UUID) -> None:
    comment = db.get(Comment, comment_id)
    if comment is None:
        raise NOT_FOUND_COMMENT
    post_author = db.scalar(select(Post.author_id).where(Post.id == comment.post_id))
    if comment.author_id != me.id and post_author != me.id and not is_admin(me):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot delete this comment")
    db.delete(comment)
    db.commit()


# ==================================================================== reports
def create_report(db: Session, me: User, target_type: str, target_id: uuid.UUID, reason: str, details: str | None) -> None:
    if target_type == "post":
        exists = db.scalar(select(Post.id).where(Post.id == target_id))
    elif target_type == "comment":
        exists = db.scalar(select(Comment.id).where(Comment.id == target_id))
    else:
        exists = db.scalar(select(User.id).where(User.id == target_id))
        if target_id == me.id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot report yourself")
    if not exists:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing to report")
    db.add(Report(reporter_id=me.id, target_type=target_type, target_id=target_id, reason=reason, details=details))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You already reported this")