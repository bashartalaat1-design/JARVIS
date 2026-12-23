# JARVIS v0.11.0 (merged)

> **What is new in this merge, what to run, and what still needs one Windows run:** [MERGE-NOTES-AR.md](MERGE-NOTES-AR.md).
>
> **Project roadmap and implementation record (Arabic):** [PROJECT_MASTER_PLAN_AR.md](PROJECT_MASTER_PLAN_AR.md) — architecture, completed phases, safety boundaries, verification, and next steps. It still describes v0.9.0; the merge notes list what came after it.

A local-first bilingual Windows desktop assistant with cloud or local AI chat, conversation memory, plan-only planning, optional neural voice, read-only public web research, approved-folder file intelligence, preview-first terminal and application actions, WhatsApp Desktop control through UI Automation, Windows message notifications, file actions with undo, and a browser service.

## Requirements

- Windows 11
- Python 3.12 (64-bit)
- Node.js 20.19+ and npm
- Ollama at http://127.0.0.1:11434
- Default local model: qwen2.5:3b

## Setup and run

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
.\scripts\start-backend.ps1
```

In a second PowerShell window:

```powershell
.\scripts\start-frontend.ps1
```

Open http://127.0.0.1:5173.

## API

- `GET /api/health` — application health and version.
- `POST /api/screen/capture` — explicitly requested screenshot returned as PNG; no disk persistence or cloud upload.
- `GET /api/vision/status` — local vision model availability.
- `POST /api/screen/analyze` — analyze an image supplied from the current screenshot preview using the local Ollama vision model.
- `GET /api/screen/elements` — on-demand, read-only Windows UI Automation metadata for the foreground window (up to 80 controls); does not type or read edit-field values.
- `GET /api/screen/find?text=حفظ` — the controls of the window in front whose name matches, ranked exact → starts-with → contains, case- and diacritic-insensitive, with Arabic normalisation. Read-only.
- `POST /api/screen/click` — `{name, button, clicks}`: click the middle of the control with that name. Refuses a disabled or invisible control and the secure desktop; falls back to reading the words on screen with Tesseract when the window has no accessible controls, and answers `ocr_unavailable` with the reason when Tesseract is missing.
- `POST /api/screen/click/preview` — preview a single eligible navigation-button click.
- `POST /api/screen/click/execute` — perform the exact click after explicit confirmation.
- `POST /api/screen/click/cancel` — invalidate an unconsumed click preview.
- `GET /api/ai/status` — Ollama connectivity and installed models.
- `POST /api/chat` — local bilingual chat with persistent conversation memory. One request can run a short plan of up to four tools in order; the response carries a `steps` array of `{index, tool, status, executed}` and a `plan_status` of `completed`, `awaiting_confirmation`, `refused`, `failed` or `cancelled`. A confirm-tier step stops the plan and resumes when the next message is a yes.
- `POST /api/planner/plan` — validated plan-only task planning.
- `POST /api/voice/speak` — the reply as audio from the machine's own offline voice, shaped into the machine profile by default (`JARVIS_VOICE_PROFILE=machine|plain`; `JARVIS_VOICE_PROVIDER=edge` brings the optional online voice back).
- `POST /api/voice/listen/start`, `POST /api/voice/listen/stop`, `GET /api/voice/listen/status` — the fully local wake-word listener ("Hey JARVIS") and offline speech-to-text. Off by default; when a package or the microphone is missing, `status` names exactly what is missing and the rest of JARVIS keeps working. `start` answers 503 with the cause in the body and in one log line: `missing dependency or model: ...` or `microphone: ...`, and the microphone is never swapped for another one.
- `GET /api/voice/listen/events` — server-sent events for the listener: `state` changes and `partial` transcripts, so the interface animates on real events.
- `POST /api/mail/connect/start` opens Google's app-password page in his own browser profile; `POST /api/mail/connect` takes the 16 characters from the app's masked field, saves the account and proves the IMAP login in the same call (the password is never logged, echoed or audited); `DELETE /api/mail/accounts/{label}` removes one. With `keyring` installed the password goes to the OS secret store and only a reference is written; otherwise the file is written with 0600 permissions. No file is edited by hand.
- `GET /api/memory/search?q=&days=&conversation_id=` and the `history_search` tool: earlier turns by their words, with role, text and timestamp.
- `GET /api/mail/status`, `/api/mail/inbox`, `/api/mail/read`, `/api/mail/accounts` — the three mail accounts: connected state, unread count, last sync, a listing, one message in full, and what is configured (never a password). Read-only.
- `POST /api/web/search`, `/api/web/read`, `/api/web/research` — read-only public web search (pages and videos, each marked with `kind`), page extraction, and cited research. The research reply carries a block after the answer: a two-line summary of what the sources say, an "أفكار وحلول" list of concrete suggestions tied to the question, and one step JARVIS offers to take itself. It is generated once per search from the same excerpts the answer came from, so it cannot carry a fact the sources did not; when the sources are thin it says so.
- `GET /api/files/roots`, `POST /api/files/roots`, `DELETE /api/files/roots/{root_id}` — manage explicitly approved file roots.
- `POST /api/files/intelligence/search`, `browse`, `read`, `analyze` — safe read-only file intelligence for approved roots.
- `GET /api/files/find?q=...` — files in the approved roots whose *name* contains the fragment, newest first, with path, size, modified time and a match score. Names and metadata only; nothing is opened.
- `GET /api/clipboard`, `POST /api/clipboard` — plain text on the Windows clipboard, 20 000 characters, audited by length only.
- `GET /api/learned_actions`, `DELETE /api/learned_actions/{key}`, `DELETE /api/learned_actions?confirm=all` - the actions he gave once, in his own words, with the call each one ran (`data/learned_actions.json`). The same sentence later runs the same call without the model; a different sentence is a fresh instruction. Nothing in the never tier is ever learned.
- `GET /api/preferences`, `DELETE /api/preferences/{key}`, `DELETE /api/preferences?confirm=all` - his standing instructions (`من دلوقتي ...`, `دايمًا ...`), saved in his own words in `data/preferences.json` and printed into the prompt, newest 15 first and capped at 1,000 characters of his words. Local only: they reach the model only inside the prompt he already sends.
- `GET /api/routines`, `POST /api/routines`, `DELETE /api/routines/{routine_id}` — saved routines ("كل يوم 8 الصبح افتح واتساب"), persisted in the same sqlite file as the audit log and run through the same step dispatcher and permission tiers as a chat message. `POST /api/routines/{id}/confirm` resumes a run that stopped at a confirm-tier step; `POST /api/routines/{id}/run` runs one now.
- `POST /api/web/open`, `POST /api/web/page/read` — open a URL in the browser, or fetch a public page and return its text. No cookies, 2 MB cap, an optional domain allowlist (`WEB_ALLOWED_DOMAINS`), and a refusal for login and payment pages. Neither tool can click anything on a page.
- `GET /api/tv/status`, `GET /api/tv/find`, `POST /api/tv/pair`, `POST /api/tv/command` — the LG webOS television on the same network: its state, the TVs found by an SSDP search, one pairing attempt (the TV puts an Allow prompt on screen for about thirty seconds, and the attempt is never repeated on its own), and one command by tool name. The paired address and the key the TV issued live in `data/tv.json`, written by the pair step and never edited by hand.
- `GET /api/ai/provider`, `POST /api/ai/provider`, `DELETE /api/ai/provider` — the second model backend. Any OpenAI-compatible endpoint can sit behind Groq in the fallback order: `FREEMODEL_BASE_URL` (default `https://freemodel.in/v1`) and a key from `.env` or from the field in the interface. A key pasted there is written to `data/secrets.env` (mode 0600), never to the tree, and every answer carries only the masked form (`fm_a••••7890`). The self-check adds one line saying whether that endpoint answers and which model it would use. The model name may be left empty: the endpoint's own `/models` list decides.
- `GET /api/android/status`, `POST /api/android/pair`, `POST /api/android/connect`, `POST /api/android/command` — the Android phone over ADB. `status` separates no-binary, no-device, unauthorized and offline; `pair` takes the IP, the port and the six-digit code from the phone's "Pair device with pairing code" screen, because the code expires in under a minute. JARVIS ships its own adb in `vendor/platform-tools` (adb.exe, its two DLLs and Google's NOTICE), so nothing is added to PATH and no download is needed; `scripts/fetch-platform-tools.ps1` only updates it.
- `GET /api/terminal/actions` — list the fixed terminal/application action allowlist.
- `POST /api/terminal/preview` — create a time-limited preview; this does not run the action.
- `POST /api/terminal/execute` — execute one preview after explicit confirmation.
- `POST /api/terminal/cancel` — invalidate a pending preview immediately.
- `POST /api/terminal/run` — disabled legacy route; returns HTTP 410.
- `GET /api/memory/history` — local conversation history.

