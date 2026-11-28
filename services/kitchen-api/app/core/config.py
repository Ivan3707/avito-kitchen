from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    JWT_PRIVATE_KEY_PATH: str = "/run/secrets/jwt_private"
    JWT_PUBLIC_KEY_PATH: str = "/run/secrets/jwt_public"
    JWT_ISSUER: str = "avito-kitchen"
    JWT_KEY_ID: str = "kitchen-key-1"
    DEMO_RESTAURANT_URL: str = "http://demo-restaurant:8001"
    SMTP_HOST: str = "mailpit"
    SMTP_PORT: int = Field(default=1025, gt=0, le=65535)
    SMTP_SENDER: str = "noreply@avito-kitchen.local"
    SMTP_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)
    SMTP_USE_TLS: bool = False
    SMTP_START_TLS: bool = False
    SMTP_VALIDATE_CERTS: bool = True
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    EMAIL_VERIFICATION_BASE_URL: str = "http://127.0.0.1:8000/docs"
    AUTH_REGISTER_RATE_LIMIT: int = Field(default=10, gt=0)
    AUTH_RESEND_RATE_LIMIT: int = Field(default=10, gt=0)
    AUTH_VERIFY_RATE_LIMIT: int = Field(default=20, gt=0)
    AUTH_LOGIN_IP_RATE_LIMIT: int = Field(default=10, gt=0)
    AUTH_LOGIN_EMAIL_RATE_LIMIT: int = Field(default=5, gt=0)
    AUTH_REFRESH_IP_RATE_LIMIT: int = Field(default=30, gt=0)
    AUTH_LOGOUT_IP_RATE_LIMIT: int = Field(default=30, gt=0)
    AUTH_LOGOUT_ALL_IP_RATE_LIMIT: int = Field(default=10, gt=0)
    AUTH_COOKIE_SECURE: bool = True
    AUTH_TRUSTED_ORIGINS: list[str] = ["http://127.0.0.1:8000"]

    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, gt=0)
    AUTH_RATE_LIMIT_MAX_BUCKETS: int = Field(default=10_000, gt=0)
    AUTH_RATE_LIMIT_CLEANUP_INTERVAL_SECONDS: int = Field(default=60, gt=0)

    @field_validator("AUTH_TRUSTED_ORIGINS")
    @classmethod
    def validate_trusted_origins(cls, origins: list[str]) -> list[str]:
        if not origins or any(
            not origin or origin == "null" or "*" in origin
            for origin in origins
        ):
            raise ValueError(
                "AUTH_TRUSTED_ORIGINS must contain explicit origins"
            )
        return origins

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
