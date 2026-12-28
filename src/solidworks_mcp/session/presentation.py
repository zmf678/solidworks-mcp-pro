"""Extract visible solids on the COM worker. Only plain data crosses to the renderer."""

from .. import binding
from ..constants import SW_DOC_PART, SW_THIS_CONFIGURATION
from ..errors import SolidWorksError
from ..scene import SceneExport, encode_mesh, prepare_scene


class PresentationMixin:
    def _capture_scene(self, motion, steps):
        assembly = self._require_assembly()
        cfg = self._active_config()
        meshes = {}
        cache = {}
        nodes = []
        if steps is None:
            steps = self._explosion_steps(cfg) if assembly.GetExplodedViewNames2(cfg.Name) else []
        for root in self._components(assembly):
            if root.IsSuppressed() or root.IsHidden(False):
                continue
            for component in self._solid_parts(root):
                if component.IsHidden(False):
                    continue
                doc = binding.wrap(component.GetModelDoc2(), self._mod.IModelDoc2)
                if not doc or doc.GetType() != SW_DOC_PART:
                    raise SolidWorksError(f"Resolve {component.Name2}.")
                config = component.ReferencedConfiguration
                key = (component.GetPathName() or component.Name2, config)
                if key not in cache:
                    if binding.wrap(doc.GetActiveConfiguration(), self._mod.IConfiguration).Name != config:
                        raise SolidWorksError(
                            f"Activate the referenced part configuration of {component.Name2} before export."
                        )
                    part = binding.wrap(doc, self._mod.IPartDoc)
                    cache[key] = str(len(meshes))
                    meshes[cache[key]] = encode_mesh(part.GetTessTriangles(True), part.GetTessNorms())
                rgb = component.GetMaterialPropertyValues2(SW_THIS_CONFIGURATION, None)
                if not rgb or rgb[0] < 0:
                    rgb = doc.MaterialPropertyValues
                if not rgb or rgb[0] < 0:
                    rgb = (0.45, 0.58, 0.7)
                transform = binding.wrap(component.GetSpecificTransform(True), self._mod.IMathTransform)
                if transform is None:
                    raise SolidWorksError(f"No placement for {component.Name2}.")
                arr = transform.ArrayData
                nodes.append(
                    dict(
                        name=component.Name2,
                        mesh=cache[key],
                        configuration=config,
                        columns=[[v * arr[12] for v in arr[i : i + 3]] for i in (0, 3, 6)],
                        origin_mm=[t * 1000 for t in arr[9:12]],
                        color=list(rgb[:3]),
                    )
                )
        return prepare_scene(meshes, nodes, steps, motion, cfg.Name)

    def export_scene(self, path, motion=None, steps=None, interactive_path=None, animation_path=None):
        return SceneExport(self._capture_scene(motion, steps), path, "json", {}, interactive_path, animation_path)

    def export_interactive_3d(self, path, motion=None, steps=None):
        return SceneExport(self._capture_scene(motion, steps), path, "html", {})

    def export_animation(
        self, path, motion=None, steps=None, duration_s=12.0, fps=30, width=1920, height=1080, mode="both"
    ):
        from ..video import options

        params = options(duration_s, fps, width, height, mode)
        return SceneExport(self._capture_scene(motion, steps), path, "mp4", params)
