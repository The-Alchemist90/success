import hmac
import random
import re
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    DUMMY_HASH,
    create_access_token,
    generate_code,
    hash_code,
    hash_password,
    hash_token,
    new_refresh_token,
    verify_password,
)
from app.models import AuthCode, RefreshToken, User
from app.schemas.auth import RegisterIn

INVALID_CREDENTIALS = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Invalid credentials, or account temporarily locked",
)
INVALID_REFRESH = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session"
)
INVALID_CODE = HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired code")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


_STOP_WORDS = {"de", "du", "des", "la", "le", "les", "d", "l", "of", "the", "et", "and", "a"}


def university_code(university: str | None) -> str:
    """'Universite de Yaounde I' -> 'UYI'. Three letters, padded with X."""
    if not university:
        return "XXX"
    ascii_text = unicodedata.normalize("NFKD", university).encode("ascii", "ignore").decode()
    words = re.findall(r"[A-Za-z0-9]+", ascii_text)
    letters = "".join(w[0].upper() for w in words if w.lower() not in _STOP_WORDS)
    return letters[:4].ljust(4, "X")


def generate_matricule(university: str | None) -> str:
    """Example: 26SUYI-4821  (year + S + university code + 4 random digits)."""
    year = utcnow().strftime("%y")
    return f"{year}S{university_code(university)}-{random.randint(0, 9999):04d}"


def register_user(db: Session, data: RegisterIn) -> User:
    for _ in range(5):  
        user = User(
            first_name=data.first_name,
            last_name=data.last_name,
            email=data.email,
            phone=data.phone,
            password_hash=hash_password(data.password),
            university=data.university,
            faculty=data.faculty,
            department=data.department,
            specialty=data.specialty,
            academic_level=data.academic_level,
            preferred_language=data.preferred_language,
            birthdate=data.birthdate,
            matricule=generate_matricule(data.university),
            charter_accepted_at=utcnow(),
            password_changed_at=utcnow(),
        )
        try:
            with db.begin_nested():  
                db.add(user)
                db.flush()
            db.commit()
            db.refresh(user)
            return user
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or ""
            if "matricule" in constraint:
                continue
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Email or phone number already in use")
    db.rollback()
    raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not generate a matricule")


def authenticate(db: Session, identifier: str, password: str) -> User:
    """Returns the user or raises the SAME generic 401 for every kind of failure."""
    identifier = identifier.strip()
    if "@" in identifier:
        user = db.scalar(select(User).where(User.email == identifier.lower()))
    else:
        user = db.scalar(select(User).where(User.matricule == identifier.upper()))

    now = utcnow()

    if user is None:
        verify_password(password, DUMMY_HASH)
        raise INVALID_CREDENTIALS

    if user.locked_until is not None and user.locked_until > now:
        verify_password(password, DUMMY_HASH)
        raise INVALID_CREDENTIALS

    if not verify_password(password, user.password_hash):
        attempts = db.execute(
            update(User)
            .where(User.id == user.id)
            .values(failed_login_attempts=User.failed_login_attempts + 1)
            .returning(User.failed_login_attempts)
        ).scalar_one()
        if attempts >= settings.max_failed_logins:
            db.execute(
                update(User)
                .where(User.id == user.id)
                .values(
                    failed_login_attempts=0,
                    locked_until=now + timedelta(minutes=settings.lockout_minutes),
                )
            )
        db.commit()
        raise INVALID_CREDENTIALS

    if not user.is_active:
        raise INVALID_CREDENTIALS

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_seen_at = now
    db.commit()
    return user

def _create_refresh_row(
    db: Session, user: User, request: Request, lifetime: timedelta, family_id: uuid.UUID
) -> str:
    plain = new_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(plain),
            family_id=family_id,
            expires_at=utcnow() + lifetime,
            user_agent=(request.headers.get("user-agent") or "")[:255] or None,
            ip_address=(request.client.host if request.client else None),
        )
    )
    return plain


def issue_session(
    db: Session, user: User, request: Request, public_computer: bool
) -> tuple[str, str, timedelta]:
    """Creates a NEW session (new token family). Returns (access, refresh, refresh_lifetime)."""
    lifetime = (
        timedelta(hours=settings.refresh_token_hours_short)
        if public_computer
        else timedelta(days=settings.refresh_token_days)
    )
    refresh = _create_refresh_row(db, user, request, lifetime, uuid.uuid4())
    db.commit()
    return create_access_token(user.id, user.token_version), refresh, lifetime


