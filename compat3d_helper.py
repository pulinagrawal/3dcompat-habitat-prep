# Copyright 2026 Thousand Brains Project
#
# Use of this source code is governed by the MIT
# license that can be found in the LICENSE file or at
# https://opensource.org/licenses/MIT.

"""Interactive helper for building 3DCoMPaT++ -> Habitat object datasets.

A friendlier front-end to ``convert_compat3d_to_habitat.py``. It lets you:

* browse and **select objects** by class / shape id,
* **texture their parts** by hand (assign any material to each part, optionally
  starting from one of the dataset's pre-made compositions),
* set the **semantic level** (fine / coarse) and **split** (train / valid),
* **preview** a styled object in a 3D window before committing, and
* **build** the Habitat dataset for the whole selection in one go.

The selection ("recipe") can be saved/loaded as YAML so a dataset is fully
reproducible from a single file.

Run interactively::

    python compat3d_helper.py --zip ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip

or build straight from a saved recipe (no prompts)::

    python compat3d_helper.py --zip ... --recipe my_dataset.yaml --build

Requirements: ``pip install trimesh pillow networkx pyyaml`` (plus ``pyglet<2``
for the optional ``viz`` preview window).
"""

import argparse
import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import yaml

import convert_compat3d_to_habitat as conv

SPLITS = ("train", "valid")
LEVELS = ("fine", "coarse")


class Catalog:
    """Read-only index over the 3DCoMPaT++ zip (classes, shapes, materials)."""

    def __init__(self, zip_f):
        self.zip_f = zip_f
        self.textures_map = json.load(zip_f.open("textures_map.json", "r"))

        # class name -> sorted shape ids; shape id -> class name
        self.shapes_by_class = {}
        self.class_of = {}
        for name in zip_f.namelist():
            if name.startswith(conv.MODELS_DIR) and name.endswith(".gltf"):
                shape_id = name[len(conv.MODELS_DIR) : -len(".gltf")]
                cls = conv.CLASS_NAMES[int(shape_id[:2], 16)]
                self.shapes_by_class.setdefault(cls, []).append(shape_id)
                self.class_of[shape_id] = cls
        for ids in self.shapes_by_class.values():
            ids.sort()

        # material family -> sorted full material names (e.g. wood -> wood_00..)
        self.materials_by_family = {}
        for mat in sorted(self.textures_map):
            family = re.sub(r"_?\d+$", "", mat)
            self.materials_by_family.setdefault(family, []).append(mat)

        # shape id -> its split. In 3DCoMPaT++ train/valid is a partition of the
        # *shapes* (disjoint), and each split's style JSONs only carry entries
        # for its own shapes -- so a shape's compositions exist in exactly one
        # split. comp 0 (fine) is a complete roster of that split's shapes.
        self.split_of = {}
        for split in SPLITS:
            try:
                roster = json.load(
                    zip_f.open(f"{conv.STYLES_DIR}{split}/comp_fine_0.json", "r")
                )
            except KeyError:
                continue
            for key in roster:
                self.split_of[key.split("__", 1)[0]] = split

    def split_for(self, shape_id, fallback):
        """The split a shape's compositions live in (``fallback`` if unknown)."""
        return self.split_of.get(shape_id, fallback)

    def parts(self, shape_id, level="fine"):
        return conv.list_parts(self.zip_f, shape_id, level)

    def has_material(self, mat):
        return mat in self.textures_map

    def composition(self, shape_id, comp_k, split, level):
        """Return the part->material dict for a shape's pre-made composition."""
        _, entry = conv.find_style_entry(self.zip_f, shape_id, comp_k, split, level)
        return entry


