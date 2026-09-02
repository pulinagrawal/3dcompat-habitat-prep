# Copyright 2026 Thousand Brains Project
#
# Use of this source code is governed by the MIT
# license that can be found in the LICENSE file or at
# https://opensource.org/licenses/MIT.

"""Web interface for building 3DCoMPaT++ -> Habitat object datasets.

A browser front-end over the same logic as ``compat3d_helper.py``: browse
classes / shapes / parts / materials, add objects by composition, hand-texture
parts, set the split / level / size / outdir, save/load a recipe, and build the
dataset to disk -- but with a **live 3D preview** that re-renders as you edit
materials, instead of the REPL's separate-tab ``viz``.

It is a thin Flask layer: ``Catalog`` and ``Recipe`` (from ``compat3d_helper``)
and ``build_styled_scene`` (from ``convert_compat3d_to_habitat``) do all the
real work; the realtime preview reuses the export-a-.glb-and-render-with-
``<model-viewer>`` approach already in ``compat3d_helper.preview()``, just
embedded in the page and refreshed on each edit.

Run::

    python web_app.py --zip ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip

then open the printed ``http://127.0.0.1:<port>/``.

Requirements: ``pip install flask`` (plus the converter's deps: trimesh, pillow,
numpy, networkx). The live preview fetches the ``<model-viewer>`` component from
a CDN, so the first render needs an internet connection.
"""

import argparse
import threading
import uuid
import zipfile
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

import compat3d_helper as helper
import convert_compat3d_to_habitat as conv

# Shared scene-building over a single zip handle is not thread-safe, so we
# serialize the (CPU-bound) preview/build work with one lock. This matches the
# single-user assumption the REPL already makes.
_LOCK = threading.Lock()

# Process-wide state, populated by main() before the server starts.
STATE: dict = {
    "catalog": None,
    "recipe": None,
    "preview_dir": None,
    "thumb_dir": None,
}

# Side length (px) of the material swatch thumbnails served to the UI.
THUMB_SIZE = 48

app = Flask(__name__, static_folder="static", static_url_path="/static")


def catalog():
    return STATE["catalog"]


def recipe():
    return STATE["recipe"]


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------


@app.get("/")
def index():
    return send_from_directory(Path(__file__).parent / "static", "index.html")


# --------------------------------------------------------------------------
# Catalog (read-only browsing)
# --------------------------------------------------------------------------


@app.get("/api/catalog")
def api_catalog():
    cat = catalog()
    return jsonify(
        {
            "classes": {
                cls: len(ids) for cls, ids in sorted(cat.shapes_by_class.items())
            },
            "materials": {
                fam: cat.materials_by_family[fam]
                for fam in sorted(cat.materials_by_family)
            },
        }
    )


@app.get("/api/shapes/<cls>")
def api_shapes(cls):
    cat = catalog()
    return jsonify(
        [
            {"id": sid, "split": cat.split_of.get(sid)}
            for sid in cat.shapes_by_class.get(cls, [])
        ]
    )


@app.get("/api/parts/<shape_id>")
def api_parts(shape_id):
    cat = catalog()
    if shape_id not in cat.class_of:
        return jsonify({"error": "unknown shape id"}), 404
    r = recipe()
    # How many ready-made compositions exist for this shape's split at the
    # active level -- lets the UI hint the valid comp indices (0..n-1).
    split = cat.split_for(shape_id, r.split)
    prefix = f"{conv.STYLES_DIR}{split}/comp_{r.level}_"
    n_comps = sum(
        1
        for n in cat.zip_f.namelist()
        if n.startswith(prefix) and n.endswith(".json")
    )
    return jsonify(
        {
            "class": cat.class_of[shape_id],
            "parts": cat.parts(shape_id, r.level),
            "n_comps": n_comps,
            "split": split,
        }
    )


@app.get("/api/material_thumb/<mat>")
def api_material_thumb(mat):
    """A small base-color (diffuse) thumbnail for a material, cached on disk.

    Lets the UI show what each material looks like while picking, since a native
    ``<select>`` can't render images. The diffuse map is read from the zip,
    downscaled with PIL once, and thereafter served from the cache dir.
    """
    import io

    from PIL import Image

    cat = catalog()
    if mat not in cat.textures_map:
        return jsonify({"error": "unknown material"}), 404
    out = STATE["thumb_dir"] / f"{mat}.png"
    if not out.exists():
        rel = cat.textures_map[mat]["diffuse"][0]
        with _LOCK:
            img = Image.open(io.BytesIO(cat.zip_f.open(rel).read())).convert("RGB")
            img.thumbnail((THUMB_SIZE, THUMB_SIZE))
            img.save(out, "PNG")
    return send_from_directory(STATE["thumb_dir"], f"{mat}.png", max_age=86400)


@app.get("/api/composition/<shape_id>/<int:comp_k>")
def api_composition(shape_id, comp_k):
    """The part->material map for a shape's pre-made composition (seed/base)."""
    r = recipe()
    try:
        with _LOCK:
            entry = catalog().composition(
                shape_id, comp_k, catalog().split_for(shape_id, r.split), r.level
            )
    except (KeyError, ValueError) as e:
        return jsonify({"error": str(e)}), 404
    return jsonify(entry)


