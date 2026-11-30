import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user, require_admin
from app.models import User
from app.routers.posts import user_key
from app.schemas.content import Page
from app.schemas.project import DraftIn, ProjectBriefIn, ProjectBriefOut, ReviewIn, SubmissionOut, SubmitIn
from app.schemas.social import MediaSignatureOut
from app.services import media_service
from app.services import project_service as svc

router = APIRouter(tags=["Projects"])
NO_CONTENT = status.HTTP_204_NO_CONTENT
Kind = Literal["module", "course"]


# ============================================================== briefs
@router.get("/modules/{module_id}/project", response_model=ProjectBriefOut)
def read_module_project(module_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.read_brief(db, user, "module", module_id)


@router.put("/modules/{module_id}/project", response_model=ProjectBriefOut)
def put_module_project(module_id: uuid.UUID, data: ProjectBriefIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return svc.put_brief(db, admin, "module", module_id, data)


@router.delete("/modules/{module_id}/project", status_code=NO_CONTENT)
def delete_module_project(module_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    svc.delete_brief(db, admin, "module", module_id)
    return Response(status_code=NO_CONTENT)


@router.get("/courses/{course_id}/project", response_model=ProjectBriefOut)
def read_course_project(course_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.read_brief(db, user, "course", course_id)


@router.put("/courses/{course_id}/project", response_model=ProjectBriefOut)
def put_course_project(course_id: uuid.UUID, data: ProjectBriefIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return svc.put_brief(db, admin, "course", course_id, data)


@router.delete("/courses/{course_id}/project", status_code=NO_CONTENT)
def delete_course_project(course_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    svc.delete_brief(db, admin, "course", course_id)
    return Response(status_code=NO_CONTENT)


# ============================================================== draft
@router.put("/projects/{kind}/{project_id}/draft", response_model=SubmissionOut)
def save_draft(
    kind: Kind,
    project_id: uuid.UUID,
    data: DraftIn,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Autosave. Creates the draft the first time, updates it afterwards (no mentor needed yet)."""
    submission, removed = svc.save_draft(db, user, kind, project_id, data)
    if settings.cloudinary_configured:
        for public_id in removed:
            background_tasks.add_task(media_service.delete_remote_project_file, public_id)
    return submission


# ======================================================== submissions
# NOTE: fixed paths (/submissions/files/signature) come BEFORE /submissions/{submission_id}.
@router.post("/submissions/files/signature", response_model=MediaSignatureOut)
@limiter.limit("40/hour", key_func=user_key)
def file_signature(request: Request, user: User = Depends(get_current_user)):
    """Step 1 of attaching a file: permission to upload ONE file straight to Cloudinary."""
    if not settings.cloudinary_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File upload is not configured")
    return media_service.build_project_upload(user.id)


@router.get("/submissions", response_model=Page[SubmissionOut])
def list_submissions(
    role: Literal["student", "mentor"] = Query(default="student", description="student = my projects, mentor = my mentees' projects"),
    status_filter: Literal["draft", "pending", "changes_requested", "approved", "rejected", "reviewed", "all"] = Query(default="all", alias="status"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_mine(db, user, role, status_filter, limit, offset)


@router.get("/submissions/{submission_id}", response_model=SubmissionOut)
def read_submission(submission_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.get_one(db, user, submission_id)


@router.post("/submissions/{submission_id}/submit", response_model=SubmissionOut)
@limiter.limit("20/hour", key_func=user_key)
def submit(
    request: Request,
    submission_id: uuid.UUID,
    data: SubmitIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.submit(db, user, submission_id, data.mentorship_id)


@router.post("/submissions/{submission_id}/review", response_model=SubmissionOut)
def review(submission_id: uuid.UUID, data: ReviewIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.review(db, user, submission_id, data)