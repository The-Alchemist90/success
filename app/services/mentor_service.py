import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Course,
    Enrollment,
    MentorCourse,
    MentorProfile,
    MentorReview,
    MentorshipRequest,
    User,
    UserBlock,
)
from app.services import content_service as content
from app.services.enrollment_service import READER_STATES

MIN_MENTOR_LEVEL = 2
VERIFIED_SCORE = 15  # 15/20 earns a "verified" badge. It is NOT needed to mentor.


def can_mentor(user: User) -> bool:
    return (user.academic_level or 0) >= MIN_MENTOR_LEVEL


def require_mentor_level(user: User) -> None:
    if not can_mentor(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You must be at least level 2 to mentor other students")


# ================================================================== reading
def _profile_out(db: Session, profile: MentorProfile | None) -> dict | None:
    if profile is None:
        return None
    active = db.scalar(
        select(func.count())
        .select_from(MentorshipRequest)
        .where(MentorshipRequest.mentor_id == profile.user_id, MentorshipRequest.status == "accepted")
    ) or 0
    return {
        "is_available": profile.is_available,
        "max_mentees": profile.max_mentees,
        "availability_text": profile.availability_text,
        "meeting_place": profile.meeting_place,
        "bio": profile.bio,
        "active_mentees": active,
        "created_at": profile.created_at,
    }


def _courses(db: Session, user_id: uuid.UUID) -> list[dict]:
    rows = db.execute(
        select(MentorCourse, Course, Enrollment)
        .join(Course, Course.id == MentorCourse.course_id)
        .outerjoin(Enrollment, and_(Enrollment.course_id == Course.id, Enrollment.student_id == user_id))
        .where(MentorCourse.mentor_id == user_id)
        .order_by(MentorCourse.created_at)
    ).all()
    items = []
    for link, course, enrollment in rows:
        verified = (
            float(enrollment.final_score)
            if enrollment is not None
            and enrollment.status == "completed"
            and enrollment.final_score is not None
            and enrollment.final_score >= VERIFIED_SCORE
            else None
        )
        items.append(
            {
                "course_id": course.id,
                "code": course.code,
                "title": course.title_json,
                "level": course.level,
                "enrollment_status": enrollment.status if enrollment is not None else None,
                "verified_score": verified,
                "declared_at": link.created_at,
            }
        )
    return items


def get_me(db: Session, user: User) -> dict:
    courses = _courses(db, user.id)
    return {
        "can_mentor": can_mentor(user),
        "mentees_unlocked": len(courses) > 0,
        "profile": _profile_out(db, db.get(MentorProfile, user.id)),
        "courses": courses,
    }


# ================================================================== writing
def save_profile(db: Session, user: User, data) -> dict:
    require_mentor_level(user)
    profile = db.get(MentorProfile, user.id)
    if profile is None:
        profile = MentorProfile(user_id=user.id)
        db.add(profile)
    profile.is_available = data.is_available
    profile.max_mentees = data.max_mentees
    profile.availability_text = data.availability_text
    profile.meeting_place = data.meeting_place
    profile.bio = data.bio
    try:
        db.commit()
    except IntegrityError:  # two first saves at the same moment
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Please try again")
    return get_me(db, user)


def declare_course(db: Session, user: User, course_id: uuid.UUID) -> dict:
    require_mentor_level(user)
    course = content.get_course(db, course_id, user)  # a draft or unknown course answers 404
    enrollment = db.scalar(
        select(Enrollment).where(Enrollment.student_id == user.id, Enrollment.course_id == course.id)
    )
    if enrollment is None or enrollment.status not in READER_STATES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You must be enrolled in a course to mentor it")
    if db.get(MentorCourse, (user.id, course.id)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "You already mentor this course")
    if db.get(MentorProfile, user.id) is None:  # first course: the profile is created with the defaults
        db.add(MentorProfile(user_id=user.id))
        db.flush()
    db.add(MentorCourse(mentor_id=user.id, course_id=course.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You already mentor this course")
    return get_me(db, user)


def remove_course(db: Session, user: User, course_id: uuid.UUID) -> dict:
    link = db.get(MentorCourse, (user.id, course_id))
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You do not mentor this course")
    busy = db.scalar(
        select(func.count())
        .select_from(MentorshipRequest)
        .where(
            MentorshipRequest.mentor_id == user.id,
            MentorshipRequest.course_id == course_id,
            MentorshipRequest.status.in_(("pending", "accepted")),
        )
    )
    if busy:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Answer or end your pending and active mentorships for this course first",
        )
    db.delete(link)
    db.commit()
    return get_me(db, user)
# ================================================================ discovery
def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _verified_score(enrollment) -> float | None:
    if (
        enrollment is not None
        and enrollment.status == "completed"
        and enrollment.final_score is not None
        and enrollment.final_score >= VERIFIED_SCORE
    ):
        return float(enrollment.final_score)
    return None


def _my_course_ids(db: Session, me: User) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(Enrollment.course_id).where(Enrollment.student_id == me.id, Enrollment.status.in_(READER_STATES))
        )
    )


