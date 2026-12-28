"""Assembly positions, business item codes and first-angle engineering sheets."""

import math
import os
from collections import defaultdict

from .. import binding
from ..constants import SW_PREF_DEFAULT_TEMPLATE_DRAWING
from ..errors import OperationError, SolidWorksError

SHEETS = {"A0": (11, 1189, 841), "A1": (10, 841, 594), "A2": (9, 594, 420), "A3": (8, 420, 297), "A4": (6, 297, 210)}


def group_bom(rows, assignments):
    """Keep unique part files and instance counts independent of drawing item numbers."""
    groups = defaultdict(list)
    for row in rows:
        code = assignments.get(row["name"], row.get("item_no"))
        key = code or (row["path"], row["configuration"])
        groups[key].append(row)
    return [
        {
            "item_no": key if isinstance(key, str) else None,
            "quantity": len(group),
            "instances": [item["name"] for item in group],
            "parts": sorted({item["path"] for item in group}),
            "configurations": sorted({item["configuration"] for item in group}),
        }
        for key, group in groups.items()
    ]


def _read_properties(mgr, fields=None):
    result = {}
    for field in (mgr.GetNames() or ()) if fields is None else fields:
        res = mgr.Get6(field, True, "", "", False, False)
        if res[0] != 1:
            result[field] = {"value": res[1], "resolved": res[2], "linked": bool(res[-1])}
    return result