# --------------------------------------------------------------------------
# Recipe (settings + entries)
# --------------------------------------------------------------------------


def _entry_view(e):
    """One recipe entry for the UI: its resolved parts + built name.

    ``materials`` is the resolved ``{fine_part: material}`` map -- the same
    content the name is hashed from. ``error`` means the stored ``materials``
    keys don't match ``level`` (e.g. the recipe's level was changed).
    """
    cat = catalog()
    try:
        with _LOCK:
            resolved = helper.resolved_for(cat, e)
    except (KeyError, ValueError):
        return {"name": None, "materials": {}, "error": True}
    return {
        "name": conv.styled_object_name(e["shape_id"], resolved, e.get("name")),
        "materials": dict(sorted(resolved.items())),
    }


def _recipe_json():
    r = recipe()
    entries = []
    for i, e in enumerate(r.entries):
        entries.append(
            {
                "index": i,
                "shape_id": e["shape_id"],
                "level": e["level"],
                "materials": e["materials"],
                "name": e.get("name"),
                **_entry_view(e),
            }
        )
    return {
        "split": r.split,
        "level": r.level,
        "target_size": r.target_size,
        "outdir": r.outdir,
        "entries": entries,
    }


@app.get("/api/recipe")
def api_recipe():
    return jsonify(_recipe_json())


@app.put("/api/settings")
def api_settings():
    data = request.get_json(force=True)
    r = recipe()
    if "split" in data:
        if data["split"] not in helper.SPLITS:
            return jsonify({"error": f"split must be one of {helper.SPLITS}"}), 400
        r.split = data["split"]
    if "level" in data:
        if data["level"] not in helper.LEVELS:
            return jsonify({"error": f"level must be one of {helper.LEVELS}"}), 400
        r.level = data["level"]
    if "target_size" in data:
        try:
            r.target_size = float(data["target_size"])
        except (TypeError, ValueError):
            return jsonify({"error": "target_size must be a number"}), 400
    if "outdir" in data and data["outdir"]:
        r.outdir = data["outdir"]
    return jsonify(_recipe_json())


@app.post("/api/recipe/entries")
def api_add_entry():
    """Add one hand-textured object (``materials``) or one-or-more from dataset
    compositions (``comps``). Compositions are resolved to a materials map now;
    the comp index is not stored -- each becomes its own entry."""
    data = request.get_json(force=True)
    shape_id = data.get("shape_id")
    if shape_id not in catalog().class_of:
        return jsonify({"error": "unknown shape id"}), 400

    name = (data.get("name") or "").strip()
    level = recipe().level
    if "materials" in data:
        assignment = data["materials"]
        bad = [m for m in assignment.values() if not catalog().has_material(m)]
        if bad:
            return jsonify({"error": f"unknown material(s): {sorted(set(bad))}"}), 400
        # Keys are for the level active now; pin it so the entry still resolves
        # after the recipe's level is later changed.
        new = [{"shape_id": shape_id, "level": level, "materials": assignment}]
        if name:
            new[0]["name"] = name
    else:
        comps = data.get("comps", "0")
        try:
            comp_list = (
                comps
                if isinstance(comps, list)
                else helper._parse_comps(str(comps).strip() or "0")
            )
        except ValueError:
            return jsonify({"error": "bad comps (use e.g. 0, 0-3, 0,2,5)"}), 400
        split = catalog().split_for(shape_id, recipe().split)
        try:
            with _LOCK:
                new = [
                    {
                        "shape_id": shape_id,
                        "level": level,
                        "materials": catalog().composition(shape_id, k, split, level),
                    }
                    for k in comp_list
                ]
        except (KeyError, ValueError) as e:
            return jsonify({"error": str(e)}), 400
        if name and len(new) == 1:
            new[0]["name"] = name

    recipe().entries.extend(new)
    return jsonify(_recipe_json())


@app.delete("/api/recipe/entries/<int:index>")
def api_remove_entry(index):
    try:
        recipe().entries.pop(index)
    except IndexError:
        return jsonify({"error": "invalid index"}), 400
    return jsonify(_recipe_json())


@app.patch("/api/recipe/entries/<int:index>")
def api_rename_entry(index):
    """Override an entry's generated name. ``{"name": "..."}``; an empty string
    clears the override (back to the content hash)."""
    data = request.get_json(force=True) or {}
    try:
        entry = recipe().entries[index]
    except IndexError:
        return jsonify({"error": "invalid index"}), 400

    val = (data.get("name") or "").strip()
    if val:
        entry["name"] = val
    else:
        entry.pop("name", None)
    return jsonify(_recipe_json())


