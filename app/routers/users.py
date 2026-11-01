from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.deps import get_current_user
from app.models import User
from app.routers.auth import COOKIE_NAME, COOKIE_PATH
from app.schemas.auth import ChangePasswordIn, MessageOut, UserOut
from app.services import auth_service

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=UserOut)
def read_me(user: User = Depends(get_current_user)):
    return user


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