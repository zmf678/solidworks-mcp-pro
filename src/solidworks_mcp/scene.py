"""Portable, COM-free triangle data, explode paths and revolute animation channels."""

import base64
import json
import math
import os
import sys
import tempfile
from array import array
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from .errors import OperationError, SolidWorksError
from .kinematics import vector


def encode_mesh(positions, normals):
    if not positions or len(positions) % 9 or len(positions) != len(normals):
        raise SolidWorksError("Missing or inconsistent tessellation. Fully resolve the part and rebuild its graphics.")
    data = array("f")
    low = [math.inf] * 3
    high = [-math.inf] * 3
    for i in range(0, len(positions), 3):
        for j in range(3):
            x = positions[i + j] * 1000
            low[j] = min(low[j], x)
            high[j] = max(high[j], x)
            data.append(x)
        data.extend(normals[i : i + 3])
    if not all(map(math.isfinite, data)):
        raise SolidWorksError("Non-finite vertex data.")
    if sys.byteorder != "little":
        data.byteswap()
    return {
        "vertices": len(data) // 6,
        "f32le": base64.b64encode(data.tobytes()).decode("ascii"),
        "bounds_mm": [low, high],
    }


def channels(motion, names):
    taken = set()
    result = []
    for group in motion or []:
        if not isinstance(group, dict) or set(group) != {"components", "turns", "pivot_mm", "axis"}:
            raise SolidWorksError("Each rotation needs components, signed turns, pivot_mm and axis.")
        targets = group["components"]
        if (
            not targets
            or not isinstance(targets, list)
            or set(targets) - names
            or set(targets) & taken
            or len(set(targets)) != len(targets)
        ):
            raise SolidWorksError("Use unique, visible component names in motion groups.")
        taken.update(targets)
        axis = vector(group["axis"])
        length = math.hypot(*axis)
        turns = float(group["turns"])
        if length == 0 or not math.isfinite(turns) or abs(turns) > 1000:
            raise SolidWorksError("Invalid rotation axis or turns.")
        result.append(
            {
                "components": targets,
                "axis": [x / length for x in axis],
                "turns": turns,
                "pivot_mm": vector(group["pivot_mm"]),
            }
        )
    return result


def timelines(nodes, steps):
    names = {node["name"] for node in nodes}
    paths = {n: [] for n in names}
    for i, step in enumerate(steps):
        axis = step["axis"]
        if axis not in ("x", "y", "z"):
            raise SolidWorksError("Use explicit xyz translation steps for a custom explosion.")
        delta = [float(step["distance_mm"]) if axis == k else 0.0 for k in "xyz"]
        if not math.isfinite(step["distance_mm"]) or not step["components"]:
            raise SolidWorksError("Invalid explosion step.")
        selected = set()
        for key in step["components"]:
            targets = {k for k in names if k == key or k.startswith(key + "/")}
            if not targets or targets & selected:
                raise SolidWorksError(f"Unknown or repeated explosion target {key}.")
            selected.update(targets)
        for name in selected:
            paths[name].append([i, delta])
    return paths


def sub(a, b):
    return [i - j for i, j in zip(a, b, strict=True)]


def dot(a, b):
    return sum(i * j for i, j in zip(a, b, strict=True))


def cross(a, b):
    return [a[(i + 1) % 3] * b[(i + 2) % 3] - a[(i + 2) % 3] * b[(i + 1) % 3] for i in range(3)]


def rotate(p, axis, theta):
    c = math.cos(theta)
    s = math.sin(theta)
    return [c * a + s * b + (1 - c) * dot(p, axis) * u for a, b, u in zip(p, cross(axis, p), axis, strict=True)]


def transform(node, amount, progress, mode):
    cols = node["columns"]
    pos = node["origin_mm"].copy()
    if mode == "explode":
        for i, delta in node["path"]:
            t = min(1.0, max(0.0, amount - i))
            pos = [a + b * t * t * (3 - 2 * t) for a, b in zip(pos, delta, strict=True)]
    elif node["drive"]:
        ch = node["drive"]
        angle = ch["turns"] * progress * math.tau
        pivot = ch["pivot_mm"]
        cols = [rotate(col, ch["axis"], angle) for col in cols]
        pos = [a + b for a, b in zip(rotate(sub(pos, pivot), ch["axis"], angle), pivot, strict=True)]
    return cols, pos


