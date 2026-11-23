from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]

class Settings(BaseSettings):
    app_env: str = "local"
    database_url: str = "sqlite:///./data/scout.db"
    host: str = "127.0.0.1"
    port: int = 8000
    analysis_mode: str = "LOCAL_ONLY"
    gemini_api_key: str | None = None
    nvidia_api_key: str | None = None
    roboflow_api_key: str | None = None
    twitch_client_id: str | None = None
    twitch_client_secret: str | None = None
    github_token: str | None = None
    scout_email_enabled: bool = False
    scout_email_address: str | None = None
    scout_email_app_password: str | None = None
    scout_email_recipient: str | None = None
    scout_email_poll_seconds: int = 30
    scout_gmail_client_id: str | None = None
    scout_gmail_client_secret: str | None = None
    scout_gmail_refresh_token: str | None = None
    scout_email_fallback_minutes: int = 0
    scout_email_fallback_model: str = "gemini-3.5-flash-lite"
    scout_email_fallback_daily_limit: int = 3
    recordings_dir: str = "recordings"
    exports_dir: str = "exports"
    max_workers: int = 1
    paid_budget_usd: float = 0
    model_config = SettingsConfigDict(env_file=(ROOT / "API_KEYS.txt", ROOT / ".env"),
                                      env_ignore_empty=True, extra="ignore")

settings = Settings()
for relative in (settings.recordings_dir, settings.exports_dir, "data", "models"):
    (ROOT / relative).mkdir(parents=True, exist_ok=True)
