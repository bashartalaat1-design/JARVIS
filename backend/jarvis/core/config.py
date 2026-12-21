from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_name: str = "JARVIS"
    app_env: str = "development"
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    workspace_dir: Path = PROJECT_ROOT / "workspace"
    data_dir: Path = PROJECT_ROOT / "data"
    logs_dir: Path = PROJECT_ROOT / "logs"

    # ---- Which model answers ------------------------------------------------
    # JARVIS_PROVIDER wins: local | groq | gemini. MODEL_PROVIDER is the older
    # switch, still honored when JARVIS_PROVIDER is empty.
    jarvis_provider: str = ""
    model_provider: str = "ollama"

    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    groq_structured_mode: str = "json_schema"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"
    gemini_thinking_level: str = "MINIMAL"

    # Cloud call budget: per attempt, and for the whole cloud path before the
    # local model takes over.
    cloud_timeout_seconds: int = 15
    cloud_deadline_seconds: int = 25
    cloud_retries: int = 1

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    ollama_timeout_seconds: int = 120
    vision_model: str = "moondream:1.8b"

    # ---- Desktop control ----------------------------------------------------
    # Notifications come from the Windows notification listener; WhatsApp is
    # driven through UI Automation.
    notifications_enabled: bool = True
    notification_poll_seconds: int = 5
    whatsapp_exe_path: str = ""

    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
for directory in (settings.workspace_dir, settings.data_dir, settings.logs_dir):
    directory.mkdir(parents=True, exist_ok=True)
