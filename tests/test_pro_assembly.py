"""Assembly API regression tests with in-memory objects only."""

from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from solidworks_mcp import binding
from solidworks_mcp.errors import SolidWorksError
from solidworks_mcp.session import SolidWorksSession
from solidworks_mcp.session.configurations import explosion_plan
from solidworks_mcp.session.drafting import group_bom


@pytest.fixture
def rig(monkeypatch):
    monkeypatch.setattr(binding, "wrap", lambda v, t: v)
    s = SolidWorksSession()
    s._mod = MagicMock()
    s._model = MagicMock()
    s._sw = MagicMock()
    a = MagicMock()
    s._require_assembly = lambda: a
    s._require_model = lambda: s._model
    cfg = MagicMock()
    cfg.Name = "all"
    s._model.GetActiveConfiguration.return_value = cfg
    s._model.GetConfigurationNames.return_value = ["all", "inside"]
    a.GetExplodedViewNames2.return_value = None
    parts = []
    for name in ["gear-1", "shaft-1", "lid-1"]:
        c = MagicMock()
        c.Name2 = name
        c.IsSuppressed.return_value = False
        c.GetPathName.return_value = name + ".SLDPRT"
        c.ReferencedConfiguration = "default"
        c.GetSpecificTransform.side_effect = lambda ignore: NS(ArrayData=[0.0] * 12)
        parts.append(c)
    s._components = lambda asm: parts
    return s, a, cfg, parts


def test_43_explode_steps(rig):
    s, a, cfg, parts = rig
    steps = [dict(axis="y", distance_mm=6, components=["lid-1"])] * 43
    assert explosion_plan(steps, {"lid-1": None})[1]["lid-1"] == [0, 258, 0]
    chain = MagicMock(ExplodeDistance=0.0, Name="automatic")
    chain.GetNumOfComponents.return_value = 3
    seq = [chain]
    cfg.GetNumberOfExplodeSteps.side_effect = lambda: len(seq)
    cfg.GetExplodeStep.side_effect = lambda i: seq[i]
    cfg.DeleteExplodeStep.side_effect = lambda name: seq.clear()

    def create():
        a.GetExplodedViewNames2.return_value = ["x"]
        return True

    a.CreateExplodedView.side_effect = create

    def step(d, i, rev, *args):
        m = MagicMock(Name="e", ExplodeDistance=d, ReverseTranslationDirection=rev)
        m.GetComponents.return_value = [parts[2]]
        m.GetExplodeDirection.return_value = (None, i)
        seq.append(m)
        return m, 0

    cfg.AddExplodeStep2.side_effect = step

    def show(show, name):
        parts[2].GetSpecificTransform.side_effect = lambda ignore: NS(
            ArrayData=[0.0] * 10 + [0.258 if show and not ignore else 0.0, 0.0]
        )

    a.ShowExploded2.side_effect = show
    assert s.create_exploded_view(steps)["steps"] == 43
    cfg.DeleteExplodeStep.assert_called_once_with("automatic")
    assert s.exploded_view("collapse")["expanded"] is False
    assert s.exploded_view("expand")["offsets_mm"]["lid-1"] == [0.0, 258.0, 0.0]
    with pytest.raises(SolidWorksError, match="protected"):
        s.create_exploded_view(steps)
    assert len(seq) == 43


@pytest.mark.parametrize(
    "bad",
    [[], [{}], [dict(axis="?", components=["a"], distance_mm=1)], [dict(axis="x", components=["b"], distance_mm=1)]],
)
def test_reject_bad_explosion(bad):
    with pytest.raises(SolidWorksError):
        explosion_plan(bad, {"a": None})


def test_config_readback(rig):
    s, a, cfg, parts = rig
    s.manage_configurations("activate", "all")
    s._model.ShowConfiguration2.assert_not_called()
    s._model.ShowConfiguration2.side_effect = lambda x: setattr(cfg, "Name", x)

    def change(b):
        parts[2].IsSuppressed.return_value = b
        return True

    s._model.EditSuppress2.side_effect = lambda: change(True)
    s._model.EditUnsuppress2.side_effect = lambda: change(False)
    assert s.manage_configurations("isolate", "inside", ["gear-1", "shaft-1"])["suppressed"] == ["lid-1"]
    assert not s.manage_configurations("unsuppress", "inside", ["lid-1"])["suppressed"]
    assert s.manage_configurations("create", "open", ["gear-1", "shaft-1"])["active"] == "open"
    with pytest.raises(SolidWorksError):
        s.manage_configurations("activate", "absent")
    with pytest.raises(SolidWorksError):
        s.manage_configurations("create", "all")
    with pytest.raises(SolidWorksError):
        s.manage_configurations("suppress", "inside", ["bad"])
    assert cfg.Name == "open"


