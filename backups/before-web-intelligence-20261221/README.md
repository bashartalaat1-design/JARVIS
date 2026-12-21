# JARVIS v0.2.1

A local-first Windows desktop assistant foundation. This development version includes local Ollama chat, persistent per-conversation SQLite history, and structured plan-only task planning.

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

API checks:

- http://127.0.0.1:8765/api/health
- http://127.0.0.1:8765/api/ai/status

## Current functionality

- React + Vite command-center UI with chat and task-planning views.
- FastAPI backend connected to the local Ollama chat API.
- Conversation history persisted locally in SQLite and isolated by conversation ID.
- Structured task planner using Ollama JSON-schema output and Pydantic validation.
- Optional Microsoft Edge Neural TTS for Egyptian Arabic and English; generated speech sends only the selected reply text to Microsoft's online TTS service when the user presses Listen or enables Auto voice.
- Planner displays goal, assumptions, questions, ordered steps, suggested tools, risk levels, and completion criteria.
- Planning is explicitly plan-only: it does not execute suggested actions.
- Workspace-only text file search and reading.
- SQLite audit log.
- A small read-only terminal diagnostics allowlist. Terminal calls require explicit approval and do not use `shell=True`.

## Safety boundaries

- File APIs are restricted to the project's `workspace/` folder.
- Terminal service only supports fixed, read-only diagnostics.
- The LLM cannot invoke local tools in this version.
- The planner proposes steps only. It cannot run commands, browse, edit files, send messages, or make purchases.
- No file deletion, arbitrary shell execution, administrator commands, automatic message sending, or purchase actions are implemented.
- Treat conversation content, files, and future web content as untrusted data.

## Known environment note

Some Ollama installations may have a client command available while the local inference runtime is incomplete. Check `ollama --version`, `ollama list`, and the `/api/ai/status` endpoint. The project reports model availability separately from API health.

## Tests

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'backend')
.\.venv\Scripts\python.exe -m compileall -q backend\jarvis tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip check
```

## Next development steps

1. Verify or repair the Ollama installation so the local runtime can load models consistently.
2. Add browser research with source tracking and an isolated browser profile.
3. Expand document reading within explicitly approved folders.
4. Add a safer terminal job runner with previews, approvals, cancellation, and audit records.
5. Add voice input/output after the core task lifecycle is stable.
6. Add computer-use integrations only behind explicit permissions and verification.
