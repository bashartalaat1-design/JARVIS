"""The scene document: parts JARVIS can build, save and hand to the viewer.

One scene is a flat list of parts. A part is one primitive with a transform, a
colour, a material and an optional label. The viewer and the GLB exporter both
read this same document, so what he sees is what he exports.

Unit convention, shared with the frontend (``frontend/src/models3d/types.ts``):

* box      1 x 1 x 1, centred
* sphere   radius 0.5
* cylinder radius 0.5, height 1, along +Y
* cone     base radius 0.5, height 1, apex at +Y
* torus    ring radius 0.5, tube radius 0.2, lying in XZ
* polygon  points in XY, extruded 1 unit along Z

``scale`` multiplies those units, so a sphere with scale 2 has radius 1.
"""

from __future__ import annotations

import hashlib
import math
import random
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

Primitive = Literal["box", "sphere", "cylinder", "cone", "torus", "polygon"]
Material = Literal["matte", "metal", "glass", "emissive"]

# Density in g/cm3 and the collision feel of each material. The frontend reads
# the same numbers from ``types.ts`` when it builds rigid bodies, so mass,
# restitution and friction follow the material he picks.
MATERIALS: dict[str, dict[str, float]] = {
    "matte": {"density": 1.1, "restitution": 0.25, "friction": 0.75, "metalness": 0.05, "roughness": 0.85},
    "metal": {"density": 7.8, "restitution": 0.45, "friction": 0.4, "metalness": 0.9, "roughness": 0.25},
    "glass": {"density": 2.5, "restitution": 0.6, "friction": 0.2, "metalness": 0.0, "roughness": 0.08},
    "emissive": {"density": 0.6, "restitution": 0.3, "friction": 0.5, "metalness": 0.0, "roughness": 0.4},
}

PALETTE = ["#7cc4ff", "#ff8a3d", "#8ef0a8", "#ffd166", "#c792ff", "#ff6b8b", "#5ce1e6", "#f4f4f4"]


def _vec3(value: Any, default: tuple[float, float, float]) -> list[float]:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            return [float(value[0]), float(value[1]), float(value[2])]
        except (TypeError, ValueError):
            return list(default)
    return list(default)


def _hex(value: Any, fallback: str = "#7cc4ff") -> str:
    text = str(value or "").strip()
    if len(text) == 7 and text.startswith("#"):
        try:
            int(text[1:], 16)
            return text.lower()
        except ValueError:
            return fallback
    if len(text) == 4 and text.startswith("#"):
        try:
            int(text[1:] * 2, 16)
        except ValueError:
            return fallback
        return ("#" + "".join(ch * 2 for ch in text[1:])).lower()
    return fallback


class Part(BaseModel):
    """One primitive in the scene."""

    id: str
    label: str = ""
    primitive: Primitive = "box"
    position: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    rotation: list[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])  # degrees, XYZ
    scale: list[float] = Field(default_factory=lambda: [1.0, 1.0, 1.0])
    color: str = "#7cc4ff"
    material: Material = "matte"
    visible: bool = True
    points: list[list[float]] | None = None  # polygon only, in XY
    shell: bool = False
    tube: float = 0.2  # torus only: ring thickness as a fraction of the radius  # outer skin: the cutaway preset slices this

    @field_validator("position", "rotation", mode="before")
    @classmethod
    def _clean_vec(cls, value: Any) -> list[float]:
        return _vec3(value, (0.0, 0.0, 0.0))

    @field_validator("scale", mode="before")
    @classmethod
    def _clean_scale(cls, value: Any) -> list[float]:
        vec = _vec3(value, (1.0, 1.0, 1.0))
        return [v if abs(v) > 1e-4 else 1.0 for v in vec]

    @field_validator("color", mode="before")
    @classmethod
    def _clean_color(cls, value: Any) -> str:
        return _hex(value)

    @field_validator("points", mode="before")
    @classmethod
    def _clean_points(cls, value: Any) -> Any:
        if value is None:
            return None
        out: list[list[float]] = []
        if isinstance(value, (list, tuple)):
            for item in value[:24]:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    try:
                        out.append([float(item[0]), float(item[1])])
                    except (TypeError, ValueError):
                        continue
        return out if len(out) >= 3 else None


