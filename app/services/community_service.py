import base64
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import and_, case, func, or_, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Community, CommunityCourse, CommunityMember, CommunityMessage, Course, Enrollment, MentorCourse, User
from app.services import activity_service as activity
from app.services.enrollment_service import READER_STATES
from app.services.mentor_service import _like, _my_course_ids

MANAGERS = ("admin", "moderator")
NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Circle not found")


def _membership(db: Session, community_id: uuid.UUID, user_id: uuid.UUID) -> CommunityMember | None:
    return db.get(CommunityMember, (community_id, user_id))


def _get(db: Session, community_id: uuid.UUID, *, lock: bool = False) -> Community:
    stmt = select(Community).where(Community.id == community_id)
    if lock:
        stmt = stmt.with_for_update()
    community = db.scalar(stmt)
    if community is None:
        raise NOT_FOUND
    return community


def _require_role(db: Session, me: User, community_id: uuid.UUID, roles: tuple[str, ...]) -> CommunityMember:
    member = _membership(db, community_id, me.id)
    if member is None or member.status != "active" or member.role not in roles:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only an admin can do this" if roles == ("admin",) else "Only the managers of this circle can do this",
        )
    return member


def _other_admins(db: Session, community_id: uuid.UUID, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(CommunityMember)
            .where(
                CommunityMember.community_id == community_id,
                CommunityMember.status == "active",
                CommunityMember.role == "admin",
                CommunityMember.user_id != user_id,
            )
        )
        or 0
    )


# =============================================================== serialising
def _cards(db: Session, communities: list[Community], me: User) -> list[dict]:
    if not communities:
        return []
    ids = [c.id for c in communities]
    counts = dict(
        db.execute(
            select(CommunityMember.community_id, func.count())
            .where(CommunityMember.community_id.in_(ids), CommunityMember.status == "active")
            .group_by(CommunityMember.community_id)
        ).all()
    )
    mine = {
        m.community_id: m
        for m in db.scalars(select(CommunityMember).where(CommunityMember.community_id.in_(ids), CommunityMember.user_id == me.id))
    }
    courses: dict[uuid.UUID, list[dict]] = {}
    for community_id, course in db.execute(
        select(CommunityCourse.community_id, Course)
        .join(Course, Course.id == CommunityCourse.course_id)
        .where(CommunityCourse.community_id.in_(ids))
        .order_by(Course.code)
    ).all():
        courses.setdefault(community_id, []).append({"id": course.id, "code": course.code, "title": course.title_json})
    tutor_ids = {c.tutor_id for c in communities if c.tutor_id}
    tutors = {u.id: u for u in db.scalars(select(User).where(User.id.in_(tutor_ids)))} if tutor_ids else {}
    my_courses = set(_my_course_ids(db, me))
    unread = dict(
        db.execute(
            select(CommunityMessage.community_id, func.count())
            .join(
                CommunityMember,
                and_(
                    CommunityMember.community_id == CommunityMessage.community_id,
                    CommunityMember.user_id == me.id,
                    CommunityMember.status == "active",
                ),
            )
            .where(
                CommunityMessage.community_id.in_(ids),
                CommunityMessage.sender_id != me.id,
                CommunityMessage.sent_at > func.coalesce(CommunityMember.last_read_at, CommunityMember.joined_at),
            )
            .group_by(CommunityMessage.community_id)
        ).all()
    )

    items = []
    for c in communities:
        linked = courses.get(c.id, [])
        membership = mine.get(c.id)
        enrolled = any(x["id"] in my_courses for x in linked)
        active = membership is not None and membership.status == "active"
        items.append(
            {
                "id": c.id,
                "name": c.name,
                "description": c.description,
                "campus": c.campus,
                "is_inter_campus": c.is_inter_campus,
                "join_policy": c.join_policy,
                "sessions_per_week": c.sessions_per_week,
                "created_at": c.created_at,
                "members_count": counts.get(c.id, 0),
                "tutor": tutors.get(c.tutor_id),
                "courses": linked,
                "my_status": membership.status if membership else "none",
                "my_role": membership.role if active else None,
                "can_join": membership is None and enrolled,
                "join_blocked": "not_enrolled" if membership is None and not enrolled else None,
            }
        )
    return items


