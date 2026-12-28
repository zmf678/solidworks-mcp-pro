"""Small, synthetic offline export checks. No CAD application is started."""

import json
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from solidworks_mcp import binding
from solidworks_mcp.errors import SolidWorksError
from solidworks_mcp.scene import SceneExport, channels, encode_mesh, framing, prepare_scene, timelines, transform
from solidworks_mcp.session import SolidWorksSession
from solidworks_mcp.video import options


def triangle_scene():
    mesh = encode_mesh([0, 0, 0, 0.025, 0, 0, 0, 0.02, 0], [0, 0, 1] * 3)
    nodes = [
        dict(name=n, mesh="0", columns=[[1, 0, 0], [0, 1, 0], [0, 0, 1]], origin_mm=[x, 0, 0], color=color)
        for x, n, color in [(0, "drive", [0.1, 0.45, 0.65]), (40, "follower", [0.91, 0.5, 0.15])]
    ]
    return prepare_scene(
        {"0": mesh},
        nodes,
        [dict(components=["drive"], axis="y", distance_mm=30)],
        [
            dict(components=[n["name"]], axis=[0, 0, 1], pivot_mm=n["origin_mm"], turns=t)
            for n, t in zip(nodes, [4, -1], strict=True)
        ],
        "offline</script>",
    )


def test_offline_channels(tmp_path):
    scene = triangle_scene()
    a, b = scene["instances"]
    assert transform(a, 1, 0, "explode")[1] == [0, 30, 0]
    assert transform(b, 1, 0.25, "motion")[0][0] == pytest.approx([0, -1, 0])
    assert transform(a, 1, 0.25, "motion")[0][0] == pytest.approx([1, 0, 0])
    assert framing(scene, "explode")["diameter"] > 65
    assert framing(scene, "motion")["diameter"] > 65
    for fmt in ("json", "html"):
        file = tmp_path / f"gears.{fmt}"
        export = SceneExport(scene, str(file), fmt, {})
        assert export.write()["instances"] == 2
        with pytest.raises(SolidWorksError):
            export.write()
        if fmt == "html":
            page = file.read_text(encoding="utf8")
            assert "offline</script>" not in page and "__SCENE__" not in page
        else:
            out = json.loads(file.read_text(encoding="utf8"))
            assert out["meshes"]["0"]["bounds_mm"][1] == [25, 20, 0]


def test_offline_validation():
    with pytest.raises(SolidWorksError):
        options(1, 24, 641, 360, "both")
    with pytest.raises(SolidWorksError):
        options(1, 24, 640, 360, "bad")
    with pytest.raises(SolidWorksError):
        encode_mesh([], [])
    with pytest.raises(SolidWorksError):
        encode_mesh([float("nan")] * 9, [0] * 9)
    with pytest.raises(SolidWorksError):
        prepare_scene({}, [], [], [], "")
    for m in [
        [{}],
        [dict(axis=[0] * 3, pivot_mm=[0] * 3, turns=1, components=["a"])],
        [dict(axis=[0, 1, 0], pivot_mm=[0] * 3, turns=1, components=["b"])],
    ]:
        with pytest.raises(SolidWorksError):
            channels(m, {"a"})
    for m in ["custom", "y"]:
        with pytest.raises(SolidWorksError):
            timelines([], [dict(axis=m, components=["missing"], distance_mm=10)])


def test_capture_reuses_mesh_and_excludes_hidden(monkeypatch, tmp_path):
    monkeypatch.setattr(binding, "wrap", lambda x, t: x)
    s = SolidWorksSession()
    s._mod = MagicMock()
    part = MagicMock()
    part.GetType.return_value = 1
    part.GetActiveConfiguration.return_value.Name = "A"
    part.GetTessTriangles.return_value = [0, 0, 0, 0.025, 0, 0, 0, 0.02, 0]
    part.GetTessNorms.return_value = [0, 0, 1] * 3

    def make(i):
        return NS(
            Name2=str(i),
            IsSuppressed=lambda: False,
            IsHidden=lambda _: i == 2,
            GetModelDoc2=lambda: part,
            ReferencedConfiguration="A",
            GetPathName=lambda: "p.sldprt",
            GetSpecificTransform=lambda _: NS(ArrayData=[1, 0, 0, 0, 1, 0, 0, 0, 1, 0.04 * i, 0.0, 0.0, 1, 0, 0, 0]),
            GetMaterialPropertyValues2=lambda *_: [0.1, 0.35, 0.23],
        )

    s._require_assembly = lambda: NS(GetExplodedViewNames2=lambda cfg: None)
    s._active_config = lambda: NS(Name="assembly")
    s._components = lambda asm: [make(i) for i in range(3)]
    s._solid_parts = lambda root: [root]
    s.export_scene(str(tmp_path / "x.json")).write()
    assert part.GetTessTriangles.call_count == 1
    assert s.export_interactive_3d(str(tmp_path / "v.html")).write()["instances"] == 2
    assert s.export_animation(str(tmp_path / "v.mp4")).format == "mp4"


@pytest.mark.skipif(
    __import__("os").environ.get("SW_PRO_OFFLINE_VIDEO") != "1", reason="opt-in synthetic GL and ffmpeg codec test"
)
def test_synthetic_movie(tmp_path):
    import imageio_ffmpeg

    movie = tmp_path / "test.mp4"
    out = SceneExport(triangle_scene(), str(movie), "mp4", options(1, 12, 512, 320, "both")).write()
    assert out["frames"] == 12 and imageio_ffmpeg.count_frames_and_secs(str(movie))[0] == 12
