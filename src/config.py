import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    # PostgreSQL Configuration
    postgres_user: str = Field(default="fraudbox", validation_alias="POSTGRES_USER")
    postgres_password: str = Field(default="fraudbox_secret", validation_alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(default="fraudbox", validation_alias="POSTGRES_DB")
    postgres_host: str = Field(default="localhost", validation_alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5433, validation_alias="POSTGRES_PORT")

    # MinIO Object Storage
    minio_endpoint: str = Field(default="localhost:9000", validation_alias="MINIO_ENDPOINT")
    minio_root_user: str = Field(default="minioadmin", validation_alias="MINIO_ROOT_USER")
    minio_root_password: str = Field(default="minioadmin", validation_alias="MINIO_ROOT_PASSWORD")
    minio_secure: bool = Field(default=False, validation_alias="MINIO_SECURE")
    minio_bucket: str = Field(default="fraud-artifacts", validation_alias="MINIO_BUCKET")

    # Gemini API
    gemini_api_key: str = Field(default="", validation_alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.5-flash-lite", validation_alias="GEMINI_MODEL")
    gemini_filter_model: str = Field(default="", validation_alias="GEMINI_FILTER_MODEL")
    gemini_extract_model: str = Field(default="", validation_alias="GEMINI_EXTRACT_MODEL")
    mock_llm: bool = Field(default=False, validation_alias="MOCK_LLM")

    # Serper Search API
    serper_api_key: str = Field(default="", validation_alias="SERPER_API_KEY")

    # Optional Webhook Alerting
    alert_webhook_url: str = Field(default="", validation_alias="ALERT_WEBHOOK_URL")

    @property
    def filter_model(self) -> str:
        return self.gemini_filter_model or self.gemini_model

    @property
    def extract_model(self) -> str:
        return self.gemini_extract_model or self.gemini_model

    @property
    def postgres_dsn(self) -> str:
        return f"postgresql://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