class Scene(BaseModel):
    """A whole model: what JARVIS built, and what the viewer edits."""

    version: int = 1
    name: str = "scene"
    title: str = "موديل"
    kind: str = "custom"
    generated_by: str = "deterministic"
    notes: str = ""
    created_at: str = ""
    parts: list[Part] = Field(default_factory=list)

    @field_validator("parts", mode="before")
    @classmethod
    def _cap_parts(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            return list(value)[:400]
        return []


def _part(pid: str, label: str, primitive: Primitive, position, scale, color, material="matte", rotation=None, **extra) -> dict[str, Any]:
    return {
        "id": pid,
        "label": label,
        "primitive": primitive,
        "position": list(position),
        "rotation": list(rotation or (0.0, 0.0, 0.0)),
        "scale": list(scale),
        "color": color,
        "material": material,
        **extra,
    }


def _slug(text: str) -> str:
    keep = [ch.lower() if ch.isalnum() and ch.isascii() else "-" for ch in str(text or "")]
    slug = "".join(keep).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:48]


def new_scene(title: str, kind: str, parts: list[dict[str, Any]], *, generated_by: str, notes: str = "", name: str = "") -> dict[str, Any]:
    """Finish a scene document: ids, colours and the timestamp in one place."""
    cleaned: list[dict[str, Any]] = []
    for index, raw in enumerate(parts):
        item = dict(raw)
        item.setdefault("id", f"part-{index + 1}")
        item.setdefault("color", PALETTE[index % len(PALETTE)])
        cleaned.append(item)
    scene = Scene(
        name=_slug(name or kind) or f"scene-{int(datetime.now().timestamp())}",
        title=title,
        kind=kind,
        generated_by=generated_by,
        notes=notes,
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        parts=cleaned,
    )
    return scene.model_dump()


# --------------------------------------------------------------------------- builders
# Deterministic scenes, so a dead or slow model never dead-ends the feature. Each
# one is a real arrangement of primitives, not a placeholder box.


def _atom() -> dict[str, Any]:
    parts = [
        _part("nucleus", "النواة", "sphere", (0, 0, 0), (1.7, 1.7, 1.7), "#ff8a3d", "emissive"),
        _part("proton", "بروتون", "sphere", (0.42, 0.2, 0.1), (0.7, 0.7, 0.7), "#ff5c5c", "emissive"),
        _part("neutron", "نيوترون", "sphere", (-0.4, -0.2, -0.2), (0.7, 0.7, 0.7), "#9aa4b2", "matte"),
    ]
    for shell, (radius, count, tilt) in enumerate(((2.6, 2, 0.0), (3.7, 4, 62.0), (4.8, 3, 118.0))):
        parts.append(
            _part(
                f"shell-{shell + 1}",
                f"مدار {shell + 1}",
                "torus",
                (0, 0, 0),
                (radius * 2, radius * 2, radius * 2),
                "#93a9c6",
                "metal",
                rotation=(tilt, 0.0, tilt * 0.4),
                tube=0.035,
            )
        )
        for index in range(count):
            angle = (2 * math.pi * index) / count + shell * 0.7
            x = math.cos(angle) * radius
            z = math.sin(angle) * radius
            y = math.sin(angle * 1.3) * radius * 0.18
            parts.append(
                _part(
                    f"electron-{shell + 1}-{index + 1}",
                    "إلكترون",
                    "sphere",
                    (round(x, 3), round(y, 3), round(z, 3)),
                    (0.55, 0.55, 0.55),
                    "#5ce1e6",
                    "emissive",
                )
            )
    return new_scene("ذرة", "atom", parts, generated_by="deterministic", notes="نواة وإلكترونات على مدارات")


