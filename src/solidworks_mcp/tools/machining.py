"""Native mechanical features."""

from ..app import _call, _session, mcp


@mcp.tool()
async def profile_feature(
    loops: list,
    depth_mm: float,
    plane: str = "front",
    start_mm: float = 0.0,
    cut: bool = False,
    merge: bool = True,
    name: str = "Profile",
) -> dict:
    """Extrude/cut closed loops along the positive plane normal from a signed start offset. Sketch coordinates in mm.
    Loops can be {circle:[u,v,r]} or [[u,v], [u,v], {arc:[u,v],center:[u,v],ccw:true}, {spline:[[u,v],...]}].
    Loops auto-close. Profile sketch points are fixed. Use nested loops for holes.
    """
    return await _call(_session.profile_feature, loops, depth_mm, plane, start_mm, cut, merge, name)


@mcp.tool()
async def add_axis_pattern(
    feature_name: str, count: int, axis: str = "y", center_mm: list[float] | None = None, name: str = "AxisPattern"
) -> dict:
    """Circular geometry pattern about x/y/z through center_mm (requires a coaxial cylinder), or axis:Name."""
    return await _call(_session.add_axis_pattern, feature_name, count, axis, center_mm, name)


@mcp.tool()
async def add_helical_gear(
    teeth: int,
    module_mm: float,
    helix_deg: float,
    hand: str,
    width_mm: float,
    bore_mm: float = 0.0,
    pressure_deg: float = 20.0,
    phase_deg: float = 0.0,
    allowance_mm: float = 0.0,
    sections: int = 7,
    mate_teeth: int | None = None,
    center_distance_mm: float | None = None,
    existing_blank: bool = False,
    name: str = "HelicalGear",
) -> dict:
    """Model an unshifted helical gear centred about local Y at y=0 using a sampled involute loft and native pattern.
    Use normal module and pressure angle, positive helix magnitude, hand left/right, per-flank thinning allowance.
    Optional mate_teeth + centre distance check. Existing blank must already have the root cylinder and any bore.
    Simplified root transitions. Check phase and mesh separately before use.
    """
    return await _call(
        _session.add_helical_gear,
        teeth,
        module_mm,
        helix_deg,
        hand,
        width_mm,
        bore_mm,
        pressure_deg,
        phase_deg,
        allowance_mm,
        sections,
        mate_teeth,
        center_distance_mm,
        existing_blank,
        name,
    )


@mcp.tool()
async def add_bearing(model: str, name: str = "Bearing") -> dict:
    """Create a 7206AC or 7208AC multibody bearing in an empty part on Y. Schematic rolling elements and cage."""
    return await _call(_session.add_bearing, model, name)


@mcp.tool()
async def insert_standard_part(
    kind: str,
    size: str,
    path: str,
    length_mm: float = 0.0,
    position_mm: list[float] | None = None,
    rotation_deg: list[float] | None = None,
    fixed: bool | None = None,
) -> dict:
    """Create a simplified nominal part at a new SLDPRT path and insert. Reuse with insert_components.
    bolt, nut, washer: M6/8/10/12/16/20 on Y (bolt shank toward -Y). bearing: 7206AC/7208AC.
    key: 8x7, 10x8 or 14x9 along Y with base z=0. Specify length_mm for bolts and keys.
    """
    return await _call(_session.insert_standard_part, kind, size, path, length_mm, position_mm, rotation_deg, fixed)
