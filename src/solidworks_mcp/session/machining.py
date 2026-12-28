"""Closed profiles shared by extrusion, cut, revolved races and involute lofts."""

import math
import os

from .. import binding
from ..errors import OperationError, SolidWorksError
from ..kinematics import vector
from ..mechanical import bearing_plan, gear_plan, hardware, rectangle


def _uv(point):
    if len(point) != 2 or not all(math.isfinite(c) for c in point):
        raise SolidWorksError("Expected [u,v] in mm.")
    return (point[0] * 0.001, point[1] * 0.001, 0.0)


class MachiningMixin:
    def _profile_loop(self, sk, loop):
        if isinstance(loop, dict):
            if set(loop) != {"circle"}:
                raise SolidWorksError("Circle format: {circle:[u,v,radius]}.")
            u, v, r = vector(loop["circle"])
            if r <= 0:
                raise SolidWorksError("Positive radius required.")
            return [sk.CreateCircleByRadius(*_uv([u, v]), r / 1000)]
        if len(loop) < 2:
            raise SolidWorksError("Too few profile points.")
        start = _uv(loop[0])
        prev = start
        edges = []
        for value in loop[1:]:
            if isinstance(value, dict) and "arc" in value:
                center = _uv(value["center"])
                end = _uv(value["arc"])
                if not math.isclose(math.dist(prev, center), math.dist(end, center), abs_tol=1e-8):
                    raise SolidWorksError("Unequal arc endpoint radii.")
                seg = sk.CreateArc(*center, *prev, *end, 1 if value.get("ccw", True) else -1)
            elif isinstance(value, dict) and value.get("spline"):
                pts = [prev, *map(_uv, value["spline"])]
                end = pts[-1]
                seg = sk.CreateSpline2(self._doubles([x for p in pts for x in p]), False)
            else:
                end = _uv(value)
                seg = sk.CreateLine(*prev, *end)
            edges.append(seg)
            prev = end
        if math.dist(prev, start) > 1e-10:
            edges.append(sk.CreateLine(*prev, *start))
        if len(edges) < 2:
            raise SolidWorksError("A profile must enclose an area.")
        return edges

    def _multi_sketch(self, plane, loops, axis=None, offset=0.0):
        if not loops:
            raise SolidWorksError("No closed loops supplied.")
        self._require_part()
        model = self._model
        ref, created = self._plane_at(plane, offset)
        sk = binding.wrap(model.SketchManager, self._mod.ISketchManager)
        model.ClearSelection2(True)
        if not ref.Select2(False, 0):
            raise SolidWorksError("Cannot select profile plane.")
        sk.InsertSketch(True)
        try:
            sk.AddToDB = True
            segments = [edge for loop in loops for edge in self._profile_loop(sk, loop)]
            if axis is not None:
                segments.append(sk.CreateCenterLine(*_uv(axis[0]), *_uv(axis[1])))
            if not all(segments):
                raise SolidWorksError("Could not construct a profile edge.")
            sk.AddToDB = False
            if not self._fix_sketch(sk, segments)["fully_defined"]:
                raise SolidWorksError("Profile is under-defined.")
        finally:
            sk.AddToDB = False
            model.ClearSelection2(True)
            sk.InsertSketch(True)
        return ref if created else None

    def _machined(self, feat, name, **info):
        if feat is None:
            raise SolidWorksError(f"{name}: SolidWorks rejected this feature.")
        result = self._finish_feature(binding.wrap(feat, self._mod.IFeature), name, **info)
        if not result["rebuild_ok"] or result["mass_properties"]["volume_mm3"] <= 0:
            raise SolidWorksError(f"{name}: no valid rebuilt solid.")
        return result

    def profile_feature(self, loops, depth_mm, plane="front", start_mm=0.0, cut=False, merge=True, name="Profile"):
        if depth_mm <= 0 or not math.isfinite(depth_mm) or not math.isfinite(start_mm):
            raise SolidWorksError("Use positive depth and finite start offset.")
        self._multi_sketch(plane, loops)
        mgr = binding.wrap(self._model.FeatureManager, self._mod.IFeatureManager)
        common = [
            True,
            False,
            cut,
            0,
            0,
            depth_mm / 1000,
            0.0,
            False,
            False,
            False,
            False,
            0.0,
            0.0,
            False,
            False,
            False,
            False,
        ]
        start = [3 if start_mm else 0, abs(start_mm) * 0.001, start_mm < 0]
        if cut:
            f = mgr.FeatureCut4(*common, False, True, True, False, False, False, *start, False)
        else:
            f = mgr.FeatureExtrusion3(*common, merge, True, True, *start)
        return self._machined(f, name, fully_defined=True, loop_count=len(loops))

    def _turn_loops(self, loops, name, plane="front", axis=((0, -10), (0, 10)), merge=False):
        self._multi_sketch(plane, loops, axis=axis)
        fm = binding.wrap(self._model.FeatureManager, self._mod.IFeatureManager)
        f = fm.FeatureRevolve2(
            True,
            True,
            False,
            False,
            False,
            False,
            0,
            0,
            2 * math.pi,
            0.0,
            False,
            False,
            0.0,
            0.0,
            0,
            0.0,
            0.0,
            merge,
            True,
            True,
        )
        return self._machined(f, name)

    def add_axis_pattern(self, feature_name, count, axis="y", center_mm=None, name="AxisPattern"):
        self._require_part()
        model = self._model
        if count < 2 or count > 10000:
            raise SolidWorksError("Pattern count must be 2..10000.")
        center = vector(center_mm if center_mm is not None else [0, 0, 0])
        model.ClearSelection2(True)
        selected = False
        if axis.startswith("axis:"):
            feat = self._history_feature(axis[5:])
            selected = feat.GetTypeName2() == "RefAxis" and feat.Select2(False, 1)
        elif axis in ("x", "y", "z"):
            i = "xyz".index(axis)
            for face in self._solid_body().GetFaces() or []:
                s = binding.wrap(binding.wrap(face, self._mod.IFace2).GetSurface(), self._mod.ISurface)
                if not s or not s.IsCylinder():
                    continue
                params = s.CylinderParams
                if abs(params[3 + i]) > 1 - 1e-8 and all(
                    abs(1000 * params[j] - center[j]) < 0.001 for j in range(3) if j != i
                ):
                    selected = binding.wrap(face, self._mod.IEntity).Select4(True, self._select_data(1))
                    if selected:
                        break
        if not selected:
            raise SolidWorksError("Provide axis:Name or an axis through a cylindrical face centre.")
        ext = binding.wrap(model.Extension, self._mod.IModelDocExtension)
        if not ext.SelectByID2(feature_name, "BODYFEATURE", 0.0, 0.0, 0.0, True, 4, None, 0):
            model.ClearSelection2(True)
            raise SolidWorksError(f"Cannot select seed {feature_name}.")
        fm = binding.wrap(model.FeatureManager, self._mod.IFeatureManager)
        f = fm.FeatureCircularPattern4(count, math.tau / count, False, "", True, False, False)
        return self._machined(f, name, instances=count, seed=feature_name)

    def add_helical_gear(
        self,
        teeth,
        module_mm,
        helix_deg,
        hand,
        width_mm,
        bore_mm=0.0,
        pressure_deg=20.0,
        phase_deg=0.0,
        allowance_mm=0.0,
        sections=7,
        mate_teeth=None,
        center_distance_mm=None,
        existing_blank=False,
        name="HelicalGear",
    ):
        plan = gear_plan(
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
        )
        self._require_part()
        if existing_blank and bore_mm:
            raise SolidWorksError("An existing blank supplies its own bore.")
        root = plan["root_diameter_mm"] / 2
        if not existing_blank:
            if self._part_bodies():
                raise SolidWorksError("Use an empty part, or explicitly set existing_blank.")
            self._turn_loops([rectangle(bore_mm / 2, -width_mm / 2, root, width_mm / 2)], name + "_Blank")
        if len(self._part_bodies()) != 1:
            raise SolidWorksError("A single root-diameter blank is required.")
        before = self.get_mass_properties()["mass_properties"]["volume_mm3"]
        names = []
        planes = []
        for h, profile in plan.pop("layers"):
            ref = self._multi_sketch("top", [profile], offset=h)
            if ref is not None:
                planes.append(ref)
            sketch = binding.wrap(self._model.FeatureByPositionReverse(0), self._mod.IFeature)
            if sketch.GetTypeName2() != "ProfileFeature":
                raise SolidWorksError("Cannot identify tooth section.")
            names.append(sketch.Name)
        seed = self.loft_sketches(names, name + "_Tooth")
        for pl in planes:
            if pl.Select2(False, 0):
                self._model.BlankRefGeom()
        tooth = seed["mass_properties"]["volume_mm3"] - before
        if (
            not seed["rebuild_ok"]
            or not math.isclose(tooth, plan["tooth_volume_mm3"], rel_tol=0.03)
            or len(self._part_bodies()) != 1
        ):
            raise SolidWorksError("Single tooth volume outside 3% of involute integral. Check the blank.")
        result = self.add_axis_pattern(seed["feature"], teeth, "y", name=name)
        if (
            not math.isclose(result["mass_properties"]["volume_mm3"] - before, teeth * tooth, rel_tol=0.005)
            or len(self._part_bodies()) != 1
        ):
            raise SolidWorksError("Pattern volume does not match the measured seed and tooth count.")
        result.update(
            plan,
            hand=hand,
            teeth=teeth,
            sections=sections,
            approximation="sampled involute, lofted flanks and simplified roots",
        )
        return result

    def add_bearing(self, model, name="Bearing"):
        plan = bearing_plan(model)
        self._require_part()
        if self._part_bodies():
            raise SolidWorksError("Use a new empty part for the bearing.")
        for suffix, q in zip(["Outer", "Inner"], plan["rings"], strict=True):
            self._turn_loops([q], name + "_" + suffix)
        self._turn_loops(plan["cage"], name + "_Rails")
        rr = plan["rr"]
        self.profile_feature(plan["posts"], 2 * rr + 1, "top", -rr - 0.5, name=name + "_Posts")
        if len(self._part_bodies()) != 3:
            raise SolidWorksError("Bearing cage did not merge as expected.")
        base = self.get_mass_properties()["mass_properties"]["volume_mm3"]
        for i, (q, axis) in enumerate(plan["balls"], 1):
            step = self._turn_loops([q], name + f"_Ball{i}", "top", axis)
            if not math.isclose(
                step["mass_properties"]["volume_mm3"], base + i * 4 * math.pi * rr**3 / 3, rel_tol=0.0002
            ):
                raise SolidWorksError(f"Rolling element {i} failed volume check.")
        count = len(plan["balls"])
        if (
            len(self._part_bodies()) != 3 + count
            or math.dist(step["mass_properties"]["bounding_box_mm"]["size_mm"], plan["envelope"]) > 0.01
        ):
            raise SolidWorksError("Bearing body count or envelope mismatch.")
        step.update(model=model, balls=count, bore_mm=plan["bore_mm"], approximation="schematic races, cage and balls")
        return step

    def _hardware(self, kind, size, length):
        q = hardware(kind, size, length)
        if kind == "bearing":
            return self.add_bearing(size)
        if kind == "key":
            return self.add_extruded_slot([0, -q["k"]], [0, q["k"]], q["w"], q["h"], name="ParallelKey")
        if kind == "washer":
            inner, outer, h = q["washer"]
            return self.add_revolved_profile(rectangle(inner, 0, outer, h), name="Washer")
        if kind == "nut":
            return self.profile_feature([q["hex"], {"circle": [0, 0, q["r"]]}], q["nut"], "top", name="HexNut")
        self._turn_loops([rectangle(0, -length, q["r"], 0)], "Shank")
        return self.profile_feature([q["hex"]], q["head"], "top", name="HexHead")

    def insert_standard_part(self, kind, size, path, length_mm=0.0, position_mm=None, rotation_deg=None, fixed=None):
        self._require_assembly()
        target = os.path.abspath(path)
        if not path.lower().endswith(".sldprt") or os.path.exists(target):
            raise SolidWorksError("Provide a new .sldprt path. Reuse an existing file via insert_component.")
        pos = vector([0] * 3 if position_mm is None else position_mm)
        angles = vector([0] * 3 if rotation_deg is None else rotation_deg)
        hardware(kind, size, length_mm)
        assembly = self._model
        try:
            self.new_part()
            res = self._hardware(kind, size, length_mm)
            if not res["rebuild_ok"]:
                raise SolidWorksError("Hardware rebuild failed.")
            self.save_part(target)
        finally:
            created = self._model
            self._model = assembly
            if created is not None and created is not assembly:
                self._sw.CloseDoc(created.GetTitle())
            self._require_model()
        try:
            placed = self.insert_component(target, *pos, fixed, *angles)
        except OperationError as exc:
            exc.details.update(saved_path=target, side_effects=True, retry_safe=False)
            raise
        return dict(
            **placed, kind=kind, size=size, path=target, approximation="nominal geometry, no individual thread flanks"
        )