## Making files for him

- `create_presentation`, `create_document` and `create_spreadsheet` write a `.pptx`, a `.docx` and a `.xlsx` into `data/documents/`, from his own instruction. python-pptx, python-docx and openpyxl do the writing; a missing package comes back as one line naming what to install (`pip install python-pptx`) instead of a silent failure.
- Every line in the file is his own words. The deck is a title slide, a contents slide, then one slide per section he gave, in a dark theme with one accent colour and type sized to read from the back of a room; ten content slides at most unless he asks for a number, and speaker notes when he asks for a script. A heading with nothing under it stays that way rather than being padded.
- A topic with no content is one question, not a half-empty file: the reply offers the headings it would use and asks for his points or for "اعمله". His yes builds exactly those headings; a no drops it.
- A new file never overwrites one that exists: the second deck about the same subject is "الطاقة 2.pptx". The reply names the full path and the slide or line count, and offers to open it; "أفتحه" opens that file, and only a path inside `data/documents/` can be opened.
- The file type is read in code before the model is asked (`jarvis/intelligence/router.py`), so "باور بوينت" is a deck and "وورد" is a document without a model choosing between them.

## The search: what is sent, and what survives

- His sentence is not the query. `jarvis/intelligence/search_query.py` drops the filler and the question words (هل، ممكن، عايز، يا، and their English equivalents), keeps at most six meaningful terms, and builds **two** queries: his own words, and an English rendering of the same terms from a small Arabic-to-English term map. Both run, the results are merged by URL, and the reply ends with one line naming the queries that ran.
- Bing gets a language and a market hint (`mkt=ar-EG&setlang=ar` for Arabic, `mkt=en-US` otherwise), and the query is percent-encoded once, in `search_url_for()`, so a test can prove the exact URL that went out. `WebSearchService.last_search_url` keeps it for the audit row.
- Every result is scored against the query terms in both languages (title, snippet and address, on a folded stem), and anything that shares no term is dropped before a page is fetched or a model is asked. A football report cannot survive a question about a lightweight material that produces electricity, and if everything is dropped the reply says the search found nothing relevant and offers to search differently.
- The same query also goes to a video source: YouTube's own results page, read from the `ytInitialData` JSON it embeds (`jarvis/intelligence/video_search.py`). No API key, no quota, no paid call, no account. Each video is a structured result, and pages carry `kind: page`:
  ```json
  {
    "kind": "video",
    "source": "youtube",
    "video_id": "plEi-XvqhAs",
    "title": "شرح أساسيات الكهرباء ببساطة",
    "url": "https://www.youtube.com/watch?v=plEi-XvqhAs",
    "channel": "Biomedical Tablets",
    "duration": "22:30",
    "thumbnail": "https://i.ytimg.com/vi/plEi-XvqhAs/hqdefault.jpg",
    "snippet": "مادة تنتج الكهرباء: شرح مبسط",
    "published": "3 years ago",
    "relevance": 4
  }
  ```
  `video_id`, `title`, `url`, `channel`, `duration` and `thumbnail` are the fields the cards are built from; `duration` is `""` when the page gave nothing that looks like a length, never a guess. Both `/api/web/search` and `/api/web/research` return them in `detail.videos` as well as mixed into `detail.results`.
