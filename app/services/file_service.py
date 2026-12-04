import hashlib
import uuid

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import FileOpen, SavedResource, User
from app.services import media_service

# Every file I can reach: the resources of my circles + the files of the projects I handed in
# (or that my mentees handed in to me). Drafts are not listed.
_ITEMS = """
SELECT 'resource' AS source, r.id::text AS ref_id,
       COALESCE(r.cloudinary_public_id, r.source_url) AS file_key,
       r.title AS title, COALESCE(r.file_name, r.title) AS name, r.size_bytes AS size_bytes,
       r.kind::text AS kind, r.created_at AS created_at,
       r.community_id AS context_id, c.name::text AS context, r.source_url AS link,
       r.cloudinary_public_id AS public_id, NULL::int AS version, r.is_official AS is_official
FROM resources r
JOIN communities c ON c.id = r.community_id
WHERE r.community_id IN (SELECT community_id FROM community_members WHERE user_id = :me AND status = 'active')
UNION ALL
SELECT 'project', s.id::text, f.value->>'public_id', f.value->>'file_name', f.value->>'file_name',
       NULLIF(f.value->>'size_bytes', '')::bigint, 'project', s.submitted_at,
       co.id, COALESCE(co.title_json->>CAST(:lang AS text), co.title_json->>'en', co.title_json->>'fr'), NULL,
       f.value->>'public_id', NULLIF(f.value->>'version', '')::int, false
FROM project_submissions s
CROSS JOIN LATERAL jsonb_array_elements(s.submitted_files) AS f(value)
LEFT JOIN module_projects mp ON mp.id = s.module_project_id
LEFT JOIN modules m ON m.id = mp.module_id
LEFT JOIN course_projects cp ON cp.id = s.course_project_id
JOIN courses co ON co.id = COALESCE(m.course_id, cp.course_id)
WHERE s.status <> 'draft' AND s.submitted_at IS NOT NULL
  AND (s.student_id = :me OR s.mentorship_id IN (SELECT id FROM mentorship_requests WHERE mentor_id = :me))
"""

ORDERS = {
    "newest": "created_at DESC NULLS LAST, ref_id, file_key",
    "name": "lower(title), ref_id, file_key",
    "official": "is_official DESC, created_at DESC NULLS LAST, ref_id, file_key",
}
MAX_HISTORY = 300


def _pattern(q: str) -> str:
    return "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def _where(source, scope, q, kind, community_id) -> tuple[str, dict]:
    clauses: list[str] = []
    params: dict = {}
    if source:
        clauses.append("source = :source")
        params["source"] = source
    if scope == "saved":
        clauses.append("source = 'resource' AND ref_id IN (SELECT resource_id::text FROM saved_resources WHERE user_id = :me)")
    if q:
        clauses.append("(title ILIKE :q ESCAPE '!' OR name ILIKE :q ESCAPE '!' OR context ILIKE :q ESCAPE '!')")
        params["q"] = _pattern(q)
    if kind:
        clauses.append("kind = :kind")
        params["kind"] = kind
    if community_id is not None:
        clauses.append("source = 'resource' AND context_id = :community")
        params["community"] = community_id
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _url(row) -> str | None:
    if not row["public_id"]:
        return None
    if row["source"] == "resource":
        return media_service.resource_file_url(row["public_id"])
    return media_service.project_file_url(row["public_id"], row["version"]) if row["version"] else None


def list_files(
    db: Session, me: User, lang: str, *, scope: str, source: str | None, q: str | None, kind: str | None,
    community_id, sort: str, limit: int, offset: int,
) -> dict:
    if scope == "opened":
        return list_opened(db, me, source=source, q=q, limit=limit, offset=offset)
    where, params = _where(source, scope, q, kind, community_id)
    params.update(me=me.id, lang=lang)
    total = db.execute(text(f"WITH items AS ({_ITEMS}) SELECT count(*) FROM items{where}"), params).scalar_one()
    rows = (
        db.execute(
            text(f"WITH items AS ({_ITEMS}) SELECT * FROM items{where} ORDER BY {ORDERS[sort]} LIMIT :limit OFFSET :offset"),
            {**params, "limit": limit, "offset": offset},
        )
        .mappings()
        .all()
    )
    resource_ids = [uuid.UUID(r["ref_id"]) for r in rows if r["source"] == "resource"]
    saved = (
        set(db.scalars(select(SavedResource.resource_id).where(SavedResource.user_id == me.id, SavedResource.resource_id.in_(resource_ids))))
        if resource_ids
        else set()
    )
    items = []
    for r in rows:
        is_resource = r["source"] == "resource"
        items.append(
            {
                "key": f'{r["source"]}:{r["ref_id"]}:{r["file_key"]}',
                "source": r["source"],
                "ref_id": r["ref_id"],
                "title": r["title"],
                "name": r["name"],
                "size_bytes": r["size_bytes"],
                "kind": r["kind"],
                "is_official": r["is_official"],
                "created_at": r["created_at"],
                "context": {"type": "circle" if is_resource else "course", "id": r["context_id"], "name": r["context"]},
                "link": r["link"],
                "url": _url(r),
                "saved_by_me": is_resource and uuid.UUID(r["ref_id"]) in saved,
            }
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


# ================================================================ downloaded
def list_opened(db: Session, me: User, *, source: str | None, q: str | None, limit: int, offset: int) -> dict:
    conditions = [FileOpen.user_id == me.id]
    if source:
        conditions.append(FileOpen.source == source)
    if q:
        pattern = _pattern(q)
        conditions.append(FileOpen.name.ilike(pattern, escape="!") | FileOpen.context.ilike(pattern, escape="!"))
    total = db.scalar(select(func.count()).select_from(FileOpen).where(*conditions)) or 0
    rows = db.scalars(select(FileOpen).where(*conditions).order_by(FileOpen.last_opened_at.desc()).limit(limit).offset(offset)).all()
    items = [
        {
            "key": o.file_key,
            "source": o.source,
            "ref_id": o.ref_id,
            "title": o.name,
            "name": o.name,
            "size_bytes": o.size_bytes,
            "kind": None,
            "created_at": o.last_opened_at,
            "context_label": o.context,
            "url": o.url,
            "open_count": o.open_count,
        }
        for o in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def record_open(db: Session, me: User, data) -> None:
    key = hashlib.sha256(f"{data.source}|{data.url}".encode("utf-8")).hexdigest()
    stmt = pg_insert(FileOpen).values(
        user_id=me.id, file_key=key, source=data.source, ref_id=data.ref_id, name=data.name,
        url=data.url, size_bytes=data.size_bytes, context=data.context,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[FileOpen.user_id, FileOpen.file_key],
        set_={
            "last_opened_at": func.now(),
            "open_count": FileOpen.__table__.c.open_count + 1,
            "name": data.name,
            "size_bytes": data.size_bytes,
            "context": data.context,
        },
    )
    db.execute(stmt)
    keep = select(FileOpen.file_key).where(FileOpen.user_id == me.id).order_by(FileOpen.last_opened_at.desc()).limit(MAX_HISTORY)
    db.execute(delete(FileOpen).where(FileOpen.user_id == me.id, FileOpen.file_key.not_in(keep)))
    db.commit()


def forget_open(db: Session, me: User, key: str) -> None:
    db.execute(delete(FileOpen).where(FileOpen.user_id == me.id, FileOpen.file_key == key))
    db.commit()


def clear_opened(db: Session, me: User) -> None:
    db.execute(delete(FileOpen).where(FileOpen.user_id == me.id))
    db.commit()