def prepare_scene(meshes, nodes, steps, motion, config):
    if not nodes:
        raise SolidWorksError("No visible solid components to export.")
    names = {n["name"] for n in nodes}
    if len(names) != len(nodes):
        raise SolidWorksError("Duplicate instance names.")
    tracks = channels(motion, names)
    paths = timelines(nodes, steps)
    for node in nodes:
        n = node["name"]
        node["path"] = paths[n]
        node["drive"] = next(
            ({k: v for k, v in g.items() if k != "components"} for g in tracks if n in g["components"]), None
        )
    return dict(
        schema="sw-pro-scene/1",
        units="mm",
        configuration=config,
        meshes=meshes,
        instances=nodes,
        steps=steps,
        motion=tracks,
    )


def framing(scene, mode):
    """Bound every translated corner and the full sweep about each axis."""
    low = [math.inf] * 3
    high = [-math.inf] * 3

    def include(q):
        for i in range(3):
            low[i] = min(low[i], q[i])
            high[i] = max(high[i], q[i])

    for node in scene["instances"]:
        bounds = scene["meshes"][node["mesh"]]["bounds_mm"]
        if mode == "motion" and scene["motion"] and not node["drive"]:
            continue
        for mask in range(8):
            p = [bounds[(mask >> j) & 1][j] for j in range(3)]
            pt = [dot(p, col) + x for col, x in zip(zip(*node["columns"], strict=True), node["origin_mm"], strict=True)]
            include(pt)
            if mode == "explode":
                for _, delta in node["path"]:
                    pt = [x + y for x, y in zip(pt, delta, strict=True)]
                    include(pt)
            elif node["drive"]:
                g = node["drive"]
                pivot = g["pivot_mm"]
                axis = g["axis"]
                along = dot(sub(pt, pivot), axis)
                center = [a + along * b for a, b in zip(pivot, axis, strict=True)]
                radius = math.dist(center, pt)
                for sign in (-1, 1):
                    include(
                        [x + sign * radius * math.sqrt(max(0.0, 1 - y * y)) for x, y in zip(center, axis, strict=True)]
                    )
    return {"center": [(x + y) / 2 for x, y in zip(low, high, strict=True)], "diameter": max(math.dist(low, high), 1.0)}


@dataclass
class SceneExport:
    scene: dict
    path: str
    format: str
    options: dict
    interactive_path: str | None = None
    animation_path: str | None = None

    def write(self):
        if not (self.interactive_path or self.animation_path):
            return self._write_one()
        exports = [self]
        if self.interactive_path:
            exports.append(SceneExport(self.scene, self.interactive_path, "html", {}))
        if self.animation_path:
            from .video import options

            exports.append(SceneExport(self.scene, self.animation_path, "mp4", options(12, 30, 1920, 1080, "both")))
        for output in exports:
            file = Path(output.path)
            if file.exists() or file.suffix.lower() != "." + output.format:
                raise SolidWorksError(f"Provide a fresh .{output.format} path.")
        results = []
        try:
            for output in exports:
                results.append(output._write_one())
        except Exception as exc:
            raise OperationError(
                "EXPORT_FAILED",
                str(exc),
                stage="render",
                target=output.path,
                side_effects=bool(results),
                written=[i["path"] for i in results],
            ) from exc
        return {**results[0], "outputs": results}

    def _write_one(self):
        dest = Path(self.path).absolute()
        if dest.suffix.lower() != "." + self.format or dest.exists():
            raise SolidWorksError(f"Provide a new .{self.format} path.")
        dest.parent.mkdir(exist_ok=True, parents=True)
        scene = self.scene
        info = {}
        with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
            tmp = Path(folder) / dest.name
            scene["bounds"] = {m: framing(scene, m) for m in ("explode", "motion")}
            if self.format == "mp4":
                from .video import render_movie

                info = render_movie(tmp, scene, **self.options)
            else:
                body = json.dumps(scene, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
                if self.format == "html":
                    tpl = resources.files("solidworks_mcp").joinpath("viewer.html").read_text(encoding="utf8")
                    body = tpl.replace("__SCENE__", body.replace("<", r"\u003c"))
                tmp.write_text(body, encoding="utf8")
            if tmp.stat().st_size == 0:
                raise SolidWorksError("Empty export.")
            # Publish only a complete file, without clobbering a concurrent writer.
            if os.name == "nt":
                tmp.rename(dest)
            else:
                os.link(tmp, dest)
        return dict(
            ok=True,
            path=str(dest),
            format=self.format,
            bytes=dest.stat().st_size,
            meshes=len(scene["meshes"]),
            instances=len(scene["instances"]),
            configuration=scene["configuration"],
            **info,
        )
