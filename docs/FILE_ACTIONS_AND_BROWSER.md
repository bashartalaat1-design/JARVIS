# File actions and browser search (JARVIS 0.9.1)

خلاصة بالعربي: جارفيس بقى يقدر يشتغل على أي ملف في الجهاز باسم المسار الكامل — ينقل، ينسخ، يغيّر
اسم، يعمل فولدر، ينزّل من لينك، يكتب في ملف، ويمسح. المسح بيروح سلة المحذوفات مش حذف نهائي، وأي
تعديل على ملف موجود بياخد نسخة احتياطية الأول، وكل عملية ليها سجل وإمكانية تراجع. الحاجات العادية
(نسخ، فولدر جديد، تنزيل، إضافة نص) بتتنفذ على طول؛ اللي بيمسح أو بيستبدل ملف موجود بيطلب تأكيد
باسم المسار بالظبط. وكمان يفتح كروم على بحث أو لينك، ويقرا الصفحة ويرجّع النتايج باللينكات.

## New modules

| File | What it does |
| --- | --- |
| `backend/jarvis/filesystem/actions.py` | `FileActionService`: copy, move, rename, create folder, download, append/replace text, delete to Recycle Bin, backups, undo. |
| `backend/jarvis/filesystem/undo_log.py` | `UndoLog`: SQLite record of every action and what reverses it. |
| `backend/jarvis/browser/service.py` | `BrowserService`: open Chrome at a URL or a search page, read the page through the existing web pipeline, resolve short chat commands. |
| `backend/jarvis/api/desktop_actions_api.py` | FastAPI router with every endpoint below. |
| `tests/test_file_actions.py`, `tests/test_browser_actions.py`, `tests/test_desktop_actions_api.py` | The tests listed at the end. |

`main.py` gets exactly two added lines:

```python
from jarvis.api.desktop_actions_api import router as desktop_actions_router
app.include_router(desktop_actions_router)
```

If another archive replaces `main.py`, re-add those two lines; `tests/test_desktop_actions_api.py`
fails loudly when they are missing.

## File action endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/files/actions/operations` | The operation catalogue and which ones need confirmation. |
| `GET` | `/api/files/actions/history?limit=50` | The undo log, newest first. |
| `POST` | `/api/files/actions/run` | Run an operation that does not remove or overwrite existing data. |
| `POST` | `/api/files/actions/preview` | Preview a destructive operation; returns a single-use token. |
| `POST` | `/api/files/actions/execute` | Execute that preview after `confirmed: true`. |
| `POST` | `/api/files/actions/cancel` | Drop a preview. |
| `POST` | `/api/files/actions/undo/{entry_id}` | Reverse one logged action. |

Request body for `run` / `preview`:

```json
{"operation": "copy", "params": {"source": "D:\\a\\report.pdf", "destination": "D:\\backup\\report.pdf"}}
```

Operations and their `params`:

| Operation | Params | Confirmation |
| --- | --- | --- |
| `copy` | `source`, `destination` | only when the destination already exists |
| `move` | `source`, `destination` | always |
| `rename` | `path`, `new_name` | always |
| `create_folder` | `path` | never |
| `download` | `url`, `folder`, `filename?`, `overwrite?` | only with `overwrite: true` on an existing file |
| `write_text` | `path`, `content`, `mode` (`append` or `replace`) | `replace` on an existing file |
| `delete` | `path` | always |

The preview response names the exact paths, so the confirmation the user sees is the real target:

```json
{
  "preview_id": "...",
  "operation": "delete",
  "summary": "Delete \"D:\\Projects\\old\\draft.docx\"",
  "paths": ["D:\\Projects\\old\\draft.docx"],
  "warning": "The item goes to the Windows Recycle Bin, and a backup copy is kept ...",
  "requires_confirmation": true,
  "expires_in_seconds": 90
}
```

