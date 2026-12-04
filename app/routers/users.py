from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user
from app.models import User
from app.routers.auth import COOKIE_NAME, COOKIE_PATH
from app.schemas.auth import AvatarSaveIn, AvatarSignatureOut, ChangePasswordIn, MessageOut, ProfileUpdate, UserOut
from app.services import auth_service, media_service

router = APIRouter(prefix="/users", tags=["Users"])


def _require_photo_service() -> None:
    if not settings.cloudinary_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Photo service is not configured")


@router.get("/me", response_model=UserOut)
def read_me(user: User = Depends(get_current_user)):
    return user

@router.patch("/me", response_model=UserOut)
def update_me(data: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return auth_service.update_profile(db, user, data.model_dump(exclude_unset=True))


@router.post("/me/password", response_model=MessageOut)
def change_my_password(
    data: ChangePasswordIn,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    auth_service.change_password(db, user, data.current_password, data.new_password)
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return MessageOut(message="Password changed. Please log in again.")


# ------------------------------------------------------------ profile picture
@router.post("/me/avatar/signature", response_model=AvatarSignatureOut)
@limiter.limit("10/hour")
def avatar_signature(request: Request, user: User = Depends(get_current_user)):
    """Step 1: the browser asks for permission to upload ONE picture to Cloudinary."""
    _require_photo_service()
    return media_service.build_avatar_upload(user.id)


@router.put("/me/avatar", response_model=UserOut)
def save_avatar(data: AvatarSaveIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Step 2: after uploading, the browser reports what Cloudinary answered. We check the proof."""
    _require_photo_service()
    valid_place = data.public_id == media_service.avatar_public_id(user.id)
    if not valid_place or not media_service.verify_upload_response(data.public_id, data.version, data.signature):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid upload")
    user.profile_pic_cloudinary_id = media_service.stored_avatar_id(data.public_id, data.version)
    db.commit()
    db.refresh(user)
    return user


@router.delete("/me/avatar", response_model=UserOut)
def remove_avatar(
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.profile_pic_cloudinary_id:
        user.profile_pic_cloudinary_id = None
        db.commit()
        db.refresh(user)
        if settings.cloudinary_configured:
            background_tasks.add_task(media_service.delete_remote_avatar, user.id)
    return user