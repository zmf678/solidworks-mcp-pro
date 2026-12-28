# SolidWorks MCP Pro 0.22 · 装配工作流

This release adds 20 tools. The [capability manifest](../src/solidworks_mcp/capabilities.json) lists all 108 signatures. The existing import path stays `solidworks_mcp`. Use a separate environment for this distribution and the upstream package, since both contain that module.

本版本保留原有 88 个工具的参数顺序与默认值，增加 20 个工具。原生 CAD 接口经过离线模拟验证，本版本未进行 SolidWorks 实机验收。请先对工程副本核对结果。

## Install and identify / 安装与识别

In a checkout of this release, run the following in PowerShell.

```powershell
uv sync --frozen --extra video
.\.venv\Scripts\python.exe -I -m solidworks_mcp.server --info
```

The optional video extra installs NumPy, ModernGL and imageio-ffmpeg. Omit it for CAD, JSON and HTML only. Use the absolute path of this checkout's interpreter in your MCP client. Codex example for a checkout in C:\CAD follows.

```toml
[mcp_servers.solidworks]
command = 'C:\CAD\solidworks-mcp-pro\.venv\Scripts\python.exe'
args = ["-I", "-m", "solidworks_mcp.server"]
startup_timeout_sec = 60
tool_timeout_sec = 600
```

`get_server_info` reports version, repository, available Git revision and tool names without connecting to CAD. The expected distribution is `solidworks-mcp-pro`. `get_status` also reads the connected SolidWorks revision, current and active document tokens. A token is session-local. Reopen or explicitly activate the intended document after a disconnect. The older `--selftest` runs live CAD operations and is separate from `--info`.

## 批量装配 / Resumable insertion

Use a saved assembly for resumption across MCP restarts. Pass a unique task ID for a new operation and the same ID and rows for a retry. The following is an example argument object for `insert_components`.

```json
{
  "task_id": "training-gearbox-01",
  "chunk_size": 16,
  "items": [
    {"id":"housing","path":"C:/CAD/base.SLDPRT","fixed":true},
    {"id":"pinion","path":"C:/CAD/shaft.SLDPRT","rotation_deg":[90,0,0],"fixed":false},
    {"id":"wheel","path":"C:/CAD/gear.SLDPRT","position_mm":[155,0,0],"rotation_deg":[90,0,0],"fixed":false}
  ]
}
```

- Each row accepts a referenced `configuration`. Rotations apply X, Y, Z in order about the part origin. `insert_component` also accepts initial rotation and configuration. `list_components(lightweight=true)` skips boxes and mates. Set `include_transforms=false` to omit placement.
- `get_task_status(task_id)` reads an atomic JSON receipt from `~/.solidworks-mcp-pro/jobs` or `SOLIDWORKS_MCP_STATE_DIR/jobs`. It reports the committed rows and in-flight chunk even when the COM worker is busy. Receipts include local names and file references. Keep them local. CAD documents are not saved automatically.
- On a failure the current chunk is rolled back and prior chunks remain. A timeout may leave a COM call running. Inspect the receipt before retrying. A blocked request requires reconciling the residual instances. A missing or changed previously committed instance is reported, never silently duplicated. Rebuild and save at suitable checkpoints.
- 只对同一装配、同一配置和同一请求重用任务 ID。原装配未保存时，任务标识只对当前会话有效。COM 断开后需要重新选择目标。错误码、失败阶段和残留实例用于判断是否可以重试。

## 配合与验收 / Mates and acceptance

1. Place both shafts, constrain the radial and axial positions with the existing `add_mate` tool and leave the shaft rotation free. Set the tooth phase before coupling. Use `add_lock_mate` for shaft attachments.
2. Call `add_gear_mate` with the two component names, cylindrical selectors such as `@15,60,0` in local coordinates or `axis:Axis1`, and the two tooth counts. Inspect the actual direction in a motion test. A gear mate represents a constraint, independently of tooth contact.
3. `add_angle_driver` takes a component, a planar face, an assembly plane and an initial angle. Pass the returned dimension name to `check_motion`. Example for a 30/120 pair with both positive axes along assembly Z and a 90° initial angle follows.

```json
{
  "dimension_name":"D1@Drive",
  "values":[30,60,90,120,150],
  "watch":[
    {"component":"shaft-1","axis":[0,0,1],"ratio":1},
    {"component":"gear-1","axis":[0,0,1],"ratio":-0.25}
  ],
  "must_move":["gear-1"],
  "must_stay":["base-1"],
  "angle_tolerance_deg":0.01,
  "center_tolerance_mm":0.01
}
```

