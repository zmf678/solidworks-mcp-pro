"""Assembly control and motion building blocks."""

from ..app import _call, _session, mcp


@mcp.tool()
async def add_gear_mate(
    driver: str,
    driver_axis: str,
    driven: str,
    driven_axis: str,
    driver_teeth: int,
    driven_teeth: int,
    reverse: bool = False,
    name: str = "",
) -> dict:
    """Couple two components using cylindrical face selectors (#i or @x,y,z) or axis:Name.
    Example 30 and 120 teeth. Set the initial phase first. Verify signed motion with check_motion.
    """
    return await _call(
        _session.add_gear_mate, driver, driver_axis, driven, driven_axis, driver_teeth, driven_teeth, reverse, name
    )


@mcp.tool()
async def add_lock_mate(comp_a: str, comp_b: str, name: str = "") -> dict:
    """Create a rigid component-to-component mate at the current relative placement."""
    return await _call(_session.add_lock_mate, comp_a, comp_b, name)


@mcp.tool()
async def add_angle_driver(
    component: str, face: str, plane: str, angle_deg: float = 90.0, flip: bool = False, name: str = ""
) -> dict:
    """Drive a planar component face against a front/top/right or named assembly plane. Returns a dimension for check_motion."""
    return await _call(_session.add_angle_driver, component, face, plane, angle_deg, flip, name)


@mcp.tool()
async def manage_configurations(action: str = "list", name: str = "", components: list[str] | None = None) -> dict:
    """list, create, activate, suppress, unsuppress or isolate top-level instances by exact name.
    With create, optional components lists the instances to keep. Activating the active configuration is safe.
    """
    return await _call(_session.manage_configurations, action, name, components)


@mcp.tool()
async def create_exploded_view(steps: list[dict], task_id: str | None = None) -> dict:
    """Create and verify translation steps [{axis:'y',distance_mm:60,components:['Cover-1']}].
    Use exact names, or IDs from insert_components when passing task_id. Existing explosions are protected.
    """
    return await _call(_session.create_exploded_view, steps, task_id)


@mcp.tool()
async def exploded_view(action: str = "inspect", name: str = "") -> dict:
    """Inspect, expand or collapse a translation explosion in the active configuration. Returns per-instance offsets."""
    return await _call(_session.exploded_view, action, name)
