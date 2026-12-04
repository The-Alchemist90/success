import logging
import uuid

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models import Comment, Like, Notification, Post, User

logger = logging.getLogger("Orbit.activity")


def _snippet(text: str | None, size: int = 90) -> str | None:
    if not text:
        return None
    text = " ".join(text.split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"



def _allowed(db: Session, user_id: uuid.UUID, group: str) -> bool:
    """False when the student turned this kind of notification off in the settings."""
    prefs = db.scalar(select(User.settings_json).where(User.id == user_id)) or {}
    return prefs.get("notifications", {}).get(group, True) is not False    


# ===================================================== creating notifications
# These NEVER break the real action (comment, like): a failure is only logged.
def notify_comment(db: Session, actor: User, post: Post, comment: Comment) -> None:
    if post.author_id == actor.id:
        return
        if not _allowed(db, post.author_id, "social"):
         return
    try:
        db.add(
            Notification(
                user_id=post.author_id,
                type="post_comment",
                data={
                    "post_id": str(post.id),
                    "actor_id": str(actor.id),
                    "category": post.category,
                    "snippet": _snippet(comment.content_text),
                },
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not create the comment notification")


def notify_like(db: Session, actor: User, post: Post) -> None:
    if post.author_id == actor.id:
        return
    if not _allowed(db, post.author_id, "social"):
        return
    try:
        already = db.scalar(
            select(Notification.id).where(
                Notification.user_id == post.author_id,
                Notification.type == "post_like",
                Notification.data["post_id"].astext == str(post.id),
                Notification.data["actor_id"].astext == str(actor.id),
            )
        )
        if already:  # unlike + like again must not spam the author
            return
        db.add(
            Notification(
                user_id=post.author_id,
                type="post_like",
                data={
                    "post_id": str(post.id),
                    "actor_id": str(actor.id),
                    "category": post.category,
                    "snippet": _snippet(post.content_text),
                },
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not create the like notification")

def notify_mentorship(
    db: Session,
    kind: str,
    to_user_id: uuid.UUID,
    actor: User,
    mentorship_id: uuid.UUID,
    course_code: str | None,
    event: str | None = None,
) -> None:
    """kind: mentorship_request | mentorship_accepted | mentorship_rejected | system (mentorship ended)."""
    if not _allowed(db, to_user_id, "mentoring"):
           return
    
    try:
        data = {"actor_id": str(actor.id), "mentorship_id": str(mentorship_id), "snippet": _snippet(course_code)}
        if event:
            data["event"] = event
        db.add(Notification(user_id=to_user_id, type=kind, data=data))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not create the mentorship notification")

def notify_community(
    db: Session, kind: str, to_user_id: uuid.UUID, actor: User, community_id: uuid.UUID, name: str | None
) -> None:
    """kind: community_join_request | community_approved | community_invite."""
    if not _allowed(db, to_user_id, "circles"):
        return

    try:
        db.add(
            Notification(
                user_id=to_user_id,
                type=kind,
                data={"actor_id": str(actor.id), "community_id": str(community_id), "snippet": _snippet(name)},
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not create the circle notification")


# ======================================================== reading / updating
GROUPS = {
    "social": ("post_like", "post_comment", "friend_request", "friend_accepted"),
    "mentoring": ("mentorship_request", "mentorship_accepted", "mentorship_rejected", "assignment", "project_reviewed"),
    "circles": ("community_invite", "community_join_request", "community_approved"),
}


def list_notifications(
    db: Session, me: User, limit: int, offset: int = 0, unread_only: bool = False, group: str | None = None
) -> dict:
    conditions = [Notification.user_id == me.id]
    if unread_only:
        conditions.append(Notification.is_read.is_(False))
    if group in GROUPS:
        conditions.append(Notification.type.in_(GROUPS[group]))
    elif group == "other":
        conditions.append(~Notification.type.in_([name for names in GROUPS.values() for name in names]))
    total = db.scalar(select(func.count()).select_from(Notification).where(*conditions)) or 0
    rows = db.scalars(
        select(Notification)
        .where(*conditions)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    actor_ids = {uuid.UUID(r.data["actor_id"]) for r in rows if r.data.get("actor_id")}
    actors = {u.id: u for u in db.scalars(select(User).where(User.id.in_(actor_ids)))} if actor_ids else {}
    unread = db.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == me.id, Notification.is_read.is_(False))
    )
    items = []
    for r in rows:
        actor_id = r.data.get("actor_id")
        post_id = r.data.get("post_id")
        mentorship_id = r.data.get("mentorship_id")
        community_id = r.data.get("community_id")
        items.append(
            {
                "id": r.id,
                "type": r.type,
                "created_at": r.created_at,
                "is_read": r.is_read,
                "post_id": uuid.UUID(post_id) if post_id else None,
                "mentorship_id": uuid.UUID(mentorship_id) if mentorship_id else None,
                "community_id": uuid.UUID(community_id) if community_id else None,
                "event": r.data.get("event"),
                "category": r.data.get("category"),
                "snippet": r.data.get("snippet"),
                "actor": actors.get(uuid.UUID(actor_id)) if actor_id else None,
            }
        )
    return {"items": items, "unread_count": unread or 0, "total": total}


def delete_notification(db: Session, me: User, notification_id: uuid.UUID) -> None:
    result = db.execute(delete(Notification).where(Notification.id == notification_id, Notification.user_id == me.id))
    if result.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    db.commit()


def clear_read(db: Session, me: User) -> None:
    """Removes the notifications I already read."""
    db.execute(delete(Notification).where(Notification.user_id == me.id, Notification.is_read.is_(True)))
    db.commit()


def mark_read(db: Session, me: User, notification_id: uuid.UUID) -> None:
    result = db.execute(
        update(Notification)
        .where(Notification.id == notification_id, Notification.user_id == me.id)
        .values(is_read=True, read_at=func.now())
    )
    if result.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    db.commit()


def mark_all_read(db: Session, me: User) -> None:
    db.execute(
        update(Notification)
        .where(Notification.user_id == me.id, Notification.is_read.is_(False))
        .values(is_read=True, read_at=func.now())
    )
    db.commit()


# ============================================================== my numbers
def my_stats(db: Session, me: User) -> dict:
    posts = db.scalar(select(func.count()).select_from(Post).where(Post.author_id == me.id)) or 0
    on_my_posts = db.scalar(
        select(func.count())
        .select_from(Like)
        .join(Post, Post.id == Like.post_id)
        .where(Post.author_id == me.id, Like.user_id != me.id)
    ) or 0
    on_my_comments = db.scalar(
        select(func.count())
        .select_from(Like)
        .join(Comment, Comment.id == Like.comment_id)
        .where(Comment.author_id == me.id, Like.user_id != me.id)
    ) or 0
    answers = db.scalar(
        select(func.count())
        .select_from(Comment)
        .join(Post, Post.id == Comment.post_id)
        .where(Comment.author_id == me.id, Post.author_id != me.id)
    ) or 0
    return {"posts": posts, "helpful": on_my_posts + on_my_comments, "answers": answers}