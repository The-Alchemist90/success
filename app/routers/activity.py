import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.activity import MyStats, NotificationList
from app.schemas.auth import MessageOut
from app.services import activity_service as svc

router = APIRouter(prefix="/users/me", tags=["Activity"])


@router.get("/notifications", response_model=NotificationList)
def read_notifications(
    limit: int = Query(default=8, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    unread_only: bool = Query(default=False),
    group: Literal["social", "mentoring", "circles", "other"] | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return svc.list_notifications(db, user, limit, offset, unread_only, group)


@router.post("/notifications/read-all", response_model=MessageOut)
def read_all(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.mark_all_read(db, user)
    return MessageOut(message="All notifications marked as read")


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def read_one(notification_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.mark_read(db, user, notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/notifications/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_one(notification_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    svc.delete_notification(db, user, notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/notifications", status_code=status.HTTP_204_NO_CONTENT)
def clear_read(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Removes the notifications I already read."""
    svc.clear_read(db, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/stats", response_model=MyStats)
def read_stats(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return svc.my_stats(db, user)