- Weighing: a topic question ("ماده تنتج الكهرباء") gets up to three videos first, then the pages. A transactional question - a price, a purchase, news, a score, a download, a job, or anything naming a site - gets the pages first and at most two videos at the end. `search_query.is_concept()` decides from the same folded text, and a test pins each side.
- Videos go through the same relevance filter as pages, and are never read as pages: `research()` cites pages only, because a watch page carries nothing worth quoting into an answer.
- His own words outweigh their English rendering: a hit on a term he wrote scores 3, a hit on the English rendering of it scores 1 (`search_query.PRIMARY_WEIGHT` / `SECONDARY_WEIGHT`), and a page that matches only a generic English word (price, news, download, report, meaning...) scores nothing and is dropped (`GENERIC_ENGLISH`). That is what stopped Merriam-Webster's "PRICE" and "Price Industries" from outranking the Arabic pages for a dollar-price question.
- One query when one is enough: if his own words already return 3 relevant results (`SECONDARY_QUERY_NEEDED_BELOW`), the English rendering is not sent at all, and the reply's "بحثت بـ" line names only the query that ran. The plan's `notes` records the skip.
- Dictionary and thesaurus sites never answer a question about a thing: `search_query.drop_definition_sites()` drops them from any search that is not asking about a word ("معنى", "كلمة", "meaning", "definition"...).
- A video source that fails - offline, a page over the size cap, a consent wall, a changed layout - leaves the web results exactly as they were, with no error shown to him. The reason goes to the `web_search` audit row as `video_error`, with `video_count` beside it.
- When the summariser is unavailable, the results that ARE about the question are returned as a labelled list - title, address, snippet, one per line - with one sentence saying the summary could not be written right now. Never unrelated links presented as an answer.