def _revoke_family(db: Session, family_id: uuid.UUID) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def rotate_refresh(db: Session, plain_token: str, request: Request) -> tuple[User, str, str, timedelta]:
    """Uses a refresh token ONCE and returns (user, new_access, new_refresh, lifetime)."""
    row = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(plain_token)).with_for_update()
    )
    if row is None:
        raise INVALID_REFRESH

    now = utcnow()

    if row.revoked_at is not None:
        if (now - row.revoked_at).total_seconds() <= settings.refresh_reuse_grace_seconds:
            raise INVALID_REFRESH 
        _revoke_family(db, row.family_id)  
        db.commit()
        raise INVALID_REFRESH

    if row.expires_at <= now:
        raise INVALID_REFRESH

    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise INVALID_REFRESH

    lifetime = row.expires_at - row.created_at  
    row.revoked_at = now
    new_plain = _create_refresh_row(db, user, request, lifetime, row.family_id)
    db.commit()
    return user, create_access_token(user.id, user.token_version), new_plain, lifetime


def logout_session(db: Session, plain_token: str | None) -> None:
    """Ends the current session (the whole token family). Silent if the token is unknown."""
    if not plain_token:
        return
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(plain_token)))
    if row is not None:
        _revoke_family(db, row.family_id)
        db.commit()


def logout_all(db: Session, user: User) -> None:
    """Every access token and every refresh token of the user stops working."""
    user.token_version += 1
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    db.commit()



def create_code(db: Session, user: User, purpose: str) -> str:
    """Invalidates older codes of the same purpose, stores the HMAC of a new one."""
    now = utcnow()
    db.execute(
        update(AuthCode)
        .where(AuthCode.user_id == user.id, AuthCode.purpose == purpose, AuthCode.used_at.is_(None))
        .values(used_at=now)
    )
    code = generate_code()
    db.add(
        AuthCode(
            user_id=user.id,
            purpose=purpose,
            code_hash=hash_code(user.id, purpose, code),
            expires_at=now + timedelta(minutes=settings.code_ttl_minutes),
        )
    )
    db.commit()
    return code


def consume_code(db: Session, user: User, purpose: str, code: str) -> bool:
    """True if the code is right (and marks it used, caller must commit). Counts wrong attempts."""
    now = utcnow()
    row = db.scalar(
        select(AuthCode)
        .where(
            AuthCode.user_id == user.id,
            AuthCode.purpose == purpose,
            AuthCode.used_at.is_(None),
            AuthCode.expires_at > now,
        )
        .order_by(AuthCode.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if row is None or row.attempts >= settings.code_max_attempts:
        return False
    if hmac.compare_digest(row.code_hash, hash_code(user.id, purpose, code)):
        row.used_at = now
        return True
    row.attempts += 1
    db.commit()  
    return False


def verify_email(db: Session, user: User, code: str) -> None:
    if user.email_verified_at is not None:
        return
    if not consume_code(db, user, "email_verification", code):
        raise INVALID_CODE
    user.email_verified_at = utcnow()
    db.commit()


def _set_new_password(db: Session, user: User, new_password: str) -> None:
    user.password_hash = hash_password(new_password)
    user.password_changed_at = utcnow()
    user.failed_login_attempts = 0
    user.locked_until = None
    logout_all(db, user)  


def reset_password(db: Session, email: str, code: str, new_password: str) -> None:
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not consume_code(db, user, "password_reset", code):
        raise INVALID_CODE
    if user.email_verified_at is None:
        user.email_verified_at = utcnow()  
    _set_new_password(db, user, new_password)


def change_password(db: Session, user: User, current_password: str, new_password: str) -> None:
    if not verify_password(current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    _set_new_password(db, user, new_password)

def update_profile(db: Session, user: User, changes: dict) -> User:
    prefs = changes.pop("notifications", None)
    for name in ("first_name", "last_name", "university", "academic_level", "preferred_language", "show_on_leaderboard"):
        if name in changes and changes[name] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"'{name}' cannot be empty")
    for name, value in changes.items():
        setattr(user, name, value)
    if prefs:
        settings_json = dict(user.settings_json or {})
        notifications = dict(settings_json.get("notifications", {}))
        notifications.update({key: value for key, value in prefs.items() if value is not None})
        settings_json["notifications"] = notifications
        user.settings_json = settings_json
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This phone number is already in use")
    db.refresh(user)
    return user    