def discover(db: Session, me: User, *, course_id, q, campus, askable: bool, limit: int, offset: int) -> dict:
    """EVERY available mentor, like a friend list. Each course says whether I can ask for it now and, if not, why."""
    page = {"items": [], "total": 0, "limit": limit, "offset": offset}
    my_courses = _my_course_ids(db, me)
    my_set = set(my_courses)
    my_level = me.academic_level or 0

    def still_follows(stmt):  # a mentor must still follow the course he declared
        return stmt.join(
            Enrollment,
            and_(
                Enrollment.student_id == MentorCourse.mentor_id,
                Enrollment.course_id == MentorCourse.course_id,
                Enrollment.status.in_(READER_STATES),
            ),
        )

    qualifying = still_follows(select(MentorCourse.mentor_id))
    if course_id is not None:
        qualifying = qualifying.where(MentorCourse.course_id == course_id)
    # "I can ask him": a higher level AND one of the courses I follow
    can_ask = and_(
        User.academic_level > my_level,
        User.id.in_(still_follows(select(MentorCourse.mentor_id)).where(MentorCourse.course_id.in_(my_courses))),
    )
    blocked = (
        select(UserBlock.blocker_id)
        .where(
            or_(
                and_(UserBlock.blocker_id == me.id, UserBlock.blocked_id == User.id),
                and_(UserBlock.blocker_id == User.id, UserBlock.blocked_id == me.id),
            )
        )
        .exists()
    )
    conditions = [
        User.id.in_(qualifying),
        User.id != me.id,
        User.is_active.is_(True),
        MentorProfile.is_available.is_(True),
        ~blocked,
    ]
    if askable:
        conditions.append(can_ask)
    if q:
        pattern = _like(q)
        conditions.append(
            or_(
                User.first_name.ilike(pattern, escape="\\"),
                User.last_name.ilike(pattern, escape="\\"),
                func.concat(User.first_name, " ", User.last_name).ilike(pattern, escape="\\"),
            )
        )
    if campus:
        conditions.append(User.university.ilike(_like(campus), escape="\\"))

    page["total"] = (
        db.scalar(
            select(func.count()).select_from(
                select(User.id).join(MentorProfile, MentorProfile.user_id == User.id).where(*conditions).subquery()
            )
        )
        or 0
    )

    active = (
        select(MentorshipRequest.mentor_id.label("mid"), func.count().label("n"))
        .where(MentorshipRequest.status == "accepted")
        .group_by(MentorshipRequest.mentor_id)
        .subquery()
    )
    rated = (
        select(MentorshipRequest.mentor_id.label("mid"), func.avg(MentorReview.rating).label("avg"), func.count().label("n"))
        .select_from(MentorshipRequest)
        .join(MentorReview, MentorReview.mentorship_id == MentorshipRequest.id)
        .group_by(MentorshipRequest.mentor_id)
        .subquery()
    )
    active_n = func.coalesce(active.c.n, 0)
    is_full = case((and_(MentorProfile.max_mentees.is_not(None), active_n >= MentorProfile.max_mentees), 1), else_=0)
    ask_rank = case((can_ask, 0), else_=1)  # the mentors I can ask come first
    rows = db.execute(
        select(User, MentorProfile, active_n, rated.c.avg, func.coalesce(rated.c.n, 0))
        .join(MentorProfile, MentorProfile.user_id == User.id)
        .outerjoin(active, active.c.mid == User.id)
        .outerjoin(rated, rated.c.mid == User.id)
        .where(*conditions)
        .order_by(ask_rank, is_full, rated.c.avg.desc().nulls_last(), User.last_name, User.first_name, User.id)
        .limit(limit)
        .offset(offset)
    ).all()
    if not rows:
        return page

    mentor_ids = [row[0].id for row in rows]
    mentor_levels = {row[0].id: row[0].academic_level or 0 for row in rows}
    option_rows = db.execute(
        select(MentorCourse.mentor_id, Course, Enrollment)
        .join(Course, Course.id == MentorCourse.course_id)
        .join(
            Enrollment,
            and_(
                Enrollment.student_id == MentorCourse.mentor_id,
                Enrollment.course_id == MentorCourse.course_id,
                Enrollment.status.in_(READER_STATES),
            ),
        )
        .where(MentorCourse.mentor_id.in_(mentor_ids), Course.is_published.is_(True))
        .order_by(Course.code)
    ).all()
    mine = {
        (r.mentor_id, r.course_id): r
        for r in db.scalars(
            select(MentorshipRequest).where(
                MentorshipRequest.student_id == me.id,
                MentorshipRequest.mentor_id.in_(mentor_ids),
                MentorshipRequest.status.in_(("pending", "accepted")),
            )
        )
    }
    options: dict[uuid.UUID, list[dict]] = {}
    for mentor_id, course, enrollment in option_rows:
        request = mine.get((mentor_id, course.id))
        reason = None
        if request is None:
            if mentor_levels[mentor_id] <= my_level:
                reason = "level"
            elif course.id not in my_set:
                reason = "not_enrolled"
        options.setdefault(mentor_id, []).append(
            {
                "course_id": course.id,
                "code": course.code,
                "title": course.title_json,
                "verified_score": _verified_score(enrollment),
                "request_id": request.id if request else None,
                "request_status": request.status if request else None,
                "can_request": request is None and reason is None,
                "blocked_reason": reason,
            }
        )

    for user, profile, active_count, avg, reviews in rows:
        cap = profile.max_mentees
        full = cap is not None and active_count >= cap
        courses = options.get(user.id, [])
        page["items"].append(
            {
                "user": user,
                "bio": profile.bio,
                "availability_text": profile.availability_text,
                "meeting_place": profile.meeting_place,
                "max_mentees": cap,
                "active_mentees": active_count,
                "free_spots": None if cap is None else max(0, cap - active_count),
                "is_full": full,
                "can_request": (not full) and any(c["can_request"] for c in courses),
                "rating": round(float(avg), 1) if avg is not None else None,
                "reviews_count": reviews,
                "courses": courses,
            }
        )
    return page