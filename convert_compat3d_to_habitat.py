# Copyright 2026 Thousand Brains Project
#
# Use of this source code is governed by the MIT
# license that can be found in the LICENSE file or at
# https://opensource.org/licenses/MIT.

"""Convert 3DCoMPaT++ stylized shapes into a Habitat-sim object dataset.

This script extracts shapes from a 3DCoMPaT++ 3D models zip (the ``3D_ZIP``
modality, see https://3dcompat-dataset.org/doc/dl-dataset.html), applies the
requested material compositions, rescales the meshes to a real-world size, and
writes one directory per stylized object:

    <outdir>/objects/<name>/<name>.glb
    <outdir>/objects/<name>/<name>.object_config.json

The ``objects/`` parent directory is required by Monty's HabitatSim, which only
searches per-object subdirectories underneath it (habitat-sim's own
``load_configs`` does not recurse).

The resulting directory can be used directly as ``data_path`` for Monty's
``HabitatEnvironment`` (e.g. ``$MONTY_DATA/compat3d_habitat``). Object names
follow the pattern ``<class>_<shape_num>_c<comp>`` (e.g. shape ``29_000`` in
composition 0 becomes ``vase_000_c00``) and are what you list under
``object_names`` in the env interface configs.

The style application logic is adapted from the official 3DCoMPaT-v2 loaders:
https://github.com/Vision-CAIR/3DCoMPaT-v2/blob/main/loaders/3D/utils3D/gltf.py

Requirements (besides numpy): ``pip install trimesh pillow networkx``

Example:
    python convert_compat3d_to_habitat.py \
        --zip ~/Downloads/3DCoMPaT_3D.zip \
        --outdir ~/tbp/data/compat3d_habitat \
        --object 29_000:0-3 --object 16_000:0-3 \
        --object 1c_000:0 --object 23_001:0 --object 02_001:0
"""

import argparse
import hashlib
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

MODELS_DIR = "models/"
STYLES_DIR = "styles/"

# Per-class fine->coarse part hierarchy (e.g. vase_container -> body), keyed by
# the 2-char hex class prefix of the shape id. This mapping is NOT in the
# 3DCoMPaT++ 3D zip; it lives in the dataset's metadata repo and is bundled here
# alongside this script. It is what makes the "coarse" semantic level actually
# group parts -- the glTF models only ever carry fine part names, and the coarse
# style/composition JSONs are keyed by the collapsed coarse names. See
# https://github.com/Vision-CAIR/3DCoMPaT-v2/blob/main/metadata/hier_coarse.json
METADATA_DIR = Path(__file__).resolve().parent / "metadata"
_COARSE_HIER = None  # lazily loaded {class_hex: {fine_part: coarse_part}}


def _coarse_hierarchy():
    """Load (once) the fine->coarse part hierarchy bundled in ``metadata/``."""
    global _COARSE_HIER
    if _COARSE_HIER is None:
        with open(METADATA_DIR / "hier_coarse.json") as f:
            _COARSE_HIER = json.load(f)
    return _COARSE_HIER


def get_part_remap(shape_id, semantic_level):
    """Return the fine->coarse part map for a shape, or ``None`` for fine level.

    At the ``coarse`` level the glTF's fine part names must be collapsed to the
    coarse names that the coarse style/composition JSONs are keyed by (e.g.
    ``vase_container`` -> ``body``). ``fine`` needs no remapping.
    """
    if semantic_level != "coarse":
        return None
    return _coarse_hierarchy().get(shape_id[:2])

# Class names indexed by the hex prefix of the shape ID, from
# https://raw.githubusercontent.com/Vision-CAIR/3DCoMPaT-v2/main/metadata/classes.json
CLASS_NAMES = [
    "airplane", "bag", "basket", "bbq_grill", "bed", "bench", "bicycle",
    "bird_house", "boat", "cabinet", "candle_holder", "car", "chair", "clock",
    "coat_rack", "curtain", "dishwasher", "dresser", "fan", "faucet",
    "garbage_bin", "gazebo", "jug", "ladder", "lamp", "love_seat", "ottoman",
    "parasol", "planter", "shelf", "shower", "sinks", "skateboard", "sofa",
    "sports_table", "stool", "sun_lounger", "table", "toilet", "tray",
    "trolley", "vase",
]


def object_name(shape_id, comp_k):
    """Build a readable Habitat object name from a shape + composition index.

    E.g. shape ``29_000`` (class 0x29 = vase) in composition 0 becomes
    ``vase_000_c00``. Kept for the standalone ``--object`` CLI; the recipe
    builder (``compat3d_helper``) instead names by resolved content -- see
    ``styled_object_name`` -- so identical objects collapse to one name.
    """
    class_name = CLASS_NAMES[int(shape_id[:2], 16)]
    return f"{class_name}_{shape_id[3:]}_c{comp_k:02d}"


