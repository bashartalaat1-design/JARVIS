from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class _EmptyAsUnset(PydanticBaseSettingsSource):
    """A blank value in .env or the environment means unset, not "".

    ``API_PORT=`` and a bool left blank used to crash validation: "" is not an int
    and not a bool. A blank line in .env is how people disable a setting, so it is
    dropped here and the field keeps its default - which is what the documented
    .env.example assumes. Everything else passes through untouched.
    """

    def __init__(self, inner: PydanticBaseSettingsSource) -> None:
        super().__init__(inner.settings_cls)
        self._inner = inner

    def get_field_value(self, field, field_name):  # pragma: no cover - delegate
        return self._inner.get_field_value(field, field_name)

    def __call__(self) -> dict[str, object]:
        return {
            key: value
            for key, value in self._inner().items()
            if not (isinstance(value, str) and not value.strip())
        }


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
    # Empty means "whatever DEFAULT_GROQ_MODEL in jarvis.intelligence.providers
    # says", so the model name lives in exactly one place. A value here or in
    # GROQ_MODEL overrides it.
    groq_model: str = ""
    groq_structured_mode: str = "json_schema"
    # ---- A second OpenAI-compatible backend --------------------------------
    # Any endpoint that speaks OpenAI's chat completions can sit behind Groq in the
    # fallback order. The key is never written in the tree: it comes from .env, or
    # from the field in the interface, which stores it in data/secrets.env (mode 0600)
    # and never shows it again.
    openai_compatible_base_url: str = Field(
        default="https://freemodel.in/v1",
        validation_alias=AliasChoices("FREEMODEL_BASE_URL", "OPENAI_COMPATIBLE_BASE_URL"),
    )
    openai_compatible_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("FREEMODEL_API_KEY", "OPENAI_COMPATIBLE_API_KEY"),
    )
    # Empty means "ask the endpoint's /models and take the first one", so a name he
    # was never told about does not have to be guessed or typed.
    openai_compatible_model: str = Field(
        default="",
        validation_alias=AliasChoices("FREEMODEL_MODEL", "OPENAI_COMPATIBLE_MODEL"),
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"
    gemini_thinking_level: str = "MINIMAL"

    # Cloud call budget: per attempt, and for the whole cloud path before the
    # local model takes over.
    cloud_timeout_seconds: int = 15
    cloud_deadline_seconds: int = 25
    cloud_retries: int = 1
    # One turn, cloud plus local, ends inside this many seconds. A heavy request
    # (a deck, a document, research) never falls back to the small local model at
    # all, so this is the outer bound on a turn that goes wrong.
    answer_deadline_seconds: int = 60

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

    # ---- Pages ------------------------------------------------------------
    # Empty means any public site. A comma separated list ("github.com,
    # wikipedia.org") limits web_page_read to those sites and their subdomains;
    # web_open is not limited, because opening a page in his own browser is his
    # click, not JARVIS reading anything.
    web_allowed_domains: str = ""

    # ---- Mail -------------------------------------------------------------
    # Three Gmail accounts, read over IMAP and written over SMTP. The accounts and
    # their app passwords live in data/mail_accounts.json (gitignored, never in a
    # package, never in a log line); these two are the one-account shortcut from
    # .env, and the file wins when it exists.
    email_address: str = ""
    email_app_password: str = ""
    mail_accounts_file: str = ""
    mail_timeout_seconds: int = 20

    # ---- Saved routines ---------------------------------------------------
    # The routine thread asks the store what is due on this cadence and runs it
    # through the same step dispatcher a chat message uses.
    routines_enabled: bool = True
    routine_tick_seconds: int = 20

    # ---- One-shot reminders ------------------------------------------------
    # A reminder fires once. The thread looks for due reminders on this cadence;
    # one second is what makes "بعد خمس دقايق" land on the minute he asked for, and
    # it is a single indexed read of a table that holds a handful of rows.
    reminders_enabled: bool = True
    reminder_tick_seconds: float = 1.0

    # ---- Wake word and local speech-to-text ---------------------------------
    # The listener runs beside the API (jarvis/voice/listener.py) and is off
    # until it is started from the interface. Every name is also accepted with
    # its JARVIS_ prefix, which is what .env should use.
    wake_word_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("JARVIS_WAKE_WORD_ENABLED", "WAKE_WORD_ENABLED"),
    )
    # openWakeWord's own "hey jarvis" model. A bare name is resolved inside the
    # openWakeWord models folder; a full path to a .onnx file also works.
    wake_word_model: str = Field(
        default="hey_jarvis_v0.1.onnx",
        validation_alias=AliasChoices("JARVIS_WAKE_WORD_MODEL", "WAKE_WORD_MODEL"),
    )
    # "" decides by what is installed: openwakeword first, then vosk.
    wake_word_engine: str = Field(
        default="",
        validation_alias=AliasChoices("JARVIS_WAKE_WORD_ENGINE", "WAKE_WORD_ENGINE"),
    )
    wake_word_threshold: float = Field(
        default=0.5,
        validation_alias=AliasChoices("JARVIS_WAKE_WORD_THRESHOLD", "WAKE_WORD_THRESHOLD"),
    )
    # Folder of a Vosk model, used only by the keyword-spotter fallback.
    vosk_model_path: str = Field(
        default="",
        validation_alias=AliasChoices("JARVIS_VOSK_MODEL", "VOSK_MODEL_PATH"),
    )
    # faster-whisper size or path. "small" is the default the listener promises.
    stt_model: str = Field(
        default="small",
        validation_alias=AliasChoices("JARVIS_STT_MODEL", "STT_MODEL"),
    )
    # Optional microphone: an index ("2") or part of the device name.
    mic_device: str = Field(
        default="",
        validation_alias=AliasChoices("JARVIS_MIC_DEVICE", "MIC_DEVICE"),
    )
    # How much silence ends the sentence after the wake word.
    vad_silence_ms: int = Field(
        default=1200,
        validation_alias=AliasChoices("JARVIS_VAD_SILENCE_MS", "VAD_SILENCE_MS"),
    )
    # Hard cap on one recorded sentence, and the conversation the spoken turns
    # are written to, so they sit beside the typed ones instead of a new thread.
    wake_max_utterance_ms: int = Field(
        default=15000,
        validation_alias=AliasChoices("JARVIS_WAKE_MAX_UTTERANCE_MS", "WAKE_MAX_UTTERANCE_MS"),
    )
    wake_conversation_id: str = Field(
        default="voice",
        validation_alias=AliasChoices("JARVIS_WAKE_CONVERSATION_ID", "WAKE_CONVERSATION_ID"),
    )
    wake_speak_reply: bool = Field(
        default=True,
        validation_alias=AliasChoices("JARVIS_WAKE_SPEAK_REPLY", "WAKE_SPEAK_REPLY"),
    )

    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        # Same order as the default, with a blank value read as "not set".
        return (
            init_settings,
            _EmptyAsUnset(env_settings),
            _EmptyAsUnset(dotenv_settings),
            file_secret_settings,
        )


settings = Settings()
for directory in (settings.workspace_dir, settings.data_dir, settings.logs_dir):
    directory.mkdir(parents=True, exist_ok=True)