Every executed action returns an `entry_id` and `undoable`. `POST /api/files/actions/undo/{entry_id}`
reverses it: a copy is removed, a move comes back, a rename returns to the old name, an append is
truncated back, a replace or an overwrite is restored from its backup, and a delete is restored from
its backup copy.

## Safety model

- Paths are absolute and chosen by the user. Relative paths are refused.
- Never written to: `Windows`, `Program Files`, `Program Files (x86)`, `ProgramData`, any `AppData`,
  `System Volume Information`, `$Recycle.Bin`, `.ssh`, `.aws`, `.gnupg`, `.azure`, `.kube`, browser
  profile folders, and JARVIS's own backup folder and undo database.
- Symbolic links and junctions are never modified, so a link cannot walk around that list.
- Delete goes through `SHFileOperationW` with `FOF_ALLOWUNDO`, which is the Recycle Bin, never a hard
  unlink. A copy is kept first so undo can restore it; when the item is too large to copy the entry
  says so and points at the Recycle Bin.
- Modifying or overwriting an existing file writes a timestamped backup into `data/file_backups/`
  first. The folder is bounded (300 MB, 200 items); pruned backups mark their entries as not undoable.
- Downloads are capped at 100 MB, HTTP/HTTPS only, redirects limited to three, written to a `.part`
  file and renamed when complete, and never overwrite an existing name unless asked.
- Reading is unchanged: `jarvis.filesystem.intelligence` still only reads approved roots.

## Browser endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/browser/status` | Whether Chrome was found and where. |
| `POST` | `/api/browser/open` | `{"url": "https://example.com"}` opens it in Chrome. |
| `POST` | `/api/browser/search` | `{"query": "gold price", "limit": 5, "open_page": true}` opens the search page and returns the top results with links. |
| `POST` | `/api/browser/read` | `{"url": "..."}` returns clean page text through the existing read pipeline. |
| `POST` | `/api/browser/command` | `{"text": "دور على أسعار الذهب"}` resolves the intent, searches, opens Chrome, and returns the results. |

Chrome is found through its usual install paths, then the `App Paths` registry key, then `PATH`.
When Chrome is missing the default browser is used and the reply says so.

### Wiring the chat answer

The intent resolver is deterministic, so a 3B model cannot mangle "دور على X". In the `/api/chat`
handler, before calling the model:

```python
from jarvis.browser.service import BrowserService, format_search_reply

browser = BrowserService()

# inside chat(), after `message = payload.message.strip()`
browser_result = browser.run_command(message, limit=5)
if browser_result.get("handled"):
    reply = format_search_reply(browser_result) if browser_result["intent"] == "search" else "فتحت اللينك في كروم."
    memory.add(payload.conversation_id, "user", message)
    memory.add(payload.conversation_id, "assistant", reply)
    return {"reply": reply, "status": "ok", "provider": "browser", "model": llm.model}
```

File actions stay behind the preview token: the model may ask for a preview, but only the user's
`confirmed: true` executes it.

## Tests

```powershell
cd D:\JARVIS
.\.venv\Scripts\python.exe -m compileall -q backend\jarvis tests
$env:PYTHONPATH = (Join-Path $PWD 'backend')
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

What the tests prove:

- Undo reverses copy, move, rename, create folder, append, replace and delete-to-Recycle-Bin.
- The blocklist refuses every protected root, on any host, and the backup/undo store is protected too.
- A backup is written before a replace, and the backup folder stays bounded.
- A download is size-capped, refuses non-HTTP URLs, and does not overwrite an existing name.
- Previews are single-use, expiring, cancellable, and refused without `confirmed`.
- The Arabic and English browser intents resolve, and search still answers when Chrome cannot open.

What is written for Windows and has not run on the machine yet:

- `SHFileOperationW` Recycle Bin deletion (the tests stub it; the real call needs Windows).
- Chrome discovery through the registry and the `chrome.exe` launch.
- Junction detection through `FILE_ATTRIBUTE_REPARSE_POINT`.
