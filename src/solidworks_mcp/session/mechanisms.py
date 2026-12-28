"""Selection protocols for gear, rigid lock, and assembly-plane angle mates."""

import math

from .. import binding
from ..constants import SW_ADD_MATE_NO_ERROR, SW_MATE_ALIGN_CLOSEST
from ..errors import OperationError, SolidWorksError


class MechanismMixin:
    def _select_data(self, mark):
        mgr = binding.wrap(self._model.SelectionManager, self._mod.ISelectionMgr)
        data = binding.wrap(mgr.CreateSelectData(), self._mod.ISelectData)
        data.Mark = mark
        return data

    def _select_gear_axis(self, comp, selector, sd):
        if selector.startswith("axis:"):
            feat = binding.wrap(comp.FeatureByName(selector[5:]), self._mod.IFeature)
            if feat is None or feat.GetTypeName2() != "RefAxis":
                raise SolidWorksError(f"Missing reference axis {selector} on {comp.Name2}.")
            return feat.Select2(True, 1)
        face, _ = self._component_face(comp, selector)
        if not binding.wrap(face.GetSurface(), self._mod.ISurface).IsCylinder():
            raise SolidWorksError("Select a cylindrical face or axis:Name for each gear.")
        return binding.wrap(face, self._mod.IEntity).Select4(True, sd)

    def _assembly_plane(self, name):
        key = name.lower()
        for feat in self._iter_features():
            if feat.GetTypeName2() != "RefPlane":
                continue
            if feat.Name == name or (
                key in self._DEFAULT_PLANE_AXES
                and self._lies_along(self._plane_transform(feat), self._DEFAULT_PLANE_AXES[key])
            ):
                return feat
        raise SolidWorksError(f"Missing assembly plane {name}.")

    def _mechanical_mate(self, kind, parts, selectors, name, flip=False, ratio=(1, 1), angle=0.0):
        asm = self._require_assembly()
        if len({p.Name2 for p in parts}) != len(parts):
            raise SolidWorksError("Choose different components.")
        before = {m.Name for m in self._mates()}
        if name and name in before:
            raise SolidWorksError("Mate name already used.")
        poses = [(c, self._transform_data(c)) for c in self._components(asm) if not c.IsSuppressed()]
        model = self._model
        model.ClearSelection2(True)
        sd = self._select_data(1)
        number = {"gear": 10, "lock": 16, "plane_angle": 6}[kind]
        radians = math.radians(angle)
        try:
            if kind == "lock":
                for part in parts:
                    if not part.Select4(True, sd, False):
                        raise SolidWorksError(f"Cannot select {part.Name2}.")
            elif kind == "gear":
                for part, key in zip(parts, selectors, strict=True):
                    if not self._select_gear_axis(part, key, sd):
                        raise SolidWorksError(f"Cannot select {key}.")
            else:
                plane = self._assembly_plane(selectors[0])
                face, _ = self._component_face(parts[0], selectors[1])
                if not binding.wrap(face.GetSurface(), self._mod.ISurface).IsPlane():
                    raise SolidWorksError("Angle driver needs a planar component face.")
                if not plane.Select2(False, 1) or not binding.wrap(face, self._mod.IEntity).Select4(True, sd):
                    raise SolidWorksError("Could not select assembly plane and face.")
            try:
                raw, status = asm.AddMate5(
                    number,
                    0 if kind == "gear" else SW_MATE_ALIGN_CLOSEST,
                    flip,
                    0.0,
                    0.0,
                    0.0,
                    *ratio,
                    radians,
                    radians,
                    radians,
                    False,
                    False,
                    0,
                    0,
                )
                model.ClearSelection2(True)
                if raw is None or status != SW_ADD_MATE_NO_ERROR or not model.ForceRebuild3(False):
                    raise SolidWorksError(f"{kind} failed (AddMate5 status {status}).")
                new = [m for m in self._mates() if m.Name not in before]
                if len(new) != 1 or new[0].IsSuppressed() or new[0].GetErrorCode2()[0]:
                    raise SolidWorksError(f"Cannot verify {kind} mate.")
                feat = new[0]
                if name:
                    feat.Name = name
                self._refuse_broken_mates()
                result = dict(ok=True, mate=feat.Name, mate_type=kind, components=[p.Name2 for p in parts])
                if kind == "plane_angle":
                    dim = self._mate_dimension(raw)
                    value = math.degrees(self._dimension(dim).SystemValue)
                    if abs(value - angle) > 0.01:
                        raise SolidWorksError(f"Angle reads {value:g}°.")
                    result.update(dimension=dim, angle_deg=value)
                elif kind == "gear":
                    definition = binding.wrap(feat.GetDefinition(), self._mod.IGearMateFeatureData)
                    # GearMateFeatureData reports the driven/driver tooth counts in reverse order to AddMate5.
                    observed = definition.GearRatioDenominator / definition.GearRatioNumerator
                    if not math.isclose(observed, ratio[0] / ratio[1], rel_tol=1e-6) or bool(
                        definition.Reverse
                    ) != bool(flip):
                        raise SolidWorksError("Gear ratio or reversal does not match the requested mate.")
                    result.update(ratio_magnitude=observed, reverse=bool(definition.Reverse), motion_verified=False)
                elif any(self._moved(original, c) for c, original in poses):
                    raise SolidWorksError("Lock unexpectedly changed the assembly pose.")
                return result
            except Exception as exc:
                try:
                    self._undo_mate(asm, before, poses)
                    if {m.Name for m in self._mates()} != before or any(
                        self._moved(original, c) for c, original in poses
                    ):
                        raise SolidWorksError("Changed components or mates remain.")
                except Exception as undo:
                    raise OperationError(
                        "ROLLBACK_INCOMPLETE",
                        str(exc),
                        stage="mate",
                        target=name,
                        side_effects=True,
                        cleanup_error=str(undo),
                    ) from exc
                raise
        finally:
            model.ClearSelection2(True)

    def add_gear_mate(
        self, driver, driver_axis, driven, driven_axis, driver_teeth, driven_teeth, reverse=False, name=""
    ):
        if min(driver_teeth, driven_teeth) < 1:
            raise SolidWorksError("Positive tooth counts required.")
        asm = self._require_assembly()
        return self._mechanical_mate(
            "gear",
            [self._component_by_name(asm, n) for n in (driver, driven)],
            [driver_axis, driven_axis],
            name,
            reverse,
            (driver_teeth, driven_teeth),
        )

    def add_lock_mate(self, comp_a, comp_b, name=""):
        asm = self._require_assembly()
        return self._mechanical_mate("lock", [self._component_by_name(asm, n) for n in (comp_a, comp_b)], [], name)

    def add_angle_driver(self, component, face, plane, angle_deg=90.0, flip=False, name=""):
        if not 0.0 < angle_deg < 180.0:
            raise SolidWorksError("Initial angle must be between 0 and 180 degrees.")
        comp = self._component_by_name(self._require_assembly(), component)
        return self._mechanical_mate("plane_angle", [comp], [plane, face], name, flip, angle=angle_deg)
