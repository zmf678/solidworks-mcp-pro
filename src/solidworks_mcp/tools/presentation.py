"""Capture on STA, render on another worker."""

import asyncio

from ..app import _call, _failure, _session, mcp


async def _complete(export):
    if isinstance(export, dict):
        return export
    try:
        return await asyncio.to_thread(export.write)
    except Exception as exc:
        return _failure(exc)


@mcp.tool()
async def export_scene(
    path: str,
    motion: list[dict] | None = None,
    steps: list[dict] | None = None,
    interactive_path: str | None = None,
    animation_path: str | None = None,
) -> dict:
    """Export a .json assembly snapshot in mm, with unique meshes, normals, visible instances, explosion steps and revolute channels.
    Optional .html interactive_path and .mp4 animation_path share a single tessellation pass.
    motion=[{components:['pinion-1'],axis:[0,0,1],pivot_mm:[0,0,0],turns:4}]. Signed turns are illustrative.
    Defaults to active native XYZ explosion. Use explicit [{components,axis,distance_mm}] or [] to skip.
    """
    return await _complete(await _call(_session.export_scene, path, motion, steps, interactive_path, animation_path))


@mcp.tool()
async def export_interactive_3d(path: str, motion: list[dict] | None = None, steps: list[dict] | None = None) -> dict:
    """Write self-contained offline .html with explode and motion controls. Uses export_scene parameters.
    For a 4:1 external pair, group components around each shaft pivot with turns 4 and -1. Motion panel shows driven groups.
    """
    return await _complete(await _call(_session.export_interactive_3d, path, motion, steps))


@mcp.tool()
async def export_animation(
    path: str,
    motion: list[dict] | None = None,
    steps: list[dict] | None = None,
    duration_s: float = 12.0,
    fps: int = 30,
    width: int = 1920,
    height: int = 1080,
    mode: str = "both",
) -> dict:
    """Render a silent H.264 MP4 off the COM thread, mode both / motion / explode. Requires the video extra and OpenGL 3.3.
    motion groups use components, axis, pivot_mm, signed turns. Steps follow export_scene. This illustrates specified motion, not solved dynamics.
    """
    return await _complete(
        await _call(_session.export_animation, path, motion, steps, duration_s, fps, width, height, mode)
    )
