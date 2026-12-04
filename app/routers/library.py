import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.content import Page
from app.schemas.resource import Kind, ResourceOut
from app.services import resource_service as svc

router = APIRouter(prefix="/resources", tags=["Library"])


@router.get("", response_model=Page[ResourceOut])
def read_library(
    scope: Literal["all", "saved"] = Query(default="all", description="all = my circles, saved = my bookmarks"),
    q: str | None = Query(default=None, max_length=100, description="Search in the title"),
    kind: Kind | None = Query(default=None),
    community_id: uuid.UUID | None = Query(default=None, description="Only this circle"),
    course_id: uuid.UUID | None = Query(default=None),
    sort: Literal["newest", "official", "name"] = Query(default="newest"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_library(
        db, user, scope=scope, q=q.strip() if q else None, kind=kind, community_id=community_id,
        course_id=course_id, sort=sort, limit=limit, offset=offset,
    )