from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Single source of truth for secrets: the same .env file Docker Compose uses.
ENV_FILE = Path(__file__).resolve().parents[3] / "infra" / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    postgres_user: str
    postgres_password: str
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    redis_password: str
    redis_host: str = "localhost"
    redis_port: int = 6379

    chroma_host: str = "localhost"
    chroma_port: int = 8000


settings = Settings()