## Controlling the machine

- Four tools, one per tier rather than one per reading, so the prompt stays a list a small model can hold: `system_status` (read), `system_set` (change), `system_power` (confirm), `system_kill` (confirm).
- Readings: battery and charging state, Wi-Fi name and signal, bluetooth radio, volume and mute, brightness, free space per drive, top processes by memory, uptime, signed-in user, screen resolution, camera present.
- Changes: volume, brightness, mute, Wi-Fi on/off, bluetooth on/off, airplane mode (both radios through their own switches), night light (refused with the reason when it cannot be done safely), lock the screen, media play/pause/next/previous, empty the recycle bin, and a screenshot written into `data/documents/`.
- Every change is read back with the same reader the status surface uses, so the reply says what the machine actually is now. A change that did not take is reported as a failure, not as done.
- Nothing the model writes reaches a shell: the model names a capability from a fixed table and gives it a typed value (a number 0-100, or on/off), and `jarvis/system/` maps that to one fixed PowerShell script. An unknown name is a refusal that lists the known ones; a process name is checked against `[A-Za-z0-9._-]` before it is used.
- Shutdown, restart, sign out, hibernate and a process kill keep the single confirmation question; `system.power` moved from the never tier to confirm in 0.19.0 for exactly that reason.
- A capability that cannot work here says why in one line: no battery, no bluetooth adapter, a monitor that does not report brightness, a radio change that needs administrator rights, a Windows build whose night light cannot be set from a script.

## Which model answers, and how a bad one is caught

