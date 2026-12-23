"""HTTP surface for the name search over the approved folders.

Mounted in ``main.py``. It builds the file service from the same registry file the
other file routes use, so the folders he approved are the ones searched here, and
the answer is names and metadata only: nothing is opened or read.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from jarvis.core.config import settings
from jarvis.filesystem.intelligence import MAX_FIND_RESULTS, FileIntelligenceError, FileIntelligenceService

router = APIRouter()

file_intelligence = FileIntelligenceService(settings.workspace_dir, settings.data_dir / "file_roots.json")


@router.get("/api/files/find")
def files_find(q: str = Query(min_length=2, max_length=120), limit: int = MAX_FIND_RESULTS) -> dict[str, Any]:
    try:
        bounded = max(1, min(int(limit), MAX_FIND_RESULTS))
    except (TypeError, ValueError):
        bounded = MAX_FIND_RESULTS
    try:
        return file_intelligence.find_by_name(q, limit=bounded)
    except FileIntelligenceError as exc:
        raise HTTPException(status_code=403, detail=str(exc)[:200]) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)[:200]) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)[:200]) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)[:200]) from exc
