"""Write a scene as a .glb file, with no third-party library.

glTF 2.0 is a JSON document plus one binary buffer, and a .glb is the two packed
into one file. The scene only uses six primitives, so the geometry is generated
here in plain Python: a unit mesh per primitive, and a node per part carrying the
position, rotation (as a quaternion) and scale. That is why the export needs
nothing installed and cannot fail on his machine the way a native CAD dependency
would.

The viewer uses the same unit meshes (``frontend/src/models3d/types.ts``), so the
exported file matches what he is looking at.
"""

from __future__ import annotations

import json
import math
import struct
from typing import Any

SEGMENTS = 24


def _box() -> tuple[list[float], list[float], list[int]]:
    faces = [
        ((0, 0, 1), [(-0.5, -0.5, 0.5), (0.5, -0.5, 0.5), (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5)]),
        ((0, 0, -1), [(0.5, -0.5, -0.5), (-0.5, -0.5, -0.5), (-0.5, 0.5, -0.5), (0.5, 0.5, -0.5)]),
        ((1, 0, 0), [(0.5, -0.5, 0.5), (0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (0.5, 0.5, 0.5)]),
        ((-1, 0, 0), [(-0.5, -0.5, -0.5), (-0.5, -0.5, 0.5), (-0.5, 0.5, 0.5), (-0.5, 0.5, -0.5)]),
        ((0, 1, 0), [(-0.5, 0.5, 0.5), (0.5, 0.5, 0.5), (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5)]),
        ((0, -1, 0), [(-0.5, -0.5, -0.5), (0.5, -0.5, -0.5), (0.5, -0.5, 0.5), (-0.5, -0.5, 0.5)]),
    ]
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    for normal, corners in faces:
        base = len(positions) // 3
        for corner in corners:
            positions.extend(corner)
            normals.extend(normal)
        indices.extend([base, base + 1, base + 2, base, base + 2, base + 3])
    return positions, normals, indices


def _sphere(rings: int = 16, segments: int = SEGMENTS) -> tuple[list[float], list[float], list[int]]:
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    for ring in range(rings + 1):
        v = ring / rings
        phi = v * math.pi
        for seg in range(segments + 1):
            u = seg / segments
            theta = u * 2 * math.pi
            x = math.sin(phi) * math.cos(theta)
            y = math.cos(phi)
            z = math.sin(phi) * math.sin(theta)
            positions.extend([x * 0.5, y * 0.5, z * 0.5])
            normals.extend([x, y, z])
    for ring in range(rings):
        for seg in range(segments):
            a = ring * (segments + 1) + seg
            b = a + segments + 1
            indices.extend([a, b, a + 1, a + 1, b, b + 1])
    return positions, normals, indices


def _cylinder(segments: int = SEGMENTS) -> tuple[list[float], list[float], list[int]]:
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    for seg in range(segments + 1):
        theta = (seg / segments) * 2 * math.pi
        nx, nz = math.cos(theta), math.sin(theta)
        for y, ny in ((0.5, 0.0), (-0.5, 0.0)):
            positions.extend([nx * 0.5, y, nz * 0.5])
            normals.extend([nx, ny, nz])
    for seg in range(segments):
        a = seg * 2
        indices.extend([a, a + 2, a + 1, a + 1, a + 2, a + 3])
    for sign, y in ((1, 0.5), (-1, -0.5)):
        centre = len(positions) // 3
        positions.extend([0.0, y, 0.0])
        normals.extend([0.0, float(sign), 0.0])
        for seg in range(segments + 1):
            theta = (seg / segments) * 2 * math.pi
            positions.extend([math.cos(theta) * 0.5, y, math.sin(theta) * 0.5])
            normals.extend([0.0, float(sign), 0.0])
        for seg in range(segments):
            first = centre + 1 + seg
            if sign > 0:
                indices.extend([centre, first, first + 1])
            else:
                indices.extend([centre, first + 1, first])
    return positions, normals, indices


def _cone(segments: int = SEGMENTS) -> tuple[list[float], list[float], list[int]]:
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    apex = (0.0, 0.5, 0.0)
    slope = 0.5 / 1.0
    for seg in range(segments + 1):
        theta = (seg / segments) * 2 * math.pi
        nx, nz = math.cos(theta), math.sin(theta)
        length = math.sqrt(1 + slope * slope)
        normal = (nx / length, slope / length, nz / length)
        positions.extend([nx * 0.5, -0.5, nz * 0.5])
        normals.extend(normal)
        positions.extend(apex)
        normals.extend(normal)
    for seg in range(segments):
        a = seg * 2
        indices.extend([a, a + 1, a + 2, a + 1, a + 3, a + 2])
    centre = len(positions) // 3
    positions.extend([0.0, -0.5, 0.0])
    normals.extend([0.0, -1.0, 0.0])
    for seg in range(segments + 1):
        theta = (seg / segments) * 2 * math.pi
        positions.extend([math.cos(theta) * 0.5, -0.5, math.sin(theta) * 0.5])
        normals.extend([0.0, -1.0, 0.0])
    for seg in range(segments):
        first = centre + 1 + seg
        indices.extend([centre, first + 1, first])
    return positions, normals, indices


def _torus(ring_segments: int = SEGMENTS, tube_segments: int = 12) -> tuple[list[float], list[float], list[int]]:
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    radius, tube = 0.5, 0.2
    for i in range(ring_segments + 1):
        u = (i / ring_segments) * 2 * math.pi
        for j in range(tube_segments + 1):
            v = (j / tube_segments) * 2 * math.pi
            cx, cz = math.cos(u) * radius, math.sin(u) * radius
            nx = math.cos(u) * math.cos(v)
            ny = math.sin(v)
            nz = math.sin(u) * math.cos(v)
            positions.extend([cx + nx * tube, ny * tube, cz + nz * tube])
            normals.extend([nx, ny, nz])
    for i in range(ring_segments):
        for j in range(tube_segments):
            a = i * (tube_segments + 1) + j
            b = a + tube_segments + 1
            indices.extend([a, b, a + 1, a + 1, b, b + 1])
    return positions, normals, indices


def _polygon(points: list[list[float]]) -> tuple[list[float], list[float], list[int]]:
    """Extrude a 2D polygon along Z, centred and normalised to 1 unit across."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6)
    cx = (max(xs) + min(xs)) / 2
    cy = (max(ys) + min(ys)) / 2
    flat = [((x - cx) / span, (y - cy) / span) for x, y in zip(xs, ys)]
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    count = len(flat)
    for z, normal in ((0.5, (0.0, 0.0, 1.0)), (-0.5, (0.0, 0.0, -1.0))):
        base = len(positions) // 3
        for x, y in flat:
            positions.extend([x, y, z])
            normals.extend(normal)
        for index in range(1, count - 1):
            if normal[2] > 0:
                indices.extend([base, base + index, base + index + 1])
            else:
                indices.extend([base, base + index + 1, base + index])
    for index in range(count):
        x1, y1 = flat[index]
        x2, y2 = flat[(index + 1) % count]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1e-6
        normal = (dy / length, -dx / length, 0.0)
        base = len(positions) // 3
        for x, y, z in ((x1, y1, 0.5), (x2, y2, 0.5), (x2, y2, -0.5), (x1, y1, -0.5)):
            positions.extend([x, y, z])
            normals.extend(normal)
        indices.extend([base, base + 1, base + 2, base, base + 2, base + 3])
    return positions, normals, indices


def _srgb_to_linear(component: float) -> float:
    return component / 12.92 if component <= 0.04045 else ((component + 0.055) / 1.055) ** 2.4


def _color(hex_text: str) -> list[float]:
    text = str(hex_text or "#7cc4ff").lstrip("#")
    if len(text) != 6:
        text = "7cc4ff"
    try:
        r, g, b = (int(text[i : i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        r = g = b = 0.5
    return [round(_srgb_to_linear(r), 5), round(_srgb_to_linear(g), 5), round(_srgb_to_linear(b), 5), 1.0]


def _quaternion(rotation_deg: list[float]) -> list[float]:
    """Euler XYZ in degrees to a quaternion, the same order three.js uses."""
    x, y, z = (math.radians(float(value)) / 2 for value in rotation_deg)
    c1, c2, c3 = math.cos(x), math.cos(y), math.cos(z)
    s1, s2, s3 = math.sin(x), math.sin(y), math.sin(z)
    return [
        s1 * c2 * c3 + c1 * s2 * s3,
        c1 * s2 * c3 - s1 * c2 * s3,
        c1 * c2 * s3 + s1 * s2 * c3,
        c1 * c2 * c3 - s1 * s2 * s3,
    ]


def _material_key(part: dict[str, Any]) -> str:
    return f"{part.get('material', 'matte')}|{part.get('color', '#7cc4ff')}"


def _material(part: dict[str, Any]) -> dict[str, Any]:
    name = str(part.get("material") or "matte")
    base = {"name": f"{name}-{str(part.get('color', '')).lstrip('#')}", "pbrMetallicRoughness": {"baseColorFactor": _color(str(part.get("color") or "#7cc4ff"))}}
    if name == "metal":
        base["pbrMetallicRoughness"].update({"metallicFactor": 0.9, "roughnessFactor": 0.25})
    elif name == "glass":
        base["pbrMetallicRoughness"].update({"metallicFactor": 0.0, "roughnessFactor": 0.08})
        base["alphaMode"] = "BLEND"
        base["pbrMetallicRoughness"]["baseColorFactor"] = _color(str(part.get("color") or "#8ef0a8"))[:3] + [0.35]
        base["doubleSided"] = True
    elif name == "emissive":
        base["pbrMetallicRoughness"].update({"metallicFactor": 0.0, "roughnessFactor": 0.4})
        base["emissiveFactor"] = _color(str(part.get("color") or "#ff8a3d"))[:3]
    else:
        base["pbrMetallicRoughness"].update({"metallicFactor": 0.05, "roughnessFactor": 0.85})
    return base


def build_glb(scene: dict[str, Any]) -> bytes:
    """The whole scene as .glb bytes."""
    geometry_cache: dict[str, tuple[list[float], list[float], list[int]]] = {}
    binary = bytearray()
    accessors: list[dict[str, Any]] = []
    buffer_views: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    material_index: dict[str, int] = {}
    mesh_index: dict[str, int] = {}

    def add_view(payload: bytes, target: int) -> int:
        while len(binary) % 4:
            binary.append(0)
        offset = len(binary)
        binary.extend(payload)
        buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(payload), "target": target})
        return len(buffer_views) - 1

    geometry_accessors: dict[str, tuple[int, int, int]] = {}
    for part in scene.get("parts") or []:
        if not isinstance(part, dict) or not part.get("visible", True):
            continue
        primitive = str(part.get("primitive") or "box")
        if primitive not in {"box", "sphere", "cylinder", "cone", "torus", "polygon"}:
            primitive = "box"
        cache_key = primitive
        if primitive == "polygon":
            cache_key = "polygon:" + json.dumps(part.get("points") or [], sort_keys=True)
        if cache_key not in geometry_cache:
            if primitive == "box":
                geometry_cache[cache_key] = _box()
            elif primitive == "sphere":
                geometry_cache[cache_key] = _sphere()
            elif primitive == "cylinder":
                geometry_cache[cache_key] = _cylinder()
            elif primitive == "cone":
                geometry_cache[cache_key] = _cone()
            elif primitive == "torus":
                geometry_cache[cache_key] = _torus()
            else:
                geometry_cache[cache_key] = _polygon(part.get("points") or [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]])
        positions, normals, indices = geometry_cache[cache_key]

        if cache_key not in geometry_accessors:
            position_view = add_view(struct.pack(f"<{len(positions)}f", *positions), 34962)
            normal_view = add_view(struct.pack(f"<{len(normals)}f", *normals), 34962)
            index_view = add_view(struct.pack(f"<{len(indices)}I", *indices), 34963)
            accessors.append(
                {
                    "bufferView": position_view,
                    "componentType": 5126,
                    "count": len(positions) // 3,
                    "type": "VEC3",
                    "min": [round(min(positions[i::3]), 5) for i in range(3)],
                    "max": [round(max(positions[i::3]), 5) for i in range(3)],
                }
            )
            position_accessor = len(accessors) - 1
            accessors.append({"bufferView": normal_view, "componentType": 5126, "count": len(normals) // 3, "type": "VEC3"})
            normal_accessor = len(accessors) - 1
            accessors.append({"bufferView": index_view, "componentType": 5125, "count": len(indices), "type": "SCALAR"})
            index_accessor = len(accessors) - 1
            geometry_accessors[cache_key] = (position_accessor, normal_accessor, index_accessor)

        position_accessor, normal_accessor, index_accessor = geometry_accessors[cache_key]
        material_key = _material_key(part)
        if material_key not in material_index:
            materials.append(_material(part))
            material_index[material_key] = len(materials) - 1
        mesh_key = f"{cache_key}|{material_key}"
        if mesh_key not in mesh_index:
            meshes.append(
                {
                    "name": f"{primitive}-{len(meshes)}",
                    "primitives": [
                        {
                            "attributes": {"POSITION": position_accessor, "NORMAL": normal_accessor},
                            "indices": index_accessor,
                            "material": material_index[material_key],
                        }
                    ],
                }
            )
            mesh_index[mesh_key] = len(meshes) - 1

        nodes.append(
            {
                "name": str(part.get("label") or part.get("id") or "part")[:64],
                "mesh": mesh_index[mesh_key],
                "translation": [round(float(v), 5) for v in (part.get("position") or [0, 0, 0])],
                "rotation": [round(v, 6) for v in _quaternion(part.get("rotation") or [0, 0, 0])],
                "scale": [round(float(v), 5) for v in (part.get("scale") or [1, 1, 1])],
            }
        )

    while len(binary) % 4:
        binary.append(0)

    document: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "JARVIS 3D studio"},
        "scene": 0,
        "scenes": [{"name": str(scene.get("title") or "model"), "nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(binary)}],
    }
    json_chunk = json.dumps(document, separators=(",", ":")).encode("utf-8")
    while len(json_chunk) % 4:
        json_chunk += b" "
    bin_chunk = bytes(binary)
    total = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    header = struct.pack("<III", 0x46546C67, 2, total)
    json_header = struct.pack("<II", len(json_chunk), 0x4E4F534A)
    bin_header = struct.pack("<II", len(bin_chunk), 0x004E4942)
    return header + json_header + json_chunk + bin_header + bin_chunk