def _molecule(kind: str) -> dict[str, Any]:
    """A few school molecules, geometry first, then the bonds as cylinders."""
    bond = "#c9d4e2"

    def stick(pid: str, start, end, radius=0.16):
        sx, sy, sz = start
        ex, ey, ez = end
        dx, dy, dz = ex - sx, ey - sy, ez - sz
        length = math.sqrt(dx * dx + dy * dy + dz * dz) or 0.001
        mid = ((sx + ex) / 2, (sy + ey) / 2, (sz + ez) / 2)
        # A unit cylinder runs along +Y, so the rotation that takes +Y to the bond
        # direction is a rotation about Z by -atan2(dz, dx) after a tilt about X.
        tilt_x = math.degrees(math.acos(max(-1.0, min(1.0, dy / length))))
        tilt_z = -math.degrees(math.atan2(dz, dx))
        return _part(pid, "", "cylinder", mid, (radius * 2, length, radius * 2), bond, "matte", rotation=(tilt_x, 0.0, tilt_z))

    if kind == "methane":
        parts = [_part("c", "كربون", "sphere", (0, 0, 0), (1.5, 1.5, 1.5), "#4b5563", "matte")]
        spots = [(1.25, 1.25, 1.25), (-1.25, -1.25, 1.25), (-1.25, 1.25, -1.25), (1.25, -1.25, -1.25)]
        for index, spot in enumerate(spots):
            parts.append(stick(f"bond-{index + 1}", (0, 0, 0), spot))
            parts.append(_part(f"h-{index + 1}", "هيدروجين", "sphere", spot, (0.85, 0.85, 0.85), "#f4f4f4", "matte"))
        return new_scene("جزيء الميثان CH4", "molecule", parts, generated_by="deterministic", notes="رباعي السطوح")

    if kind == "co2":
        parts = [_part("c", "كربون", "sphere", (0, 0, 0), (1.4, 1.4, 1.4), "#4b5563", "matte")]
        for index, x in enumerate((2.0, -2.0)):
            parts.append(stick(f"bond-{index + 1}", (0, 0, 0), (x, 0, 0), radius=0.22))
            parts.append(_part(f"o-{index + 1}", "أكسجين", "sphere", (x, 0, 0), (1.15, 1.15, 1.15), "#ff5c5c", "matte"))
        return new_scene("جزيء ثاني أكسيد الكربون CO2", "molecule", parts, generated_by="deterministic", notes="خطي")

    if kind == "ammonia":
        parts = [_part("n", "نيتروجين", "sphere", (0, 0, 0), (1.4, 1.4, 1.4), "#6c8cff", "matte")]
        spots = [(1.2, -0.55, 0), (-0.6, -0.55, 1.04), (-0.6, -0.55, -1.04)]
        for index, spot in enumerate(spots):
            parts.append(stick(f"bond-{index + 1}", (0, 0, 0), spot))
            parts.append(_part(f"h-{index + 1}", "هيدروجين", "sphere", spot, (0.8, 0.8, 0.8), "#f4f4f4", "matte"))
        return new_scene("جزيء الأمونيا NH3", "molecule", parts, generated_by="deterministic", notes="هرمي ثلاثي")

    # water is the default
    parts = [_part("o", "أكسجين", "sphere", (0, 0, 0), (1.6, 1.6, 1.6), "#ff5c5c", "matte")]
    for index, spot in enumerate(((1.35, 0.85, 0), (-1.35, 0.85, 0))):
        parts.append(stick(f"bond-{index + 1}", (0, 0, 0), spot))
        parts.append(_part(f"h-{index + 1}", "هيدروجين", "sphere", spot, (0.9, 0.9, 0.9), "#f4f4f4", "matte"))
    return new_scene("جزيء الماء H2O", "molecule", parts, generated_by="deterministic", notes="منحني 104.5°")


