import logging
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, case, delete, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Notification, User, UserBlock
from app.models.network import FriendRequest, Friendship, Message
from app.services.social_service import decode_cursor, encode_cursor

logger = logging.getLogger("Orbit.network")

NOT_FOUND_USER = HTTPException(status.HTTP_404_NOT_FOUND, "Student not found")
NOT_FOUND_REQUEST = HTTPException(status.HTTP_404_NOT_FOUND, "Request not found")
NOT_FRIENDS = HTTPException(status.HTTP_403_FORBIDDEN, "You can only chat with your friends")


def _pair(a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """Friendships are stored in a fixed order (the smaller id first), like the database requires."""
    return (a, b) if a < b else (b, a)


def _like(text: str) -> str:
    text = text.replace("\x00", "")  
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# ================================================================ small checks
def _blocked_between(db: Session, a: uuid.UUID, b: uuid.UUID) -> bool:
    return bool(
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
    )


def are_friends(db: Session, a: uuid.UUID, b: uuid.UUID) -> bool:
    low, high = _pair(a, b)
    return bool(db.scalar(select(Friendship.id).where(Friendship.user_one_id == low, Friendship.user_two_id == high)))


def _friend_ids(me_id: uuid.UUID):
    other = case((Friendship.user_one_id == me_id, Friendship.user_two_id), else_=Friendship.user_one_id)
    return select(other).where(or_(Friendship.user_one_id == me_id, Friendship.user_two_id == me_id))


def _target(db: Session, me: User, user_id: uuid.UUID) -> User:
    """Another active student that is not blocked in either direction (otherwise he 'does not exist')."""
    if user_id == me.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That is you")
    user = db.get(User, user_id)
    if user is None or not user.is_active or _blocked_between(db, me.id, user.id):
        raise NOT_FOUND_USER
    return user


def _notify(db: Session, receiver_id: uuid.UUID, kind: str, actor_id: uuid.UUID) -> None:
    """Never breaks the real action: a failure is only logged."""
    try:
        if kind == "friend_request":
            already = db.scalar(
                select(Notification.id).where(
                    Notification.user_id == receiver_id,
                    Notification.type == kind,
                    Notification.is_read.is_(False),
                    Notification.data["actor_id"].astext == str(actor_id),
                )
            )
            if already:
                return
        db.add(Notification(user_id=receiver_id, type=kind, data={"actor_id": str(actor_id)}))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not create the %s notification", kind)


def _make_friends(db: Session, a: uuid.UUID, b: uuid.UUID) -> None:
    low, high = _pair(a, b)
    db.execute(pg_insert(Friendship).values(user_one_id=low, user_two_id=high).on_conflict_do_nothing())


def _relations(db: Session, me_id: uuid.UUID, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[str, uuid.UUID | None]]:
    result: dict[uuid.UUID, tuple[str, uuid.UUID | None]] = {u: ("none", None) for u in user_ids}
    if not user_ids:
        return result
    for one, two in db.execute(
        select(Friendship.user_one_id, Friendship.user_two_id).where(
            or_(
                and_(Friendship.user_one_id == me_id, Friendship.user_two_id.in_(user_ids)),
                and_(Friendship.user_two_id == me_id, Friendship.user_one_id.in_(user_ids)),
            )
        )
    ).all():
        result[two if one == me_id else one] = ("friend", None)
    for req in db.scalars(
        select(FriendRequest).where(
            FriendRequest.status == "pending",
            or_(
                and_(FriendRequest.sender_id == me_id, FriendRequest.receiver_id.in_(user_ids)),
                and_(FriendRequest.receiver_id == me_id, FriendRequest.sender_id.in_(user_ids)),
            ),
        )
    ):
        if req.sender_id == me_id:
            result[req.receiver_id] = ("request_sent", req.id)
        else:
            result[req.sender_id] = ("request_received", req.id)
    return result


# ====================================================================== lists
def list_friends(db: Session, me: User, q: str | None) -> list[dict]:
    other = case((Friendship.user_one_id == me.id, Friendship.user_two_id), else_=Friendship.user_one_id)
    stmt = (
        select(User, Friendship.created_at)
        .join(Friendship, User.id == other)
        .where(or_(Friendship.user_one_id == me.id, Friendship.user_two_id == me.id))
        .order_by(User.first_name, User.last_name)
    )
    if q:
        stmt = stmt.where(func.concat(User.first_name, " ", User.last_name).ilike(_like(q), escape="\\"))
    return [{"user": user, "friends_since": since} for user, since in db.execute(stmt).all()]


def list_requests(db: Session, me: User, direction: str) -> list[dict]:
    incoming = direction == "incoming"
    mine = FriendRequest.receiver_id if incoming else FriendRequest.sender_id
    theirs = FriendRequest.sender_id if incoming else FriendRequest.receiver_id
    rows = db.execute(
        select(FriendRequest, User)
        .join(User, User.id == theirs)
        .where(mine == me.id, FriendRequest.status == "pending")
        .order_by(FriendRequest.requested_at.desc())
    ).all()
    return [{"id": r.id, "user": u, "direction": direction, "created_at": r.requested_at} for r, u in rows]


def find_people(db: Session, me: User, q: str | None, limit: int, offset: int) -> list[dict]:
    i_blocked = select(UserBlock.blocked_id).where(UserBlock.blocker_id == me.id)
    blocked_me = select(UserBlock.blocker_id).where(UserBlock.blocked_id == me.id)
    conditions = [User.is_active.is_(True), User.id != me.id, ~User.id.in_(i_blocked), ~User.id.in_(blocked_me)]
    if q:
        pattern = _like(q)
        conditions.append(
            or_(
                func.concat(User.first_name, " ", User.last_name).ilike(pattern, escape="\\"),
                func.concat(User.last_name, " ", User.first_name).ilike(pattern, escape="\\"),
            )
        )
        order = (User.first_name, User.last_name)
    else:  # suggestions: EVERYONE I am not connected with yet. Same university and faculty come first.
        pending_out = select(FriendRequest.receiver_id).where(FriendRequest.sender_id == me.id, FriendRequest.status == "pending")
        pending_in = select(FriendRequest.sender_id).where(FriendRequest.receiver_id == me.id, FriendRequest.status == "pending")
        conditions += [~User.id.in_(_friend_ids(me.id)), ~User.id.in_(pending_out), ~User.id.in_(pending_in)]
        rank = []
        if me.university:
            rank.append(case((func.lower(User.university) == me.university.lower(), 0), else_=1))
        if me.faculty:
            rank.append(case((func.lower(User.faculty) == me.faculty.lower(), 0), else_=1))
        order = (*rank, User.created_at.desc(), User.id)
    users = db.scalars(select(User).where(*conditions).order_by(*order).limit(limit).offset(offset)).all()
    relations = _relations(db, me.id, [u.id for u in users])
    return [{"user": u, "relation": relations[u.id][0], "request_id": relations[u.id][1]} for u in users]

# =============================================================== friend requests
def send_request(db: Session, me: User, user_id: uuid.UUID) -> dict:
    target = _target(db, me, user_id)
    if are_friends(db, me.id, target.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already friends")
    pending = db.scalar(
        select(FriendRequest).where(
            FriendRequest.status == "pending",
            or_(
                and_(FriendRequest.sender_id == me.id, FriendRequest.receiver_id == target.id),
                and_(FriendRequest.sender_id == target.id, FriendRequest.receiver_id == me.id),
            ),
        )
    )
    if pending is not None:
        if pending.sender_id == me.id:
            raise HTTPException(status.HTTP_409_CONFLICT, "Request already sent")
        # he already asked me: asking him back simply makes us friends
        pending.status = "accepted"
        pending.responded_at = func.now()
        _make_friends(db, me.id, target.id)
        db.commit()
        _notify(db, target.id, "friend_accepted", me.id)
        return {"status": "friends", "request": None}
    request = FriendRequest(sender_id=me.id, receiver_id=target.id)
    db.add(request)
    try:
        db.commit()
    except IntegrityError:  # two clicks at the same moment
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Request already sent")
    db.refresh(request)
    _notify(db, target.id, "friend_request", me.id)
    return {
        "status": "pending",
        "request": {"id": request.id, "user": target, "direction": "outgoing", "created_at": request.requested_at},
    }


def _pending_for_me(db: Session, me: User, request_id: uuid.UUID) -> FriendRequest:
    request = db.scalar(
        select(FriendRequest).where(
            FriendRequest.id == request_id, FriendRequest.receiver_id == me.id, FriendRequest.status == "pending"
        )
    )
    if request is None or _blocked_between(db, me.id, request.sender_id):
        raise NOT_FOUND_REQUEST
    return request


def accept_request(db: Session, me: User, request_id: uuid.UUID) -> None:
    request = _pending_for_me(db, me, request_id)
    request.status = "accepted"
    request.responded_at = func.now()
    _make_friends(db, me.id, request.sender_id)
    db.commit()
    _notify(db, request.sender_id, "friend_accepted", me.id)


def reject_request(db: Session, me: User, request_id: uuid.UUID) -> None:
    request = _pending_for_me(db, me, request_id)
    request.status = "rejected"
    request.responded_at = func.now()
    db.commit()


def cancel_request(db: Session, me: User, request_id: uuid.UUID) -> None:
    result = db.execute(
        delete(FriendRequest).where(
            FriendRequest.id == request_id, FriendRequest.sender_id == me.id, FriendRequest.status == "pending"
        )
    )
    if result.rowcount == 0:
        raise NOT_FOUND_REQUEST
    db.commit()


def unfriend(db: Session, me: User, user_id: uuid.UUID) -> None:
    low, high = _pair(me.id, user_id)
    result = db.execute(delete(Friendship).where(Friendship.user_one_id == low, Friendship.user_two_id == high))
    if result.rowcount == 0:
        raise NOT_FOUND_USER
    db.commit()


# ==================================================================== blocking
def block(db: Session, me: User, user_id: uuid.UUID) -> None:
    if user_id == me.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot block yourself")
    target = db.get(User, user_id)
    if target is None or not target.is_active:
        raise NOT_FOUND_USER
    db.execute(pg_insert(UserBlock).values(blocker_id=me.id, blocked_id=target.id).on_conflict_do_nothing())
    low, high = _pair(me.id, target.id)
    db.execute(delete(Friendship).where(Friendship.user_one_id == low, Friendship.user_two_id == high))
    db.execute(
        delete(FriendRequest).where(
            FriendRequest.status == "pending",
            or_(
                and_(FriendRequest.sender_id == me.id, FriendRequest.receiver_id == target.id),
                and_(FriendRequest.sender_id == target.id, FriendRequest.receiver_id == me.id),
            ),
        )
    )
    db.commit()


def unblock(db: Session, me: User, user_id: uuid.UUID) -> None:
    db.execute(delete(UserBlock).where(UserBlock.blocker_id == me.id, UserBlock.blocked_id == user_id))
    db.commit()


def list_blocks(db: Session, me: User) -> list[dict]:
    rows = db.execute(
        select(User, UserBlock.created_at)
        .join(UserBlock, UserBlock.blocked_id == User.id)
        .where(UserBlock.blocker_id == me.id)
        .order_by(UserBlock.created_at.desc())
    ).all()
    return [{"user": u, "blocked_at": at} for u, at in rows]


# ======================================================================== chat
def _require_friends(db: Session, me: User, other_id: uuid.UUID) -> None:
    if other_id == me.id or not are_friends(db, me.id, other_id):
        raise NOT_FRIENDS


def _message_out(message: Message, me: User) -> dict:
    return {
        "id": message.id,
        "mine": message.sender_id == me.id,
        "content": message.content_text,
        "sent_at": message.sent_at,
        "read_at": message.read_at,
    }


def send_message(db: Session, me: User, other_id: uuid.UUID, content: str) -> dict:
    _require_friends(db, me, other_id)
    message = Message(sender_id=me.id, receiver_id=other_id, content_text=content, message_type="text")
    db.add(message)
    db.commit()
    db.refresh(message)
    return _message_out(message, me)


def list_messages(db: Session, me: User, other_id: uuid.UUID, *, limit: int, before: str | None, after: str | None) -> dict:
    _require_friends(db, me, other_id)
    pair = or_(
        and_(Message.sender_id == me.id, Message.receiver_id == other_id),
        and_(Message.sender_id == other_id, Message.receiver_id == me.id),
    )
    if after:  # polling: only what is newer than the last message the screen already has
        stamp, row_id = decode_cursor(after)
        page = db.scalars(
            select(Message)
            .where(pair, tuple_(Message.sent_at, Message.id) > tuple_(stamp, row_id))
            .order_by(Message.sent_at.asc(), Message.id.asc())
            .limit(limit)
        ).all()
        more = False
    else:
        conditions = [pair]
        if before:
            stamp, row_id = decode_cursor(before)
            conditions.append(tuple_(Message.sent_at, Message.id) < tuple_(stamp, row_id))
        rows = db.scalars(select(Message).where(*conditions).order_by(Message.sent_at.desc(), Message.id.desc()).limit(limit + 1)).all()
        more = len(rows) > limit
        page = list(reversed(rows[:limit]))
    return {
        "items": [_message_out(m, me) for m in page],
        "next_cursor": encode_cursor(page[0].sent_at, page[0].id) if (more and page) else None,
        "latest_cursor": encode_cursor(page[-1].sent_at, page[-1].id) if page else None,
    }


def mark_read(db: Session, me: User, other_id: uuid.UUID) -> None:
    db.execute(
        update(Message)
        .where(Message.receiver_id == me.id, Message.sender_id == other_id, Message.read_at.is_(None))
        .values(read_at=func.now())
    )
    db.commit()

def seen_until(db: Session, me: User, other_id: uuid.UUID) -> dict:
    """The date of my newest message that the other person has opened (None = nothing seen yet)."""
    _require_friends(db, me, other_id)
    latest = db.scalar(
        select(func.max(Message.sent_at)).where(
            Message.sender_id == me.id, Message.receiver_id == other_id, Message.read_at.is_not(None)
        )
    )
    return {"seen_until": latest}


def conversations(db: Session, me: User) -> list[dict]:
    peer = case((Message.sender_id == me.id, Message.receiver_id), else_=Message.sender_id)
    ranked = (
        select(
            peer.label("peer"),
            Message.sender_id.label("sender_id"),
            Message.content_text.label("content"),
            Message.sent_at.label("sent_at"),
            func.row_number().over(partition_by=peer, order_by=(Message.sent_at.desc(), Message.id.desc())).label("rn"),
        )
        .where(or_(Message.sender_id == me.id, Message.receiver_id == me.id))
        .subquery()
    )
    last = {row.peer: row for row in db.execute(select(ranked).where(ranked.c.rn == 1)).all()}
    friend_ids = set(db.scalars(_friend_ids(me.id)))
    peers = [p for p in last if p in friend_ids]
    if not peers:
        return []
    unread = dict(
        db.execute(
            select(Message.sender_id, func.count())
            .where(Message.receiver_id == me.id, Message.read_at.is_(None), Message.sender_id.in_(peers))
            .group_by(Message.sender_id)
        ).all()
    )
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(peers)))}
    items = [
        {
            "user": users[p],
            "last_message": {"content": last[p].content, "sent_at": last[p].sent_at, "mine": last[p].sender_id == me.id},
            "unread": unread.get(p, 0),
        }
        for p in peers
        if p in users
    ]
    return sorted(items, key=lambda i: i["last_message"]["sent_at"], reverse=True)


def summary(db: Session, me: User) -> dict:
    friends = db.scalar(select(func.count()).select_from(Friendship).where(or_(Friendship.user_one_id == me.id, Friendship.user_two_id == me.id))) or 0
    incoming = db.scalar(select(func.count()).select_from(FriendRequest).where(FriendRequest.receiver_id == me.id, FriendRequest.status == "pending")) or 0
    unread = db.scalar(
        select(func.count())
        .select_from(Message)
        .where(Message.receiver_id == me.id, Message.read_at.is_(None), Message.sender_id.in_(_friend_ids(me.id)))
    ) or 0
    return {"friends": friends, "incoming_requests": incoming, "unread_messages": unread}