def resolved_materials(zip_f, shape_id, style_entry, semantic_level):
    """Expand ``style_entry`` to the concrete ``{fine_part: material}`` map.

    ``style_entry`` may be keyed by coarse part names (at the coarse level);
    this walks the glTF's fine parts and resolves each through the fine->coarse
    remap, so the result is always keyed by the fine part names that actually
    receive a material at build time.

    This map is the canonical identity of a styled object: two entries with the
    same resolved map build the exact same ``.glb`` regardless of how they were
    specified (composition index vs. hand-texture, fine vs. coarse). A coarse
    "all parts -> wood_04" and a fine "every part -> wood_04" resolve equal.
    """
    gltf_data = json.load(zip_f.open(f"{MODELS_DIR}{shape_id}.gltf", "r"))
    remap = get_part_remap(shape_id, semantic_level)
    out = {}
    for img in gltf_data["images"]:
        fine = img["name"]
        key = remap.get(fine, fine) if remap else fine
        out[fine] = style_entry[key]
    return out


def style_hash(resolved):
    """Short deterministic digest of a resolved ``{part: material}`` map."""
    canon = json.dumps(sorted(resolved.items()), separators=(",", ":"))
    return hashlib.sha1(canon.encode()).hexdigest()[:8]


def styled_object_name(shape_id, resolved, override=None):
    """Canonical object name ``<class>_<shape_num>_<suffix>``.

    ``suffix`` is ``override`` (stripped) when a non-empty string is given, else
    an 8-char hash of ``resolved`` -- so identical part/material content always
    yields the same name and can be de-duplicated.
    """
    class_name = CLASS_NAMES[int(shape_id[:2], 16)]
    suffix = override.strip() if override and override.strip() else style_hash(resolved)
    return f"{class_name}_{shape_id[3:]}_{suffix}"

# Default test set: mirrors the 11-object retextured-YCB LTP experiment.
# Two geometries with four material compositions each (texture
# discrimination on identical geometry) plus three distinct shapes.
# Class prefixes (hex): 29=vase, 16=jug, 1c=planter, 23=stool, 02=basket.
DEFAULT_OBJECTS = [
    "29_000:0-3",  # vase, 4 material compositions
    "16_000:0-3",  # jug, 4 material compositions
    "1c_000:0",  # planter
    "23_001:0",  # stool
    "02_001:0",  # basket
]


class ZipTextureResolver(trimesh.resolvers.FilePathResolver):
    """Resolve texture files referenced by the glTF from inside the zip."""

    def __init__(self, zip_f):
        self.zip_f = zip_f

    def get(self, file_path):
        return self.zip_f.open(file_path, "r").read()


def apply_style(gltf_data, style_entry, textures_file_map, part_remap=None):
    """Point each part's texture image at the composition's material maps.

    Args:
        gltf_data: Parsed glTF JSON for the raw (unstyled) shape.
        style_entry: Mapping from part name to material name for one
            (shape, composition) pair. At the coarse level these keys are the
            coarse part names.
        textures_file_map: The zip's ``textures_map.json``; maps material name
            and map type (e.g. diffuse) to the texture file in the zip.
        part_remap: Optional fine->coarse part map (from ``get_part_remap``).
            When given, each glTF image's fine part name is collapsed to its
            coarse name before looking up the material in ``style_entry``.

    Returns:
        The styled glTF as a file-like stream for trimesh.
    """
    for img in gltf_data["images"]:
        part_name = img["name"]
        if part_remap is not None:
            part_name = part_remap.get(part_name, part_name)
        mat_name = style_entry[part_name]
        map_type = img["uri"]
        map_file, map_ext = textures_file_map[mat_name][map_type]
        img["mimeType"] = "image/" + map_ext[1:]
        img["name"] = mat_name + "__" + map_type
        img["uri"] = map_file
    return trimesh.util.wrap_as_stream(json.dumps(gltf_data))


def find_style_entry(zip_f, shape_id, comp_k, split, semantic_level):
    """Look up the (part -> material) style entry for a shape & composition.

    Returns:
        Tuple of (style_id, style_entry dict).

    Raises:
        KeyError: If the shape has no style in the given composition/split.
    """
    styles_f = f"{STYLES_DIR}{split}/comp_{semantic_level}_{comp_k}.json"
    styles = json.load(zip_f.open(styles_f))
    prefix = shape_id + "__"
    for key, entry in styles.items():
        if key.startswith(prefix):
            return key[len(prefix) :], entry
    raise KeyError(
        f"No style found for shape {shape_id} in composition {comp_k} "
        f"({styles_f}). Is the shape part of the '{split}' split?"
    )