def detail(db: Session, me: User, community_id: uuid.UUID) -> dict:
    community = _get(db, community_id)
    data = _cards(db, [community], me)[0]
    if data["my_role"] in MANAGERS:
        data["pending_count"] = (
            db.scalar(
                select(func.count())
                .select_from(CommunityMember)
                .where(CommunityMember.community_id == community.id, CommunityMember.status == "pending")
            )
            or 0
        )
    if data["my_status"] == "active":
        data["pinned_messages"] = pinned_messages(db, me, community.id)
    data["created_by"] = db.get(User, community.created_by) if community.created_by else None
    return data


# ================================================================= discovery
def discover(
    db: Session, me: User, *, scope: str, q: str | None, course_id, campus: str | None,
    policy: str | None, has_tutor: bool, sort: str, limit: int, offset: int,
) -> dict:
    """EVERY circle is listed. 'my_status' / 'can_join' tell what I can do with each one."""
    my_courses = _my_course_ids(db, me)
    C = Community
    mine = select(CommunityMember.community_id).where(CommunityMember.user_id == me.id)
    conditions = []
    if scope == "mine":
        conditions.append(C.id.in_(mine.where(CommunityMember.status == "active")))
    elif scope == "pending":
        conditions.append(C.id.in_(mine.where(CommunityMember.status == "pending")))
    elif scope == "managed":
        conditions.append(C.id.in_(mine.where(CommunityMember.status == "active", CommunityMember.role.in_(MANAGERS))))
    if q:
        pattern = _like(q)
        by_course = (
            select(CommunityCourse.community_id)
            .join(Course, Course.id == CommunityCourse.course_id)
            .where(
                or_(
                    Course.code.ilike(pattern, escape="\\"),
                    Course.title_json["fr"].as_string().ilike(pattern, escape="\\"),
                    Course.title_json["en"].as_string().ilike(pattern, escape="\\"),
                )
            )
        )
        conditions.append(
            or_(C.name.ilike(pattern, escape="\\"), C.description.ilike(pattern, escape="\\"), C.id.in_(by_course))
        )
    if course_id is not None:
        conditions.append(C.id.in_(select(CommunityCourse.community_id).where(CommunityCourse.course_id == course_id)))
    if campus:
        conditions.append(C.campus.ilike(_like(campus), escape="\\"))
    if policy:
        conditions.append(C.join_policy == policy)
    if has_tutor:
        conditions.append(C.tutor_id.is_not(None))

    members_n = (
        select(func.count())
        .select_from(CommunityMember)
        .where(CommunityMember.community_id == C.id, CommunityMember.status == "active")
        .scalar_subquery()
    )
    follows_one = (
        select(CommunityCourse.course_id)
        .where(CommunityCourse.community_id == C.id, CommunityCourse.course_id.in_(my_courses))
        .exists()
    )
    if sort == "members":
        order = (members_n.desc(), C.created_at.desc(), C.id)
    elif sort == "newest":
        order = (C.created_at.desc(), C.id)
    else:  # relevance: the circles of my courses first, then the biggest
        order = (case((follows_one, 0), else_=1), members_n.desc(), C.created_at.desc(), C.id)

    total = db.scalar(select(func.count()).select_from(C).where(*conditions)) or 0
    rows = db.scalars(select(C).where(*conditions).order_by(*order).limit(limit).offset(offset)).all()
    return {"items": _cards(db, list(rows), me), "total": total, "limit": limit, "offset": offset}


# ================================================================ create / edit
def _published_courses(db: Session, course_ids) -> list[Course]:
    wanted = set(course_ids)
    courses = list(db.scalars(select(Course).where(Course.id.in_(wanted), Course.is_published.is_(True))))
    if len(courses) != len(wanted):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "One of the courses was not found")
    return courses


