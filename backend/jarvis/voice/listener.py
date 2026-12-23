"""The wake-word listener: microphone, "Hey JARVIS", local speech-to-text.

This runs beside the API, never inside a request. The API routes only start,
stop and watch it; the microphone, the wake-word model and the speech model all
live in this module's own thread, so a slow transcription can never block
``/api/chat`` or the interface.

The path of one sentence:

    microphone (16 kHz mono)
      -> openWakeWord "hey jarvis" (or a Vosk keyword spotter as fallback)
      -> energy VAD: record until JARVIS_VAD_SILENCE_MS of quiet, 15 s cap
      -> faster-whisper (language auto: Arabic and English both work)
      -> POST http://127.0.0.1:8765/api/chat
      -> POST http://127.0.0.1:8765/api/voice/speak, played in memory

Nothing leaves the machine. No audio is written to disk or kept after the
utterance: the buffer lives in memory, is transcribed, and is dropped. Only the
transcript text is retained (in memory) and written to the audit log, because
it is the user's own speech and it is what he needs to be able to check.

Everything heavy is imported lazily, inside the methods that need it, so this
module imports cleanly on a machine with no sounddevice, no openWakeWord and no
faster-whisper. That is what lets the whole test suite run without them, and it
is also what lets ``/api/voice/listen/status`` answer with the exact list of
what is missing instead of crashing the rest of JARVIS.
"""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from importlib import util as importlib_util
from typing import Any, Callable, Sequence

from jarvis.core.config import settings
from jarvis.security.permissions import decide
from jarvis.voice.listen_state import InvalidTransition, ListenState, ListenStore
from jarvis.voice.vad import MIN_THRESHOLD, UtteranceTracker, rms, threshold_for, to_float

SAMPLE_RATE = 16000
FRAME_MS = 80
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
MAX_UTTERANCE_MS = 15000
WAKE_THRESHOLD = 0.5
WAKE_COOLDOWN_MS = 900
CALIBRATION_MS = 400
CHAT_TIMEOUT_SECONDS = 120.0
SPEAK_TIMEOUT_SECONDS = 30.0
DEFAULT_WAKE_MODEL = "hey_jarvis_v0.1.onnx"

# Import name -> what it is for. Used to tell the user exactly what to install.
# Without one of these the listener cannot start at all.
REQUIRED_MODULES: tuple[tuple[str, str], ...] = (
    ("numpy", "audio buffers"),
    ("sounddevice", "microphone capture and playback"),
    ("faster_whisper", "local speech-to-text"),
)

# Without one of these it still listens and still answers; only the spoken reply
# is lost, so it is reported separately instead of blocking the start.
OPTIONAL_MODULES: tuple[tuple[str, str], ...] = (
    ("miniaudio", "decoding the spoken reply (mp3) in memory"),
)


class ListenerUnavailable(RuntimeError):
    """Raised when the listener cannot start, with the reason in the message."""


class WakeFrameError(ListenerUnavailable):
    """A frame the wake-word model cannot read, named before it reaches ONNX.

    openWakeWord hands any array of rank 2 or more straight to its mel-spectrogram
    ONNX model without adding a batch axis. A microphone block from sounddevice
    arrives as (frames, channels) - (1280, 1) for one mono 80 ms block - so the
    model receives 1,280 rows of one sample instead of one row of 1,280 and its
    Conv node refuses it with a bare "Invalid input shape: {1}", where the 1 is
    that channel axis. Nothing in that message says which shape was wrong, so
    this error carries both: what arrived, and what the model needs.
    """

    def __init__(self, *, engine: str, actual: dict[str, Any], expected: dict[str, Any]) -> None:
        self.engine = engine
        self.actual = actual
        self.expected = expected
        super().__init__(
            f"The {engine} wake-word model was given a frame it cannot read: "
            f"shape {actual.get('shape')}, dtype {actual.get('dtype')}, {actual.get('samples')} samples. "
            f"It needs shape {expected.get('shape')}, dtype {expected.get('dtype')}, "
            f"{expected.get('samples')} samples per frame (mono, 16 kHz)."
        )


def describe_frame(frame: Any) -> dict[str, Any]:
    """Shape, dtype and sample count of a frame, for an error that names itself."""
    shape = getattr(frame, "shape", None)
    dtype = getattr(frame, "dtype", None)
    if shape is None:
        try:
            shape_tuple: tuple[int, ...] = (len(frame),)
        except TypeError:
            shape_tuple = ()
    else:
        try:
            shape_tuple = tuple(int(part) for part in shape)
        except TypeError:
            shape_tuple = (int(shape),)
    samples = 1
    for part in shape_tuple:
        samples *= part
    return {
        "shape": shape_tuple,
        "dtype": str(dtype) if dtype is not None else type(frame).__name__,
        "samples": samples,
    }


