"""The 3D studio endpoints: scenes, molecules and reactions.

One router for the whole studio, so the frontend has one base path and the chat
tool and the panel go through the same service object.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from jarvis.core.config import settings
from jarvis.intelligence.providers import build_provider
from jarvis.models3d import chemistry, reactions
from jarvis.models3d.service import Model3DService

router = APIRouter(prefix="/api/models3d", tags=["3d studio"])

# One service for the process: the chat tool and the panel write to the same files.
def _provider():
    """The model that turns a sentence into a scene.

    Optional on purpose: the deterministic builder in ``service.py`` makes a
    usable scene without it, so a machine with no provider keys still opens the
    studio instead of failing to start the app.
    """
    try:
        return build_provider(settings)
    except Exception:  # noqa: BLE001 - no keys, no model, still a working studio
        return None


service = Model3DService(settings.data_dir / "models", llm=_provider())


class CreateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=600)
    use_model: bool = True


class SaveRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    scene: dict[str, Any]
    as_new: bool = False


class MoleculeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200)


class ReactionRequest(BaseModel):
    reactants: str = Field(min_length=1, max_length=300)


@router.post("/create")
def create_scene(payload: CreateRequest) -> dict[str, Any]:
    try:
        return service.create_from_text(payload.prompt, use_model=payload.use_model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/scenes")
def list_scenes() -> dict[str, Any]:
    return {"scenes": service.list_scenes(), "root": str(service.root)}


@router.get("/scenes/{name}")
def load_scene(name: str) -> dict[str, Any]:
    scene = service.load(name)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")
    return {"scene": scene}


@router.post("/scenes")
def save_scene(payload: SaveRequest) -> dict[str, Any]:
    try:
        if payload.as_new:
            return service.save_as(payload.scene, payload.name)
        return service.save(payload.name, payload.scene)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/scenes/{name}/export")
def export_scene(name: str) -> dict[str, Any]:
    result = service.export_glb(name)
    if result.get("status") == "missing":
        raise HTTPException(status_code=404, detail="scene not found")
    return result


@router.get("/scenes/{name}/glb")
def download_glb(name: str) -> FileResponse:
    path = service.root / f"{service._safe_name(name)}.glb"
    if not path.exists():
        exported = service.export_glb(name)
        if exported.get("status") == "missing":
            raise HTTPException(status_code=404, detail="scene not found")
    return FileResponse(path, media_type="model/gltf-binary", filename=path.name)


@router.get("/molecules")
def molecule_library() -> dict[str, Any]:
    return {"molecules": chemistry.library()}


@router.post("/molecules/resolve")
def resolve_molecule(payload: MoleculeRequest) -> dict[str, Any]:
    found = chemistry.find_molecule(payload.text)
    if found is None:
        return {"status": "not_found", "message": "مش لاقي الجزيء ده في المكتبة. اكتب صيغة زي H2O أو SMILES."}
    return {"status": "found", "molecule": found}


@router.post("/reactions")
def solve_reaction(payload: ReactionRequest) -> dict[str, Any]:
    return reactions.solve_or_decompose(payload.reactants)