def test_mechanical_selection_protocols(rig):
    s, a, cfg, parts = rig
    mates = []
    s._mates = lambda: mates
    s._refuse_broken_mates = lambda: None
    s._moved = lambda *args: False
    s._transform_data = lambda c: [0.0] * 12
    s._component_face = lambda c, key: (MagicMock(), c)
    s._assembly_plane = lambda name: MagicMock()
    s._mate_dimension = lambda m: "D1@Drive"
    s._dimension = lambda d: NS(SystemValue=1.5707963267948966)

    def create(*args):
        f = MagicMock(Name="default")
        f.IsSuppressed.return_value = False
        f.GetErrorCode2.return_value = (0, False)
        f.GetDefinition.return_value = NS(GearRatioNumerator=120, GearRatioDenominator=30, Reverse=False)
        mates.append(f)
        return f, 1

    a.AddMate5.side_effect = create
    g = s.add_gear_mate("gear", "#0", "shaft", "#1", 30, 120, name="Gear")
    assert g["ratio_magnitude"] == 0.25 and not g["motion_verified"]
    assert a.AddMate5.call_args.args[6:8] == (30, 120)
    assert s.add_lock_mate("gear-1", "shaft-1", "rigid")["mate_type"] == "lock"
    assert a.AddMate5.call_args.args[0] == 16
    assert s.add_angle_driver("gear-1", "+x", "right", name="Drive")["dimension"] == "D1@Drive"
    with pytest.raises(SolidWorksError):
        s.add_lock_mate("gear", "gear")
    with pytest.raises(SolidWorksError):
        s.add_angle_driver("gear", "+x", "right", 0)
    with pytest.raises(SolidWorksError):
        s.add_gear_mate("gear", "#0", "shaft", "#1", 0, 120)


def test_bom_and_properties(rig):
    s, a, cfg, parts = rig
    data = {}
    prop = MagicMock()
    prop.GetNames.side_effect = lambda: list(data)
    prop.Get6.side_effect = lambda k, *args: (
        (0, data[k], data[k], True, False) if k in data else (1, "", "", False, False)
    )
    prop.Add3.side_effect = lambda k, t, v, opt: data.update({k: v}) or 0
    s._model.Extension.CustomPropertyManager.return_value = prop
    assert s.custom_properties(values={"ItemNo": "35"})["properties"]["ItemNo"]["value"] == "35"
    for c in parts:
        c.GetModelDoc2.return_value = s._model
    bom = s.assembly_bom(assignments={"gear-1": "32"})
    assert (bom["instance_count"], bom["file_count"], bom["item_count"]) == (3, 3, 2)
    assert group_bom(bom["instances"], {})[0]["quantity"] == 3


def test_native_drawing(rig, tmp_path):
    s, a, cfg, parts = rig
    template = tmp_path / "gb.drwdot"
    template.touch()
    s._model.GetPathName.return_value = "saved.sldasm"
    d = s._sw.NewDocument.return_value
    d.GetCurrentSheet.return_value.GetProperties2.return_value = [11, 1, 1, 1, True, 1.189, 0.841]
    sheet = d.GetFirstView.return_value
    for name in ("front", "top", "left"):
        sheet = sheet.GetNextView.return_value
        sheet.GetName2.return_value = name
    sheet.GetNextView.return_value = None
    d.AutoBalloon5.return_value = [1, 2, 3]
    d.CreateSectionViewAt5.return_value.GetName2.return_value = "A-A"
    s._write_via_saveas3 = lambda fn, doc: __import__("pathlib").Path(fn).write_bytes(b"synthetic")
    out = s.make_assembly_drawing(
        str(tmp_path / "a.slddrw"),
        str(template),
        scale=[1, 1],
        section=dict(start_mm=[0, -30], end_mm=[0, 30], at_mm=[500, 500]),
    )
    assert out["views"] == ["front", "top", "left", "A-A"]
    assert out["balloons"] == 3 and s._sw.NewDocument.call_args.args[1] == 11
    d.Create1stAngleViews2.assert_called_once_with("saved.sldasm")
    s._sw.CloseDoc.assert_called_once()
    with pytest.raises(SolidWorksError):
        s.make_assembly_drawing(str(tmp_path / "a.slddrw"), str(template))
