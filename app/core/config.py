from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Success API"
    environment: str = "development"  # "development" or "production"

    # Database
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str
    db_user: str
    db_password: str

    # Secrets (two different ones, each at least 32 characters)
    jwt_secret: str
    code_secret: str

    # Tokens
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 7            # normal login
    refresh_token_hours_short: int = 12    # "public computer" login
    refresh_reuse_grace_seconds: int = 10  # tolerance for two tabs refreshing at once

    # Login protection
    max_failed_logins: int = 5
    lockout_minutes: int = 15

    # 6-digit codes (email verification, password reset)
    code_ttl_minutes: int = 10
    code_max_attempts: int = 5

    # Cookies and CORS
    frontend_origin: str = "http://localhost:5173"
    cookie_samesite: str = "lax"  # "lax" works for localhost and same-site deployments

    # Email (SMTP). Leave SMTP_HOST empty in development: codes are then printed in the terminal.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_security: str = "starttls"  # "starttls" (port 587), "ssl" (port 465) or "none"
    email_from: str = ""             # example: Success <your.verified.address@gmail.com>

    # Rate limits (format of the slowapi library)
    login_rate_limit: str = "10/minute"
    register_rate_limit: str = "20/hour"
    code_rate_limit: str = "5/minute"

    @field_validator("jwt_secret", "code_secret")
    @classmethod
    def secret_must_be_long(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("Secrets must be at least 32 characters long")
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def email_configured(self) -> bool:
        return bool(self.smtp_host and self.email_from)


settings = Settings()