def _crystal() -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    step = 1.6
    span = 2
    for ix in range(-span, span + 1):
        for iy in range(-span, span + 1):
            for iz in range(-span, span + 1):
                positive = (ix + iy + iz) % 2 == 0
                parts.append(
                    _part(
                        f"ion-{ix + span}-{iy + span}-{iz + span}",
                        "أيون صوديوم" if positive else "أيون كلور",
                        "sphere",
                        (ix * step, iy * step, iz * step),
                        (0.9, 0.9, 0.9),
                        "#c792ff" if positive else "#5ce1e6",
                        "matte",
                    )
                )
    return new_scene("شبكة بلورية", "crystal", parts, generated_by="deterministic", notes="شبكة أيونية مكعبة 5×5×5")


def _cell() -> dict[str, Any]:
    parts = [
        _part("membrane", "الغشاء", "sphere", (0, 0, 0), (6.2, 6.2, 6.2), "#8ef0a8", "glass", shell=True),
        _part("nucleus", "النواة", "sphere", (0.5, 0.4, 0.3), (2.1, 2.1, 2.1), "#c792ff", "matte"),
        _part("nucleolus", "النوية", "sphere", (0.8, 0.7, 0.6), (0.9, 0.9, 0.9), "#7a4fd6", "matte"),
    ]
    for index, spot in enumerate(((2.3, 1.2, 0.4), (-2.1, -1.5, 1.1), (0.4, -2.4, -1.6))):
        parts.append(_part(f"mito-{index + 1}", "ميتوكوندريا", "cylinder", spot, (1.0, 2.2, 1.0), "#ff8a3d", "matte", rotation=(28.0, index * 55.0, 18.0)))
    for index in range(6):
        angle = index * 1.05
        parts.append(
            _part(
                f"ribosome-{index + 1}",
                "ريبوسوم",
                "sphere",
                (round(math.cos(angle) * 2.1, 2), round(math.sin(angle * 1.7) * 1.2, 2), round(math.sin(angle) * 2.1, 2)),
                (0.34, 0.34, 0.34),
                "#ffd166",
                "matte",
            )
        )
    return new_scene("خلية", "cell", parts, generated_by="deterministic", notes="غشاء شفاف يقبل القطع النصفي")


def _solar() -> dict[str, Any]:
    parts = [_part("sun", "الشمس", "sphere", (0, 0, 0), (2.6, 2.6, 2.6), "#ffd166", "emissive")]
    planets = [
        ("عطارد", 4.2, 0.32, "#b8b8b8"),
        ("الزهرة", 5.8, 0.5, "#e8b06a"),
        ("الأرض", 7.4, 0.55, "#5ce1e6"),
        ("المريخ", 9.0, 0.4, "#ff6b5c"),
        ("المشتري", 11.2, 1.1, "#e0b48a"),
        ("زحل", 13.6, 0.95, "#f0dca8"),
    ]
    for index, (label, radius, size, color) in enumerate(planets):
        parts.append(_part(f"orbit-{index + 1}", "", "torus", (0, 0, 0), (radius * 2, radius * 2, radius * 2), "#2c3a4d", "matte", rotation=(90.0, 0.0, 0.0), tube=0.012))
        angle = index * 1.15
        parts.append(
            _part(
                f"planet-{index + 1}",
                label,
                "sphere",
                (round(math.cos(angle) * radius, 2), 0.0, round(math.sin(angle) * radius, 2)),
                (size * 2, size * 2, size * 2),
                color,
                "matte",
            )
        )
    parts.append(_part("saturn-ring", "حلقة زحل", "torus", (round(math.cos(5.75) * 13.6, 2), 0.0, round(math.sin(5.75) * 13.6, 2)), (4.4, 4.4, 4.4), "#f0dca8", "matte", rotation=(90.0, 0.0, 0.0), tube=0.05))
    return new_scene("المجموعة الشمسية", "solar", parts, generated_by="deterministic", notes="مدارات مسطحة حول الشمس")


