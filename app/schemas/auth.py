import re
import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field, field_validator

from app.core.security import MAX_PASSWORD_BYTES
from app.services.media_service import avatar_url

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def clean_text(value: str | None) -> str | None:
    """Trim, remove control characters and collapse repeated spaces."""
    if value is None:
        return None
    value = _CONTROL_CHARS.sub(" ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def check_password_strength(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must have at least 8 characters")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError("Password is too long (maximum 72 bytes)")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValueError("Password must contain at least one letter and one digit")
    return password


class RegisterIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str
    phone: str | None = None
    university: str = Field(min_length=2, max_length=150)
    faculty: str | None = Field(default=None, max_length=150)
    department: str | None = Field(default=None, max_length=100)
    specialty: str | None = Field(default=None, max_length=150)
    academic_level: int = Field(ge=1, le=8)
    preferred_language: Literal["fr", "en"] = "en"
    birthdate: date | None = None
    charter_accepted: bool

    @field_validator("first_name", "last_name", "university", "faculty", "department", "specialty")
    @classmethod
    def _clean(cls, v):
        return clean_text(v)

    @field_validator("university")
    @classmethod
    def _university_not_empty(cls, v):
        if not v or len(v) < 2:
            raise ValueError("University must have at least 2 characters")
        return v

    @field_validator("email")
    @classmethod
    def _email_lower(cls, v):
        return v.strip().lower()

    @field_validator("password")
    @classmethod
    def _password(cls, v):
        return check_password_strength(v)

    @field_validator("phone")
    @classmethod
    def _phone(cls, v):
        if v is None:
            return None
        v = re.sub(r"[\s\-.()]", "", v)
        if not v:
            return None
        if not re.fullmatch(r"\+?\d{8,15}", v):
            raise ValueError("Invalid phone number")
        return v

    @field_validator("birthdate")
    @classmethod
    def _birthdate(cls, v):
        if v is not None and not (date(1940, 1, 1) <= v <= date.today()):
            raise ValueError("Invalid birth date")
        return v

    @field_validator("charter_accepted")
    @classmethod
    def _charter(cls, v):
        if v is not True:
            raise ValueError("The academic integrity charter must be accepted")
        return v


class LoginIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=150)  
    password: str = Field(min_length=1, max_length=200)
    public_computer: bool = False  


class RefreshIn(BaseModel):
    refresh_token: str | None = None  


class CodeIn(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


class ForgotPasswordIn(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def _email_lower(cls, v):
        return v.strip().lower()


class ResetPasswordIn(BaseModel):
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")
    new_password: str

    @field_validator("email")
    @classmethod
    def _email_lower(cls, v):
        return v.strip().lower()

    @field_validator("new_password")
    @classmethod
    def _password(cls, v):
        return check_password_strength(v)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _password(cls, v):
        return check_password_strength(v)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    matricule: str | None
    phone: str | None
    university: str | None
    faculty: str | None
    department: str | None
    specialty: str | None
    academic_level: int | None
    preferred_language: str
    role: str
    bio: str | None
    profile_pic_cloudinary_id: str | None
    show_on_leaderboard: bool
    email_verified: bool
    created_at: datetime
    birthdate: date | None = None
    settings: dict = Field(default_factory=dict, validation_alias="settings_json")
    
    @computed_field
    @property
    def profile_pic_url(self) -> str | None:
        """Ready-to-use picture address (256x256, face-centred), or None."""
        return avatar_url(self.profile_pic_cloudinary_id)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  
    refresh_token: str | None = None  
    user: UserOut


class MessageOut(BaseModel):
    message: str



class AvatarSignatureOut(BaseModel):
    upload_url: str
    fields: dict[str, str]


class AvatarSaveIn(BaseModel):
    public_id: str = Field(min_length=1, max_length=200)
    version: int = Field(gt=0)
    signature: str = Field(min_length=10, max_length=200)

class NotificationPrefs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    social: bool | None = None
    mentoring: bool | None = None
    circles: bool | None = None


class ProfileUpdate(BaseModel):
    """Only the fields you send are changed. Send null to clear an optional field."""

    model_config = ConfigDict(extra="forbid")

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    bio: str | None = Field(default=None, max_length=500)
    phone: str | None = None
    university: str | None = Field(default=None, min_length=2, max_length=150)
    faculty: str | None = Field(default=None, max_length=150)
    department: str | None = Field(default=None, max_length=100)
    specialty: str | None = Field(default=None, max_length=150)
    academic_level: int | None = Field(default=None, ge=1, le=8)
    birthdate: date | None = None
    preferred_language: Literal["fr", "en"] | None = None
    show_on_leaderboard: bool | None = None
    notifications: NotificationPrefs | None = None

    @field_validator("first_name", "last_name", "university", "faculty", "department", "specialty", "bio")
    @classmethod
    def _clean(cls, v):
        return clean_text(v)

    @field_validator("phone")
    @classmethod
    def _phone(cls, v):
        if v is None:
            return None
        v = re.sub(r"[\s\-.()]", "", v)
        if not v:
            return None
        if not re.fullmatch(r"\+?\d{8,15}", v):
            raise ValueError("Invalid phone number")
        return v

    @field_validator("birthdate")
    @classmethod
    def _birthdate(cls, v):
        if v is not None and not (date(1940, 1, 1) <= v <= date.today()):
            raise ValueError("Invalid birth date")
        return v