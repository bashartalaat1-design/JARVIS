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
    model_provider: str = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    vision_model: str = "moondream:1.8b"

    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
for directory in (settings.workspace_dir, settings.data_dir, settings.logs_dir):
    directory.mkdir(parents=True, exist_ok=True)