def _engine() -> dict[str, Any]:
    parts = [
        _part("gear", "ترس", "cylinder", (0, 0, 0), (3.4, 0.8, 3.4), "#9aa4b2", "metal", rotation=(90.0, 0.0, 0.0)),
        _part("hub", "المحور", "cylinder", (0, 0, 0), (1.1, 1.4, 1.1), "#93a9c6", "metal", rotation=(90.0, 0.0, 0.0)),
        _part("cylinder", "الأسطوانة", "cylinder", (0, 2.6, 0), (1.9, 3.0, 1.9), "#6b7a8f", "metal"),
        _part("piston", "المكبس", "cylinder", (0, 3.5, 0), (1.5, 1.1, 1.5), "#ffd166", "metal"),
        _part("rod", "الذراع", "cylinder", (0, 1.5, 0), (0.5, 2.4, 0.5), "#c9d4e2", "metal", rotation=(18.0, 0.0, 0.0)),
        _part("crank", "العمود المرفقي", "box", (0, 0.4, 0), (1.2, 0.6, 1.2), "#ff8a3d", "metal"),
    ]
    for index in range(10):
        angle = index * (360 / 10)
        rad = math.radians(angle)
        parts.append(
            _part(
                f"tooth-{index + 1}",
                "",
                "box",
                (round(math.cos(rad) * 1.85, 2), 0.0, round(math.sin(rad) * 1.85, 2)),
                (0.55, 0.75, 0.9),
                "#b6c1d1",
                "metal",
                rotation=(0.0, -angle, 0.0),
            )
        )
    return new_scene("قطعة محرك", "engine", parts, generated_by="deterministic", notes="ترس ومكبس وأسطوانة")


def _abstract(prompt: str) -> dict[str, Any]:
    """No model and no known shape: a symmetric sculpture seeded by his words.

    Deterministic for the same sentence, so asking twice gives the same model, and
    it is always editable like any other scene.
    """
    seed = int(hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    parts = [_part("core", "القلب", "sphere", (0, 0.4, 0), (2.0, 2.0, 2.0), PALETTE[seed % len(PALETTE)], "metal")]
    arms = 5 + seed % 4
    for index in range(arms):
        angle = (2 * math.pi * index) / arms
        radius = 1.4 + rng.random() * 1.6
        height = 0.2 + rng.random() * 1.8
        primitive = rng.choice(["box", "cylinder", "cone", "torus"])
        parts.append(
            _part(
                f"arm-{index + 1}",
                "",
                primitive,
                (round(math.cos(angle) * radius, 2), round(height, 2), round(math.sin(angle) * radius, 2)),
                (round(0.4 + rng.random() * 0.9, 2), round(0.6 + rng.random() * 1.6, 2), round(0.4 + rng.random() * 0.9, 2)),
                PALETTE[(seed + index * 3) % len(PALETTE)],
                rng.choice(["matte", "metal", "glass"]),
                rotation=(round(rng.random() * 90, 1), round(angle * 57.3, 1), round(rng.random() * 90, 1)),
            )
        )
    parts.append(_part("base", "القاعدة", "cylinder", (0, -1.6, 0), (3.2, 0.4, 3.2), "#2c3a4d", "matte"))
    return new_scene("شكل من كلامك", "abstract", parts, generated_by="deterministic", notes="شكل مبدئي مبني من كلماتك، عدّل فيه براحتك")


KINDS: dict[str, tuple[tuple[str, ...], Any]] = {
    "atom": (("ذره", "ذرة", "atom", "نواه", "نواة", "الكترون", "electron", "proton"), _atom),
    "water": (("ماء", "الماء", "water", "h2o"), lambda: _molecule("water")),
    "methane": (("ميثان", "methane", "ch4"), lambda: _molecule("methane")),
    "co2": (("ثاني اكسيد الكربون", "co2", "carbon dioxide"), lambda: _molecule("co2")),
    "ammonia": (("امونيا", "نشادر", "ammonia", "nh3"), lambda: _molecule("ammonia")),
    "molecule": (("جزيء", "جزيي", "molecule", "molecular"), lambda: _molecule("water")),
    "crystal": (("بلوره", "بلورة", "شبكه", "شبكة", "crystal", "lattice", "ملح", "nacl"), _crystal),
    "cell": (("خليه", "خلية", "cell", "mitochondria", "ميتوكوندريا"), _cell),
    "solar": (("شمس", "المجموعه", "المجموعة", "solar", "planet", "كوكب", "كواكب"), _solar),
    "engine": (("محرك", "ترس", "engine", "gear", "piston", "مكبس"), _engine),
}


def _normalise_arabic(text: str) -> str:
    out = str(text or "").lower()
    for source, target in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه"), ("ؤ", "و"), ("ئ", "ي")):
        out = out.replace(source, target)
    return out


def detect_kind(prompt: str) -> str:
    text = _normalise_arabic(prompt)
    for kind, (words, _builder) in KINDS.items():
        if any(word in text for word in words):
            return kind
    return "abstract"


def build_deterministic(prompt: str) -> dict[str, Any]:
    """The scene the code writes by itself, chosen from his sentence."""
    kind = detect_kind(prompt)
    if kind == "abstract":
        return _abstract(prompt)
    return KINDS[kind][1]()


# --------------------------------------------------------------------------- the model path

SCENE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "kind": {"type": "string"},
        "notes": {"type": "string"},
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "primitive": {"type": "string", "enum": ["box", "sphere", "cylinder", "cone", "torus", "polygon"]},
                    "position": {"type": "array", "items": {"type": "number"}},
                    "rotation": {"type": "array", "items": {"type": "number"}},
                    "scale": {"type": "array", "items": {"type": "number"}},
                    "color": {"type": "string"},
                    "material": {"type": "string", "enum": ["matte", "metal", "glass", "emissive"]},
                    "label_ar": {"type": "string"},
                },
                "required": ["primitive"],
            },
        },
    },
    "required": ["title", "parts"],
}

