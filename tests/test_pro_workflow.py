"""Offline regressions. No active CAD or user documents."""

import math
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest
import pythoncom

from solidworks_mcp import binding
from solidworks_mcp.errors import OperationError, SolidWorksError
from solidworks_mcp.jobs import claim, normalize, task_status, write_receipt
from solidworks_mcp.kinematics import MotionAudit
from solidworks_mcp.session import SolidWorksSession


@pytest.fixture(autouse=True)
def fake_com(monkeypatch, tmp_path):
    monkeypatch.setattr(binding, "wrap", lambda obj, cls: obj)
    monkeypatch.setenv("SOLIDWORKS_MCP_STATE_DIR", str(tmp_path / "state"))


class Dimension:
    def __init__(self):
        self.value = math.pi / 2
        self.ignore_restore = False

    @property
    def SystemValue(self):
        return self.value

    @SystemValue.setter
    def SystemValue(self, t):
        if not (self.ignore_restore and t == math.pi / 2):
            self.value = t

    def GetFeatureOwner(self):
        return None


class Mechanism(SolidWorksSession):
    def __init__(self):
        super().__init__()
        self.dim = Dimension()
        self._model = NS(ForceRebuild3=lambda _: True)
        self._mod = MagicMock()
        self.ratio = -0.25
        self.parts = [NS(Name2=n) for n in ["shaft", "wheel", "bearing"]]

    def _require_assembly(self):
        return self

    def _components(self, asm):
        return self.parts

    def _nested_components(self, nodes):
        return nodes

    def _dimension(self, name):
        return self.dim

    def _dimension_unit(self, d):
        return "deg", math.radians, math.degrees

    def _refuse_broken_mates(self):
        pass

    def _transform_data(self, c):
        a = (math.degrees(self.dim.value) - 90) * {"shaft": 1, "wheel": self.ratio, "bearing": 0}[c.Name2]
        return self._rotation_columns(0, 0, a) + [0.0, 0.0, 0.0, 1.0]

    def check_interference(self):
        return {"interferences": []}


def verify(m):
    return m.check_motion(
        "angle",
        [30, 60, 90, 120, 150],
        watch=[dict(component="shaft", ratio=1), dict(component="wheel", ratio=-0.25)],
        must_move=["wheel"],
        must_stay=["bearing"],
    )


def test_js09_signed_motion_and_restore():
    m = Mechanism()
    r = verify(m)
    assert r["ok"] and r["ratio_checked"] and r["motion_ok"] and r["restored"]
    assert [s["observations"][1]["angle_deg"] for s in r["steps"]] == pytest.approx([15, 7.5, 0, -7.5, -15])
    assert m.dim.value == math.pi / 2
    r = m.check_motion("angle", [100])
    assert r["motion_ok"] is None and not r["ratio_checked"]


@pytest.mark.parametrize("ratio", [0, 0.25, -4])
def test_wrong_follower_even_without_overlap(ratio):
    m = Mechanism()
    m.ratio = ratio
    r = verify(m)
    assert r["clash_free"] and not r["ok"] and r["code"] == "MOTION_MISMATCH" and r["restored"]


def test_rebuild_and_reset_failures():
    m = Mechanism()
    m._model.ForceRebuild3 = lambda _: m.dim.SystemValue == math.pi / 2
    with pytest.raises(OperationError) as e:
        verify(m)
    assert e.value.details["code"] == "REBUILD_FAILED"
    m.dim.ignore_restore = True
    with pytest.raises(OperationError) as e:
        verify(m)
    assert e.value.details["code"] == "RESTORE_FAILED"
    assert "Rebuild failed" in e.value.details["original_error"]
    m = Mechanism()
    m.dim.ignore_restore = True
    with pytest.raises(OperationError, match="restore"):
        verify(m)
    m = Mechanism()
    m.check_interference = lambda: (_ for _ in ()).throw(SolidWorksError("measurement refused"))
    with pytest.raises(SolidWorksError, match="measurement refused"):
        verify(m)
    assert m.dim.value == math.pi / 2


def test_wrap_drift_and_axis():
    def pose(z, x=0, shift=0):
        return {"s": SolidWorksSession._rotation_columns(x, 0, z) + [shift, 0.0, 0.0]}

    audit = MotionAudit(pose(359), [dict(component="s", ratio=1)], [], [], "deg", 0.01, 0.01)
    assert audit.step(pose(1), 2)[1] == []
    assert audit.step(pose(1, 2, 0.004), 0)[1]
    assert audit.step(pose(181), 180)[1]
    assert MotionAudit(pose(0), None, [], ["s"], "deg", 1, 1).step(pose(1), 1)[1]
    for spec in [dict(component="s", axis=[0, 0, 0]), dict(component="missing"), dict(component="s", typo=1)]:
        with pytest.raises(SolidWorksError):
            MotionAudit(pose(0), [spec], [], [], "deg", 0.01, 0.01)


@pytest.mark.parametrize("op", ["get_status", "open_assembly", "list_documents", "save_part", "close_part"])
def test_live_app_dead_doc(op):
    m = SolidWorksSession()
    m._sw = NS(CommandInProgress=False)

    def stale():
        raise pythoncom.com_error(-2147417848, "gone", None, None)

    m._model = NS(GetType=stale)

    def callback():
        return "ok"

    callback.__name__ = op
    if op in ("save_part", "close_part"):
        with pytest.raises(OperationError):
            m.run_guarded(callback)
    else:
        assert m.run_guarded(callback) == "ok"
    assert m._model is None and not m._sw.CommandInProgress


