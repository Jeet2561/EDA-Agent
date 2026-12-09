"""Application settings.

Settings are read from environment variables or a local ``.env`` file.
The Gemini key stays on the server and is never sent to the browser.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    """Vercel functions are read-only apart from /tmp, so use it there."""
    if os.getenv("VERCEL"):
        return Path("/tmp/eda-data")
    return Path("data")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "EDA Agent"
    app_version: str = "0.1.0"
    data_dir: Path = _default_data_dir()

    analysis_timeout: int = 45
    max_retries: int = 1

    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_api_key: SecretStr | None = None

    @property
    def datasets_dir(self) -> Path:
        return self.data_dir / "datasets"

    @property
    def gemini_enabled(self) -> bool:
        if self.gemini_api_key is None:
            return False
        return bool(self.gemini_api_key.get_secret_value().strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
