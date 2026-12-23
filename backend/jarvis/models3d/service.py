"""Where a 3D model lives on disk, and the one place it is created.

``data/models/<name>.json`` is the scene, and ``data/models/<name>.glb`` is the
same scene as a file he can open in Blender, Windows 3D Viewer or anything else.
Both are written together, so a model is never a JSON without its export.

A scene JARVIS built and a scene he built by hand are the same document: saving
over a generated scene keeps its name, and the viewer treats every part the same.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from jarvis.models3d.glb import build_glb
from jarvis.models3d.scene import Scene, build_deterministic, scene_from_model

MAX_SCENE_BYTES = 2_000_000


class Model3DService:
    def __init__(self, root: Path, llm: Any = None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.llm = llm

    # ------------------------------------------------------------------ paths
    def _safe_name(self, name: str) -> str:
        text = re.sub(r"[^a-zA-Z0-9_\-\u0600-\u06FF]+", "-", str(name or "").strip())
        text = text.strip("-")[:60]
        return text or f"model-{int(time.time())}"

    def path_for(self, name: str) -> Path:
        return self.root / f"{self._safe_name(name)}.json"

    def _unique(self, name: str) -> str:
        base = self._safe_name(name)
        candidate = base
        index = 2
        while (self.root / f"{candidate}.json").exists():
            candidate = f"{base}-{index}"
            index += 1
        return candidate

    # ---------------------------------------------------------------- writing
    def _write(self, scene: dict[str, Any], name: str, *, overwrite: bool) -> dict[str, Any]:
        clean = Scene(**{**scene, "name": name}).model_dump()
        payload = json.dumps(clean, ensure_ascii=False, indent=2).encode("utf-8")
        if len(payload) > MAX_SCENE_BYTES:
            raise ValueError("the scene is too large to save")
        json_path = self.root / f"{name}.json"
        glb_path = self.root / f"{name}.glb"
        json_path.write_bytes(payload)
        glb = build_glb(clean)
        glb_path.write_bytes(glb)
        return {
            "name": name,
            "path": str(json_path),
            "glb_path": str(glb_path),
            "glb_bytes": len(glb),
            "part_count": len(clean["parts"]),
        }

    def create_from_text(self, prompt: str, *, use_model: bool = True) -> dict[str, Any]:
        """His sentence in, a saved and exportable scene out."""
        text = str(prompt or "").strip()
        if not text:
            return {"status": "empty", "message": "اكتب عايز موديل لإيه."}
        scene: dict[str, Any] | None = None
        source = "deterministic"
        note = ""
        if use_model and self.llm is not None:
            try:
                scene = scene_from_model(self.llm, text)
                source = "model"
            except Exception as exc:  # noqa: BLE001 - any model failure falls back
                note = f"الموديل ما ساعدش ({type(exc).__name__})، فبنيت الشكل بالكود."
                scene = None
        if scene is None:
            scene = build_deterministic(text)
        name = self._unique(scene.get("name") or "model")
        saved = self._write(scene, name, overwrite=False)
        return {
            "status": "created",
            "generated_by": scene.get("generated_by", source),
            "kind": scene.get("kind", "custom"),
            "title": scene.get("title", ""),
            "note": note or scene.get("notes", ""),
            "scene": {**scene, "name": name},
            **saved,
        }

    def save(self, name: str, scene: dict[str, Any]) -> dict[str, Any]:
        target = self._safe_name(name)
        saved = self._write(scene, target, overwrite=True)
        return {"status": "saved", **saved}

    def save_as(self, scene: dict[str, Any], name: str) -> dict[str, Any]:
        target = self._unique(name)
        saved = self._write(scene, target, overwrite=False)
        return {"status": "saved", **saved}

    def export_glb(self, name: str) -> dict[str, Any]:
        scene = self.load(name)
        if scene is None:
            return {"status": "missing", "message": "مفيش موديل بالاسم ده."}
        glb = build_glb(scene)
        path = self.root / f"{self._safe_name(name)}.glb"
        path.write_bytes(glb)
        return {"status": "exported", "name": self._safe_name(name), "path": str(path), "bytes": len(glb)}

    # ---------------------------------------------------------------- reading
    def load(self, name: str) -> dict[str, Any] | None:
        path = self.path_for(name)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def list_scenes(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for path in sorted(self.root.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[:60]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            rows.append(
                {
                    "name": data.get("name") or path.stem,
                    "title": data.get("title", ""),
                    "kind": data.get("kind", "custom"),
                    "parts": len(data.get("parts") or []),
                    "generated_by": data.get("generated_by", ""),
                    "updated_at": int(path.stat().st_mtime),
                    "glb": (self.root / f"{path.stem}.glb").exists(),
                }
            )
        return rows

    def describe(self, result: dict[str, Any], arabic: bool = True) -> str:
        """The one sentence JARVIS says after building a model, written by code."""
        if result.get("status") != "created":
            return result.get("message") or ("ما قدرتش أعمل الموديل." if arabic else "I could not build the model.")
        parts = int(result.get("part_count") or 0)
        title = result.get("title") or result.get("name")
        note = result.get("note") or ""
        if arabic:
            line = f"عملت موديل «{title}» فيه {parts} جزء، وحفظته في {result.get('path')} ومعه ملف glb."
            if note:
                line += f" {note}"
            line += " افتح تبويب 3D وهتلاقيه جاهز تعدّل فيه."
            return line
        line = f'Built "{title}" with {parts} parts, saved to {result.get("path")} with a .glb next to it.'
        if note:
            line += f" {note}"
        return line + " Open the 3D tab and it is there to edit."
