"""Parametric geometry and native feature call shapes without a running CAD server."""

import math
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from solidworks_mcp import binding
from solidworks_mcp.errors import SolidWorksError
from solidworks_mcp.identity import server_info
from solidworks_mcp.mechanical import bearing_plan, gear_plan, hardware, rectangle
from solidworks_mcp.session import SolidWorksSession


@pytest.fixture
def part(monkeypatch):
    monkeypatch.setattr(binding, "wrap", lambda x, t: x)
    s = SolidWorksSession()
    s._model = MagicMock()
    s._mod = MagicMock()
    s._require_part = lambda: True
    s._plane_at = lambda pl, offset: (MagicMock(), offset != 0)
    s._fix_sketch = lambda sk, edges: {"fully_defined": True}
    s._finish_feature = lambda feat, name, **kw: dict(
        feature=name, rebuild_ok=True, mass_properties=dict(volume_mm3=1000), **kw
    )
    return s


def test_fork_discovery():
    info = server_info()
    assert info["repository"].endswith("/zmf678/solidworks-mcp-pro")
    assert info["tool_count"] == len(info["capabilities"])
    assert "add_helical_gear" in info["capabilities"]


@pytest.mark.parametrize(
    "teeth,mate,hand,width,pitch,vol", [(30, 120, "left", 70, 62, 988.86), (120, 30, "right", 65, 248, 973.77)]
)
def test_involute(teeth, mate, hand, width, pitch, vol):
    result = gear_plan(
        teeth,
        2,
        math.degrees(math.acos(30 / 31)),
        hand,
        width,
        allowance_mm=0.025,
        mate_teeth=mate,
        center_distance_mm=155,
    )
    assert result["pitch_diameter_mm"] == pytest.approx(pitch)
    assert result["root_diameter_mm"] == pytest.approx(pitch - 5)
    assert result["tip_diameter_mm"] == pytest.approx(pitch + 4)
    assert result["tooth_volume_mm3"] == pytest.approx(vol, rel=1e-3)
    assert len(result["layers"]) == 7
    assert all(isinstance(profile[1], list) for _, profile in result["layers"])
    assert result["layers"][0][0] == -width / 2 and result["layers"][-1][0] == width / 2
    assert math.copysign(1, result["twist_deg"]) == (-1 if hand == "left" else 1)


@pytest.mark.parametrize(
    "options",
    [
        dict(teeth=0),
        dict(module_mm=-2),
        dict(hand="typo"),
        dict(helix_deg=60),
        dict(bore_mm=90),
        dict(allowance_mm=3),
        dict(phase_deg=math.nan),
        dict(sections=1),
        dict(mate_teeth=120),
        dict(center_distance_mm=156, mate_teeth=120),
        dict(width_mm=4000),
    ],
)
def test_invalid_gear(options):
    spec = dict(teeth=30, module_mm=2, helix_deg=14.5925, hand="left", width_mm=70)
    with pytest.raises(SolidWorksError):
        gear_plan(**(spec | options))


@pytest.mark.parametrize("model,balls,d", [("7206AC", 12, 62), ("7208AC", 14, 80)])
def test_rolling_elements(part, model, balls, d):
    p = bearing_plan(model)
    assert len(p["balls"]) == len(p["posts"]) == balls
    assert p["envelope"][0] == d
    for loop, axis in p["balls"]:
        assert math.dist(loop[0], loop[1]["arc"]) == pytest.approx(p["rr"] * 2)
        assert math.dist(axis[0], axis[1]) == pytest.approx(2 * p["rr"] + 2)
        assert len(part._profile_loop(part._model.SketchManager, loop)) == 2
    assert len(part._profile_loop(part._model.SketchManager, p["rings"][0])) == 8
    assert hardware("bearing", model, 0) == p


