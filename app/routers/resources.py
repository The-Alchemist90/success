import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user
from app.models import User
from app.routers.posts import user_key
from app.schemas.content import Page
from app.schemas.resource import Kind, ResourceCreate, ResourceOut, ResourceUpdate, SaveOut, SignatureIn
from app.schemas.social import MediaSignatureOut
from app.services import media_service
from app.services import resource_service as svc

router = APIRouter(prefix="/communities", tags=["Circle resources"])
NO_CONTENT = status.HTTP_204_NO_CONTENT


@router.post("/{community_id}/resources/signature", response_model=MediaSignatureOut)
@limiter.limit("40/hour", key_func=user_key)
def file_signature(
    request: Request, community_id: uuid.UUID, data: SignatureIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Step 1 of adding a file: permission to upload ONE file straight to Cloudinary."""
    return svc.signature(db, user, community_id, data.file_name)


@router.get("/{community_id}/resources", response_model=Page[ResourceOut])
def read_resources(
    community_id: uuid.UUID,
    q: str | None = Query(default=None, max_length=100, description="Search in the title"),
    kind: Kind | None = Query(default=None),
    course_id: uuid.UUID | None = Query(default=None),
    official: bool = Query(default=False, description="Only the official resources"),
    saved: bool = Query(default=False, description="Only the ones I saved"),
    sort: Literal["newest", "official", "name"] = Query(default="newest"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_resources(
        db, user, community_id, q=q.strip() if q else None, kind=kind, course_id=course_id,
        official=official, saved=saved, sort=sort, limit=limit, offset=offset,
    )


@router.post("/{community_id}/resources", response_model=ResourceOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("30/hour", key_func=user_key)
def add_resource(
    request: Request, community_id: uuid.UUID, data: ResourceCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    return svc.create(db, user, community_id, data)


@router.patch("/{community_id}/resources/{resource_id}", response_model=ResourceOut)
def edit_resource(
    community_id: uuid.UUID, resource_id: uuid.UUID, data: ResourceUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    return svc.update(db, user, community_id, resource_id, data.model_dump(exclude_unset=True))


@router.delete("/{community_id}/resources/{resource_id}", status_code=NO_CONTENT)
def remove_resource(
    community_id: uuid.UUID,
    resource_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stored = svc.delete(db, user, community_id, resource_id)
    if stored and settings.cloudinary_configured:
        background_tasks.add_task(media_service.delete_remote_project_file, stored)  # removes any raw file
    return Response(status_code=NO_CONTENT)


@router.put("/{community_id}/resources/{resource_id}/save", response_model=SaveOut)
def save_resource(community_id: uuid.UUID, resource_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.set_saved(db, user, community_id, resource_id, True)


@router.delete("/{community_id}/resources/{resource_id}/save", response_model=SaveOut)
def unsave_resource(community_id: uuid.UUID, resource_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.set_saved(db, user, community_id, resource_id, False)