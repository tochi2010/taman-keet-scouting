import os
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(os.environ.get("TAMAN_KEET_DATA_ROOT", str(Path(__file__).resolve().parents[1]))).resolve()

class Settings(BaseSettings):
    first_api_username: str | None = None
    first_api_token: str | None = None
    first_api_base_url: str = "https://ftc-api.firstinspires.org"
    first_season: int = 2026
    app_env: str = "local"
    database_url: str = "sqlite:///./data/scout.db"
    host: str = "127.0.0.1"
    port: int = 8000
    analysis_mode: str = "GEMINI_WEB_LOCAL"
    google_drive_folder_id: str | None = None
    google_oauth_client_file: str | None = None
    google_oauth_token_file: str | None = None
    gmail_scouting_address: str | None = None
    gemini_gmail_monitor_enabled: bool = False
    gemini_max_inflight: int = Field(default=15, ge=1)
    gemini_result_poll_seconds: int = Field(default=10, ge=1)
    gemini_result_timeout_seconds: int = Field(default=600, ge=1)
    gemini_manual_inbox: str | None = r"C:\Scouting" if os.name == "nt" else None
    allow_paid_api_fallback: bool = False
    google_drive_path: str | None = None
    gemini_api_key: str | None = None
    nvidia_api_key: str | None = None
    roboflow_api_key: str | None = None
    twitch_client_id: str | None = None
    twitch_client_secret: str | None = None
    github_token: str | None = None
    recordings_dir: str = "recordings"
    exports_dir: str = "exports"
    max_workers: int = 1
    paid_budget_usd: float = 0
    @property
    def gemini_web(self):
        return self.analysis_mode.strip().upper() == "GEMINI_WEB_DRIVE"

    @property
    def gemini_web_local(self):
        return self.analysis_mode.strip().upper() == "GEMINI_WEB_LOCAL"

    def require_legacy_analysis(self):
        if self.gemini_web or self.gemini_web_local:
            raise RuntimeError("Modo Gemini Web: análisis local y APIs de IA desactivados")

    model_config = SettingsConfigDict(env_file=(ROOT / "API_KEYS.txt", ROOT / ".env"),
                                      env_ignore_empty=True, extra="ignore")

settings = Settings()
for relative in (settings.recordings_dir, settings.exports_dir, "data", "models"):
    (ROOT / relative).mkdir(parents=True, exist_ok=True)