def _check_tutor(db: Session, tutor_id: uuid.UUID | None, course_ids: set[uuid.UUID]) -> uuid.UUID | None:
    """The referent tutor is a mentor (level 2+, still enrolled) of one of the circle's courses."""
    if tutor_id is None:
        return None
    tutor = db.get(User, tutor_id)
    ok = (
        tutor is not None
        and tutor.is_active
        and (tutor.academic_level or 0) >= 2
        and db.scalar(
            select(MentorCourse.mentor_id)
            .join(
                Enrollment,
                and_(
                    Enrollment.student_id == MentorCourse.mentor_id,
                    Enrollment.course_id == MentorCourse.course_id,
                    Enrollment.status.in_(READER_STATES),
                ),
            )
            .where(MentorCourse.mentor_id == tutor_id, MentorCourse.course_id.in_(course_ids))
            .limit(1)
        )
        is not None
    )
    if not ok:
        raise HTTPException(status.HTTP_409_CONFLICT, "The referent tutor must be a mentor of one of the circle's courses")
    return tutor_id


def _make_tutor_member(db: Session, community_id: uuid.UUID, tutor_id: uuid.UUID) -> None:
    member = _membership(db, community_id, tutor_id)
    if member is None:
        db.add(CommunityMember(community_id=community_id, user_id=tutor_id, role="moderator", status="active"))
    else:
        member.status = "active"
        if member.role == "member":
            member.role = "moderator"


def create(db: Session, me: User, data) -> dict:
    _published_courses(db, data.course_ids)
    if me.role != "admin" and not (set(_my_course_ids(db, me)) & set(data.course_ids)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Enroll in one of these courses first")
    tutor = _check_tutor(db, data.tutor_id, set(data.course_ids))
    community = Community(
        name=data.name,
        description=data.description,
        created_by=me.id,
        join_policy=data.join_policy,
        is_inter_campus=data.is_inter_campus,
        campus=data.campus or ((me.university or "")[:100] or None),
        sessions_per_week=data.sessions_per_week,
        tutor_id=tutor,
    )
    db.add(community)
    db.flush()
    for course_id in data.course_ids:
        db.add(CommunityCourse(community_id=community.id, course_id=course_id))
    db.add(CommunityMember(community_id=community.id, user_id=me.id, role="admin", status="active"))
    if tutor and tutor != me.id:
        db.add(CommunityMember(community_id=community.id, user_id=tutor, role="moderator", status="active"))
    db.commit()
    return detail(db, me, community.id)


def update(db: Session, me: User, community_id: uuid.UUID, changes: dict) -> dict:
    community = _get(db, community_id, lock=True)
    _require_role(db, me, community.id, ("admin",))
    for name in ("name", "join_policy", "is_inter_campus"):
        if name in changes and changes[name] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"'{name}' cannot be empty")
    for name in ("name", "description", "join_policy", "is_inter_campus", "campus", "sessions_per_week"):
        if name in changes:
            setattr(community, name, changes[name])

    current = {l.course_id: l for l in db.scalars(select(CommunityCourse).where(CommunityCourse.community_id == community.id))}
    final_courses = set(current)
    if "course_ids" in changes and changes["course_ids"] is not None:
        _published_courses(db, changes["course_ids"])
        final_courses = set(changes["course_ids"])
        for course_id, link in current.items():
            if course_id not in final_courses:
                db.delete(link)
        for course_id in final_courses - set(current):
            db.add(CommunityCourse(community_id=community.id, course_id=course_id))

    if "tutor_id" in changes:
        community.tutor_id = _check_tutor(db, changes["tutor_id"], final_courses)
        if community.tutor_id:
            _make_tutor_member(db, community.id, community.tutor_id)
    elif "course_ids" in changes and community.tutor_id:
        _check_tutor(db, community.tutor_id, final_courses)  # the tutor must still fit the new courses
    db.commit()
    return detail(db, me, community.id)


