# `compat3d_helper.py` — user guide

A small interactive tool for building Habitat object datasets out of the
3DCoMPaT++ zip **without** having to memorize shape IDs or hand-write command
lines. You browse the dataset, pick objects, optionally re-texture their parts,
preview them in 3D, and then write everything out in one step.

If you've never touched this dataset before, read this top to bottom once — the
[Quick start](#quick-start) walkthrough is enough to produce a real dataset.

---

> **Prefer a GUI?** There's a browser-based version of this tool with a **live
> 3D preview** that re-renders as you edit materials — see
> [Web interface](#web-interface) below. It does everything the shell does
> (browse, hand-texture, save/load recipes, build) without typing commands.

## Contents

- [What this tool does](#what-this-tool-does)
- [Web interface](#web-interface)
- [Before you start](#before-you-start)
- [Quick start (a full session)](#quick-start-a-full-session)
- [Mental model: objects, parts, materials, compositions](#mental-model)
- [Command reference](#command-reference)
- [Hand-texturing a shape](#hand-texturing-a-shape)
- [The recipe file](#the-recipe-file)
- [Building without the shell](#building-without-the-shell)
- [What gets written](#what-gets-written)
- [Troubleshooting](#troubleshooting)

---

## What this tool does

The 3DCoMPaT++ zip contains thousands of raw 3D shapes plus "styles" that paint
materials onto each shape's parts. This helper lets you:

1. **Select objects** — find shapes by class (vase, chair, lamp, …) and add them.
2. **Texture their parts** — accept the dataset's ready-made material
   combinations, *or* assign any material to any part by hand.
3. **Choose the semantic level and split** — `fine`/`coarse` and `train`/`valid`.
4. **Preview** any object in a 3D window before committing.
5. **Build** the whole selection into a Habitat object dataset that Monty can
   load directly.

Your choices live in a **recipe** (a YAML file) that you can save, reload, and
rebuild later — so a dataset is fully reproducible from one file.

> This is a friendlier front-end to `convert_compat3d_to_habitat.py`. That
> script is still there for scripted/one-off use; the helper is for exploring
> and designing a set interactively.

---

## Web interface

If you'd rather click than type, `web_app.py` is a browser front-end over the
exact same logic (same `Catalog`, `Recipe`, and converter). Its headline feature
is a **live 3D preview**: the embedded viewer re-renders the styled object every
time you change a part's material — no separate `viz` tab, no manual refresh.

```bash
pip install flask pyyaml               # extra deps beyond the converter's
python web_app.py --zip ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip
```

Then open the printed `http://127.0.0.1:5000/`. The layout:

- **Left** — pick a class, then a shape (each shape is tagged `t`/`v` for its
  split, and dimmed when it's not in the current split); set split / level /
  size / output dir.
- **Center** — the live `<model-viewer>` preview with the current scale/extents.
- **Right** — one dropdown per part to assign materials (seeded from
  composition 0), a "reseed from comp" button, a read-only **Object name**
  preview (the auto hash name the add will produce), **Add hand-textured to
  recipe**, and **Add by composition(s)** (`0`, `0-3`, `0,2,5`) with a live
  preview of the names it will produce.
- **Bottom** — the current recipe. Each row's name is locked; click the 🔒 in
  the field to rename it (clear the field to restore the auto name). Remove
  entries inline, **Save** / **Load** a recipe YAML, and **Build dataset**.

`--recipe my_recipe.yaml` preloads a recipe at startup, just like the shell.

> Same caveat as `viz`: the live preview fetches the `<model-viewer>` component
> from a CDN, so the first render needs an internet connection. The server is
> single-user (it serializes scene-building over one shared zip handle).

---

## Before you start

1. **Get the zip.** You need the 3DCoMPaT++ 3D models zip (the `3D_ZIP`
   modality). See the top-level `README.md` for the licensing/download steps.
   The file looks like `3DCoMPaT_3D/3DCoMPaT_ZIP.zip`.

2. **Install dependencies** into the environment you'll run from:

   ```bash
   pip install trimesh pillow networkx
   ```

   The `viz` preview opens objects in your **web browser** (it starts a tiny
   local server and renders with `<model-viewer>`), so it needs no extra Python
   packages — just an internet connection the first time, to fetch the viewer
   component from a CDN.

3. **Launch the shell:**

   ```bash
   python compat3d_helper.py --zip ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip
   ```

   You'll see a prompt:

   ```
   3DCoMPaT++ -> Habitat dataset helper. Type 'help' for commands.

   split=train level=fine size=0.12m outdir=~/tbp/data/compat3d_habitat

   compat3d>
   ```

Type `help` at any time to list commands, and `quit` to leave.

---

## Quick start (a full session)

Goal: a small dataset with a couple of vases (one ready-made, one
hand-textured) and a jug, written to `~/tbp/data/my_compat3d`.

```text
compat3d> classes                      # see what object classes exist
  ...
  jug              123
  vase             254
  ...

compat3d> shapes vase                  # list shape ids in the 'vase' class
  29_000  29_001  29_002  ...

compat3d> outdir ~/tbp/data/my_compat3d
  outdir=~/tbp/data/my_compat3d

compat3d> add 29_000 0                  # add vase 29_000, composition 0
  added vase_000_abbfdaa6

compat3d> add 16_000 0-1                # add jug 16_000, compositions 0 and 1
  added jug_000_5de1a2c9              #   -> one entry per composition
  added jug_000_1f0c93a2

compat3d> texture 29_001                # hand-texture a second vase
  (opens the texturing sub-menu — see below)
  ...
  added vase_001_glassvase

compat3d> list                          # review the selection
  [0] vase_000_abbfdaa6 (fine)
  [1] jug_000_5de1a2c9 (fine)
  [2] jug_000_1f0c93a2 (fine)
  [3] vase_001_glassvase (fine)

compat3d> viz 29_000 0                  # optional: preview in 3D (close window to continue)

compat3d> save my_recipe.yaml           # save so you can rebuild later
  saved recipe to my_recipe.yaml

compat3d> build                         # write the dataset
  vase_000_abbfdaa6: scale=0.1200 extents=[...]
  jug_000_5de1a2c9:  scale=0.1200 extents=[...]
  jug_000_1f0c93a2:  scale=0.1200 extents=[...]
  vase_001_glassvase: scale=0.1200 extents=[...]

  Wrote 4 objects to /Users/you/tbp/data/my_compat3d
  Object names list: /Users/you/tbp/data/my_compat3d/object_names.yaml
  Object manifest:   /Users/you/tbp/data/my_compat3d/object_manifest.yaml

compat3d> quit
```

That's it. The output directory is a ready-to-use Habitat object dataset.

---

## Mental model

Four concepts, and how they map to commands:

| Concept | What it is | Where you see it |
|---|---|---|
| **Class** | A category like `vase`, `chair`, `lamp`. | `classes` |
| **Shape** | One geometry, identified by a shape ID like `29_000`. | `shapes <class>` |
| **Part** | A named region of a shape, e.g. a vase has `vase_container`, `vase_neck`, `pedestal`. | `parts <shape_id>` |
| **Material** | A texture applied to a part, e.g. `wood_04`, `marble_10`. Grouped into **families** (wood, metal, marble, glass, fabric, …). | `materials [family]` |

A **composition** is a ready-made assignment of materials to all parts of a
shape (the dataset ships up to 1000 of them per split/level). Picking
compositions with `add` is the fast path; **hand-texturing** with `texture`
lets you override the material on each part yourself.

The **semantic level** (`fine` / `coarse`) controls how finely a shape is
broken into parts before materials are assigned. `fine` exposes every part
(a vase's `vase_container`, `vase_neck`, `pedestal`); `coarse` **groups** those
into a handful of high-level parts (all three collapse to a single `body`), so
you texture fewer, larger regions. The **split** (`train` / `valid`) selects
which set of compositions to draw from. Set these *before* you `add` / `texture`,
since they determine which parts exist and which compositions are available.

> The released zip only contains the `fine` and `coarse` levels and the `train`
> and `valid` splits — there is no `medium` level or `test` split.

> The coarse grouping (which fine part maps to which coarse part, per class) is
> **not** in the dataset zip — the glTF models only carry fine part names. It
> comes from `metadata/hier_coarse.json`, bundled next to the scripts (sourced
> from the [3DCoMPaT-v2 metadata](https://github.com/Vision-CAIR/3DCoMPaT-v2/blob/main/metadata/hier_coarse.json)).
> Without that file the `coarse` level can't group parts.

---

## Command reference

Run `help` in the shell for this same list. Arguments in `<…>` are required,
`[…]` are optional.

### Browsing

| Command | What it does |
|---|---|
| `classes` | List every object class and how many shapes it has. |
| `shapes <class>` | List the shape IDs in a class (e.g. `shapes vase`). |
| `parts <shape_id>` | List a shape's parts (the things you can texture). |
| `materials` | List material families and how many variants each has. |
| `materials <family>` | List the variants in one family (e.g. `materials wood`). |

### Selecting objects

| Command | What it does |
|---|---|
| `add <shape_id> [comps]` | Add one object per ready-made composition, resolved to its parts+materials now (the comp index isn't kept). `comps` is e.g. `0`, `0-3` (range), or `0,2,5` (list). Defaults to `0`. |
| `texture <shape_id>` | Open the [hand-texturing](#hand-texturing-a-shape) sub-menu for a shape. |
| `list` | Show the current selection with index numbers. |
| `remove <index>` | Remove a selection entry by its number (from `list`). |

### Settings

| Command | What it does |
|---|---|
| `split <train\|valid>` | Set which split's compositions to use. |
| `level <fine\|coarse>` | Set the semantic (part) level. |
| `size <meters>` | Max object extent after rescaling (default `0.12`, YCB-like). |
| `outdir <path>` | Output dataset directory. |

### Preview, save, build

| Command | What it does |
|---|---|
| `viz <shape_id> [comp_k]` | Preview a composition in your web browser (renders with `<model-viewer>` via a local server). Default comp `0`. |
| `save <file.yaml>` | Save the current recipe (selection + settings) as YAML. |
| `load <file.yaml>` | Load a recipe, replacing the current one. |
| `build` | Write the whole selection as a Habitat dataset. |
| `help` | Show the command list. |
| `quit` | Exit (warns if you have unbuilt changes). |

---

## Hand-texturing a shape

`texture <shape_id>` opens a focused sub-menu so you can set the material on
each part yourself. It starts by seeding every part from composition 0 so you
always begin from something valid:

```text
compat3d> texture 29_001

Texturing 29_001 (vase):
  [0] vase_container                   -> metal_53
  [1] vase_neck                        -> wood_04
  [2] pedestal                         -> metal_28
  set <part#|name> <material> | base <comp_k> | fam [family] | viz | done | cancel

texture> fam                                   # list material families
  ceramic, fabric, glass, granite, leather, marble, metal, ...

texture> fam glass                             # list variants in a family
  glass_00, glass_01, glass_02, glass_03, glass_04, glass_05

texture> set 0 glass_03                         # set part [0] by number
  ... (table reprints with the change)

texture> set vase_neck glass_03                 # or set a part by name
  ...

texture> base 7                                 # reseed all parts from composition 7
  ...

texture> viz                                    # preview your in-progress texturing

texture> done
object name [vase_001_1a2b3c4d]: glassvase      # Enter to accept the auto name,
                                                # or type your own → vase_001_glassvase
```

Sub-menu commands:

| Command | What it does |
|---|---|
| `set <part#\|name> <material>` | Assign a material to a part. Use the bracket number or the part name. The material must exist (use `fam` to find valid names). |
| `base <comp_k>` | Reseed every part from composition `comp_k` — handy as a starting point. |
| `fam [family]` | List material families, or the variants within one. |
| `viz` | Preview the current in-progress texturing in 3D. |
| `done` | Finish; you'll be shown the **auto object name** (a hash of the parts + materials). Press Enter to keep it, or type your own. |
| `cancel` | Discard and return without adding anything. |

---

## The recipe file

`save` writes a YAML file capturing everything needed to rebuild the dataset:

```yaml
split: train
level: fine
target_size: 0.12
outdir: ~/tbp/data/my_compat3d
entries:
- shape_id: '29_000'
  level: fine
  materials:
    vase_container: metal_53
    vase_neck: wood_04
    pedestal: metal_28
- shape_id: '29_001'
  level: fine
  materials:
    vase_container: glass_03
    vase_neck: glass_03
    pedestal: metal_28
  name: glassvase          # optional; omit to use the content-hash name
```

- **Every entry is one object**: `{shape_id, level, materials}` (+ optional
  `name`). Picking a dataset composition just fills `materials` in at add time —
  `add 29_000 0-3` writes four entries, the composition index isn't kept.
- `materials` is keyed at the entry's `level` (fine part names, or coarse group
  names), so the entry keeps resolving after you change the recipe's `level`.
  The recipe-wide `split` / `level` only govern the seed source and *new*
  additions.
- 3DCoMPaT++ `train` / `valid` is a **disjoint partition of the shapes** (a shape
  is in exactly one), so the composition picker looks each shape up in its own
  split regardless of the recipe default.
- **Object names are derived from the resolved parts + materials** — two entries
  with the same content (however they were added, at `fine` or `coarse`) build to
  the **same** name and the `.glb` is written once. Add an optional `name:` to
  override it.
- You can edit this by hand and `load` it back, or pass it to `--build`.
- Keep recipes in version control to make a dataset reproducible.

---

## Building without the shell

Once you have a recipe, rebuild it non-interactively:

```bash
python compat3d_helper.py \
    --zip ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip \
    --recipe my_recipe.yaml \
    --build
```

This skips the prompt entirely, builds the dataset described by the recipe, and
exits. Useful in scripts or CI.

---

## What gets written

`build` produces a standard Habitat object dataset under your `outdir`:

```
<outdir>/
  objects/
    vase_000_abbfdaa6/
      vase_000_abbfdaa6.glb                 # the rescaled, textured mesh
      vase_000_abbfdaa6.object_config.json  # Habitat object config
    jug_000_5de1a2c9/ ...
    vase_001_glassvase/ ...                 # entries with a name: keep that name
  object_names.yaml                         # ready-to-paste list of object names
  object_manifest.yaml                      # name -> shape_id, level, materials
  recipe.yaml                               # copy of the recipe that built this
```

- **Object names** follow `<class>_<shape_num>_<suffix>`, where `<suffix>` is an
  8-char hash of the resolved `{part: material}` map, or the `name` you gave the
  entry. Identical content ⇒ identical name ⇒ built once — so the same object
  can't sneak in twice under two names, and `fine`/`coarse` versions that end up
  texturing every part the same way collapse together.
- `object_manifest.yaml` is the reverse lookup: for each name, the `shape_id`,
  `level`, and the exact resolved `{part: material}` map.
- `recipe.yaml` is a copy of the recipe used for the build, so every dataset
  carries what it needs to be rebuilt (`--recipe <outdir>/recipe.yaml --build`)
  or reopened for editing. It is overwritten on each build.
- Meshes are rescaled so the largest dimension equals `size` (default 0.12 m)
  and centered on their bounding box, so they behave like YCB objects in Habitat.
- `object_names.yaml` lists every object — paste these names into your Monty
  experiment's env interface config. See `README.md` §3 for how to point Monty
  at the dataset.

---

## Troubleshooting

**`unknown shape id`** — the ID doesn't exist (or you used the class name).
Run `shapes <class>` to get valid IDs; they look like `29_000`.

**`unknown material`** in the texture menu — the material name is wrong. Run
`fam` to list families and `fam <family>` to list exact names like `wood_04`.

**`could not load composition` / `cannot preview`** — that shape has no style in
the current split/level/composition. Try a different `comp_k`, or switch
`split` / `level`. Not every shape appears in every composition.

**Objects render as a flat gray** — two unrelated causes, both fixed in the
helper but worth knowing if you inspect files yourself:

1. *Wrong renderer.* trimesh's own window (`scene.show()` /
   `trimesh.load(...).show()`) and macOS Quick Look / Preview do **not** reliably
   render glTF PBR textures — they show gray. Use a real glTF renderer:
   `viz` (which opens `<model-viewer>` in your browser),
   <https://gltf-viewer.donmccurdy.com>, or the VS Code "glTF Tools" extension.
2. *Fully-metallic materials.* The raw 3DCoMPaT materials leave the metalness
   unset, which glTF treats as fully metallic — with no environment map that
   renders as gray. The converter forces materials matte so the color shows; if
   you ever see gray in a *real* renderer, make sure you rebuilt with the current
   converter (older builds are fully metallic).
3. *Missing vertex normals.* glTF meshes without a NORMAL attribute are drawn
   unlit (flat gray) by strict renderers like `<model-viewer>`. The converter
   computes and attaches normals with numpy (so it works even without `scipy`
   installed); again, rebuild with the current converter if older files look
   gray.

**`viz` opened the browser but the model area is blank/gray** — `<model-viewer>`
is fetched from a CDN, so the first preview needs internet. The page URL is
printed (`http://127.0.0.1:<port>/...`); the textured `.glb` is alongside it in
your temp dir if you'd rather open it in another viewer.

**Important:** edits to the helper or converter only take effect in a **freshly
started** session — a running `compat3d>` shell keeps the old code in memory.
After any code change, `quit` and relaunch before rebuilding or previewing.

**`ModuleNotFoundError: No module named 'trimesh'`** — install the
dependencies (`pip install trimesh pillow networkx pyyaml`) into the environment
you're running the helper from.

**Nothing happens on `build`** — you haven't selected anything yet. Use `add`
or `texture` first; check with `list`.