SCENE_PROMPT = (
    "You turn a sentence into a 3D scene made of primitives. Answer with JSON only.\n"
    "Every part needs: primitive (box, sphere, cylinder, cone, torus or polygon), position [x,y,z], "
    "rotation [x,y,z] in degrees, scale [x,y,z] in centimetres, color as #rrggbb, material "
    "(matte, metal, glass or emissive), and a short Arabic label.\n"
    "Keep the model between 4 and 40 parts, centred on the origin, nothing bigger than 40 cm across. "
    "Build the shape the sentence asks for, arranged the way it really looks, not a pile of boxes.\n"
    "title is one short Arabic name for the model. kind is one word in English."
)


def scene_from_model(llm: Any, prompt: str) -> dict[str, Any]:
    """Ask the model for a scene. Raises on anything unusable; the caller falls back."""
    messages = [
        {"role": "system", "content": SCENE_PROMPT},
        {"role": "user", "content": str(prompt or "").strip()[:600]},
    ]
    data = llm.structured_chat(messages, SCENE_SCHEMA, {"num_predict": 1400, "temperature": 0.3})
    parts = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(parts, list) or len(parts) < 2:
        raise ValueError("the model returned no usable parts")
    cleaned: list[dict[str, Any]] = []
    for index, raw in enumerate(parts[:120]):
        if not isinstance(raw, dict):
            continue
        primitive = str(raw.get("primitive") or "box").lower().strip()
        if primitive not in {"box", "sphere", "cylinder", "cone", "torus", "polygon"}:
            primitive = "box"
        cleaned.append(
            {
                "id": str(raw.get("id") or f"part-{index + 1}")[:40],
                "label": str(raw.get("label_ar") or raw.get("label") or "")[:40],
                "primitive": primitive,
                "position": _vec3(raw.get("position"), (0.0, 0.0, 0.0)),
                "rotation": _vec3(raw.get("rotation"), (0.0, 0.0, 0.0)),
                "scale": _vec3(raw.get("scale"), (1.0, 1.0, 1.0)),
                "color": _hex(raw.get("color")),
                "material": str(raw.get("material") or "matte").lower() if str(raw.get("material") or "").lower() in MATERIALS else "matte",
            }
        )
    if len(cleaned) < 2:
        raise ValueError("the model returned no usable parts")
    title = str(data.get("title") or "موديل")[:60]
    return new_scene(title, str(data.get("kind") or "custom")[:24], cleaned, generated_by="model", notes=str(data.get("notes") or "")[:200])