def delete(db: Session, me: User, community_id: uuid.UUID) -> None:
    community = _get(db, community_id, lock=True)
    _require_role(db, me, community.id, ("admin",))
    db.delete(community)  # members, messages and quizzes disappear with it (database cascade)
    db.commit()


# ============================================================ join / leave
def join(db: Session, me: User, community_id: uuid.UUID) -> dict:
    community = _get(db, community_id)
    existing = _membership(db, community.id, me.id)
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "You already belong to this circle" if existing.status == "active" else "Your request is already waiting for an answer",
        )
    linked = set(db.scalars(select(CommunityCourse.course_id).where(CommunityCourse.community_id == community.id)))
    if not (linked & set(_my_course_ids(db, me))):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Enroll in one of this circle's courses first")
    member_status = "active" if community.join_policy == "open" else "pending"
    db.add(CommunityMember(community_id=community.id, user_id=me.id, role="member", status=member_status))
    try:
        db.commit()
    except IntegrityError:  # two clicks at the same moment
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You already belong to this circle")
    if member_status == "pending":
        managers = db.scalars(
            select(CommunityMember.user_id).where(
                CommunityMember.community_id == community.id,
                CommunityMember.status == "active",
                CommunityMember.role.in_(MANAGERS),
            )
        ).all()
        for manager_id in managers:
            activity.notify_community(db, "community_join_request", manager_id, me, community.id, community.name)
    return detail(db, me, community.id)


def leave(db: Session, me: User, community_id: uuid.UUID) -> None:
    """Withdraws a pending request, or leaves the circle."""
    community = _get(db, community_id, lock=True)
    member = _membership(db, community.id, me.id)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You are not part of this circle")
    if member.status == "active":
        if member.role == "admin" and _other_admins(db, community.id, me.id) == 0:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "You are the only admin: promote another admin first, or delete the circle",
            )
        if community.tutor_id == me.id:
            community.tutor_id = None
    db.delete(member)
    db.commit()


# ================================================================== members
def _member_out(member: CommunityMember, user: User, community: Community) -> dict:
    return {
        "user": user,
        "role": member.role,
        "status": member.status,
        "joined_at": member.joined_at,
        "is_tutor": community.tutor_id == user.id,
    }


def list_members(
    db: Session, me: User, community_id: uuid.UUID, *, status_filter: str, q: str | None, role: str | None, limit: int, offset: int
) -> dict:
    community = _get(db, community_id)
    mine = _membership(db, community.id, me.id)
    if mine is None or mine.status != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Join this circle to see its members")
    if status_filter == "pending" and mine.role not in MANAGERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the managers can see the requests")
    M = CommunityMember
    conditions = [M.community_id == community.id, M.status == status_filter]
    if role:
        conditions.append(M.role == role)
    if q:
        pattern = _like(q)
        conditions.append(
            or_(
                User.first_name.ilike(pattern, escape="\\"),
                User.last_name.ilike(pattern, escape="\\"),
                func.concat(User.first_name, " ", User.last_name).ilike(pattern, escape="\\"),
            )
        )
    rank = case((M.role == "admin", 0), (M.role == "moderator", 1), else_=2)
    order = (M.joined_at.asc(), User.id) if status_filter == "pending" else (rank, User.first_name, User.last_name, User.id)
    base = select(M, User).join(User, User.id == M.user_id).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(base.order_by(*order).limit(limit).offset(offset)).all()
    return {"items": [_member_out(m, u, community) for m, u in rows], "total": total, "limit": limit, "offset": offset}


def _pending(db: Session, community_id: uuid.UUID, user_id: uuid.UUID) -> CommunityMember:
    member = _membership(db, community_id, user_id)
    if member is None or member.status != "pending":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no pending request from this student")
    return member