class Assembly(SolidWorksSession):
    def __init__(self):
        super().__init__()
        self._mod = MagicMock()
        self._sw = MagicMock(CommandInProgress=False)
        self.pieces = []
        self.accept = True
        self.fail = None
        self.chosen = []
        self._model = NS(
            GetType=lambda: 2,
            GetTitle=lambda: "A",
            GetPathName=lambda: "job.SLDASM",
            SelectionManager=NS(CreateSelectData=lambda: NS()),
            Extension=self,
            ClearSelection2=lambda _: self.chosen.clear(),
            ForceRebuild3=lambda _: True,
            GetActiveConfiguration=lambda: NS(Name="all"),
        )

    def _require_model(self):
        return self._model

    def _require_assembly(self):
        return self

    def _components(self, asm):
        return self.pieces.copy()

    def AddComponent5(self, path, *a):
        c = NS(
            Name2=f"Part-{len(self.pieces) + 1}",
            ReferencedConfiguration="default",
            GetPathName=lambda: path,
            fixed=False,
            IsSuppressed=lambda: False,
        )
        c.GetModelDoc2 = lambda: object()
        c.IsFixed = lambda: c.fixed
        c.Select4 = lambda *a: self.chosen.append(c) or True
        self.pieces.append(c)
        return c

    def DeleteSelection2(self, n):
        if not self.accept:
            return False
        self.pieces.remove(self.chosen[-1])
        return True

    def FixComponent(self):
        if self.fail == "fix":
            raise SolidWorksError("pin failed")
        self.chosen[-1].fixed = True

    def _make_transform(self, x, y, z, rx, ry, rz):
        if self.fail == x:
            raise SolidWorksError("placement failed")
        return NS(ArrayData=self._rotation_columns(rx, ry, rz) + [x / 1000, y / 1000, z / 1000, 1.0, 0.0, 0.0, 0.0])

    def _component_box(self, comp):
        if self.fail == "box":
            raise SolidWorksError("readback")
        return {"size_mm": [1, 2, 3]}


def items(tmp_path, count=128):
    src = []
    for i in range(count):
        path = tmp_path / f"件{i % 42}.sldprt"
        path.touch()
        src.append(
            dict(
                id=f"instance-{i}",
                path=str(path),
                position_mm=[i, 0, 0],
                rotation_deg=[90 if i < 86 else 0, 0, 0],
                fixed=True,
                configuration="A",
            )
        )
    return src


def test_js09_128_placements(tmp_path):
    m = Assembly()
    rows = items(tmp_path)
    out = m.insert_components("job", rows)
    assert out["inserted"] == 128 and out["results"]["instance-0"]["rotation_deg"] == [90.0, 0.0, 0.0]
    assert m._sw.OpenDoc6.call_count == 42
    assert m.insert_components("job", rows)["reused"] == 128
    assert len(m.pieces) == 128
    m.fail = "box"
    assert m.list_components(lightweight=True, include_transforms=False)["count"] == 128
    m.pieces[0].fixed = False
    with pytest.raises(OperationError, match="changed"):
        m.insert_components("job", rows)
    with pytest.raises(OperationError, match="another"):
        m.insert_components("job", rows[:2])
    assert task_status("job")["status"] == "completed"


@pytest.mark.parametrize("failure", [1, "box", "fix"])
def test_rollback_on_failed_single(failure, tmp_path):
    m = Assembly()
    path = items(tmp_path, 1)[0]["path"]
    m.insert_component(path, rx_deg=90)
    m.fail = failure
    for _ in range(2):
        with pytest.raises(OperationError) as exc:
            m.run_guarded(m.insert_component, path, 1, 0, 0, True)
        assert exc.value.details["retry_safe"] and not exc.value.details["residual_instances"]
        assert [c.Name2 for c in m.pieces] == ["Part-1"]


def test_retry_chunk(tmp_path):
    m = Assembly()
    m.fail = 3
    spec = items(tmp_path, 6)
    with pytest.raises(OperationError):
        m.insert_components("recover", spec, 2)
    assert len(m.pieces) == 2 and task_status("recover")["last_error"]["committed"] == 2
    m.fail = None
    assert m.insert_components("recover", spec, 2)["reused"] == 2
    assert len(m.pieces) == 6
    partial = task_status("recover")
    partial.update(status="running", before=[], inflight=["?"])
    write_receipt(partial)
    with pytest.raises(OperationError):
        m.insert_components("recover", spec, 2)


def test_cleanup_failure_blocks_retry(tmp_path):
    m = Assembly()
    m.fail = 0
    m.accept = False
    spec = items(tmp_path, 2)
    with pytest.raises(OperationError) as e:
        m.insert_components("halt", spec, 1)
    assert e.value.details["residual_instances"] == ["Part-1"] and not e.value.details["retry_safe"]
    with pytest.raises(OperationError, match="interrupted"):
        m.insert_components("halt", spec)
    assert len(m.pieces) == 1
    with claim("halt"), pytest.raises(OperationError), claim("halt"):
        pass


def test_batch_validation(tmp_path):
    spec = items(tmp_path, 1)
    for rows in [
        [],
        2 * spec,
        [{}],
        [dict(spec[0], flag=True)],
        [dict(spec[0], fixed=3)],
        [dict(id="missing", path="not-a-part")],
    ]:
        with pytest.raises(SolidWorksError):
            normalize(rows)
    with pytest.raises(SolidWorksError):
        task_status("../oops")