class DraftingMixin:
    def custom_properties(self, configuration="", values=None):
        model = self._require_model()
        if configuration and configuration not in model.GetConfigurationNames():
            raise SolidWorksError("Unknown property configuration.")
        ext = binding.wrap(model.Extension, self._mod.IModelDocExtension)
        mgr = binding.wrap(ext.CustomPropertyManager(configuration), self._mod.ICustomPropertyManager)
        orig = _read_properties(mgr)
        changed = []
        if values:
            try:
                for k, v in values.items():
                    if not k.strip() or not isinstance(v, str) or orig.get(k, {}).get("linked"):
                        raise SolidWorksError(f"Invalid or linked text property {k}.")
                    if k in orig and mgr.GetType2(k) != 30:
                        raise SolidWorksError(f"{k} is not a text property.")
                for k, v in values.items():
                    changed.append(k)
                    if mgr.Add3(k, 30, v, 2) != 0 or _read_properties(mgr, [k]).get(k, {}).get("value") != v:
                        raise SolidWorksError(f"Property {k} could not be verified.")
            except Exception as exc:
                for k in reversed(changed):
                    if k not in orig:
                        mgr.Delete2(k)
                    else:
                        mgr.Add3(k, 30, orig[k]["value"], 2)
                if _read_properties(mgr) != orig:
                    raise OperationError(
                        "ROLLBACK_INCOMPLETE", str(exc), stage="properties", side_effects=True
                    ) from exc
                raise
        return dict(ok=True, configuration=configuration, properties=_read_properties(mgr))

    def assembly_bom(self, item_property="ItemNo", assignments=None, fields=None):
        asm = self._require_assembly()
        assignments = assignments or {}
        rows = []
        cache = {}
        for c in self._components(asm):
            if c.IsSuppressed():
                continue
            doc = binding.wrap(c.GetModelDoc2(), self._mod.IModelDoc2)
            if not doc:
                raise SolidWorksError(f"Resolve {c.Name2} before reading its properties.")
            path = c.GetPathName()
            cfg = c.ReferencedConfiguration
            key = (path or c.Name2, cfg)
            if key not in cache:
                ext = binding.wrap(doc.Extension, self._mod.IModelDocExtension)
                info = {}
                for name in dict.fromkeys(["", cfg]):
                    manager = binding.wrap(ext.CustomPropertyManager(name), self._mod.ICustomPropertyManager)
                    info.update(_read_properties(manager, [item_property, *(fields or [])]))
                cache[key] = {k: obj["resolved"] or obj["value"] for k, obj in info.items()}
            rows.append(
                dict(
                    name=c.Name2,
                    path=path,
                    configuration=cfg,
                    properties=cache[key],
                    item_no=cache[key].get(item_property),
                )
            )
        if assignments.keys() - {r["name"] for r in rows}:
            raise SolidWorksError("Unknown or suppressed BOM instance.")
        items = group_bom(rows, assignments)
        return dict(
            ok=True,
            instances=rows,
            items=items,
            item_count=len(items),
            instance_count=len(rows),
            file_count=len({r["path"] for r in rows}),
            configuration=self._active_config().Name,
        )

    def make_assembly_drawing(
        self, path, template=None, paper="A0", scale=None, bom=True, bom_template="", balloons=True, section=None
    ):
        self._require_assembly()
        model = self._model
        source = model.GetPathName()
        target = os.path.abspath(path)
        if not source or not target.lower().endswith((".slddrw", ".pdf")) or paper not in SHEETS:
            raise SolidWorksError("Use a saved assembly, A0..A4 and a .slddrw or .pdf output.")
        if os.path.exists(target):
            raise SolidWorksError("Use a new drawing path.")
        if scale is not None and (len(scale) != 2 or not all(math.isfinite(q) and q > 0 for q in scale)):
            raise SolidWorksError("Scale is [numerator, denominator].")
        if balloons and not bom:
            raise SolidWorksError("Enable BOM for linked balloons.")
        if section is not None:
            if (
                not all(
                    len(section[k]) == 2 and all(math.isfinite(x) for x in section[k])
                    for k in ("start_mm", "end_mm", "at_mm")
                )
                or section["start_mm"] == section["end_mm"]
            ):
                raise SolidWorksError("Give a cutting line and a section insertion point.")
        tpl = template or self._sw.GetUserPreferenceStringValue(SW_PREF_DEFAULT_TEMPLATE_DRAWING)
        if not tpl or not os.path.isfile(tpl):
            raise SolidWorksError("Provide an installed drawing template.")
        if bom_template and not os.path.isfile(bom_template):
            raise SolidWorksError("Invalid BOM template.")
        config = self._active_config().Name
        size, w, h = SHEETS[paper]
        doc = binding.wrap(self._sw.NewDocument(tpl, size, w / 1000, h / 1000), self._mod.IModelDoc2)
        if not doc:
            raise SolidWorksError("Could not start assembly drawing.")
        try:
            drawing = binding.wrap(doc, self._mod.IDrawingDoc)
            sheet = binding.wrap(drawing.GetCurrentSheet(), self._mod.ISheet)
            sheet.SetSize(size, w / 1000, h / 1000)
            if not drawing.Create1stAngleViews2(source):
                raise SolidWorksError("Could not create first-angle assembly views.")
            if scale:
                sheet.SetScale(*scale, True, False)
            properties = sheet.GetProperties2()
            if math.dist([w, h], [properties[5] * 1000, properties[6] * 1000]) > 0.5:
                raise SolidWorksError(f"Sheet size differs from {paper}. Use a matching GB template.")
            if scale and not math.isclose(properties[2] / properties[3], scale[0] / scale[1], rel_tol=1e-6):
                raise SolidWorksError("Sheet scale readback failed.")
            sheet_view = binding.wrap(drawing.GetFirstView(), self._mod.IView)
            front = binding.wrap(sheet_view.GetNextView(), self._mod.IView)
            views = []
            view = front
            while view is not None:
                view.ReferencedConfiguration = config
                if view.ReferencedConfiguration != config:
                    raise SolidWorksError("View references the wrong configuration.")
                if scale:
                    view.UseSheetScale = True
                views.append(view.GetName2())
                view = binding.wrap(view.GetNextView(), self._mod.IView)
            if len(views) < 3:
                raise SolidWorksError("Expected three first-angle views.")
            if section:
                if not drawing.ActivateView(views[0]):
                    raise SolidWorksError("Cannot activate front view.")
                sk = binding.wrap(doc.SketchManager, self._mod.ISketchManager)

                def point(k):
                    return [x * 0.001 for x in section[k]] + [0.0]

                line = sk.CreateLine(*point("start_mm"), *point("end_mm"))
                doc.ClearSelection2(True)
                if not line or not binding.wrap(line, self._mod.ISketchSegment).Select4(False, None):
                    raise SolidWorksError("Cannot select section line.")
                result = drawing.CreateSectionViewAt5(*point("at_mm"), section.get("label", "A"), 0, None, 0.0)
                if not result:
                    raise SolidWorksError("Section view failed.")
                views.append(binding.wrap(result, self._mod.IView).GetName2())
            count = 0
            if bom:
                doc.ClearSelection2(True)
                table = front.InsertBomTable4(
                    False, (w - 15) * 0.001, (h - 15) * 0.001, 2, 2, config, bom_template, False, 0, False
                )
                if not table:
                    raise SolidWorksError("Native BOM failed. Supply a .sldbomtbt template.")
                if balloons:
                    doc.ClearSelection2(True)
                    ext = binding.wrap(doc.Extension, self._mod.IModelDocExtension)
                    if not ext.SelectByID2(views[0], "DRAWINGVIEW", 0.0, 0.0, 0.0, False, 0, None, 0):
                        raise SolidWorksError("Cannot select the view for balloons.")
                    options = binding.wrap(drawing.CreateAutoBalloonOptions(), self._mod.IAutoBalloonOptions)
                    options.IgnoreMultiple = True
                    count = len(drawing.AutoBalloon5(options) or ())
                    if not count:
                        raise SolidWorksError("No item balloons created.")
            if not doc.ForceRebuild3(False):
                raise SolidWorksError("Assembly drawing rebuild failed.")
            self._write_via_saveas3(target, doc)
            return dict(
                ok=True,
                path=target,
                bytes=os.path.getsize(target),
                paper=paper,
                views=views,
                projection="first-angle",
                configuration=config,
                bom=bom,
                balloons=count,
                scale=list(properties[2:4]),
            )
        finally:
            self._sw.CloseDoc(doc.GetTitle())
            self._require_model()