def prepare_frame(frame: Any) -> Any:
    """One microphone block as the flat, mono, int16 array a wake-word model takes.

    This is the fix for "Invalid input shape: {1}": the block is flattened and
    the channel axis is gone before anything sees it, so openWakeWord's
    preprocessor cannot mistake it for a batch. A stereo block is mixed to mono,
    and float samples in -1..1 are scaled to int16 rather than clipped to a
    square wave.
    """
    try:
        import numpy as np  # noqa: PLC0415 - lazy, so this module imports without it
    except Exception:  # noqa: BLE001 - without numpy nothing can be reshaped here
        return frame

    array = np.asarray(frame)
    if array.ndim == 2:
        array = array[:, 0] if array.shape[1] == 1 else array.mean(axis=1)
    elif array.ndim > 2:
        array = array.reshape(-1)
    if array.dtype == np.int16:
        return np.ascontiguousarray(array)
    if np.issubdtype(array.dtype, np.floating):
        if array.size and float(np.max(np.abs(array))) > 1.5:
            # Already int16-scaled, just in float clothing.
            return np.ascontiguousarray(np.clip(array, -32768.0, 32767.0)).astype(np.int16)
        return np.ascontiguousarray(np.clip(array, -1.0, 1.0) * 32767.0).astype(np.int16)
    return np.ascontiguousarray(array).astype(np.int16)


def module_available(name: str) -> bool:
    """True when a module can be imported, without importing it."""
    try:
        return importlib_util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def wake_engine(*, prefer: str = "") -> str:
    """Which wake-word engine this machine can use: openwakeword, vosk, or ''."""
    order = [prefer] if prefer else []
    order += [name for name in ("openwakeword", "vosk") if name not in order]
    for name in order:
        if name and module_available(name):
            return name
    return ""


def device_problem(mic_device: str = "") -> str:
    """One line about the microphone, or "" when it opens.

    Checked before the thread starts, so a device that will not open comes back
    from /api/voice/listen/start as its own reason instead of a bare 503. The
    device is never swapped for another one: a different microphone is a different
    room, and picking one behind his back is how a listener ends up deaf while
    looking healthy.
    """
    try:
        import sounddevice as sd  # noqa: PLC0415 - lazy on purpose
    except Exception:  # noqa: BLE001 - already reported by missing_dependencies()
        # Not having sounddevice is a missing dependency, and the check above
        # already named it; this check is only about a device that will not open.
        return ""
    try:
        if mic_device:
            sd.query_devices(mic_device, "input")
        else:
            sd.query_devices(kind="input")
    except Exception as exc:  # noqa: BLE001 - the driver's own message is the reason
        return f"the microphone {mic_device or 'default'} did not open: {exc}"
    return ""


def missing_dependencies(*, vosk_model: str = "", wake: str = "") -> list[str]:
    """Exactly what is missing, phrased so it can be shown to the user as-is.

    An empty list means the listener can start. The wake word is satisfied by
    either engine, so the message names both possibilities rather than telling
    the user to install something they may not need.
    """
    missing = [f"{module} ({purpose})" for module, purpose in REQUIRED_MODULES if not module_available(module)]

    engine = wake or wake_engine()
    if engine == "vosk" and not vosk_model:
        missing.append("a Vosk model folder for JARVIS_VOSK_MODEL (openWakeWord is not installed, so the keyword-spotter fallback needs its model)")
    elif not engine:
        missing.append("openwakeword (wake word) or vosk plus JARVIS_VOSK_MODEL (offline fallback)")

    return missing


def optional_dependencies() -> list[str]:
    """What is missing for the spoken reply only. The listener still runs."""
    return [f"{module} ({purpose})" for module, purpose in OPTIONAL_MODULES if not module_available(module)]


