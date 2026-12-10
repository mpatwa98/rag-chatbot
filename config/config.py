from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    openrouter_api_key: str = Field(default="", validation_alias="OPENROUTER_API_KEY")
    text_generation_model: str = Field(
        default="", validation_alias="TEXT_GENERATION_MODEL"
    )
    blob_storage_bucket_url: str = Field(
        default="", validation_alias="BLOB_STORAGE_BUCKET_URL"
    )
    supabase_access_key_id: str = Field(
        default="", validation_alias="SUPABASE_ACCESS_KEY_ID"
    )
    supabase_secret_access_key: str = Field(
        default="", validation_alias="SUPABASE_SECRET_ACCESS_KEY"
    )
    database_url: str = Field(default="", validation_alias="DATABASE_URL")
    embedding_model: str = Field(default="", validation_alias="EMBEDDING_MODEL")
    embedding_dimensions: int = Field(
        default=1536, validation_alias="EMBEDDING_DIMENSIONS"
    )
    supabase_storage_region: str = Field(
        default="", validation_alias="SUPABASE_STORAGE_REGION"
    )

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


@lru_cache
def get_settings() -> Settings:
    return Settings()