def list_parts(zip_f, shape_id, semantic_level="fine"):
    """Return the ordered list of distinct part names for a shape.

    Parts are read from the glTF image names (which is exactly what
    ``apply_style`` must assign a material to), de-duplicated while preserving
    order. At the ``coarse`` level the fine names are collapsed to coarse ones
    first, so the list matches the coarse style/composition keys (and is the
    shorter list a coarse object should expose).
    """
    gltf_data = json.load(zip_f.open(f"{MODELS_DIR}{shape_id}.gltf", "r"))
    names = (img["name"] for img in gltf_data["images"])
    remap = get_part_remap(shape_id, semantic_level)
    if remap is not None:
        names = (remap.get(n, n) for n in names)
    return list(dict.fromkeys(names))


def build_styled_scene(
    zip_f, textures_map, shape_id, style_entry, target_size, part_remap=None
):
    """Load a shape, apply ``style_entry`` (part -> material), rescale & center.

    ``part_remap`` (from ``get_part_remap``) collapses the glTF's fine part
    names to coarse ones when building a coarse-level object; pass ``None`` for
    fine. ``style_entry`` must be keyed to match (coarse keys when remapping).

    Returns:
        Tuple of (trimesh.Scene, scale_factor).
    """
    gltf_data = json.load(zip_f.open(f"{MODELS_DIR}{shape_id}.gltf", "r"))
    gltf_stream = apply_style(gltf_data, style_entry, textures_map, part_remap)

    scene = trimesh.load(
        gltf_stream,
        file_type=".gltf",
        force="scene",
        resolver=ZipTextureResolver(zip_f=zip_f),
    )

    # Explicitly attach each part's base-color (diffuse) image, loaded straight
    # from the zip with PIL, instead of trusting trimesh's resolver-based texture
    # loading -- some trimesh versions fail to embed those textures in the
    # exported .glb, producing an untextured (gray) mesh. Map by material name,
    # which apply_style preserves through the load.
    base_color = _base_color_images(gltf_data, zip_f)
    for geom in scene.geometry.values():
        material = getattr(geom.visual, "material", None)
        name = getattr(material, "name", None)
        if material is not None and name in base_color:
            material.baseColorTexture = base_color[name]

    # The 3DCoMPaT materials leave metallicFactor/roughnessFactor unset, which
    # glTF defaults to 1.0 -> fully metallic. A fully metallic surface has no
    # diffuse albedo, so PBR renderers (Habitat, glTF viewers) show the colorful
    # baseColor texture as gray specular with no environment map. Force the
    # materials matte so the texture (which is what we actually care about for
    # texture discrimination) renders as visible color.
    for geom in scene.geometry.values():
        material = getattr(geom.visual, "material", None)
        if material is not None and hasattr(material, "metallicFactor"):
            material.metallicFactor = 0.0
            material.roughnessFactor = 1.0
            material.metallicRoughnessTexture = None

    # Rescale to a graspable, YCB-like real-world size and center the mesh on
    # its bounding-box center so Habitat placement behaves like YCB objects.
    scale = target_size / max(scene.extents)
    scene = scene.scaled(scale)
    scene.apply_translation(-scene.bounds.mean(axis=0))

    # Attach vertex normals AFTER all transforms (scaling/translation rebuild the
    # geometry and clear cached normals). glTF meshes without a NORMAL attribute
    # are rendered unlit/flat-gray by strict viewers like <model-viewer>, and the
    # glTF exporter only writes NORMAL when it is present in the mesh cache. We
    # compute normals with numpy (trimesh's own computation needs scipy, which may
    # be missing) and assign them so the export reliably includes NORMAL.
    for geom in scene.geometry.values():
        if isinstance(geom, trimesh.Trimesh):
            geom.vertex_normals = _vertex_normals(geom)
    return scene, scale


def _base_color_images(gltf_data, zip_f):
    """Map each material name to its base-color PIL image, loaded from the zip.

    Relies on ``apply_style`` having rewritten each image ``uri`` to point at the
    texture file inside the zip.
    """
    images = {}
    for material in gltf_data.get("materials", []):
        base = material.get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if base is None:
            continue
        source = gltf_data["textures"][base["index"]]["source"]
        uri = gltf_data["images"][source]["uri"]
        images[material["name"]] = Image.open(io.BytesIO(zip_f.open(uri).read()))
    return images


