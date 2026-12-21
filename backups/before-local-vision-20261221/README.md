# JARVIS v0.6.0

A local-first bilingual Windows desktop assistant with local Ollama chat, conversation memory, plan-only planning, optional neural voice, read-only public web research, approved-folder file intelligence, and preview-first terminal/application actions.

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
- `GET /api/ai/status` — Ollama connectivity and installed models.
- `POST /api/chat` — local bilingual chat with persistent conversation memory.
- `POST /api/planner/plan` — validated plan-only task planning.
- `POST /api/voice/speak` — optional online neural speech.
- `POST /api/web/search`, `/api/web/read`, `/api/web/research` — read-only public web search, page extraction, and cited research.
- `GET /api/files/roots`, `POST /api/files/roots`, `DELETE /api/files/roots/{root_id}` — manage explicitly approved file roots.
- `POST /api/files/intelligence/search`, `browse`, `read`, `analyze` — safe read-only file intelligence for approved roots.
- `GET /api/terminal/actions` — list the fixed terminal/application action allowlist.
- `POST /api/terminal/preview` — create a time-limited preview; this does not run the action.
- `POST /api/terminal/execute` — execute one preview after explicit confirmation.
- `POST /api/terminal/cancel` — invalidate a pending preview immediately.
- `POST /api/terminal/run` — disabled legacy route; returns HTTP 410.
- `GET /api/memory/history` — local conversation history.

## Screen awareness

- Screen capture is user-triggered only; there is no background monitoring or continuous recording.
- The screenshot is resized to at most 1600×1000, returned in memory, and not written to disk or sent to a cloud service.
- The browser preview is cleared when the user presses Clear image. Close sensitive windows before capturing.
- Visual question-answering is not enabled yet; the current Qwen text model cannot interpret images. A compatible local vision model is a separate next step.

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

Tests cover conversation memory, planning, permission checks, terminal preview/approval/expiry/single-use behavior, file-root boundaries and document parsing, and public web URL safety.

## Current environment notes

- Ollama v0.40.25 and qwen2.5:3b are installed.
- The Radeon Pro WX 4150 is not currently detected as an Ollama GPU backend on this laptop; inference may run on CPU.
- Microsoft Edge Neural TTS is online and optional. No local Arabic Windows SAPI voice was detected.
