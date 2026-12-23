"""A key he pastes once, kept out of the tree and never shown again.

The rule this file exists for: an API key he pastes into the interface is a secret.
It must never be written into the source tree, never echoed into a reply, never put
in a log line, and never printed in full by any endpoint. So it is written to
``data/secrets.env`` (the data folder, mode 0600, outside the code), loaded into the
environment at startup so the ordinary settings object sees it, and read back only
as a masked form: the first few characters and the last two, which is enough for him
to recognise which key it is and useless to anyone else.

One file, one line per name, rewritten in place. No encryption, because a key the app
must send to a provider is a key the app can read; what this buys is that it is not in
git, not in a zip, and not in the chat.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from jarvis.core.config import settings

# Names this store is allowed to hold. A short list on purpose: a generic "write any
# environment variable from HTTP" endpoint is a much bigger thing than this needs.
ALLOWED: tuple[str, ...] = (
    "FREEMODEL_API_KEY",
    "OPENAI_COMPATIBLE_API_KEY",
    # Not a secret, but it belongs beside the key: an endpoint he points JARVIS at
    # should not need a file edit either.
    "FREEMODEL_BASE_URL",
)

_LINE = re.compile(r"^\s*(?P<key>[A-Z0-9_]+)\s*=\s*(?P<value>.*)$")


def split_keys(value: str) -> list[str]:
    """One field, several keys: commas, semicolons, newlines or spaces all separate."""
    text = str(value or "")
    for separator in (",", ";", "\n", "\r", "\t", " "):
        text = text.replace(separator, "\n")
    return [item.strip() for item in text.split("\n") if item.strip()]


def mask_list(value: str) -> str:
    """The masked forms, joined, so several keys are still never shown in full."""
    return ", ".join(mask(item) for item in split_keys(value))


def mask(secret: str) -> str:
    """A short, recognisable form of a secret: never the secret.

    ``fm_1234...cdef`` -> ``fm_1••••cdef``: enough to tell two keys apart, not enough
    to use one. A short value is masked completely rather than partly revealed.
    """
    value = str(secret or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    head = value[:4]
    tail = value[-4:]
    return f"{head}••••{tail}"


class SecretStore:
    """The keys he pasted, in one file under the data folder."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path or (settings.data_dir / "secrets.env"))

    # -- reading ----------------------------------------------------------
    def load(self) -> dict[str, str]:
        values: dict[str, str] = {}
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return values
        for line in text.splitlines():
            match = _LINE.match(line)
            if match:
                values[match.group("key")] = match.group("value").strip()
        return values

    def keys(self, name: str) -> list[str]:
        """Every key stored under one name, in the order he pasted them."""
        return split_keys(self.get(name))

    def get(self, name: str) -> str:
        """The stored value, then the environment, then ""."""
        clean = str(name or "").strip().upper()
        if clean not in ALLOWED:
            return ""
        stored = self.load().get(clean, "")
        if stored:
            return stored
        return str(os.environ.get(clean, "") or "").strip()

    def has(self, name: str) -> bool:
        return bool(self.get(name))

    def masked(self, name: str) -> str:
        return mask_list(self.get(name))

    # -- writing ----------------------------------------------------------
    def set(self, name: str, value: str) -> str:
        """Store one key, and return its masked form. The value is never returned."""
        clean = str(name or "").strip().upper()
        if clean not in ALLOWED:
            raise ValueError(f"{clean or 'that name'} is not a key this store holds")
        # A list is allowed: several keys under one name, kept in the order given.
        parts = split_keys(value)
        if not parts:
            raise ValueError("an empty value would delete the key; use clear() for that")
        secret = ",".join(parts)
        values = self.load()
        values[clean] = secret
        self._write(values)
        # So the settings object and the provider see it without a restart.
        os.environ[clean] = secret
        return mask_list(secret)

    def clear(self, name: str) -> bool:
        clean = str(name or "").strip().upper()
        values = self.load()
        existed = clean in values
        values.pop(clean, None)
        self._write(values)
        os.environ.pop(clean, None)
        return existed

    def _write(self, values: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(body + ("\n" if body else ""), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:  # pragma: no cover - Windows ignores this on some filesystems
            pass

    def load_into_environment(self) -> int:
        """Put the stored keys in the environment, without overwriting a real one."""
        count = 0
        for name, value in self.load().items():
            if name in ALLOWED and value and not os.environ.get(name):
                os.environ[name] = value
                count += 1
        return count