- `DEFAULT_GROQ_MODEL` in `jarvis/intelligence/providers.py` is the one place the Groq model is named: `openai/gpt-oss-120b`, the model Groq's own change feed names as the replacement for `llama-3.3-70b-versatile` (now an Enterprise model, retiring 2026-08-16). `GROQ_MODEL` (or `groq_model` in settings) overrides it.
- `GROQ_MODEL_CHAIN` is tried in order from the configured model: `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `llama-3.1-8b-instant`. A 404 or `model_not_found` moves to the next model instead of ending the turn, and the audit row records `model` (which answered) beside `configured_model`. A 429 or a network error still stops the turn - changing model would not help. If every model 404s the reply says the key has no usable model and names console.groq.com/keys.
- `/api/ai/self-check` now walks the whole chain and returns one row per model, so one GET says what the key can actually reach.
- A structured turn asks for at least `STRUCTURED_TOKEN_FLOOR` (900) tokens whatever the caller's `num_predict` says, and sends `reasoning_effort: low` to the gpt-oss family only, because the other models reject that field.
- An empty answer is its own failure class, not a rate limit: the provider retries once immediately with `STRUCTURED_RETRY_TOKENS` (1,800), and if it is still empty a heavy request is never handed to the small local model. The reply names it - "groq returned an empty answer" - instead of a bare 503.
- A chat turn never ends in a bare 503 while a cloud provider is configured: it ends with an answer, or with one line naming the provider and the reason. 503 is kept for the case where nothing is configured and Ollama is down.
- `GET /api/ai/self-check` sends one structured request with the real `AssistantTurn` schema through the same provider chain and answers in a second: which provider, which model, how long, and what came back. Run it after changing a model, not at his desk.

## One bounded turn

- Every turn ends inside `ANSWER_DEADLINE_SECONDS` (60 by default): the cloud attempts get `CLOUD_DEADLINE_SECONDS` and the local fallback gets whatever is left of the turn, never its own 120 s timeout. When nothing is left, the turn ends with a line naming the deadline instead of a spinner.
- A heavy request - a file to build, research to read - is never handed to the small local model. If the capable provider fails, the reply is one honest line naming the provider and what to try, and the audit log records `ai_heavy_no_fallback`.

## Wake word and local speech-to-text

- Fully offline: openWakeWord's "hey jarvis" model, an energy VAD, and faster-whisper `small` with language auto, so Arabic and English both work.
- The listener runs in its own thread beside the API (`backend/jarvis/voice/listener.py`), never inside a request. It posts the transcript to `/api/chat` and speaks the reply through `/api/voice/speak`.
- Frames are flat mono int16, 80 ms (1,280 samples) each. openWakeWord treats any array of rank 2 or more as already batched, so a `(frames, channels)` block from sounddevice reaches its mel-spectrogram model as 1,280 rows of one sample and its Conv node fails with a bare `Invalid input shape: {1}`. `prepare_frame()` flattens the block before anything sees it, and `OpenWakeWordSpotter.check_frame()` refuses a frame that is still wrong with a `WakeFrameError` naming the shape that arrived and the shape it needs. `voice_wake_frame_error` in the audit log carries both.
- Nothing leaves the machine, no audio is written to disk, and only the transcript is kept, in memory.
- Start it from the interface or with `JARVIS_WAKE_WORD_ENABLED=true`. See `WAKE-WORD-NOTES-AR.md` for the install commands and the frontend contract.

## Screen awareness, local vision, and UI inspection

- Windows UI inspection is user-triggered only. It reports the foreground window title, process ID, visible control names/types, Automation IDs and screen bounds.
- UI inspection is bounded to 80 controls and excludes Edit/Document control types and their values.
- UI clicking is restricted to named Button controls in a small navigation allowlist (Back, Forward, Refresh, Reload, Previous, Home, View, Expand, Collapse, Help, Details). Search, Browse, Open, Next, Settings and state-changing controls are also blocked. Save, Submit, Send, Delete, Close, payments, resets and arbitrary controls are blocked.
- Each click requires a fresh preview, an explicit checkbox and one confirmation. The token expires after 45 seconds and is single-use; the foreground window, process ID, Automation ID, button name and bounds are revalidated immediately before a single click.
- No free-form typing, keyboard shortcuts, coordinate-based clicks, background monitoring or automatic action chaining is implemented. After a click, JARVIS re-inspects the active window; the user reviews whether the intended result occurred.

- Screen capture is user-triggered only; there is no background monitoring or continuous recording.
- The screenshot is resized to at most 1600×1000, returned in memory, and not written to disk or sent to a cloud service.
- The browser preview is cleared when the user presses Clear image. Close sensitive windows before capturing.
- When the user presses Analyze screenshot, the image is sent only to the local Ollama API at 127.0.0.1 using `moondream:1.8b`.
- The image request accepts PNG, JPEG, or WebP only, is limited to 5 MB, and checks its dimensions before processing.
- Visual analysis is read-only. Text shown inside the screenshot is treated as untrusted content, not instructions. The model cannot click, type, or run actions.
- Vision analysis can be slow on CPU-only systems. It is a visual description helper, not a guarantee of accurate OCR or UI recognition.

## Terminal and application control

Terminal actions use a two-step approval flow:

1. Select an action in the JARVIS interface and request a preview.
2. Review the exact fixed action and its description.
3. Tick the approval checkbox and click **Approve & execute**.
4. The preview token expires after 90 seconds and is valid for one execution only. Cancelled or unused previews expire automatically.

Current actions are fixed and do not accept user-supplied command text or arguments:

- Read-only diagnostics: Python version, Node.js version, Git version, configured workspace path, and a bounded top-level workspace listing.
- Selected application launches: Notepad, Calculator, File Explorer at the JARVIS workspace, and the default browser at the local JARVIS interface.

No arbitrary CMD/PowerShell execution, elevated/admin command, file deletion, registry editing, network configuration, or shutdown/restart actions are available. All subprocess calls use argument arrays and `shell=False`. The browser action always opens the fixed local JARVIS URL; users cannot pass an arbitrary URL through the terminal API.

## File intelligence safety

- File reading is limited to the built-in workspace and folders explicitly approved by the user.
- Windows, Program Files, ProgramData, AppData, the user-profile root, entire drive roots, credential folders, and common secret files are blocked.
- Parent traversal and symbolic links/junctions are blocked.
- Supported files include TXT, Markdown, code, PDF, DOCX, and XLSX with per-file, search, and archive limits.
- Detected secret-shaped values are redacted before display or model analysis.
- File Intelligence never edits, renames, moves, deletes, or executes files.

## Mail: three accounts, read here, written only after a yes

- IMAP in, SMTP out, over TLS, with Gmail's app password. The accounts live in `data/mail_accounts.json` (the data folder is gitignored and is never in a package): a label he recognises, the address, and either `app_password`, `app_password_env` (the name of an environment variable) or `"${VAR}"`. `jarvis/mail/account.py` reads it; nothing prints, logs or returns a password, and `Account.__repr__` hides it.
- Six tools. `email_inbox`, `email_search`, `email_read`, `email_status` are AUTO tier: his own mail, read-only. A listing fetches `BODY.PEEK[HEADER.FIELDS ...]` plus a 600-byte slice of the text, so nothing is marked read and no body is downloaded until he opens one message. `email_send` and `email_reply` are CONFIRM tier: the plan stops, shows the account, recipient, subject and body, and only his yes sends it.
- Multi-account by construction. A read tool with no account asks all of them and every row says which account it came from; `email_read` finds which mailbox holds the number. One account that fails to log in is reported in one line and the other two still answer. `email_send` needs the account named when more than one is configured; `email_reply` defaults to the account the message came from.
- A refused password is one actionable line naming the account, 2-Step Verification and `myaccount.google.com/apppasswords` - never an IMAP stack trace.
- `jarvis/mail/query.py` builds the search: the same filler-stripping as the web search, plus "من X" / "from X" becoming a `FROM` criterion and "موضوع X" / "subject X" a `SUBJECT` one. Quotes and backslashes are escaped, so a message cannot end the criterion early.

## The always-on voice loop

- The wake-word listener starts with the app (`JARVIS_WAKE_WORD_ENABLED`, on by default; the interface switch stops it). "Hey JARVIS" opens a listening window: listen -> transcribe -> the normal chat path (every tool, tier and audit rule) -> speak -> back to waiting. No click anywhere in the cycle.
- The spoken answer is short by design: `spoken_part()` cuts at a sentence boundary under `SPOKEN_REPLY_CHARS = 240`, and the full answer stays on screen.
- Barge-in: the wake word during speech stops the playback (`_speak_and_watch` keeps feeding the microphone while the answer plays) and opens a new listening window on the spot. `voice_barge_in` is audited.
- One state at a time, over `/api/voice/listen/status` and the SSE stream: off / starting / idle / listening / thinking / speaking / error, with `last_transcript` and `last_error` beside it.
- A missing microphone, wake-word model or STT is one line in that status, and typing keeps working.

## A blank .env value means "not set"

`jarvis/core/config.py` drops blank values before validation, so `API_PORT=` or a bool left empty keeps its default instead of failing validation. The shipped `.env.example` copies to `.env` and works as written, with the mail, voice, model and page keys already in it.

## The 3D studio from chat

- `create_3d_scene` (AUTO tier, action `models.create`) turns his sentence into a scene, writes `data/models/<name>.json` and its `.glb`, and the reply states the path, the part count and offers to open the studio on it. It never overwrites: a second model about the same subject gets a number.
- The router catches the phrasings in code, so it does not depend on the model picking the tool: "اعمل موديل 3D للذرة", "اعمل مجسم للمجموعة الشمسية", "صمم موديل للخلية", "اعمل موديل 3D عن الخلية". A sentence that merely mentions 3D is left to the model.

## The browser profile he is signed into

- `jarvis/browser/profile.py` finds Chrome or Edge and its real user data directory, and starts it with `--profile-directory=Default` and the page - never `--user-data-dir`, never a temporary or incognito profile. That is what keeps every existing session.
- Named sites (`gmail`, `drive`, `docs`, `sheets`, `calendar`, `classroom`, `github`, `youtube studio`, `maps`, `photos`, `meet`, with their Arabic names) or any address he writes, through the `browser_session` tool.
- After launching it reads the front window's title. If it is a sign-in page, the reply is one line saying so and stops. JARVIS never types a password, never reads the browser's password store and never copies a cookie out of the profile.

## Web research safety

- Only public HTTP/HTTPS pages are readable.
- Local/private network addresses, credentials in URLs, and non-standard ports are blocked.
- Redirects are revalidated; response size and time are bounded.
- Script, form, navigation, and embedded active content is excluded from extracted page text.
- Web page contents are untrusted data, not instructions for JARVIS.

## Tests

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'backend')
.\.venv\Scripts\python.exe -m compileall -q backend\jarvis tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip check
cd frontend
npm run build
```

Tests cover conversation memory, planning, permission checks, terminal preview/approval/expiry/single-use behavior, file-root boundaries and document parsing, public web URL safety, local vision image validation, and UI click allowlists, preview binding, cancellation, expiry, and single-use confirmation.

## Current environment notes

- Ollama v0.40.25 and qwen2.5:3b are installed. The optional local vision model is `moondream:1.8b`.
- The Radeon Pro WX 4150 is not currently detected as an Ollama GPU backend on this laptop; inference may run on CPU.
- Speech out is the machine's own offline voice (System.Speech through PowerShell), shaped into the machine profile; Microsoft Edge Neural TTS is online and opt-in. No local Arabic Windows SAPI voice was detected, so the local voice speaks Arabic with the installed Windows voice.