@dataclass
class ListenerConfig:
    """Everything the listener needs, resolved once from settings."""

    enabled: bool = False
    wake_model: str = DEFAULT_WAKE_MODEL
    wake_engine: str = ""
    vosk_model: str = ""
    wake_threshold: float = WAKE_THRESHOLD
    stt_model: str = "small"
    mic_device: str = ""
    vad_silence_ms: int = 1200
    max_utterance_ms: int = MAX_UTTERANCE_MS
    sample_rate: int = SAMPLE_RATE
    conversation_id: str = "voice"
    api_base: str = ""
    speak_reply: bool = True

    def __post_init__(self) -> None:
        if not self.api_base:
            self.api_base = f"http://{settings.api_host}:{settings.api_port}"

    @classmethod
    def from_settings(cls, source: Any = None) -> "ListenerConfig":
        """Read the JARVIS_* settings, with the defaults the module promises."""
        source = source or settings
        host = getattr(source, "api_host", "127.0.0.1")
        port = getattr(source, "api_port", 8765)
        return cls(
            enabled=bool(getattr(source, "wake_word_enabled", False)),
            wake_model=str(getattr(source, "wake_word_model", DEFAULT_WAKE_MODEL) or DEFAULT_WAKE_MODEL),
            wake_engine=str(getattr(source, "wake_word_engine", "") or ""),
            vosk_model=str(getattr(source, "vosk_model_path", "") or ""),
            wake_threshold=float(getattr(source, "wake_word_threshold", WAKE_THRESHOLD) or WAKE_THRESHOLD),
            stt_model=str(getattr(source, "stt_model", "small") or "small"),
            mic_device=str(getattr(source, "mic_device", "") or ""),
            vad_silence_ms=int(getattr(source, "vad_silence_ms", 1200) or 1200),
            max_utterance_ms=int(getattr(source, "wake_max_utterance_ms", MAX_UTTERANCE_MS) or MAX_UTTERANCE_MS),
            sample_rate=SAMPLE_RATE,
            conversation_id=str(getattr(source, "wake_conversation_id", "voice") or "voice"),
            api_base=f"http://{host}:{port}",
            speak_reply=bool(getattr(source, "wake_speak_reply", True)),
        )

    @property
    def chat_url(self) -> str:
        return f"{self.api_base}/api/chat"

    @property
    def speak_url(self) -> str:
        return f"{self.api_base}/api/voice/speak"


# ---------------------------------------------------------------------------
# Wake-word engines. Each one exposes feed(frame) -> bool and reset().
# ---------------------------------------------------------------------------


class OpenWakeWordSpotter:
    """openWakeWord, fully offline, on its own "hey jarvis" model."""

    name = "openwakeword"
    # openWakeWord works in 80 ms frames of 16 kHz mono int16 PCM: 1,280 samples.
    EXPECTED_SAMPLES = FRAME_SAMPLES
    EXPECTED_DTYPE = "int16"

    def __init__(self, model: str = DEFAULT_WAKE_MODEL, *, threshold: float = WAKE_THRESHOLD):
        from openwakeword.model import Model  # noqa: PLC0415 - lazy on purpose

        self.threshold = threshold
        self.model_name = model
        paths = [model]
        if not model.lower().endswith((".onnx", ".tflite")):
            paths = [f"{model}.onnx"]
        try:
            self._model = Model(wakeword_models=paths, inference_framework="onnx")
        except Exception as exc:  # model file not downloaded yet
            raise ListenerUnavailable(
                f"The openWakeWord model '{model}' is not available ({exc}). "
                "Run: python -m openwakeword.utils.download_models"
            ) from exc
        self._keys = list(getattr(self._model, "models", {}).keys()) or [model]

    def expected(self) -> dict[str, Any]:
        """What a frame must look like, in the same terms the error reports."""
        return {
            "shape": (self.EXPECTED_SAMPLES,),
            "dtype": self.EXPECTED_DTYPE,
            "samples": self.EXPECTED_SAMPLES,
        }

    def check_frame(self, frame: Any) -> Any:
        """Refuse a frame the model cannot read, naming both shapes.

        Runs before every inference, so a bad frame stops here with a message
        that says what arrived and what was needed, instead of surfacing as a raw
        ONNX "Invalid input shape" from inside the session.
        """
        actual = describe_frame(frame)
        expected = self.expected()
        broken = (
            len(actual["shape"]) != 1
            or actual["dtype"] != self.EXPECTED_DTYPE
            or actual["samples"] <= 0
            or actual["samples"] % self.EXPECTED_SAMPLES != 0
        )
        if broken:
            raise WakeFrameError(engine=self.name, actual=actual, expected=expected)
        return frame

    def feed(self, frame: Any) -> bool:
        scores = self._model.predict(self.check_frame(frame))
        return any(float(scores.get(key, 0.0)) >= self.threshold for key in self._keys)

    def reset(self) -> None:
        reset = getattr(self._model, "reset", None)
        if callable(reset):
            reset()


class VoskSpotter:
    """Vosk keyword spotter: the fallback when openWakeWord cannot be installed."""

    name = "vosk"

    def __init__(self, model_path: str, *, phrases: Sequence[str] = ("hey jarvis", "jarvis"), sample_rate: int = SAMPLE_RATE):
        if not model_path:
            raise ListenerUnavailable(
                "Vosk is the wake-word fallback and needs a model folder: set JARVIS_VOSK_MODEL "
                "to the folder you downloaded from alphacephei.com/vosk/models."
            )
        from vosk import KaldiRecognizer, Model  # noqa: PLC0415 - lazy on purpose

        self._phrases = tuple(phrase.lower() for phrase in phrases)
        self._recognizer = KaldiRecognizer(Model(model_path), sample_rate, json.dumps([*self._phrases, "[unk]"]))
        self.model_name = model_path

    def feed(self, frame: Any) -> bool:
        flat = frame.reshape(-1) if hasattr(frame, "reshape") else frame
        data = flat.tobytes() if hasattr(flat, "tobytes") else bytes(flat)
        if self._recognizer.AcceptWaveform(data):
            text = str(json.loads(self._recognizer.Result()).get("text", ""))
        else:
            text = str(json.loads(self._recognizer.PartialResult()).get("partial", ""))
        hit = any(phrase in text.lower() for phrase in self._phrases)
        if hit:
            self._recognizer.Reset()
        return hit

    def reset(self) -> None:
        self._recognizer.Reset()