class Recipe:
    """The user's dataset selection: global settings + per-object entries.

    Each entry is one object: ``{shape_id, level, materials}`` where
    ``materials`` is a part -> material map keyed at that ``level``. Picking a
    dataset composition just fills ``materials`` in at add time -- the
    composition index is not kept.

    The object name is derived from the resolved part/material content (see
    ``convert_compat3d_to_habitat.styled_object_name``); an optional ``name``
    overrides it.
    """

    def __init__(self):
        self.split = "train"
        self.level = "fine"
        self.target_size = 0.12
        self.outdir = "~/tbp/data/compat3d_habitat"
        self.entries = []

    @classmethod
    def load(cls, path):
        data = yaml.safe_load(Path(path).expanduser().read_text()) or {}
        r = cls()
        r.split = data.get("split", r.split)
        r.level = data.get("level", r.level)
        r.target_size = data.get("target_size", r.target_size)
        r.outdir = data.get("outdir", r.outdir)
        r.entries = data.get("entries", [])
        return r

    def save(self, path):
        Path(path).expanduser().write_text(
            yaml.safe_dump(
                {
                    "split": self.split,
                    "level": self.level,
                    "target_size": self.target_size,
                    "outdir": self.outdir,
                    "entries": self.entries,
                },
                sort_keys=False,
                default_flow_style=False,
            )
        )


def resolved_for(catalog, entry):
    """The resolved ``{fine_part: material}`` map for ``entry``."""
    return conv.resolved_materials(
        catalog.zip_f, entry["shape_id"], entry["materials"], entry["level"]
    )


def entry_object_name(catalog, entry):
    """The Habitat object name ``entry`` will build to (``"<shape_id>?"`` if it
    can't currently be resolved, so the REPL echo stays usable)."""
    try:
        resolved = resolved_for(catalog, entry)
    except (KeyError, ValueError):
        return f"{entry['shape_id']}?"
    return conv.styled_object_name(
        entry["shape_id"], resolved, entry.get("name")
    )


def build(catalog, recipe):
    """Generate the Habitat object dataset for the whole recipe.

    Each entry is resolved to its concrete ``{fine_part: material}`` map and
    named from that content, so two entries describing the same object (same
    parts + materials, at either semantic level) collapse to a single ``.glb``
    written once. Alongside ``object_names.yaml`` a ``object_manifest.yaml``
    records what each name resolved to, and a copy of the recipe itself is
    saved as ``recipe.yaml`` so the dataset can be rebuilt from its own output.
    """
    names = []
    manifest = {}
    remap_cache = {}
    for entry in recipe.entries:
        shape_id = entry["shape_id"]
        level = entry["level"]
        style_entry = entry["materials"]
        remap = remap_cache.setdefault(
            (shape_id, level), conv.get_part_remap(shape_id, level)
        )
        resolved = conv.resolved_materials(
            catalog.zip_f, shape_id, style_entry, level
        )
        name = conv.styled_object_name(shape_id, resolved, entry.get("name"))
        if name in manifest:
            print(f"  skipped {name}: identical object already built")
            continue

        scene, scale = conv.build_styled_scene(
            catalog.zip_f, catalog.textures_map, shape_id, style_entry,
            recipe.target_size, part_remap=remap,
        )
        conv.write_object(scene, name, recipe.outdir)
        print(f"{name}: scale={scale:.4f} "
              f"extents={[round(float(e), 4) for e in scene.extents]}")
        names.append(name)
        manifest[name] = {
            "shape_id": shape_id,
            "class": catalog.class_of[shape_id],
            "level": level,
            "target_size": recipe.target_size,
            "materials": dict(sorted(resolved.items())),
        }

    outdir = Path(recipe.outdir).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    names_path = outdir / "object_names.yaml"
    names_path.write_text(yaml.safe_dump({"object_names": names}, sort_keys=False))
    manifest_path = outdir / "object_manifest.yaml"
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    recipe_path = outdir / "recipe.yaml"
    recipe.save(recipe_path)
    print(f"\nWrote {len(names)} objects to {outdir}")
    print(f"Object names list: {names_path}")
    print(f"Object manifest:   {manifest_path}")
    print(f"Recipe:            {recipe_path}")
    return names


# Lazily-started local web server that serves the preview directory, so the
# browser-based <model-viewer> can fetch the .glb over http (file:// would be
# blocked by the browser's CORS/fetch rules for large binaries).
_PREVIEW: dict[str, Any] = {"server": None, "port": None, "dir": None}

