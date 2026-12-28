"""Transactional component placement on the session STA."""

import os

from .. import binding
from ..constants import (
    SW_ADD_COMPONENT_CURRENT_CONFIG,
    SW_DELETE_ABSORBED,
    SW_DOC_ASSEMBLY,
    SW_DOC_PART,
    SW_OPEN_DOC_SILENT,
)
from ..errors import OperationError, SolidWorksError
from ..jobs import claim, digest, normalize, task_status, write_receipt


class BatchMixin:
    def _check_placement(self, comp, row):
        data = self._transform_data(comp)
        want = self._rotation_columns(*row["rotation_deg"]) + [u / 1000 for u in row["position_mm"]]
        if (
            os.path.normcase(comp.GetPathName()) != os.path.normcase(row["path"])
            or row["configuration"]
            and comp.ReferencedConfiguration != row["configuration"]
            or row["fixed"] is not None
            and bool(comp.IsFixed()) != row["fixed"]
            or any(abs(a - b) > 1e-9 for a, b in zip(data[:12], want, strict=True))
        ):
            raise SolidWorksError(f"Unexpected file, configuration, fixation or transform for {row['id']}.")

    def _remove_inserted(self, asm, created, before):
        model = self._model
        errs = []
        for comp in reversed(created):
            try:
                if comp.Name2 in before:
                    raise SolidWorksError("Refusing to remove a pre-existing instance.")
                model.ClearSelection2(True)
                sm = binding.wrap(model.SelectionManager, self._mod.ISelectionMgr)
                if not comp.Select4(False, sm.CreateSelectData(), False):
                    raise SolidWorksError("Cannot select the inserted instance.")
                ext = binding.wrap(model.Extension, self._mod.IModelDocExtension)
                if not ext.DeleteSelection2(SW_DELETE_ABSORBED):
                    raise SolidWorksError("DeleteSelection2 failed.")
            except Exception as exc:
                errs.append(str(exc))
        try:
            model.ClearSelection2(True)
            if not model.ForceRebuild3(False):
                errs.append("Rollback rebuild failed.")
            after = {c.Name2 for c in self._components(asm)}
            if not before <= after:
                errs.append("Pre-existing component list changed.")
            return sorted(after - before), errs
        except Exception as exc:
            return None, [*errs, str(exc)]

    def _insert_chunk(self, asm, rows, loaded, before, boxes):
        created = []
        stage = "load"
        entries = {}
        try:
            for row in rows:
                key = row["id"]
                path = row["path"]
                canonical = os.path.normcase(path)
                if canonical not in loaded:
                    stage = "load"
                    title = self._model.GetTitle()
                    typ = SW_DOC_PART if path.lower().endswith(".sldprt") else SW_DOC_ASSEMBLY
                    try:
                        result = self._sw.OpenDoc6(path, typ, SW_OPEN_DOC_SILENT, "", 0, 0)
                        if isinstance(result, tuple) and (result[0] is None or result[1]):
                            raise SolidWorksError(f"OpenDoc6 failed for {path} ({result[1]}).")
                    finally:
                        self._sw.ActivateDoc3(title, True, 0, 0)
                    loaded.add(canonical)
                stage = "insert"
                comp = binding.wrap(
                    asm.AddComponent5(path, SW_ADD_COMPONENT_CURRENT_CONFIG, "", False, "", 0.0, 0.0, 0.0),
                    self._mod.IComponent2,
                )
                if comp is None:
                    raise SolidWorksError(f"AddComponent5 returned None for {path}.")
                created.append(comp)
                if row["configuration"]:
                    stage = "configuration"
                    comp.ReferencedConfiguration = row["configuration"]
                stage = "position"
                self._apply_transform(comp, *row["position_mm"], *row["rotation_deg"])
                stage = "fix"
                if row["fixed"] is None:
                    row["fixed"] = not before and len(created) == 1
                if row["fixed"]:
                    self._fix_component(asm, comp)
                elif comp.IsFixed():
                    sm = binding.wrap(self._model.SelectionManager, self._mod.ISelectionMgr)
                    if not comp.Select4(False, sm.CreateSelectData(), False):
                        raise SolidWorksError("Cannot float instance.")
                    asm.UnfixComponent()
                    self._model.ClearSelection2(True)
            stage = "rebuild"
            if not self._model.ForceRebuild3(False):
                raise SolidWorksError("Batch rebuild failed.")
            stage = "readback"
            for row, comp in zip(rows, created, strict=True):
                key = row["id"]
                self._check_placement(comp, row)
                entry = (
                    self._component_entry(comp)
                    if boxes
                    else {"name": comp.Name2, "fixed": bool(comp.IsFixed()), **self._placement(comp)}
                )
                if entry.get("problem"):
                    raise SolidWorksError(entry["problem"])
                entries[key] = {**entry, "configuration": comp.ReferencedConfiguration}
            return entries
        except Exception as exc:
            left, problems = self._remove_inserted(asm, created, before)
            clean = left == [] and not problems
            raise OperationError(
                "INSERT_FAILED" if clean else "ROLLBACK_INCOMPLETE",
                f"{key}: {stage} failed: {exc}",
                stage=stage,
                target=key,
                side_effects=not clean,
                retry_safe=clean,
                residual_instances=left,
                cleanup_errors=problems,
            ) from exc

    def insert_component(
        self,
        path: str,
        x_mm: float = 0.0,
        y_mm: float = 0.0,
        z_mm: float = 0.0,
        fixed: bool | None = None,
        rx_deg: float = 0.0,
        ry_deg: float = 0.0,
        rz_deg: float = 0.0,
        configuration: str = "",
    ) -> dict:
        if not path.lower().endswith((".sldprt", ".sldasm")):
            raise SolidWorksError(f"insert_component takes a .sldprt or a .sldasm (got '{path}').")
        asm = self._require_assembly()
        if not os.path.isfile(path):
            raise SolidWorksError(f"Part not found: {path}")
        rows = normalize(
            [
                dict(
                    path=path,
                    id="single",
                    fixed=fixed,
                    position_mm=[x_mm, y_mm, z_mm],
                    rotation_deg=[rx_deg, ry_deg, rz_deg],
                    configuration=configuration,
                )
            ]
        )
        entries = self._insert_chunk(asm, rows, set(), {c.Name2 for c in self._components(asm)}, True)
        return {"ok": True, "component": entries["single"]}

    def insert_components(self, task_id, items, chunk_size=16, include_boxes=False):
        if not 1 <= chunk_size <= 128:
            raise SolidWorksError("chunk_size must be between 1 and 128.")
        rows = normalize(items)
        asm = self._require_assembly()
        with claim(task_id):
            cfg = binding.wrap(self._model.GetActiveConfiguration(), self._mod.IConfiguration).Name
            identity = self._model.GetPathName() or self._doc_token(self._model)
            signature = digest([identity, cfg, rows, include_boxes])
            prior = task_status(task_id)
            if prior["ok"]:
                if prior["digest"] != signature:
                    raise OperationError(
                        "TASK_CONFLICT",
                        "Task ID belongs to another document, configuration or request.",
                        stage="resume",
                        target=task_id,
                    )
                state = {k: v for k, v in prior.items() if k != "ok"}
            else:
                state = dict(
                    task_id=task_id,
                    digest=signature,
                    document=identity,
                    configuration=cfg,
                    total=len(rows),
                    results={},
                    status="pending",
                )
            current = {c.Name2: c for c in self._components(asm)}
            if state.get("status") == "blocked" or (state.get("inflight") and set(state["before"]) != current.keys()):
                raise OperationError(
                    "RECONCILE_REQUIRED",
                    "An interrupted chunk may remain. Inspect the task and assembly.",
                    stage="resume",
                    target=task_id,
                    side_effects=True,
                    residual_instances=sorted(current.keys() - set(state["before"])),
                )
            todo = []
            for row in rows:
                existing = state["results"].get(row["id"])
                if existing is None:
                    todo.append(row)
                    continue
                try:
                    self._check_placement(
                        current[existing["name"]],
                        {**row, "fixed": existing["fixed"], "configuration": existing["configuration"]},
                    )
                except Exception as exc:
                    raise OperationError(
                        "INSTANCE_CHANGED",
                        f"Recorded instance changed or missing: {existing['name']}",
                        stage="resume",
                        target=row["id"],
                    ) from exc
            loaded = {
                os.path.normcase(c.GetPathName())
                for c in current.values()
                if not c.IsSuppressed() and c.GetModelDoc2() is not None
            }
            for i in range(0, len(todo), chunk_size):
                chunk = todo[i : i + chunk_size]
                before = {c.Name2 for c in self._components(asm)}
                state.update(
                    status="running", inflight=[r["id"] for r in chunk], before=sorted(before), last_error=None
                )
                write_receipt(state)
                try:
                    entries = self._insert_chunk(asm, chunk, loaded, before, include_boxes)
                except OperationError as exc:
                    exc.details.update(task_id=task_id, committed=len(state["results"]))
                    if state["results"]:
                        exc.details["side_effects"] = True
                    state.update(
                        status="failed" if exc.details["retry_safe"] else "blocked",
                        last_error={"error": str(exc), **exc.details},
                    )
                    write_receipt(state)
                    raise
                state["results"].update(entries)
                state.update(inflight=[], before=[])
                write_receipt(state)
            state["status"] = "completed"
            write_receipt(state)
            return {
                "ok": True,
                "task_id": task_id,
                "inserted": len(todo),
                "reused": len(rows) - len(todo),
                "results": state["results"],
            }
