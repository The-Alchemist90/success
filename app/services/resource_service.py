import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Community, CommunityCourse, CommunityMember, Course, Resource, SavedResource, User
from app.schemas.resource import extension_of
from app.services import media_service
from app.services.community_service import MANAGERS, _require_active
from app.services.mentor_service import _like

MAX_PER_CIRCLE = 300
FILE_KINDS = ("summary", "script", "past_exam", "official")


def _get_resource(db: Session, community_id: uuid.UUID, resource_id: uuid.UUID) -> Resource:
    resource = db.get(Resource, resource_id)
    if resource is None or resource.community_id != community_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resource not found")
    return resource


def _check_course(db: Session, community_id: uuid.UUID, course_id: uuid.UUID | None) -> None:
    if course_id is None:
        return
    linked = db.scalar(
        select(CommunityCourse.course_id).where(CommunityCourse.community_id == community_id, CommunityCourse.course_id == course_id)
    )
    if linked is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This course is not linked to the circle")


def _out(db: Session, rows: list[Resource], me: User, manager: bool) -> list[dict]:
    if not rows:
        return []
    ids = [r.id for r in rows]
    saves = dict(
        db.execute(
            select(SavedResource.resource_id, func.count()).where(SavedResource.resource_id.in_(ids)).group_by(SavedResource.resource_id)
        ).all()
    )
    mine = set(db.scalars(select(SavedResource.resource_id).where(SavedResource.resource_id.in_(ids), SavedResource.user_id == me.id)))
    uploader_ids = {r.uploaded_by for r in rows if r.uploaded_by}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(uploader_ids)))} if uploader_ids else {}
    course_ids = {r.course_id for r in rows if r.course_id}
    courses = {c.id: c for c in db.scalars(select(Course).where(Course.id.in_(course_ids)))} if course_ids else {}
    items = []
    for r in rows:
        course = courses.get(r.course_id)
        own = r.uploaded_by == me.id
        items.append(
            {
                "id": r.id,
                "title": r.title,
                "kind": r.kind,
                "is_official": r.is_official,
                "created_at": r.created_at,
                "file": (
                    {"name": r.file_name, "size_bytes": r.size_bytes, "url": media_service.resource_file_url(r.cloudinary_public_id)}
                    if r.cloudinary_public_id
                    else None
                ),
                "link": r.source_url,
                "course": {"id": course.id, "code": course.code, "title": course.title_json} if course else None,
                "uploaded_by": users.get(r.uploaded_by),
                "saved_by_me": r.id in mine,
                "saves_count": saves.get(r.id, 0),
                "can_edit": own or manager,
                "can_delete": own or manager,
                "can_mark_official": manager,
            }
        )
    return items


# ======================================================================== read
def list_resources(
    db: Session, me: User, community_id: uuid.UUID, *, q: str | None, kind: str | None, course_id, official: bool,
    saved: bool, sort: str, limit: int, offset: int,
) -> dict:
    community, member = _require_active(db, me, community_id)
    R = Resource
    conditions = [R.community_id == community.id]
    if q:
        conditions.append(R.title.ilike(_like(q), escape="\\"))
    if kind:
        conditions.append(R.kind == kind)
    if course_id is not None:
        conditions.append(R.course_id == course_id)
    if official:
        conditions.append(R.is_official.is_(True))
    if saved:
        conditions.append(R.id.in_(select(SavedResource.resource_id).where(SavedResource.user_id == me.id)))
    if sort == "official":
        order = (R.is_official.desc(), R.created_at.desc(), R.id)
    elif sort == "name":
        order = (func.lower(R.title), R.id)
    else:
        order = (R.created_at.desc(), R.id)
    total = db.scalar(select(func.count()).select_from(R).where(*conditions)) or 0
    rows = db.scalars(select(R).where(*conditions).order_by(*order).limit(limit).offset(offset)).all()
    return {"items": _out(db, list(rows), me, member.role in MANAGERS), "total": total, "limit": limit, "offset": offset}


# ====================================================================== write
def signature(db: Session, me: User, community_id: uuid.UUID, file_name: str) -> dict:
    community, _ = _require_active(db, me, community_id)
    if not settings.cloudinary_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File upload is not configured")
    return media_service.build_resource_upload(community.id, extension_of(file_name))


def create(db: Session, me: User, community_id: uuid.UUID, data) -> dict:
    community, member = _require_active(db, me, community_id)
    manager = member.role in MANAGERS
    if data.kind == "official" and not manager:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the managers can add official resources")
    count = db.scalar(select(func.count()).select_from(Resource).where(Resource.community_id == community.id)) or 0
    if count >= MAX_PER_CIRCLE:
        raise HTTPException(status.HTTP_409_CONFLICT, "This circle's library is full")
    _check_course(db, community.id, data.course_id)

    resource = Resource(
        title=data.title,
        kind=data.kind,
        course_id=data.course_id,
        community_id=community.id,
        uploaded_by=me.id,
        is_official=data.kind == "official",
    )
    if data.file is not None:
        if not settings.cloudinary_configured:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File upload is not configured")
        f = data.file
        if (
            not f.public_id.startswith(media_service.resource_prefix(community.id))
            or f.public_id.rsplit(".", 1)[-1].lower() != extension_of(f.file_name)
            or not media_service.verify_upload_response(f.public_id, f.version, f.signature)
        ):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid upload")
        if db.scalar(select(Resource.id).where(Resource.cloudinary_public_id == f.public_id)):
            raise HTTPException(status.HTTP_409_CONFLICT, "This file is already in the library")
        resource.cloudinary_public_id = f.public_id
        resource.file_name = f.file_name
        resource.size_bytes = f.size_bytes
    else:
        resource.source_url = data.url
    db.add(resource)
    db.commit()
    db.refresh(resource)
    return _out(db, [resource], me, manager)[0]