def test_standards_and_sections(part):
    with pytest.raises(SolidWorksError):
        bearing_plan("0")
    for kind, size, length in [("bolt", "M16", 160), ("nut", "M8", 0), ("washer", "M10", 0)]:
        r = hardware(kind, size, length)
        assert len(r["hex"]) == 6 and r["washer"][0] > r["r"]
    assert hardware("key", "8x7", 40) == dict(w=8, h=7, k=16)
    for bad in [("key", "1x3", 5), ("bolt", "M5", 4), ("bolt", "M16", 10), ("key", "8x7", 5)]:
        with pytest.raises(SolidWorksError):
            hardware(*bad)
    part.profile_feature([rectangle(-10, -10, 10, 10), {"circle": [0, 0, 4]}], 3, start_mm=-2)
    fm = part._model.FeatureManager
    assert fm.FeatureExtrusion3.call_args.args[-3:] == (3, 0.002, True)
    part.profile_feature([{"circle": [0, 0, 2]}], 4, cut=True)
    assert fm.FeatureCut4.call_args.args[2] is True
    part._turn_loops([rectangle(5, 0, 15, 2)], "race")
    fm.FeatureRevolve2.assert_called_once()
    for loop in [[], [[0, 1]], {"circle": [1, 2, 0]}, [[1, 2], dict(arc=[3, 4], center=[0, 0])]]:
        with pytest.raises(SolidWorksError):
            part.profile_feature([loop], 10)
    assert not part._model.SketchManager.AddToDB


def test_gear_feature_pipeline(part):
    spec = gear_plan(30, 2, 14.5925, "left", 70)
    tooth = spec["tooth_volume_mm3"]
    bodies = []
    part._part_bodies = lambda: bodies
    part._turn_loops = lambda *args: bodies.append(object())
    part.get_mass_properties = lambda: {"mass_properties": {"volume_mm3": 1000}}
    part._model.FeatureByPositionReverse.return_value.GetTypeName2.return_value = "ProfileFeature"
    part._solid_body = lambda: NS(GetFaces=lambda: [MagicMock()])
    surface = MagicMock()
    surface.CylinderParams = (0, 0, 0, 0, 1, 0, 0.0285)
    part._solid_body = lambda: NS(GetFaces=lambda: [NS(GetSurface=lambda: surface, Select4=lambda *a: True)])
    part._select_data = lambda i: None
    part._doubles = lambda v: v
    part.loft_sketches = lambda profiles, name: dict(
        feature=name, rebuild_ok=True, mass_properties=dict(volume_mm3=1000 + tooth)
    )
    part._finish_feature = lambda feat, name, **kw: dict(
        feature=name, rebuild_ok=True, mass_properties=dict(volume_mm3=1000 + 30 * tooth), **kw
    )
    r = part.add_helical_gear(30, 2, 14.5925, "left", 70)
    assert r["instances"] == 30
    assert part._model.SketchManager.CreateSpline2.call_count == 14
    assert part._model.FeatureManager.FeatureCircularPattern4.call_args.args[0] == 30
    with pytest.raises(SolidWorksError):
        part.add_helical_gear(30, 2, 14.5925, "left", 70)
    with pytest.raises(SolidWorksError):
        part.add_axis_pattern("seed", 1)
    with pytest.raises(SolidWorksError):
        part.add_axis_pattern("seed", 5, "x")


def test_native_bearing_volume_checks(part):
    p = bearing_plan("7206AC")
    states = iter([0, 3, 15])
    part._part_bodies = lambda: [None] * next(states)
    part.get_mass_properties = lambda: {"mass_properties": {"volume_mm3": 1000}}

    def turn(loops, name, *a):
        i = int(name.split("Ball")[-1]) if "Ball" in name else 0
        return dict(
            mass_properties=dict(
                volume_mm3=1000 + i * 4 * math.pi * p["rr"] ** 3 / 3, bounding_box_mm={"size_mm": p["envelope"]}
            )
        )

    part._turn_loops = turn
    assert part.add_bearing("7206AC")["balls"] == 12


def test_standard_hardware_creation(part, tmp_path):
    part.add_revolved_profile = MagicMock(return_value={"rebuild_ok": True})
    part.add_extruded_slot = MagicMock(return_value={"rebuild_ok": True})
    for kind, size, length in [("bolt", "M16", 160), ("nut", "M10", 0), ("washer", "M10", 0), ("key", "8x7", 40)]:
        assert part._hardware(kind, size, length)["rebuild_ok"]
    part._require_assembly = lambda: None
    old = part._model
    part._require_model = lambda: part._model
    part.new_part = lambda: setattr(part, "_model", MagicMock())
    part.save_part = MagicMock()
    part._sw = MagicMock()
    part.insert_component = lambda *args: {"ok": True}
    filename = tmp_path / "bolt.SLDPRT"
    assert part.insert_standard_part("bolt", "M8", str(filename), 30)["ok"]
    assert part._model is old
    filename.touch()
    with pytest.raises(SolidWorksError):
        part.insert_standard_part("bolt", "M8", str(filename), 30)
