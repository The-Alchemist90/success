from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import get_current_user
from app.models import User
from app.schemas.auth import (
    CodeIn,
    ForgotPasswordIn,
    LoginIn,
    MessageOut,
    RefreshIn,
    RegisterIn,
    ResetPasswordIn,
    TokenOut,
    UserOut,
)
from app.services import auth_service
from app.services.email_service import send_code_email

router = APIRouter(prefix="/auth", tags=["Authentication"])

COOKIE_NAME = "refresh_token"
COOKIE_PATH = "/auth"  # the browser sends this cookie ONLY to /auth/... routes


def _is_mobile(request: Request) -> bool:
    return request.headers.get("x-client", "").lower() == "mobile"


def _set_refresh_cookie(response: Response, token: str, lifetime: timedelta) -> None:
    persistent = lifetime > timedelta(days=1)  # short sessions ("public computer") die with the browser
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=int(lifetime.total_seconds()) if persistent else None,
        httponly=True,                      # JavaScript can never read it
        secure=settings.is_production,      # HTTPS only in production
        samesite=settings.cookie_samesite,
        path=COOKIE_PATH,
    )


def _token_response(
    request: Request, response: Response, user: User, access: str, refresh: str, lifetime: timedelta
) -> TokenOut:
    body_refresh = None
    if _is_mobile(request):
        body_refresh = refresh  # a phone has no cookie jar: it keeps the token in secure storage
    else:
        _set_refresh_cookie(response, refresh, lifetime)
    return TokenOut(
        access_token=access,
        expires_in=settings.access_token_minutes * 60,
        refresh_token=body_refresh,
        user=UserOut.model_validate(user),
    )


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.register_rate_limit)
def register(
    request: Request,
    data: RegisterIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    user = auth_service.register_user(db, data)
    code = auth_service.create_code(db, user, "email_verification")
    background_tasks.add_task(send_code_email, user.email, "email_verification", code, user.preferred_language)
    return user


@router.post("/login", response_model=TokenOut)
@limiter.limit(settings.login_rate_limit)
def login(request: Request, response: Response, data: LoginIn, db: Session = Depends(get_db)):
    user = auth_service.authenticate(db, data.identifier, data.password)
    access, refresh, lifetime = auth_service.issue_session(db, user, request, data.public_computer)
    return _token_response(request, response, user, access, refresh, lifetime)


@router.post("/refresh", response_model=TokenOut)
@limiter.limit("30/minute")
def refresh(
    request: Request,
    response: Response,
    payload: RefreshIn | None = None,
    db: Session = Depends(get_db),
):
    plain = request.cookies.get(COOKIE_NAME) or (payload.refresh_token if payload else None)
    if not plain:
        raise auth_service.INVALID_REFRESH
    user, access, new_refresh, lifetime = auth_service.rotate_refresh(db, plain, request)
    return _token_response(request, response, user, access, new_refresh, lifetime)


@router.post("/logout", response_model=MessageOut)
def logout(
    request: Request,
    response: Response,
    payload: RefreshIn | None = None,
    db: Session = Depends(get_db),
):
    plain = request.cookies.get(COOKIE_NAME) or (payload.refresh_token if payload else None)
    auth_service.logout_session(db, plain)
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return MessageOut(message="Logged out")


@router.post("/logout-all", response_model=MessageOut)
def logout_all(
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    auth_service.logout_all(db, user)
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return MessageOut(message="Logged out of all devices")


@router.post("/verify-email", response_model=MessageOut)
@limiter.limit(settings.code_rate_limit)
def verify_email(
    request: Request,
    data: CodeIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    auth_service.verify_email(db, user, data.code)
    return MessageOut(message="Email verified")


@router.post("/resend-verification", response_model=MessageOut)
@limiter.limit(settings.code_rate_limit)
def resend_verification(
    request: Request,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.email_verified_at is None:
        code = auth_service.create_code(db, user, "email_verification")
        background_tasks.add_task(
            send_code_email, user.email, "email_verification", code, user.preferred_language
        )
    return MessageOut(message="If your email is not verified yet, a new code has been sent")


@router.post("/forgot-password", response_model=MessageOut)
@limiter.limit(settings.code_rate_limit)
def forgot_password(
    request: Request,
    data: ForgotPasswordIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    user = db.scalar(select(User).where(User.email == data.email))
    if user is not None and user.is_active:
        code = auth_service.create_code(db, user, "password_reset")
        background_tasks.add_task(send_code_email, user.email, "password_reset", code, user.preferred_language)
    # SAME answer whether the email exists or not
    return MessageOut(message="If this email is registered, a reset code has been sent")


@router.post("/reset-password", response_model=MessageOut)
@limiter.limit(settings.code_rate_limit)
def reset_password(request: Request, data: ResetPasswordIn, db: Session = Depends(get_db)):
    auth_service.reset_password(db, data.email, data.code, data.new_password)
    return MessageOut(message="Password changed. Please log in again.")