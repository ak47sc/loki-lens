from pydantic_settings import BaseSettings
from pathlib import Path

class Settings(BaseSettings):
    PROJECT_NAME: str = "LokiLens"
    API_V1_STR: str = "/api/v1"

    # LLM Settings
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    DEFAULT_MODEL: str = "qwen2.5-coder:14b"  # Or mistral, phi3, etc.

    # File Ingestion Paths
    LOGS_INPUT_DIR: str = "app/logs_input"
    LOGS_PROCESSED_DIR: str = "app/logs_processed"

    # Auto-Analyzer Chunking Settings
    CHUNK_SIZE: int = 100            # Max log entries per LLM call
    MAX_CHUNK_CHARS: int = 12000     # Safety cap on chunk character count

    # SQLite Database
    DATABASE_PATH: str = "lokilens.db"

    class Config:
        env_file = ".env"
        extra = "ignore"

    @property
    def logs_input_path(self) -> Path:
        return Path(self.LOGS_INPUT_DIR)

    @property
    def logs_processed_path(self) -> Path:
        return Path(self.LOGS_PROCESSED_DIR)

    @property
    def database_file_path(self) -> Path:
        return Path(self.DATABASE_PATH)

settings = Settings()