def _vertex_normals(mesh):
    """Compute unit vertex normals with numpy only (no scipy dependency)."""
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces)
    face_normals = np.cross(
        verts[faces[:, 1]] - verts[faces[:, 0]],
        verts[faces[:, 2]] - verts[faces[:, 0]],
    )
    vertex_normals = np.zeros_like(verts)
    for i in range(3):
        np.add.at(vertex_normals, faces[:, i], face_normals)
    lengths = np.linalg.norm(vertex_normals, axis=1, keepdims=True)
    lengths[lengths == 0] = 1.0
    return vertex_normals / lengths


def write_object(scene, name, outdir):
    """Write a styled scene as a Habitat object directory under ``objects/``.

    Returns:
        The object directory Path.
    """
    obj_dir = Path(outdir).expanduser() / "objects" / name
    obj_dir.mkdir(parents=True, exist_ok=True)

    scene.export(obj_dir / f"{name}.glb")

    config = {
        "render_asset": f"{name}.glb",
        "use_bounding_box_for_collision": True,
        "requires_lighting": True,
    }
    (obj_dir / f"{name}.object_config.json").write_text(
        json.dumps(config, indent=2) + "\n"
    )
    return obj_dir


def convert_object(
    zip_f, textures_map, shape_id, comp_k, split, semantic_level, target_size, outdir
):
    """Export one stylized shape (by composition) as a Habitat object directory.

    Returns:
        The Habitat object name (also the directory and config file stem).
    """
    style_id, style_entry = find_style_entry(
        zip_f, shape_id, comp_k, split, semantic_level
    )
    scene, scale = build_styled_scene(
        zip_f, textures_map, shape_id, style_entry, target_size,
        part_remap=get_part_remap(shape_id, semantic_level),
    )
    name = object_name(shape_id, comp_k)
    write_object(scene, name, outdir)

    print(
        f"{name}: style={style_id} scale={scale:.4f} "
        f"extents={[round(float(e), 4) for e in scene.extents]}"
    )
    return name


def parse_object_spec(spec):
    """Parse ``SHAPE_ID:COMPS`` where COMPS is e.g. ``0``, ``0-3`` or ``0,2,5``.

    Returns:
        Tuple of (shape_id, list of composition indices).
    """
    shape_id, _, comps = spec.partition(":")
    if not comps:
        comps = "0"
    comp_ks = []
    for part in comps.split(","):
        if "-" in part:
            lo, hi = part.split("-")
            comp_ks.extend(range(int(lo), int(hi) + 1))
        else:
            comp_ks.append(int(part))
    return shape_id, comp_ks


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--zip", required=True, help="Path to the 3DCoMPaT++ 3D models zip."
    )
    parser.add_argument(
        "--outdir",
        default="~/tbp/data/compat3d_habitat",
        help="Output dataset directory (default: %(default)s).",
    )
    parser.add_argument(
        "--object",
        action="append",
        dest="objects",
        metavar="SHAPE_ID:COMPS",
        help=(
            "Shape and composition indices to export, e.g. '29_000:0-3'. "
            "Repeatable. Defaults to the 11-object LTP test set."
        ),
    )
    parser.add_argument("--split", default="train", choices=["train", "valid"])
    parser.add_argument(
        "--semantic-level", default="fine", choices=["fine", "coarse"]
    )
    parser.add_argument(
        "--target-size",
        type=float,
        default=0.12,
        help="Maximum object extent in meters after rescaling (default: 0.12).",
    )
    args = parser.parse_args()

    object_specs = args.objects or DEFAULT_OBJECTS

    names = []
    with zipfile.ZipFile(Path(args.zip).expanduser(), "r") as zip_f:
        textures_map = json.load(zip_f.open("textures_map.json", "r"))
        for spec in object_specs:
            shape_id, comp_ks = parse_object_spec(spec)
            for comp_k in comp_ks:
                names.append(
                    convert_object(
                        zip_f,
                        textures_map,
                        shape_id,
                        comp_k,
                        args.split,
                        args.semantic_level,
                        args.target_size,
                        args.outdir,
                    )
                )

    # Ready-to-paste object_names list for the Monty env interface configs.
    names_path = Path(args.outdir).expanduser() / "object_names.yaml"
    names_path.write_text(
        "object_names:\n" + "".join(f"- {n}\n" for n in names)
    )
    print(f"\nWrote {len(names)} objects. Object names list: {names_path}")


if __name__ == "__main__":
    main()