A watch ratio is the signed component rotation per degree of drive dimension. Axis vectors are in the assembly frame. Use `point_mm` for an on-axis point in the part frame if the local origin is offset. Sample often enough to keep each angular increment below 180°. With no expected motion, `motion_ok` is null. A bad direction, unexpected fixed-part movement or centre drift fails the requested audit. A rebuild or restore failure has a distinct code. `check_interference` exposes `include_multibody` and `treat_subassemblies_as_components` and reports the chosen scope. Exact touching is excluded.

以 90° 为初始驱动角，改到 120° 时输入轴相对转动 +30°，外啮合输出轴应为 −7.5°。方向、比值、复位需要各自核对，不能用干涉结果代替。

## 零件 / Native features

- `profile_feature` combines closed polygon, arc, spline and circular contours. A signed start offset and positive depth act along the plane normal, including in cut mode. Complex profile geometry is fixed. For example, an outer 40 mm circle and inner 20 mm circle are `[{"circle":[0,0,20]},{"circle":[0,0,10]}]`.
- `add_axis_pattern` accepts a named reference axis or X/Y/Z and the centre of a coaxial cylinder.
- `add_helical_gear` uses a normal module, positive helix magnitude, handedness and optional per-flank thinning. A single solid blank can be supplied with `existing_blank=true`. For the 155 mm example, use module 2, helix 14.59255°, 30 teeth left, 120 teeth right, widths 70 and 65 mm, and a 1.5° phase on the large gear. Set both `mate_teeth` and `center_distance_mm` for centre verification. The approximation uses a sampled involute and simplified root. It does not certify manufacturing tolerances.
- `add_bearing` builds 7206AC and 7208AC as schematic multibody parts. `insert_standard_part` creates and places bearings, nominal hex bolts, nuts, washers and round-ended keys. It uses a new file path and does not overwrite existing parts. Thread flanks and internal bearing dynamics are omitted. Use existing thread tools where a real thread is required.

## 配置、爆炸、制图 / Configurations and drawings

- `manage_configurations` accepts list, create, activate, suppress, unsuppress and isolate. Specify exact top-level instances. With create, `components` is an optional allowlist. Repeated activation is idempotent.
- `create_exploded_view` takes signed translations such as `[{"axis":"y","distance_mm":240,"components":["lid-1"]}]`. Optionally supply a placement task ID to resolve its business IDs. Create in an unused configuration. The tool checks cumulative offsets to 0.01 mm and protects existing explosions. Use `exploded_view` to inspect, expand and collapse. Rotation-only or custom-axis views need manual review.
- `custom_properties` reads or updates unlinked text fields. `assembly_bom` reports top-level unsuppressed components grouped by item property or instance mapping. Drawing codes, part paths and quantities remain separate. This report does not renumber native BOM rows.
- `make_assembly_drawing` uses a saved assembly and a matching A0–A4 template. First-angle views, a top-level BOM, auto balloons and one optional section are supported. Pass `scale:[1,1]` for full size, and `section:{"start_mm":[0,-70],"end_mm":[0,70],"at_mm":[320,200],"label":"A"}` for an example cut. Check view spacing and annotations against the actual drawing template. Save to a fresh .slddrw or .pdf path.

## 同屏导出 / Presentation

`export_scene` extracts each unique visible part/configuration mesh once. Coordinates are in mm. The same capture can produce an offline WebGL 2 viewer and a silent H.264 MP4 outside the COM thread. For a single format use `export_interactive_3d` or `export_animation`. MP4 needs a working standalone OpenGL 3.3 context and the video extra. The viewer and MP4 animate specified signed revolutions. They do not run the mate solver.

```json
{
  "path":"C:/CAD/demo.json",
  "interactive_path":"C:/CAD/demo.html",
  "animation_path":"C:/CAD/demo.mp4",
  "steps":[{"axis":"y","distance_mm":240,"components":["lid-1"]}],
  "motion":[
    {"components":["shaft-1"],"axis":[0,0,1],"pivot_mm":[0,0,0],"turns":4},
    {"components":["gear-1"],"axis":[0,0,1],"pivot_mm":[155,0,0],"turns":-1}
  ]
}
```

Omit steps to use native translation steps. Each motion group uses one pivot in world mm. The right panel includes the named groups, so add attached components to their shaft group. The exporter refuses a mismatched part configuration to avoid substituting the wrong mesh. The JSON and HTML contain geometry and instance names and should be shared with the same care as CAD files.

## Offline checks

```powershell
uv sync --frozen --extra dev --extra video
uv run --no-sync pytest -m "not solidworks"
$env:SW_PRO_OFFLINE_VIDEO="1"
uv run --no-sync pytest tests/test_pro_scene.py
```

The optional movie test uses two triangles only. Assembly state, document disconnects, mate failure paths and drawings use simulated COM data. No customer geometry or absolute project paths are required.