def approve(db: Session, me: User, community_id: uuid.UUID, user_id: uuid.UUID) -> None:
    community = _get(db, community_id)
    _require_role(db, me, community.id, MANAGERS)
    member = _pending(db, community.id, user_id)
    member.status = "active"
    db.commit()
    activity.notify_community(db, "community_approved", user_id, me, community.id, community.name)


def approve_all(db: Session, me: User, community_id: uuid.UUID) -> int:
    community = _get(db, community_id)
    _require_role(db, me, community.id, MANAGERS)
    waiting = db.scalars(
        select(CommunityMember).where(CommunityMember.community_id == community.id, CommunityMember.status == "pending")
    ).all()
    for member in waiting:
        member.status = "active"
    db.commit()
    for member in waiting:
        activity.notify_community(db, "community_approved", member.user_id, me, community.id, community.name)
    return len(waiting)


def decline(db: Session, me: User, community_id: uuid.UUID, user_id: uuid.UUID) -> None:
    community = _get(db, community_id)
    _require_role(db, me, community.id, MANAGERS)
    db.delete(_pending(db, community.id, user_id))  # the student may ask again later
    db.commit()


def set_role(db: Session, me: User, community_id: uuid.UUID, user_id: uuid.UUID, role: str) -> dict:
    community = _get(db, community_id, lock=True)
    _require_role(db, me, community.id, ("admin",))
    member = _membership(db, community.id, user_id)
    if member is None or member.status != "active":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This student is not a member")
    if member.role == "admin" and role != "admin" and _other_admins(db, community.id, user_id) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "A circle needs at least one admin")
    if community.tutor_id == user_id and role == "member":
        raise HTTPException(status.HTTP_409_CONFLICT, "The referent tutor must stay at least a moderator")
    member.role = role
    db.commit()
    return _member_out(member, db.get(User, user_id), community)


def remove(db: Session, me: User, community_id: uuid.UUID, user_id: uuid.UUID) -> None:
    if user_id == me.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "To leave the circle, use the leave action")
    community = _get(db, community_id, lock=True)
    mine = _require_role(db, me, community.id, MANAGERS)
    member = _membership(db, community.id, user_id)
    if member is None or member.status != "active":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This student is not a member")
    if mine.role != "admin" and member.role != "member":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin can remove a moderator or an admin")
    if community.tutor_id == user_id:
        community.tutor_id = None
    db.delete(member)
    db.commit()

# ================================================================== messages
MAX_PINNED = 3


def _require_active(db: Session, me: User, community_id: uuid.UUID) -> tuple[Community, CommunityMember]:
    community = _get(db, community_id)
    member = _membership(db, community.id, me.id)
    if member is None or member.status != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Join this circle to take part in the discussion")
    return community, member


def _cursor(message: CommunityMessage) -> str:
    return base64.urlsafe_b64encode(f"{message.sent_at.isoformat()}|{message.id}".encode()).decode()


def _parse_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        stamp, ident = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
        return datetime.fromisoformat(stamp), uuid.UUID(ident)
    except Exception:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Invalid cursor")


def _message_dicts(db: Session, messages: list[CommunityMessage], me: User) -> list[dict]:
    sender_ids = {m.sender_id for m in messages}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(sender_ids)))} if sender_ids else {}
    return [
        {
            "id": m.id,
            "sender": users[m.sender_id],
            "mine": m.sender_id == me.id,
            "content": m.content_text,
            "sent_at": m.sent_at,
            "is_pinned": m.is_pinned,
        }
        for m in messages
    ]


def pinned_messages(db: Session, me: User, community_id: uuid.UUID) -> list[dict]:
    rows = db.scalars(
        select(CommunityMessage)
        .where(CommunityMessage.community_id == community_id, CommunityMessage.is_pinned.is_(True))
        .order_by(CommunityMessage.sent_at.desc())
        .limit(MAX_PINNED)
    ).all()
    return _message_dicts(db, list(rows), me)


