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
    # Optional: commit the run report to a branch of this repo (see report.py).
    publish_repo: str | None = None  # "owner/name"
    publish_token: str | None = None  # fine-grained token, Contents: read and write
    publish_branch: str = "job-logs"
    # Where the run report is written (the workflow mounts a folder for it).
    report_path: Path = Path("last_run.json")
    git_sha: str = ""
