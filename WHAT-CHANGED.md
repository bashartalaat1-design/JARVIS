# JARVIS: open apps by name + short answers (2026-12-21)

## 1. A real app launcher

- `backend/jarvis/apps/catalog.py` (new) — Start Menu indexing (per-user and all-users `Programs` folders, recursive; uninstallers and readmes skipped), a built-in map of common apps to executables and Store app identifiers, and name normalization (case-fold, Arabic diacritics and tatweel dropped, `أ/إ/آ`→`ا`, `ى`→`ي`, `ة`→`ه`, leading `ال` ignored, filler words dropped).
- `backend/jarvis/apps/service.py` (new) — `AppLauncher`: preview → confirm → single-use token, the same shape and TTL discipline as `SafeTerminal`, plus `PendingAppPreviews` (one waiting preview per conversation).
- `GET /api/apps/list` — name, stable id, source, kind. No paths are returned.
- `POST /api/apps/open {"name": "..."}` — tolerant match; returns a confirmation preview, or `status: ambiguous` with the candidates, or 404.
- `POST /api/apps/confirm {"preview_id", "confirmed": true}` — opens it once.
- `POST /api/apps/cancel {"preview_id"}` — invalidates the preview.

What can never be launched: anything that is not an indexed `.lnk` inside the two Start Menu folders, or one of the built-in map's executable paths or Store identifiers. No user-supplied paths, arguments, URLs or shell. Shortcuts and Store apps go through the Windows shell open verb; executables through `subprocess.Popen([path], shell=False)`.

## 2. The system prompt and the chat turn

- `backend/jarvis/intelligence/assistant.py` (new) — the prompt states what JARVIS can do, what is not built yet, the style rules (two or three sentences, Egyptian Arabic, no "as an AI", no filler) and the rule that it never claims an action it did not perform.
- Chat is schema-constrained like the planner: `AssistantTurn {reply, tool, tool_argument}` validated with Pydantic, `tool` a closed list of the real tools.
- `POST /api/chat` returns `reply`, `tool_request`, `action`, `executed`. When a tool is requested the sentence the user sees is written by code (`describe_action`), so the model cannot claim success.
- Spoken confirmation: after JARVIS asks, `أيوه`/`تمام`/`yes` opens the app and `لا`/`بلاش`/`no` cancels it. A different request replaces the waiting question.
- A plain "open X" / "افتح X" is answered directly by the backend, without asking the model, so the commonest request is instant and cannot be mangled by a small model. Other phrasings still go through the structured chat turn.
- `OllamaProvider.chat` gained an optional `system_prompt` argument; its default prompt is unchanged and still used by web research summarization.

## 3. Tests

- `tests/test_app_launcher.py` — 33 tests: Arabic, English, diacritics, partial, filler words, ambiguous, path-like names, stable ids, preview expiry, single use, cancel, confirmation flag, pending-preview bookkeeping, and launch-target validation (outside shortcut, unknown executable, unknown Store id, no shell).
- `tests/test_assistant.py` — 25 tests: prompt content, schema validation, history handling, missing-argument downgrade, yes/no recognition, and the code-written action sentences.

## 4. Housekeeping

- `README.md` — new endpoints, a section on opening apps by name, updated test description.
- `backups/before-app-launcher-20261221/` — the pre-change versions of every modified file.
