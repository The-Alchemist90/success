import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.content import Page
from app.schemas.files import FileItem, OpenIn, Source
from app.schemas.resource import Kind
from app.services import file_service as svc

router = APIRouter(prefix="/files", tags=["Files"])
NO_CONTENT = status.HTTP_204_NO_CONTENT


@router.get("", response_model=Page[FileItem])
def read_files(
    scope: Literal["all", "saved", "opened"] = Query(default="all", description="all = every file I can reach, opened = my downloads"),
    source: Source | None = Query(default=None, description="The folder: resource (circles), project, post, other"),
    q: str | None = Query(default=None, max_length=100),
    kind: Kind | None = Query(default=None),
    community_id: uuid.UUID | None = Query(default=None),
    sort: Literal["newest", "official", "name"] = Query(default="newest"),
    lang: Literal["fr", "en"] = Query(default="en"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_files(
        db, user, lang, scope=scope, source=source, q=q.strip() if q else None, kind=kind,
        community_id=community_id, sort=sort, limit=limit, offset=offset,
    )


@router.post("/opened", status_code=NO_CONTENT)
def remember_open(data: OpenIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Called when the student opens or downloads a file anywhere in the app."""
    svc.record_open(db, user, data)
    return Response(status_code=NO_CONTENT)


@router.delete("/opened/{key}", status_code=NO_CONTENT)
def forget_one(key: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.forget_open(db, user, key[:64])
    return Response(status_code=NO_CONTENT)


@router.delete("/opened", status_code=NO_CONTENT)
def clear_history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.clear_opened(db, user)
    return Response(status_code=NO_CONTENT)