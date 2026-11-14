from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Success API"
    environment: str = "development" 

    # Database
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str
    db_user: str
    db_password: str

   
    jwt_secret: str
    code_secret: str

   
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 7           
    refresh_token_hours_short: int = 12  
    refresh_reuse_grace_seconds: int = 10  

   
    max_failed_logins: int = 5
    lockout_minutes: int = 15

   
    code_ttl_minutes: int = 10
    code_max_attempts: int = 5

    
    frontend_origin: str = "http://localhost:5173"
    cookie_samesite: str = "lax"  

   
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_security: str = "starttls"  
    email_from: str = ""            

   
    cloudinary_cloud_name: str = ""
    cloudinary_api_key: str = ""
    cloudinary_api_secret: str = ""

   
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

    @property
    def cloudinary_configured(self) -> bool:
        return bool(self.cloudinary_cloud_name and self.cloudinary_api_key and self.cloudinary_api_secret)


settings = Settings()