def list_messages(db: Session, me: User, community_id: uuid.UUID, limit: int, before: str | None, after: str | None) -> dict:
    _require_active(db, me, community_id)
    M = CommunityMessage
    base = select(M).where(M.community_id == community_id)
    more_older = False
    if after:  # polling: only what is NEWER than the last message the page already has
        stamp, ident = _parse_cursor(after)
        items = list(db.scalars(base.where(tuple_(M.sent_at, M.id) > (stamp, ident)).order_by(M.sent_at, M.id).limit(limit)))
    else:  # first load, or "load older"
        query = base
        if before:
            stamp, ident = _parse_cursor(before)
            query = query.where(tuple_(M.sent_at, M.id) < (stamp, ident))
        rows = list(db.scalars(query.order_by(M.sent_at.desc(), M.id.desc()).limit(limit + 1)))
        more_older = len(rows) > limit
        items = list(reversed(rows[:limit]))
    return {
        "items": _message_dicts(db, items, me),
        "next_cursor": _cursor(items[0]) if more_older and items else None,
        "latest_cursor": _cursor(items[-1]) if items else None,
    }


def send_message(db: Session, me: User, community_id: uuid.UUID, content: str) -> dict:
    _require_active(db, me, community_id)
    message = CommunityMessage(community_id=community_id, sender_id=me.id, content_text=content)
    db.add(message)
    db.commit()
    db.refresh(message)
    return _message_dicts(db, [message], me)[0]


def mark_read(db: Session, me: User, community_id: uuid.UUID) -> None:
    _, member = _require_active(db, me, community_id)
    member.last_read_at = func.now()
    db.commit()


def _get_message(db: Session, community_id: uuid.UUID, message_id: uuid.UUID) -> CommunityMessage:
    message = db.get(CommunityMessage, message_id)
    if message is None or message.community_id != community_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found")
    return message


def set_pinned(db: Session, me: User, community_id: uuid.UUID, message_id: uuid.UUID, pinned: bool) -> dict:
    community = _get(db, community_id, lock=True)  # the lock keeps the limit of 3 safe
    _require_role(db, me, community.id, MANAGERS)
    message = _get_message(db, community.id, message_id)
    if pinned and not message.is_pinned:
        count = db.scalar(
            select(func.count())
            .select_from(CommunityMessage)
            .where(CommunityMessage.community_id == community.id, CommunityMessage.is_pinned.is_(True))
        )
        if (count or 0) >= MAX_PINNED:
            raise HTTPException(status.HTTP_409_CONFLICT, f"At most {MAX_PINNED} messages can be pinned: unpin one first")
    message.is_pinned = pinned
    db.commit()
    db.refresh(message)
    return _message_dicts(db, [message], me)[0]


def delete_message(db: Session, me: User, community_id: uuid.UUID, message_id: uuid.UUID) -> None:
    _, member = _require_active(db, me, community_id)
    message = _get_message(db, community_id, message_id)
    if message.sender_id != me.id and member.role not in MANAGERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own messages")
    db.delete(message)
    db.commit()


def summary(db: Session, me: User) -> dict:
    """For the sidebar badge: unread messages in my circles, and requests waiting for me."""
    unread = db.scalar(
        select(func.count())
        .select_from(CommunityMessage)
        .join(
            CommunityMember,
            and_(CommunityMember.community_id == CommunityMessage.community_id, CommunityMember.user_id == me.id, CommunityMember.status == "active"),
        )
        .where(
            CommunityMessage.sender_id != me.id,
            CommunityMessage.sent_at > func.coalesce(CommunityMember.last_read_at, CommunityMember.joined_at),
        )
    )
    managed = select(CommunityMember.community_id).where(
        CommunityMember.user_id == me.id, CommunityMember.status == "active", CommunityMember.role.in_(MANAGERS)
    )
    pending = db.scalar(
        select(func.count())
        .select_from(CommunityMember)
        .where(CommunityMember.community_id.in_(managed), CommunityMember.status == "pending")
    )
    return {"unread_messages": unread or 0, "pending_requests": pending or 0}