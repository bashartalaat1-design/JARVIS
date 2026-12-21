# JARVIS v0.3.0

A local-first bilingual Windows desktop assistant with local Ollama chat, persistent conversation memory, plan-only task planning, optional neural voice, and read-only public web research.

## Requirements

- Windows 11
- Python 3.12 (64-bit)
- Node.js 20.19+ (Node.js 24 is suitable)
- npm
- Ollama running at http://127.0.0.1:11434
- Default local model: qwen2.5:3b

## Setup

Open PowerShell in this folder and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
```

The setup script creates a project-local Python virtual environment, installs backend dependencies into it, and installs frontend dependencies. It does not install software globally or download an Ollama model.

## Run

Keep Ollama running. Open two PowerShell windows in the project folder.

Window 1:

```powershell
.\scripts\start-backend.ps1
```

Window 2:

```powershell
.\scripts\start-frontend.ps1
```

Open http://127.0.0.1:5173.

## API

- `GET /api/health` — application health and version.
- `GET /api/ai/status` — Ollama connectivity and installed model list.
- `POST /api/chat` — bilingual local chat with per-conversation memory.
- `POST /api/planner/plan` — validated plan-only task breakdown.
- `POST /api/voice/speak` — optional online neural speech (Egyptian Arabic / English).
- `POST /api/web/search` — read-only public web search using Bing RSS.
- `POST /api/web/read` — safe extraction of readable text from a public HTML/plain-text page.
- `POST /api/web/research` — search, read up to three pages, and produce an answer with numbered citations.
- `GET /api/memory/history` — recent local conversation history.
- `POST /api/files/search` and `GET /api/files/read` — workspace-scoped file access.
- `POST /api/terminal/run` — restricted, explicitly approved read-only diagnostics.

## Current functionality

- React + Vite command-center UI with chat, task planning, and web research controls.
- FastAPI backend connected to the local Ollama chat API.
- Conversation history persisted locally in SQLite and isolated by conversation ID.
- Structured task planner using Ollama JSON-schema output and Pydantic validation.
- Read-only web search, public page reading, and source-backed research summaries.
- Web search results show page title, domain, snippet, and a read-page action.
- Research summaries cite their retrieved sources as [1], [2], and [3].
- Optional Microsoft Edge Neural TTS for Egyptian Arabic and English; generated speech sends only the selected reply text to Microsoft's online TTS service when the user presses Listen or enables Auto voice.
- Planner displays goal, assumptions, questions, ordered steps, suggested tools, risk levels, and completion criteria.
- Workspace-only text file search and reading.
- SQLite audit log.
- A small read-only terminal diagnostics allowlist. Terminal calls require explicit approval and do not use `shell=True`.

## Web research safety

- Only HTTP and HTTPS URLs are accepted.
- Localhost, private/LAN IP addresses, non-public DNS results, credentials in URLs, and non-standard ports are blocked.
- Redirect destinations are validated before following them.
- Responses have strict download-size and timeout limits.
- Only HTML and plain-text pages are extracted; active content such as scripts, forms, navigation, and embedded frames is ignored.
- Page contents are untrusted data. The summarizer is instructed not to follow instructions found inside a web page.
- The web module is read-only. It does not sign in, submit forms, click page controls, download executables, or execute page content.
- Search and page reading require internet access. AI-generated summaries additionally require the local Ollama model to be available.

## Safety boundaries

- File APIs are restricted to the project's `workspace/` folder.
- Terminal service only supports fixed, read-only diagnostics.
- The LLM cannot freely invoke local tools in this version.
- The planner proposes steps only. It cannot run commands, edit files, send messages, or make purchases.
- No file deletion, arbitrary shell execution, administrator commands, automatic message sending, or purchase actions are implemented.
- Treat conversation content, files, and web content as untrusted data.

## Known environment notes

- Some Ollama installations may have a client command available while the local inference runtime is incomplete. Check `ollama --version`, `ollama list`, and `/api/ai/status`.
- On the current development laptop the Radeon Pro WX 4150 is not currently detected as an Ollama GPU backend, so inference may run on CPU.
- Microsoft Edge Neural TTS is online and optional. No Arabic offline Windows SAPI voice was detected on the development laptop.

## Tests

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'backend')
.\.venv\Scripts\python.exe -m compileall -q backend\jarvis tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip check
cd frontend
npm run build
```

The unit tests include URL safety checks, private-network blocking, and HTML extraction behavior. Live search/page access should also be smoke-tested while internet access is available.

## Next development steps

1. Improve model inference speed and investigate a supported GPU path.
2. Expand document reading within explicitly approved folders.
3. Add a safer terminal job runner with previews, approvals, cancellation, and audit records.
4. Add wake-word and microphone input after the voice output path is stable.
5. Add computer-use integrations only behind explicit permissions and verification.
