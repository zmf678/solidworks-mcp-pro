"""Native assembly drawings and item data."""

from ..app import _call, _session, mcp


@mcp.tool()
async def custom_properties(configuration: str = "", values: dict[str, str] | None = None) -> dict:
    """Read properties of the current part/assembly or write and verify unlinked text properties. Blank configuration means file properties."""
    return await _call(_session.custom_properties, configuration, values)


@mcp.tool()
async def assembly_bom(
    item_property: str = "ItemNo", assignments: dict[str, str] | None = None, fields: list[str] | None = None
) -> dict:
    """Report active unsuppressed top-level instances, unique files and drawing item counts. assignments maps instance names to item numbers. Reads optional custom fields."""
    return await _call(_session.assembly_bom, item_property, assignments, fields)


@mcp.tool()
async def make_assembly_drawing(
    path: str,
    template: str | None = None,
    paper: str = "A0",
    scale: list[float] | None = None,
    bom: bool = True,
    bom_template: str = "",
    balloons: bool = True,
    section: dict | None = None,
) -> dict:
    """Create a first-angle drawing for a saved assembly with a native top-level BOM and item balloons.
    Use matching GB .drwdot, optional .sldbomtbt and scale [1,1]. Optional section has start_mm, end_mm in front sketch, at_mm in sheet and label.
    Review the template, view spacing, annotation overlaps and cut orientation after export.
    """
    return await _call(
        _session.make_assembly_drawing, path, template, paper, scale, bom, bom_template, balloons, section
    )
