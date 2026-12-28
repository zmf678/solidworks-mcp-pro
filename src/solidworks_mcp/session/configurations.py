"""Native configurations and reversible translation-only exploded views."""

import math
from collections import defaultdict

from .. import binding
from ..errors import OperationError, SolidWorksError


def explosion_plan(rows, available):
    if not rows:
        raise SolidWorksError("At least one explosion step is required.")
    moves = defaultdict(lambda: [0.0, 0.0, 0.0])
    stages = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"axis", "distance_mm", "components"}:
            raise SolidWorksError("Each step needs axis, distance_mm and components.")
        names = row["components"]
        axis = str(row["axis"]).lower()
        d = float(row["distance_mm"])
        if axis not in ("x", "y", "z") or not d or not math.isfinite(d):
            raise SolidWorksError("Use x, y or z and a signed, finite nonzero distance_mm.")
        if not isinstance(names, list) or not names or len(set(names)) != len(names) or set(names) - available.keys():
            raise SolidWorksError(f"Missing, suppressed or duplicate instance in {names}.")
        index = "xyz".index(axis)
        for n in names:
            moves[n][index] += d
        stages.append((names, index, d))
    return stages, dict(moves)


class ConfigurationMixin:
    def _active_config(self):
        return binding.wrap(self._model.GetActiveConfiguration(), self._mod.IConfiguration)

    def _activate_config(self, name):
        if self._active_config().Name != name:
            self._model.ShowConfiguration2(name)
            if self._active_config().Name != name:
                raise SolidWorksError(f"Could not activate configuration '{name}'.")

    def _set_suppression(self, items, flag):
        picked = [c for c in items if bool(c.IsSuppressed()) != flag]
        if not picked:
            return
        model = self._model
        model.ClearSelection2(True)
        try:
            sd = self._select_data(0)
            for c in picked:
                if not c.Select4(True, sd, False):
                    raise SolidWorksError(f"Cannot select {c.Name2}.")
            if not (model.EditSuppress2() if flag else model.EditUnsuppress2()):
                raise SolidWorksError("Component suppression failed.")
        finally:
            model.ClearSelection2(True)

    def manage_configurations(self, action="list", name="", components=None):
        asm = self._require_assembly()
        model = self._model
        configs = list(model.GetConfigurationNames() or [])
        original = self._active_config().Name
        if action not in {"list", "create", "activate", "suppress", "unsuppress", "isolate"}:
            raise SolidWorksError("Unknown configuration action.")
        if action == "create" and (not name or name.casefold() in {n.casefold() for n in configs}):
            raise SolidWorksError("Choose a unique configuration name.")
        if action not in {"list", "create"} and name and name not in configs:
            raise SolidWorksError(f"Configuration {name} does not exist.")
        created = False
        previous = {}
        try:
            if action == "create":
                cm = binding.wrap(model.ConfigurationManager, self._mod.IConfigurationManager)
                if not cm.AddConfiguration2(name, "", "", 0, "", name, True):
                    raise SolidWorksError("Configuration creation failed.")
                created = True
            if name and action != "list":
                self._activate_config(name)
            refs = {c.Name2: c for c in self._components(asm)}
            previous = {n: bool(c.IsSuppressed()) for n, c in refs.items()}
            expected = previous.copy()
            if action in {"suppress", "unsuppress", "isolate"} or (created and components is not None):
                requested = set(components or [])
                if not requested or requested - refs.keys():
                    raise SolidWorksError("Specify valid, exact top-level instance names.")
                for n in refs:
                    if action in {"create", "isolate"}:
                        expected[n] = n not in requested
                    elif n in requested:
                        expected[n] = action == "suppress"
                for flag in (False, True):
                    self._set_suppression([refs[n] for n in refs if expected[n] == flag], flag)
            if action != "list":
                if not model.ForceRebuild3(False):
                    raise SolidWorksError("Configuration failed to rebuild.")
                if any(bool(c.IsSuppressed()) != expected[n] for n, c in refs.items()):
                    raise SolidWorksError("Suppression readback failed.")
                if created:
                    self._active_config().AddRebuildSaveMark = True
            return dict(
                ok=True,
                active=self._active_config().Name,
                configurations=list(model.GetConfigurationNames()),
                enabled=[n for n, v in expected.items() if not v],
                suppressed=[n for n, v in expected.items() if v],
            )
        except Exception as exc:
            try:
                if not created and previous:
                    for b in (False, True):
                        self._set_suppression([refs[n] for n, x in previous.items() if x == b], b)
                self._activate_config(original)
                if created and not model.DeleteConfiguration2(name):
                    raise SolidWorksError("New configuration remains.")
            except Exception as undo:
                raise OperationError(
                    "ROLLBACK_INCOMPLETE",
                    str(exc),
                    target=name,
                    stage="configuration",
                    side_effects=True,
                    cleanup_error=str(undo),
                ) from exc
            raise

    def _exploded_locations(self, refs):
        result = {}
        for n, c in refs.items():
            collapsed = binding.wrap(c.GetSpecificTransform(True), self._mod.IMathTransform)
            expanded = binding.wrap(c.GetSpecificTransform(False), self._mod.IMathTransform)
            if not collapsed or not expanded:
                raise SolidWorksError(f"Missing placement for {n}.")
            result[n] = [
                round((x - y) * 1000, 6)
                for x, y in zip(expanded.ArrayData[9:12], collapsed.ArrayData[9:12], strict=True)
            ]
        return result

    def _explosion_steps(self, cfg):
        result = []
        for i in range(cfg.GetNumberOfExplodeSteps()):
            item = binding.wrap(cfg.GetExplodeStep(i), self._mod.IExplodeStep)
            direction, index = item.GetExplodeDirection(0)
            result.append(
                dict(
                    name=item.Name,
                    axis="xyz"[index] if direction is None and index in (0, 1, 2) else "custom",
                    distance_mm=item.ExplodeDistance * 1000 * (-1 if item.ReverseTranslationDirection else 1),
                    components=[binding.wrap(c, self._mod.IComponent2).Name2 for c in item.GetComponents() or ()],
                )
            )
        return result

    def create_exploded_view(self, steps, task_id=None):
        asm = self._require_assembly()
        cfg = self._active_config()
        if asm.GetExplodedViewNames2(cfg.Name):
            raise SolidWorksError("Use a configuration without an exploded view. Existing views are protected.")
        refs = {c.Name2: c for c in self._components(asm) if not c.IsSuppressed()}
        if task_id:
            from ..jobs import task_status

            receipt = task_status(task_id)
            if (
                not receipt["ok"]
                or receipt.get("status") != "completed"
                or receipt.get("document") != (self._model.GetPathName() or self._doc_token(self._model))
                or receipt.get("configuration") != cfg.Name
            ):
                raise SolidWorksError("Task does not match this assembly configuration.")
            steps = [{**r, "components": [receipt["results"][n]["name"] for n in r["components"]]} for r in steps]
        plan, offsets = explosion_plan(steps, refs)
        if not asm.CreateExplodedView():
            raise SolidWorksError("Could not create exploded view.")
        names = list(asm.GetExplodedViewNames2(cfg.Name) or [])
        try:
            if len(names) != 1:
                raise SolidWorksError("Cannot identify the new explosion.")
            # A fresh view can contain a default chain which moves every component.
            if cfg.GetNumberOfExplodeSteps() == 1:
                step = binding.wrap(cfg.GetExplodeStep(0), self._mod.IExplodeStep)
                if step.GetNumOfComponents() == len(refs) and abs(step.ExplodeDistance) < 1e-10:
                    cfg.DeleteExplodeStep(step.Name)
            if cfg.GetNumberOfExplodeSteps():
                raise SolidWorksError("Unrecognised initial explosion. No steps overwritten.")
            for sequence, (items, axis, dist) in enumerate(plan, 1):
                self._model.ClearSelection2(True)
                sd = self._select_data(1)
                for n in items:
                    if not refs[n].Select4(True, sd, False):
                        raise SolidWorksError(f"Cannot select {n}.")
                step, err = cfg.AddExplodeStep2(abs(dist) / 1000, axis, dist < 0, 0.0, -1, False, False, False, 0)
                if err or step is None or cfg.GetNumberOfExplodeSteps() != sequence:
                    raise SolidWorksError(f"Explode step {sequence} failed ({err}).")
            self._model.ClearSelection2(True)
            asm.ShowExploded2(True, names[0])
            actual = self._exploded_locations(refs)
            bad = [k for k, v in actual.items() if math.dist(v, offsets.get(k, [0, 0, 0])) > 0.01]
            if bad:
                raise SolidWorksError(f"Explosion position mismatch for {bad}.")
            return dict(ok=True, view=names[0], steps=len(plan), verified=len(actual), offsets_mm=actual)
        except Exception as exc:
            # Do not touch any other configuration. Only discard a newly created view.
            cleaned = False
            try:
                if len(names) == 1:
                    asm.ShowExploded2(False, names[0])
                    model = self._model
                    model.ClearSelection2(True)
                    ext = binding.wrap(model.Extension, self._mod.IModelDocExtension)
                    if ext.SelectByID2(names[0], "EXPLODEDVIEWS", 0.0, 0.0, 0.0, False, 0, None, 0):
                        ext.DeleteSelection2(0)
                    cleaned = not asm.GetExplodedViewNames2(cfg.Name)
            except Exception:
                cleaned = False
            raise OperationError(
                "EXPLODE_FAILED",
                str(exc),
                stage="explode",
                side_effects=not cleaned,
                retry_safe=cleaned,
                residual_views=[] if cleaned else names,
            ) from exc
        finally:
            self._model.ClearSelection2(True)

    def exploded_view(self, action="inspect", name=""):
        asm = self._require_assembly()
        cfg = self._active_config()
        names = list(asm.GetExplodedViewNames2(cfg.Name) or [])
        if action not in {"inspect", "expand", "collapse"}:
            raise SolidWorksError("Unknown exploded view action.")
        if action != "inspect":
            target = name or (names[0] if len(names) == 1 else "")
            if target not in names:
                raise SolidWorksError("Specify an existing exploded view name.")
            asm.ShowExploded2(action == "expand", target)
        offsets = self._exploded_locations({c.Name2: c for c in self._components(asm) if not c.IsSuppressed()})
        expanded = any(math.hypot(*v) > 0.0001 for v in offsets.values())
        if action != "inspect" and expanded != (action == "expand"):
            raise SolidWorksError("Exploded state did not change as requested.")
        return dict(
            ok=True,
            views=names,
            expanded=expanded,
            offsets_mm=offsets,
            steps=self._explosion_steps(cfg) if names else [],
        )
