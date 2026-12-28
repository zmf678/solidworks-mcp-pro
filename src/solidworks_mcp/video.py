"""Off-screen H.264 renderer for the optional video extra. No SolidWorks dependency."""

import base64
import math
import subprocess
import tempfile

from .errors import SolidWorksError
from .scene import transform


def options(duration_s, fps, width, height, mode):
    if mode not in {"both", "motion", "explode"}:
        raise SolidWorksError("Select both, motion or explode.")
    if not (
        0 < duration_s <= 300
        and 1 <= fps <= 60
        and 128 <= width <= 4096
        and 128 <= height <= 4096
        and width % 2 == height % 2 == 0
    ):
        raise SolidWorksError("Use 0..300 seconds, 1..60 fps, even dimensions in 128..4096.")
    return dict(duration_s=duration_s, fps=fps, width=width, height=height, mode=mode)


def render_movie(path, scene, duration_s, fps, width, height, mode):
    try:
        import imageio_ffmpeg
        import moderngl as gl
        import numpy as np
    except ImportError as exc:
        raise SolidWorksError("Install the Pro video extra for MP4 rendering.") from exc
    if mode == "motion" and not scene["motion"]:
        raise SolidWorksError("Specify motion groups.")
    if mode == "explode" and not scene["steps"]:
        raise SolidWorksError("Specify explosion steps.")
    if not scene["motion"] and not scene["steps"]:
        raise SolidWorksError("No animation channels.")
    ctx = gl.create_standalone_context(require=330)
    try:
        program = ctx.program(
            vertex_shader="""#version 330
        in vec3 position; in vec3 normal; uniform mat3 matrix; uniform vec3 shift;
        uniform vec3 scale;out vec3 n;
        void main(){n=matrix*normal;gl_Position=vec4((matrix*position+shift)*scale,1.);}
        """,
            fragment_shader="""#version 330
        in vec3 n;uniform vec3 tint;out vec4 color;
        void main(){vec3 N=normalize(n);vec3 L=normalize(vec3(-.6,.8,.65));
        float d=max(0.,dot(N,L));float h=pow(max(dot(N,normalize(L+vec3(0,0,1))),0.),28.);
        color=vec4(tint*(.62+.55*d+.12*N.y)+.31*h,1.);}
        """,
        )
        objects = {}
        for key, mesh in scene["meshes"].items():
            buf = ctx.buffer(base64.b64decode(mesh["f32le"]))
            objects[key] = ctx.vertex_array(program, [(buf, "3f 3f", "position", "normal")])
        frame = ctx.simple_framebuffer((width, height), components=3)
        ctx.enable(gl.DEPTH_TEST)
        frame.use()
        a, b = -0.69, 0.35
        ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
        view = np.array([[ca, 0, -sa], [-sa * sb, cb, -ca * sb], [sa * cb, sb, ca * cb]])
        panels = ["explode", "motion"] if mode == "both" else [mode]
        count = max(2, round(fps * duration_s))
        cmd = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
            "-an",
            "-vf",
            "vflip",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ]
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stderr=err, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            try:
                for step in range(count):
                    t = step / (count - 1)
                    amount = len(scene["steps"]) * min(1.0, (1 - abs(2 * t - 1)) * 1.35)
                    frame.clear(0.955, 0.967, 0.975)
                    w = width // len(panels)
                    for j, panel in enumerate(panels):
                        ctx.viewport = (w * j, 0, w, height)
                        bound = scene["bounds"][panel]
                        fit = 1.94 * min(w, height) / bound["diameter"]
                        program["scale"].value = (fit / w, fit / height, -0.94 / bound["diameter"])
                        for node in scene["instances"]:
                            if panel == "motion" and scene["motion"] and not node["drive"]:
                                continue
                            cols, pos = transform(node, amount, t, panel)
                            program["matrix"].write((np.array(cols) @ view.T).astype("f4").tobytes())
                            program["shift"].value = tuple(view @ (np.array(pos) - bound["center"]))
                            program["tint"].value = tuple(node["color"])
                            objects[node["mesh"]].render()
                    proc.stdin.write(frame.read(components=3, alignment=1))
                proc.stdin.close()
                status = proc.wait(timeout=120)
            except BaseException:
                proc.kill()
                proc.wait()
                raise
            finally:
                if not proc.stdin.closed:
                    proc.stdin.close()
            if status:
                err.seek(0)
                raise SolidWorksError(err.read(512).decode(errors="replace"))
        return dict(frames=count, fps=fps, width=width, height=height, duration_s=count / fps)
    finally:
        ctx.release()