def update(db: Session, me: User, community_id: uuid.UUID, resource_id: uuid.UUID, changes: dict) -> dict:
    _, member = _require_active(db, me, community_id)
    manager = member.role in MANAGERS
    resource = _get_resource(db, community_id, resource_id)
    if resource.uploaded_by != me.id and not manager:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only edit your own resources")
    if "title" in changes and changes["title"] is not None:
        resource.title = changes["title"]
    if "course_id" in changes:
        _check_course(db, community_id, changes["course_id"])
        resource.course_id = changes["course_id"]
    if "is_official" in changes and changes["is_official"] is not None:
        if not manager:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the managers can mark a resource as official")
        resource.is_official = changes["is_official"]
    if "kind" in changes and changes["kind"] is not None and changes["kind"] != resource.kind:
        new_kind = changes["kind"]
        if (resource.source_url is not None) != (new_kind == "link"):
            raise HTTPException(status.HTTP_409_CONFLICT, "A link stays a link and a file stays a file")
        if new_kind == "official" and not manager:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the managers can add official resources")
        resource.kind = new_kind
        if new_kind == "official":
            resource.is_official = True
    db.commit()
    db.refresh(resource)
    return _out(db, [resource], me, manager)[0]


def delete(db: Session, me: User, community_id: uuid.UUID, resource_id: uuid.UUID) -> str | None:
    """Returns the Cloudinary id to remove in the background (None for a link)."""
    _, member = _require_active(db, me, community_id)
    resource = _get_resource(db, community_id, resource_id)
    if resource.uploaded_by != me.id and member.role not in MANAGERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own resources")
    stored = resource.cloudinary_public_id
    db.delete(resource)
    db.commit()
    return stored


def set_saved(db: Session, me: User, community_id: uuid.UUID, resource_id: uuid.UUID, saved: bool) -> dict:
    _require_active(db, me, community_id)
    resource = _get_resource(db, community_id, resource_id)
    row = db.get(SavedResource, (me.id, resource.id))
    if saved and row is None:
        db.add(SavedResource(user_id=me.id, resource_id=resource.id))
    elif not saved and row is not None:
        db.delete(row)
    try:
        db.commit()
    except IntegrityError:  # two clicks at the same moment
        db.rollback()
    count = db.scalar(select(func.count()).select_from(SavedResource).where(SavedResource.resource_id == resource.id)) or 0
    return {"saved": saved, "saves_count": count}

def list_library(
    db: Session, me: User, *, scope: str, q: str | None, kind: str | None, community_id, course_id,
    sort: str, limit: int, offset: int,
) -> dict:
    """Every resource of the circles I belong to, or only the ones I saved."""
    memberships = {
        m.community_id: m
        for m in db.scalars(select(CommunityMember).where(CommunityMember.user_id == me.id, CommunityMember.status == "active"))
    }
    R = Resource
    conditions = [R.community_id.in_(list(memberships))]
    if community_id is not None:
        conditions.append(R.community_id == community_id)
    if course_id is not None:
        conditions.append(R.course_id == course_id)
    if q:
        conditions.append(R.title.ilike(_like(q), escape="\\"))
    if kind:
        conditions.append(R.kind == kind)
    if scope == "saved":
        conditions.append(R.id.in_(select(SavedResource.resource_id).where(SavedResource.user_id == me.id)))
    if sort == "official":
        order = (R.is_official.desc(), R.created_at.desc(), R.id)
    elif sort == "name":
        order = (func.lower(R.title), R.id)
    else:
        order = (R.created_at.desc(), R.id)
    total = db.scalar(select(func.count()).select_from(R).where(*conditions)) or 0
    rows = list(db.scalars(select(R).where(*conditions).order_by(*order).limit(limit).offset(offset)).all())
    items = _out(db, rows, me, False)
    circles = (
        {c.id: c for c in db.scalars(select(Community).where(Community.id.in_({r.community_id for r in rows})))} if rows else {}
    )
    for r, item in zip(rows, items):
        manager = memberships[r.community_id].role in MANAGERS
        own = r.uploaded_by == me.id
        item["can_edit"] = own or manager
        item["can_delete"] = own or manager
        item["can_mark_official"] = manager
        circle = circles.get(r.community_id)
        item["circle"] = {"id": circle.id, "name": circle.name} if circle else None
    return {"items": items, "total": total, "limit": limit, "offset": offset}