@app.post("/api/style_key")
def api_style_key():
    """Preview the object name(s) a not-yet-added selection would build to.

    Body: ``{"shape_id", "materials": {...}}`` (hand-textured) or
    ``{"shape_id", "comps": "0-3"}`` (by composition). Returns
    ``{"objects": [{name, comp?, materials}]}`` with the resolved part map.
    """
    data = request.get_json(force=True)
    shape_id = data.get("shape_id")
    if shape_id not in catalog().class_of:
        return jsonify({"error": "unknown shape id"}), 400
    r = recipe()
    try:
        with _LOCK:
            if "materials" in data:
                resolved = conv.resolved_materials(
                    catalog().zip_f, shape_id, data["materials"], r.level
                )
                objs = [
                    {
                        "name": conv.styled_object_name(shape_id, resolved),
                        "materials": dict(sorted(resolved.items())),
                    }
                ]
            else:
                comp_list = helper._parse_comps(
                    str(data.get("comps", "0")).strip() or "0"
                )
                split = catalog().split_for(shape_id, r.split)
                objs = []
                for comp_k in comp_list:
                    style_entry = catalog().composition(
                        shape_id, comp_k, split, r.level
                    )
                    resolved = conv.resolved_materials(
                        catalog().zip_f, shape_id, style_entry, r.level
                    )
                    objs.append(
                        {
                            "comp": comp_k,
                            "name": conv.styled_object_name(shape_id, resolved),
                            "materials": dict(sorted(resolved.items())),
                        }
                    )
    except (KeyError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"objects": objs})


@app.post("/api/recipe/save")
def api_save():
    path = (request.get_json(force=True) or {}).get("path")
    if not path:
        return jsonify({"error": "path required"}), 400
    try:
        recipe().save(path)
    except OSError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"saved": str(Path(path).expanduser())})


@app.post("/api/recipe/load")
def api_load():
    import yaml

    path = (request.get_json(force=True) or {}).get("path")
    if not path:
        return jsonify({"error": "path required"}), 400
    try:
        loaded = helper.Recipe.load(path)
    except (OSError, yaml.YAMLError) as e:
        return jsonify({"error": str(e)}), 400
    STATE["recipe"] = loaded
    return jsonify(_recipe_json())


# --------------------------------------------------------------------------
# Live preview + build
# --------------------------------------------------------------------------


@app.post("/api/preview")
def api_preview():
    """Build a styled .glb for {shape_id, materials} and return its URL."""
    data = request.get_json(force=True)
    shape_id = data.get("shape_id")
    materials = data.get("materials") or {}
    if shape_id not in catalog().class_of:
        return jsonify({"error": "unknown shape id"}), 400
    bad = [m for m in materials.values() if not catalog().has_material(m)]
    if bad:
        return jsonify({"error": f"unknown material(s): {sorted(set(bad))}"}), 400

    token = f"{shape_id}_{uuid.uuid4().hex[:8]}.glb"
    try:
        with _LOCK:
            scene, scale = conv.build_styled_scene(
                catalog().zip_f,
                catalog().textures_map,
                shape_id,
                materials,
                recipe().target_size,
                part_remap=conv.get_part_remap(shape_id, recipe().level),
            )
            scene.export(STATE["preview_dir"] / token)
            extents = [round(float(e), 4) for e in scene.extents]
    except Exception as e:  # noqa: BLE001 - surface any build error to the UI
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 400
    return jsonify(
        {"url": f"/preview/{token}", "scale": round(float(scale), 4), "extents": extents}
    )


@app.get("/preview/<path:filename>")
def serve_preview(filename):
    return send_from_directory(STATE["preview_dir"], filename)


@app.post("/api/build")
def api_build():
    r = recipe()
    if not r.entries:
        return jsonify({"error": "nothing selected; add or texture an object first"}), 400
    try:
        with _LOCK:
            names = helper.build(catalog(), r)
    except Exception as e:  # noqa: BLE001 - surface any build error to the UI
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
    return jsonify({"names": names, "outdir": str(Path(r.outdir).expanduser())})


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def main():
    import tempfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", required=True, help="Path to the 3DCoMPaT++ 3D zip.")
    parser.add_argument("--recipe", help="Recipe JSON to preload.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()

    tmp = Path(tempfile.gettempdir())
    preview_dir = tmp / "compat3d_web_preview"
    preview_dir.mkdir(exist_ok=True)
    thumb_dir = tmp / "compat3d_web_thumbs"
    thumb_dir.mkdir(exist_ok=True)
    STATE["preview_dir"] = preview_dir
    STATE["thumb_dir"] = thumb_dir
    STATE["recipe"] = (
        helper.Recipe.load(args.recipe) if args.recipe else helper.Recipe()
    )

    # Keep the zip open for the whole server lifetime; Catalog indexes it once.
    zip_f = zipfile.ZipFile(Path(args.zip).expanduser(), "r")
    STATE["catalog"] = helper.Catalog(zip_f)

    print(f"compat3d web interface: http://{args.host}:{args.port}/")
    # threaded=False keeps shared zip/trimesh access serialized (so does _LOCK).
    app.run(host=args.host, port=args.port, threaded=False)


if __name__ == "__main__":
    main()
