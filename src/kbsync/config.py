from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_key: str | None = Field(
        None, validation_alias=AliasChoices("API_KEY", "GEMINI_API_KEY")
    )
    gemini_model: str = "gemini-3.5-flash-lite"
    store_display_name: str = "support-kb"
    help_center_url: str = "https://support.optisigns.com/api/v2/help_center/en-us"
    max_articles: int | None = None
    raw_cache_dir: Path = Path("data/raw")
    # Optional: publish the last run report to a public Gist (see report.py).
    gist_id: str | None = None
    gist_token: str | None = None
    report_path: Path = Path("last_run.json")
    git_sha: str = ""