# <model-viewer> is a real (three.js-based) PBR renderer, unlike macOS
# Quick Look / Preview, whose glTF rendering is unreliable and was showing a
# gray mesh. It needs internet access to fetch the component from a CDN.
_VIEWER_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>compat3d preview: {title}</title>
<script type="module"
  src="https://unpkg.com/@google/model-viewer/dist/model-viewer.min.js"></script>
<style>html,body{{margin:0;height:100%}}model-viewer{{width:100%;height:100%}}
.label{{position:fixed;top:8px;left:12px;font:14px sans-serif;color:#333}}</style>
</head><body>
<div class="label">{title}</div>
<model-viewer src="{glb}" camera-controls auto-rotate shadow-intensity="1"
  exposure="1" environment-image="neutral"
  style="background:#e9e9e9"></model-viewer>
</body></html>
"""


def _ensure_preview_server(directory):
    """Start (once) a daemon http server for ``directory``; return its port."""
    import http.server
    import socketserver
    import threading
    import functools

    if _PREVIEW["server"] is not None:
        return _PREVIEW["port"]
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(directory)
    )
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    _PREVIEW.update(server=httpd, port=httpd.server_address[1], dir=directory)
    return _PREVIEW["port"]


def preview(catalog, recipe, shape_id, style_entry):
    """Preview one styled shape in the browser via a real PBR renderer.

    We deliberately avoid both trimesh's ``scene.show()`` (its legacy-OpenGL
    viewer can't render glTF PBR textures) and the macOS default app (Quick Look
    / Preview render glTF unreliably). Instead we export a .glb, serve it from a
    tiny local web server, and open a ``<model-viewer>`` page in the browser,
    which renders textured PBR correctly. Needs internet for the CDN component.
    """
    import webbrowser

    scene, _ = conv.build_styled_scene(
        catalog.zip_f, catalog.textures_map, shape_id, style_entry,
        recipe.target_size,
        part_remap=conv.get_part_remap(shape_id, recipe.level),
    )
    preview_dir = Path(tempfile.gettempdir()) / "compat3d_preview"
    preview_dir.mkdir(exist_ok=True)
    glb_name = f"{shape_id}.glb"
    scene.export(preview_dir / glb_name)
    html = preview_dir / f"{shape_id}.html"
    html.write_text(_VIEWER_HTML.format(title=shape_id, glb=glb_name))

    port = _ensure_preview_server(preview_dir)
    url = f"http://127.0.0.1:{port}/{html.name}"
    if webbrowser.open(url):
        print(f"Opened preview in your browser: {url}")
    else:
        print(f"Open this in a browser to preview: {url}")


# --------------------------------------------------------------------------
# Interactive shell
# --------------------------------------------------------------------------

HELP = """\
Commands:
  classes                         list object classes and shape counts
  shapes <class>                  list shape ids in a class
  parts <shape_id>                list a shape's parts
  materials [family]              list material families, or variants in one
  add <shape_id> [comps]          add object(s) from composition(s), e.g. 0-3 or 0,2
                                  (resolved to parts+materials now; index not kept)
  texture <shape_id>              hand-texture a shape's parts (sub-menu)
  viz <shape_id> [comp_k]         preview a composition in 3D
  list                            show current selection
  remove <index>                  remove a selection entry by its number
  split <train|valid>             set the split
  level <fine|coarse>             set the semantic level
  size <meters>                   set max object extent after rescale
  outdir <path>                   set the output dataset directory
  save <file.yaml>                save the current recipe
  load <file.yaml>                load a recipe
  build                           generate the Habitat dataset
  help                            show this help
  quit                            exit (warns if unbuilt changes)\
"""


def _parse_comps(text):
    """Parse '0', '0-3', '0,2,5' into a list of composition indices."""
    comps = []
    for part in text.split(","):
        if "-" in part:
            lo, hi = part.split("-")
            comps.extend(range(int(lo), int(hi) + 1))
        else:
            comps.append(int(part))
    return comps


def _texture_menu(catalog, recipe, shape_id):
    """Sub-shell: assign a material to each part of one shape; returns entry."""
    parts = catalog.parts(shape_id, recipe.level)
    split = catalog.split_for(shape_id, recipe.split)
    # Seed from composition 0 so every part starts with a sensible material.
    try:
        assignment = dict(catalog.composition(shape_id, 0, split, recipe.level))
        assignment = {p: assignment.get(p, "placeholder") for p in parts}
    except KeyError:
        assignment = {p: "placeholder" for p in parts}

    def show():
        print(f"\nTexturing {shape_id} ({catalog.class_of[shape_id]}):")
        for i, p in enumerate(parts):
            print(f"  [{i}] {p:32s} -> {assignment[p]}")

    show()
    print("  set <part#|name> <material> | base <comp_k> | fam [family] | "
          "viz | done | cancel")
    while True:
        try:
            raw = input("texture> ").strip()
        except EOFError:
            return None
        if not raw:
            continue
        cmd, _, arg = raw.partition(" ")
        arg = arg.strip()
        if cmd == "cancel":
            return None
        if cmd == "done":
            entry = {"shape_id": shape_id, "materials": assignment,
                     "level": recipe.level}
            resolved = conv.resolved_materials(
                catalog.zip_f, shape_id, assignment, recipe.level
            )
            auto = conv.styled_object_name(shape_id, resolved)
            typed = input(f"object name [{auto}]: ").strip()
            if typed and typed != auto:
                entry["name"] = typed
            return entry
        if cmd == "fam":
            if arg:
                mats = catalog.materials_by_family.get(arg)
                print("  " + ", ".join(mats) if mats else "  no such family")
            else:
                print("  " + ", ".join(sorted(catalog.materials_by_family)))
        elif cmd == "base":
            try:
                base = catalog.composition(shape_id, int(arg), split, recipe.level)
                for p in parts:
                    if p in base:
                        assignment[p] = base[p]
                show()
            except (KeyError, ValueError) as e:
                print(f"  could not load composition: {e}")
        elif cmd == "viz":
            preview(catalog, recipe, shape_id, assignment)
        elif cmd == "set":
            target, _, mat = arg.partition(" ")
            mat = mat.strip()
            part = parts[int(target)] if target.isdigit() else target
            if part not in assignment:
                print(f"  unknown part: {part}")
            elif not catalog.has_material(mat):
                print(f"  unknown material: {mat} (try 'fam' to list)")
            else:
                assignment[part] = mat
                show()
        else:
            print("  set <part#|name> <material> | base <comp_k> | fam | viz | "
                  "done | cancel")


def repl(catalog, recipe):
    print("3DCoMPaT++ -> Habitat dataset helper. Type 'help' for commands.\n")
    print(f"split={recipe.split} level={recipe.level} "
          f"size={recipe.target_size}m outdir={recipe.outdir}")
    dirty = False
    while True:
        try:
            raw = input("\ncompat3d> ").strip()
        except EOFError:
            break
        if not raw:
            continue
        cmd, _, arg = raw.partition(" ")
        arg = arg.strip()

        if cmd in ("quit", "exit", "q"):
            if dirty and input("Unbuilt changes. Quit anyway? [y/N] ").lower() != "y":
                continue
            break
        elif cmd in ("help", "h", "?"):
            print(HELP)
        elif cmd == "classes":
            for cls in sorted(catalog.shapes_by_class):
                print(f"  {cls:16s} {len(catalog.shapes_by_class[cls])}")
        elif cmd == "shapes":
            ids = catalog.shapes_by_class.get(arg)
            if not ids:
                print("  no such class (try 'classes')")
            else:
                print("  " + "  ".join(ids))
        elif cmd == "parts":
            if arg in catalog.class_of:
                print("  " + ", ".join(catalog.parts(arg, recipe.level)))
            else:
                print("  unknown shape id")
        elif cmd == "materials":
            if arg:
                mats = catalog.materials_by_family.get(arg)
                print("  " + ", ".join(mats) if mats else "  no such family")
            else:
                for fam in sorted(catalog.materials_by_family):
                    print(f"  {fam:12s} {len(catalog.materials_by_family[fam])}")
        elif cmd == "add":
            shape_id, _, comps = arg.partition(" ")
            if shape_id not in catalog.class_of:
                print("  unknown shape id")
                continue
            # Resolve each composition to a materials map now; the comp index is
            # not stored. A shape's compositions live in exactly one split.
            split = catalog.split_for(shape_id, recipe.split)
            try:
                new = [
                    {
                        "shape_id": shape_id,
                        "level": recipe.level,
                        "materials": catalog.composition(
                            shape_id, k, split, recipe.level
                        ),
                    }
                    for k in _parse_comps(comps.strip() or "0")
                ]
            except (KeyError, ValueError) as e:
                print(f"  cannot add: {e}")
                continue
            recipe.entries.extend(new)
            dirty = True
            for entry in new:
                print(f"  added {entry_object_name(catalog, entry)}")
        elif cmd == "texture":
            if arg not in catalog.class_of:
                print("  unknown shape id")
                continue
            entry = _texture_menu(catalog, recipe, arg)
            if entry:
                recipe.entries.append(entry)
                dirty = True
                print(f"  added {entry_object_name(catalog, entry)}")
        elif cmd == "viz":
            shape_id, _, ck = arg.partition(" ")
            if shape_id not in catalog.class_of:
                print("  unknown shape id")
                continue
            try:
                entry = catalog.composition(
                    shape_id, int(ck or 0),
                    catalog.split_for(shape_id, recipe.split), recipe.level,
                )
                preview(catalog, recipe, shape_id, entry)
            except (KeyError, ValueError) as e:
                print(f"  cannot preview: {e}")
        elif cmd == "list":
            if not recipe.entries:
                print("  (empty)")
            for i, e in enumerate(recipe.entries):
                print(f"  [{i}] {entry_object_name(catalog, e)} ({e['level']})")
        elif cmd == "remove":
            try:
                removed = recipe.entries.pop(int(arg))
                dirty = True
                print(f"  removed {removed['shape_id']}")
            except (ValueError, IndexError):
                print("  invalid index (see 'list')")
        elif cmd == "split":
            if arg in SPLITS:
                recipe.split = arg
            else:
                print(f"  split must be one of {SPLITS}")
        elif cmd == "level":
            if arg in LEVELS:
                recipe.level = arg
            else:
                print(f"  level must be one of {LEVELS}")
        elif cmd == "size":
            try:
                recipe.target_size = float(arg)
            except ValueError:
                print("  size must be a number (meters)")
        elif cmd == "outdir":
            recipe.outdir = arg or recipe.outdir
            print(f"  outdir={recipe.outdir}")
        elif cmd == "save":
            recipe.save(arg)
            print(f"  saved recipe to {arg}")
        elif cmd == "load":
            try:
                loaded = Recipe.load(arg)
                recipe.__dict__.update(loaded.__dict__)
                dirty = True
                print(f"  loaded {len(recipe.entries)} entries from {arg}")
            except (OSError, yaml.YAMLError) as e:
                print(f"  could not load: {e}")
        elif cmd == "build":
            if not recipe.entries:
                print("  nothing selected; use 'add' or 'texture' first")
            else:
                build(catalog, recipe)
                dirty = False
        else:
            print("  unknown command; type 'help'")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--zip", required=True, help="Path to the 3DCoMPaT++ 3D zip.")
    parser.add_argument("--recipe", help="Recipe YAML to preload.")
    parser.add_argument(
        "--build", action="store_true",
        help="Build immediately from --recipe and exit (no interactive shell).",
    )
    args = parser.parse_args()

    recipe = Recipe.load(args.recipe) if args.recipe else Recipe()

    with zipfile.ZipFile(Path(args.zip).expanduser(), "r") as zip_f:
        catalog = Catalog(zip_f)
        if args.build:
            if not recipe.entries:
                parser.error("--build needs a --recipe with at least one entry")
            build(catalog, recipe)
        else:
            repl(catalog, recipe)


if __name__ == "__main__":
    main()
