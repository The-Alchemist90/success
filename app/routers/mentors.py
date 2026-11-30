import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.content import Page
from app.schemas.mentorship import DeclareCourseIn, HoursOut, MentorCard, MentorMeOut, MentorProfileIn
from app.services import mentor_service as svc
from app.services import workspace_service as workspace

router = APIRouter(prefix="/mentors", tags=["Mentors"])

# NOTE: fixed paths like /mentors/me come BEFORE any /mentors/{id} path added later.
@router.get("", response_model=Page[MentorCard])
def discover_mentors(
    course_id: uuid.UUID | None = Query(default=None, description="Only mentors of this course"),
    q: str | None = Query(default=None, max_length=100, description="Name search"),
    campus: str | None = Query(default=None, max_length=150, description="Only mentors of this university"),
    askable: bool = Query(default=False, description="Only the mentors I can ask right now"),
    limit: int = Query(default=12, ge=1, le=30),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Every available mentor. The mentors I can ask come first."""
    return svc.discover(
        db, user, course_id=course_id, q=q.strip() if q else None, campus=campus, askable=askable, limit=limit, offset=offset
    )

@router.get("/me/hours", response_model=HoursOut)
def my_volunteer_hours(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Total of the mentoring sessions I marked as done."""
    return workspace.volunteer_hours(db, user)


@router.get("/me", response_model=MentorMeOut)
def read_my_mentor_space(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.get_me(db, user)


@router.put("/me/profile", response_model=MentorMeOut)
def save_my_profile(data: MentorProfileIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.save_profile(db, user, data)


@router.post("/me/courses", response_model=MentorMeOut, status_code=status.HTTP_201_CREATED)
def declare_course(data: DeclareCourseIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.declare_course(db, user, data.course_id)


@router.delete("/me/courses/{course_id}", response_model=MentorMeOut)
def remove_course(course_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.remove_course(db, user, course_id)