def build_spotter(config: ListenerConfig) -> Any:
    engine = config.wake_engine or wake_engine()
    if engine == "vosk":
        return VoskSpotter(config.vosk_model, sample_rate=config.sample_rate)
    if engine == "openwakeword":
        return OpenWakeWordSpotter(config.wake_model, threshold=config.wake_threshold)
    raise ListenerUnavailable(
        "No wake-word engine is installed. Install openwakeword, or vosk plus a model folder in JARVIS_VOSK_MODEL."
    )


# ---------------------------------------------------------------------------
# Speech-to-text and playback, in memory only.
# ---------------------------------------------------------------------------


class FasterWhisperTranscriber:
    """faster-whisper on CPU. Language is left on auto for Arabic and English."""

    def __init__(self, model: str = "small"):
        from faster_whisper import WhisperModel  # noqa: PLC0415 - lazy on purpose

        self.model_name = model
        try:
            self._model = WhisperModel(model, device="cpu", compute_type="int8")
        except Exception as exc:
            raise ListenerUnavailable(
                f"The speech model '{model}' could not be loaded ({exc}). The first run downloads it."
            ) from exc

    def transcribe(self, audio: Sequence[float], *, sample_rate: int = SAMPLE_RATE) -> tuple[str, str]:
        import numpy as np  # noqa: PLC0415 - lazy on purpose

        samples = np.asarray(list(audio), dtype=np.float32)
        segments, info = self._model.transcribe(
            samples,
            language=None,  # auto: Arabic or English, whichever was spoken
            beam_size=1,
            vad_filter=False,
            condition_on_previous_text=False,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return text, str(getattr(info, "language", "") or "")


def decode_audio(data: bytes) -> tuple[list[float], int]:
    """Decode speech bytes to mono float samples, entirely in memory.

    WAV is read with the standard library; mp3 (what ``/api/voice/speak``
    returns) goes through miniaudio, which decodes in memory. No temp file.
    """
    if data[:4] == b"RIFF":
        import io
        import wave  # noqa: PLC0415 - stdlib, only needed here

        with wave.open(io.BytesIO(data), "rb") as handle:
            frames = handle.readframes(handle.getnframes())
            width = handle.getsampwidth()
            channels = max(1, handle.getnchannels())
            rate = handle.getframerate()
        if width != 2:
            raise ListenerUnavailable(f"Unsupported WAV sample width: {width} bytes.")
        import array  # noqa: PLC0415

        raw = array.array("h")
        raw.frombytes(frames)
        mono = [raw[index] / 32768.0 for index in range(0, len(raw), channels)]
        return mono, rate

    import miniaudio  # noqa: PLC0415 - lazy on purpose

    decoded = miniaudio.decode(data)
    channels = max(1, decoded.nchannels)
    mono = [decoded.samples[index] / 32768.0 for index in range(0, len(decoded.samples), channels)]
    return mono, decoded.sample_rate


def play_audio(data: bytes) -> None:
    """Play speech bytes on the default output device, in memory."""
    import numpy as np  # noqa: PLC0415 - lazy on purpose
    import sounddevice as sd  # noqa: PLC0415 - lazy on purpose

    samples, rate = decode_audio(data)
    if not samples:
        raise ListenerUnavailable("The speech service returned no audio.")
    sd.play(np.asarray(samples, dtype=np.float32), rate)
    sd.wait()


# ---------------------------------------------------------------------------
# The listener itself.
# ---------------------------------------------------------------------------


# A spoken answer has to fit in a breath. The full answer stays on screen; this is
# what the machine says out loud, cut at a sentence boundary so it never stops
# mid-word.
SPOKEN_REPLY_CHARS = 240


def spoken_part(reply: str, *, limit: int = SPOKEN_REPLY_CHARS) -> str:
    """The first sentence or two of an answer, for the voice."""
    text = " ".join(str(reply or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in ("؟", "?", ".", "!", "\n"):
        position = cut.rfind(mark)
        if position >= limit // 3:
            return cut[: position + 1].strip()
    return cut.rsplit(" ", 1)[0].strip() + "…"


class WakeWordListener:
    """Owns the microphone thread, the wake word, the transcription and the reply."""

    def __init__(
        self,
        *,
        config: ListenerConfig | None = None,
        audit: Any = None,
        store: ListenStore | None = None,
        spotter_factory: Callable[[ListenerConfig], Any] | None = None,
        transcriber_factory: Callable[[ListenerConfig], Any] | None = None,
        stream_factory: Callable[[ListenerConfig], Any] | None = None,
        chat: Callable[[str], str] | None = None,
        speak: Callable[[str], bool] | None = None,
    ):
        self.config = config or ListenerConfig.from_settings()
        self.audit = audit
        self.store = store or ListenStore()
        self._spotter_factory = spotter_factory or build_spotter
        self._transcriber_factory = transcriber_factory or (lambda cfg: FasterWhisperTranscriber(cfg.stt_model))
        self._stream_factory = stream_factory or self._open_stream
        self._chat = chat or self._post_chat
        self._speak_text = speak or self._post_and_play

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # Barge-in: the wake word during speech stops the speech and listens again.
        self._speaking = threading.Event()
        self._stop_speech: Callable[[], None] | None = None
        self.barged_in = 0
        self._stop = threading.Event()
        self._frames: queue.Queue = queue.Queue(maxsize=256)
        self._stream: Any = None
        self._spotter: Any = None
        self._transcriber: Any = None
        self._started_at = 0.0
        self._chat_url = self.config.chat_url
        self._uses_http_chat = chat is None
        self._noise_floor = 0.0
        self._noise_frames = 0
        # The one-line reason the last start() refused, so the route can say it.
        self._cause = ""

    # -- public surface ---------------------------------------------------
    def missing(self) -> list[str]:
        return missing_dependencies(vosk_model=self.config.vosk_model, wake=self.config.wake_engine)

    def status(self) -> dict[str, Any]:
        """Everything the interface needs to draw the listener, always answerable."""
        snapshot = self.store.snapshot()
        engine = self.config.wake_engine or wake_engine()
        return {
            **snapshot,
            "enabled": self.config.enabled,
            "running": bool(self._thread and self._thread.is_alive()),
            "device": snapshot.get("device") or self.config.mic_device or "",
            "missing": self.missing(),
            "cause": self._cause,
            "missing_optional": optional_dependencies(),
            "wake_word": {"engine": engine or "none", "model": self.config.wake_model if engine != "vosk" else self.config.vosk_model},
            "stt_model": self.config.stt_model,
            # "language" in the snapshot is the language of the last transcript;
            # the model itself is always on auto.
            "stt_language": "auto",
            "sample_rate": self.config.sample_rate,
            "vad_silence_ms": self.config.vad_silence_ms,
            "max_utterance_ms": self.config.max_utterance_ms,
            "local_only": True,
            "audio_persisted": False,
        }

    def start(self) -> dict[str, Any]:
        """Begin listening. Returns immediately; loading is reported on the stream."""
        decision = decide("voice.listen")
        if not decision.allowed:
            self.store.fail(decision.reason)
            self._audit("voice_listen_refused", {"reason": decision.reason})
            return self.status()

        missing = self.missing()
        self.store.set_missing(missing)
        if missing:
            message = "The wake-word listener cannot start. Missing: " + "; ".join(missing)
            self._cause = "missing dependency or model: " + "; ".join(missing)
            self.store.fail(message, missing=missing)
            self._audit("voice_listen_unavailable", {"missing": missing, "cause": self._cause})
            return self.status()

        # The device is the other half of the same question, and it is asked
        # before the thread starts so the answer reaches the caller.
        problem = device_problem(self.config.mic_device)
        if problem:
            self._cause = "microphone: " + problem
            message = "The wake-word listener cannot start. " + self._cause
            self.store.fail(message)
            self._audit("voice_listen_device_unavailable", {"problem": problem})
            return self.status()

        self._cause = ""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self.status()
            self._stop.clear()
            self._drain_frames()
            self.store.set_missing([])
            self.store.transition(ListenState.STARTING, detail="loading the wake-word and speech models")
            self._thread = threading.Thread(target=self._run, name="jarvis-wake-word", daemon=True)
            self._started_at = time.monotonic()
            self._thread.start()

        self._audit(
            "voice_listen_start",
            {
                "device": self.config.mic_device or "default",
                "wake_model": self.config.wake_model,
                "stt_model": self.config.stt_model,
                "vad_silence_ms": self.config.vad_silence_ms,
                "local_only": True,
            },
        )
        return self.status()

    def stop(self) -> dict[str, Any]:
        """Stop listening and close the microphone. Safe to call when already off."""
        with self._lock:
            thread = self._thread
            self._stop.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
        # A thread stuck inside a slow chat call must not be forgotten: keeping the
        # reference means start() refuses to open a second microphone beside it.
        with self._lock:
            if thread is None or not thread.is_alive():
                self._thread = None
        self._close_stream()
        if self.store.state is not ListenState.OFF:
            try:
                self.store.transition(ListenState.OFF, detail="stopped")
            except Exception:  # pragma: no cover - off is reachable from every state
                pass
        self._audit("voice_listen_stop", {"listened_seconds": round(time.monotonic() - self._started_at, 1) if self._started_at else 0})
        return self.status()

    # -- the thread -------------------------------------------------------
    def _run(self) -> None:
        try:
            if self._uses_http_chat:
                self._chat_url = resolve_chat_endpoint(self.config.api_base)
            self._spotter = self._spotter_factory(self.config)
            self._transcriber = self._transcriber_factory(self.config)
            self._stream = self._stream_factory(self.config)
            self.store.transition(ListenState.IDLE, detail="waiting for the wake word")
        except ListenerUnavailable as exc:
            self._fail(str(exc))
            return
        except Exception as exc:  # a driver or a model can fail in its own way
            self._fail(f"The wake-word listener could not start: {exc}")
            return

        try:
            while not self._stop.is_set():
                self._pump()
        finally:
            self._close_stream()
            if not self._stop.is_set():
                self._fail("The microphone stopped unexpectedly.")
            else:
                try:
                    if self.store.state is not ListenState.OFF:
                        self.store.transition(ListenState.OFF, detail="stopped")
                except Exception:  # pragma: no cover
                    pass

    def _pump(self) -> None:
        frame = self._next_frame(timeout=0.5)
        if frame is None or self._spotter is None:
            return
        if self.store.state is not ListenState.IDLE:
            return
        try:
            hit = self._spotter.feed(frame)
        except WakeFrameError as exc:
            self._audit(
                "voice_wake_frame_error",
                {"engine": exc.engine, "actual": list(exc.actual["shape"]), "expected": list(exc.expected["shape"]),
                 "dtype": exc.actual["dtype"], "samples": exc.actual["samples"]},
            )
            self._fail(f"The wake-word model failed: {exc}")
            return
        except Exception as exc:
            self._fail(f"The wake-word model failed: {exc}")
            return
        if not hit:
            self._track_noise(frame)
            return

        model_name = str(getattr(self._spotter, "model_name", self.config.wake_model))
        self.store.wake(model=model_name, threshold=self.config.wake_threshold)
        self.store.transition(ListenState.LISTENING, detail="wake word heard")
        self._audit("voice_wake_word", {"model": model_name})
        try:
            self._conversation_turn()
        except Exception as exc:
            self._fail(f"The listener failed while handling a sentence: {exc}")
            return
        if self._spotter is not None and hasattr(self._spotter, "reset"):
            try:
                self._spotter.reset()
            except Exception:  # pragma: no cover
                pass
        time.sleep(WAKE_COOLDOWN_MS / 1000.0)

    def _conversation_turn(self) -> str | None:
        """Record one sentence, transcribe it, answer it, speak it."""
        tracker = self._new_tracker()
        status = tracker.status
        while not self._stop.is_set() and not status.done:
            frame = self._next_frame(timeout=0.5)
            if frame is None:
                continue
            status = tracker.feed(frame)
            # The interface draws the waveform from real loudness, not a fake one.
            self.store.level(rms(to_float(list(frame))) * 4.0)
        if not status.done:
            tracker.stop()
        audio = tracker.audio()
        return self.handle_utterance(audio, reason=tracker.status.reason)

    def handle_utterance(self, audio: Sequence[float], *, reason: str = "silence") -> str | None:
        """The transcription/answer/speech step, callable on its own for tests."""
        minimum = int(self.config.sample_rate * 0.2)
        if len(audio) < minimum:
            self._audit("voice_transcript_empty", {"reason": reason, "samples": len(audio)})
            self._to(ListenState.IDLE, "no speech after the wake word")
            return None

        self._to(ListenState.THINKING, "transcribing")
        text, language = self._transcribe(audio)
        text = " ".join(text.split())
        if not text:
            self._audit("voice_transcript_empty", {"reason": reason, "samples": len(audio)})
            self._to(ListenState.IDLE, "nothing was recognised")
            return None

        self.store.transcript(text, language=language)
        # His own speech: the text may be logged, the audio never is.
        self._audit(
            "voice_transcript",
            {
                "text": text[:2000],
                "chars": len(text),
                "language": language,
                "reason": reason,
                "samples": len(audio),
                "audio_persisted": False,
            },
        )

        try:
            reply = self._chat(text) or ""
        except Exception as exc:
            self._audit("voice_chat_failed", {"reason": str(exc)[:300]})
            self._to(ListenState.IDLE, f"the chat request failed: {exc}")
            return None

        if not reply.strip():
            self._to(ListenState.IDLE, "the answer was empty")
            return None

        spoken = spoken_part(reply)
        self._to(ListenState.SPEAKING, "speaking the answer")
        try:
            interrupted = self._speak_and_watch(spoken)
        except Exception as exc:
            self._audit("voice_playback_failed", {"reason": str(exc)[:300]})
            self._to(ListenState.IDLE, f"the answer could not be played: {exc}")
            return reply

        if interrupted:
            # He said the wake word over the answer: the speech stops here and the
            # next listening window opens on the spot, without a second "hey".
            self.barged_in += 1
            self._audit("voice_barge_in", {"spoken_chars": len(spoken), "reply_chars": len(reply)})
            self.store.transition(ListenState.LISTENING, detail="wake word heard over the answer")
            return reply

        self._to(ListenState.IDLE, "waiting for the wake word")
        return reply

    def _speak_and_watch(self, spoken: str) -> bool:
        """Speak, while the microphone keeps listening for the wake word.

        Returns True when he interrupted: the speech is stopped and the caller opens
        a new listening window. A microphone that is not running (a scripted test, a
        headless machine) simply plays the answer out.
        """
        if self._spotter is None or self._stop.is_set():
            self._speak_text(spoken)
            return False
        self._speaking.set()
        finished = threading.Event()

        def play() -> None:
            try:
                self._speak_text(spoken)
            except Exception as exc:  # noqa: BLE001 - a dead speaker is not a dead loop
                self._audit("voice_playback_failed", {"reason": str(exc)[:200]})
            finally:
                finished.set()

        worker = threading.Thread(target=play, name="jarvis-speak", daemon=True)
        worker.start()
        interrupted = False
        try:
            while not finished.is_set() and not self._stop.is_set():
                frame = self._next_frame(timeout=0.2)
                if frame is None:
                    continue
                try:
                    hit = self._spotter.feed(frame)
                except Exception:  # noqa: BLE001 - keep speaking; the next frame may be fine
                    continue
                if hit:
                    interrupted = True
                    self._stop_playback()
                    break
        finally:
            self._speaking.clear()
        if interrupted:
            worker.join(timeout=2.0)
        else:
            worker.join(timeout=30.0)
        return interrupted

    def _stop_playback(self) -> None:
        """Cut the speech. The hook is what the player registers, so it can be a no-op."""
        hook = self._stop_speech
        if callable(hook):
            try:
                hook()
            except Exception:  # noqa: BLE001
                pass

    # -- helpers ----------------------------------------------------------
    def _new_tracker(self) -> UtteranceTracker:
        return UtteranceTracker(
            sample_rate=self.config.sample_rate,
            threshold=self._threshold,
            silence_ms=self.config.vad_silence_ms,
            max_ms=self.config.max_utterance_ms,
        )

    @property
    def _threshold(self) -> float:
        # The room is measured while waiting for the wake word, so the VAD in a
        # quiet room still needs a real voice and a fan does not hold it open.
        if self._noise_frames < 5:
            return MIN_THRESHOLD
        return threshold_for(self._noise_floor)

    def _track_noise(self, frame: Any) -> None:
        """Slow running estimate of the room, from the frames nobody spoke over."""
        level = rms(to_float(list(frame)))
        self._noise_floor = level if self._noise_frames == 0 else (self._noise_floor * 0.95) + (level * 0.05)
        self._noise_frames += 1

    def _transcribe(self, audio: Sequence[float]) -> tuple[str, str]:
        if self._transcriber is None:
            self._transcriber = self._transcriber_factory(self.config)
        result = self._transcriber.transcribe(audio, sample_rate=self.config.sample_rate)
        if isinstance(result, tuple):
            return str(result[0] or ""), str(result[1] if len(result) > 1 else "")
        return str(result or ""), ""

    def _post_chat(self, text: str) -> str:
        """POST the transcript to the running API and return its reply."""
        payload = json.dumps({"message": text, "conversation_id": self.config.conversation_id}).encode("utf-8")
        request = urllib.request.Request(
            self._chat_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=CHAT_TIMEOUT_SECONDS) as response:
            content_type = response.headers.get("Content-Type", "")
            body = response.read().decode("utf-8", "replace")
        if "text/event-stream" in content_type:
            return read_sse_reply(body)
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ListenerUnavailable("The chat endpoint did not answer with JSON.") from exc
        return str(data.get("reply") or "")

    def _post_and_play(self, text: str) -> bool:
        """Ask the existing voice route for speech and play it, in memory."""
        if not self.config.speak_reply or not text.strip():
            return False
        payload = json.dumps({"text": text[:2000]}).encode("utf-8")
        request = urllib.request.Request(
            self.config.speak_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=SPEAK_TIMEOUT_SECONDS) as response:
            audio = response.read()
        if not audio:
            raise ListenerUnavailable("The voice route returned no audio.")
        play_audio(audio)
        return True

    def _open_stream(self, config: ListenerConfig) -> Any:
        import sounddevice as sd  # noqa: PLC0415 - lazy on purpose

        index, name = resolve_input_device(sd, config.mic_device)
        self.store.set_device(name, index)

        def callback(indata, frames, time_info, status):  # noqa: ANN001 - sounddevice signature
            try:
                self._frames.put_nowait(indata.copy())
            except queue.Full:
                pass

        stream = sd.InputStream(
            samplerate=config.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=FRAME_SAMPLES,
            device=index,
            callback=callback,
        )
        stream.start()
        self._audit("voice_microphone_open", {"device": name, "index": index, "sample_rate": config.sample_rate})
        return stream

    def _next_frame(self, *, timeout: float = 0.5) -> Any:
        """The next microphone block, flattened to the shape the models expect.

        Everything downstream - the wake word, the VAD, the transcriber - gets a
        flat mono int16 frame, whichever stream produced it.
        """
        try:
            return prepare_frame(self._frames.get(timeout=timeout))
        except queue.Empty:
            return None

    def _drain_frames(self) -> None:
        while True:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                return

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is None:
            return
        for method in ("stop", "close"):
            action = getattr(stream, method, None)
            if callable(action):
                try:
                    action()
                except Exception:  # pragma: no cover - closing twice is harmless
                    pass

    def _to(self, state: ListenState, detail: str = "") -> None:
        """Transition without raising: a stop in the middle of a turn is normal."""
        try:
            self.store.transition(state, detail=detail)
        except InvalidTransition:
            pass

    def _fail(self, message: str) -> None:
        self.store.fail(message)
        self._audit("voice_listen_error", {"reason": message[:300]})

    def _audit(self, event_type: str, details: dict[str, Any]) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(event_type, details)
        except Exception:  # pragma: no cover - audit must never break listening
            pass


# ---------------------------------------------------------------------------
# Small pieces the listener uses, each testable on its own.
# ---------------------------------------------------------------------------


def resolve_input_device(sounddevice_module: Any, preferred: str) -> tuple[int, str]:
    """Pick the microphone: the named one, or the system default input."""
    try:
        devices = list(sounddevice_module.query_devices())
    except Exception as exc:
        raise ListenerUnavailable(f"The audio system could not list input devices: {exc}") from exc

    inputs = [index for index, device in enumerate(devices) if int(device.get("max_input_channels", 0) or 0) > 0]
    if not inputs:
        raise ListenerUnavailable(
            "No microphone was found. Plug one in, or check Windows Settings > Privacy > Microphone."
        )

    if preferred:
        wanted = str(preferred).strip()
        if wanted.isdigit():
            index = int(wanted)
            if index not in inputs:
                raise ListenerUnavailable(f"Microphone device {index} is not an input device on this machine.")
            return index, str(devices[index].get("name", f"device {index}"))
        lowered = wanted.lower()
        for index in inputs:
            name = str(devices[index].get("name", ""))
            if lowered in name.lower():
                return index, name
        raise ListenerUnavailable(f"No microphone matches JARVIS_MIC_DEVICE='{wanted}'.")

    default = getattr(sounddevice_module, "default", None)
    default_index = None
    try:
        candidate = getattr(default, "device", None)
        if isinstance(candidate, (list, tuple)) and candidate:
            default_index = candidate[0]
        elif isinstance(candidate, int):
            default_index = candidate
    except Exception:  # pragma: no cover - exotic sounddevice builds
        default_index = None

    if default_index in inputs:
        return int(default_index), str(devices[int(default_index)].get("name", f"device {default_index}"))
    index = inputs[0]
    return index, str(devices[index].get("name", f"device {index}"))


def read_sse_reply(body: str) -> str:
    """Pull the answer out of an SSE chat stream, if the API offers one.

    ``/api/chat`` returns one JSON object; a streaming variant would send
    ``data:`` lines. Both are accepted, so pointing the listener at either route
    works without a second code path.
    """
    pieces: list[str] = []
    final = ""
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            pieces.append(payload)
            continue
        if isinstance(data, dict):
            if data.get("reply"):
                final = str(data["reply"])
            elif data.get("delta"):
                pieces.append(str(data["delta"]))
            elif data.get("token"):
                pieces.append(str(data["token"]))
            elif data.get("done"):
                continue
        elif isinstance(data, str):
            pieces.append(data)
    return (final or "".join(pieces)).strip()


def resolve_chat_endpoint(api_base: str, *, timeout: float = 3.0) -> str:
    """Use /api/chat/stream when the API has it, otherwise /api/chat."""
    try:
        with urllib.request.urlopen(f"{api_base}/openapi.json", timeout=timeout) as response:
            spec = json.loads(response.read().decode("utf-8", "replace"))
        if "/api/chat/stream" in (spec.get("paths") or {}):
            return f"{api_base}/api/chat/stream"
    except Exception:
        pass
    return f"{api_base}/api/chat"
