# 3DCoMPaT++ → Habitat dataset prep for Monty LTP experiments

Converts stylized 3D shapes from the [3DCoMPaT++ dataset](https://3dcompat-dataset.org/)
into a Habitat-sim object dataset usable by `tbp.monty` (analogous to the
`retextured_ycb` dataset used on the `Add-rotation-invariant-LTP-feature-extraction`
branch). This lives outside the public `tbp.monty` repo on purpose: it is
exploratory tooling tied to a dataset that requires a license agreement.

## Why 3DCoMPaT++ for LTP testing

Each shape can be rendered with multiple "compositions" — different material
assignments to the same parts of the same geometry. That gives many objects with
identical geometry but different textures, which is exactly what the
rotation-invariant LTP (local ternary pattern) features need to discriminate.

The default 11-object test set mirrors the retextured-YCB experiment
(baseball + 3 retextures, softball + 3 retextures, 3 distinct objects):

| Shape ID | Object names | Compositions |
|---|---|---|
| `29_000` | `vase_000_c00`–`vase_000_c03` | 4 material variants |
| `16_000` | `jug_000_c00`–`jug_000_c03` | 4 material variants |
| `1c_000` | `planter_000_c00` | 1 |
| `23_001` | `stool_001_c00` | 1 |
| `02_001` | `basket_001_c00` | 1 |

Object names are `<class>_<shape_num>_c<comp>` — the class name (from
`metadata/classes.json`, indexed by the hex prefix of the shape ID) keeps names
recognizable, while shape number + composition index keep them unique.

## 1. Get the data

3DCoMPaT++ requires signing a licensing agreement (Google form) before
download: see https://3dcompat-dataset.org/doc/dl-dataset.html. Once approved
you get S3 access and a `download.py` script; fetch the **3D meshes** modality:

```bash
python3 download.py --n-comp compat_010 --modality 3D_ZIP --outdir ./3DCoMPaT_3D/
```

The zip contains raw glTF shapes (`models/`), per-composition style JSONs
(`styles/`), material textures, and `textures_map.json`.

## 2. Build the dataset (web app — recommended)

The web app is the primary way to use this repo. It's a browser front-end over
the same `Catalog` / `Recipe` / converter logic, with a **live 3D preview** that
re-renders the styled object as you edit materials — so you can browse classes,
shapes, parts and materials, add objects by composition, hand-texture parts, set
the split / level / size / outdir, save/load a recipe, and build the dataset to
disk, all without memorizing shape IDs or writing command lines.

![The compat3d web app: class / shape browser on the left, live 3D preview in
the center, per-part material editor on the right, and the recipe table across
the bottom](webapp.png)

```bash
pip install trimesh pillow networkx pyyaml flask   # in the tbp.monty conda env
export MONTY_DATA=~/tbp/data

./run.sh                                 # bundled zip at ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip
ZIP=./3DCoMPaT_3D/<the_models_zip>.zip ./run.sh   # or point at another zip
```

Then open the printed `http://127.0.0.1:5000/`. `run.sh` just calls
`python web_app.py --zip <ZIP> --host <HOST> --port <PORT>`; extra flags are
passed through (`./run.sh --recipe recipe.yaml`). The live preview fetches the
`<model-viewer>` component from a CDN, so the first render needs an internet
connection.

**See [`HELPER.md`](HELPER.md) for the full guide** to the concepts (objects,
parts, materials, compositions, semantic level, split) and the recipe file — it
covers the shell tool but the web app exposes the same choices.

**Build output.** Clicking **build** writes, under the recipe's `outdir` (e.g.
`$MONTY_DATA/compat3d_habitat`):

- `objects/<name>/<name>.glb` + `<name>.object_config.json` per object — the
  `objects/` parent directory is what makes the output directly loadable as a
  Monty/habitat `data_path`. Each mesh is rescaled so its max extent is 0.12 m
  (YCB-like scale; tune with the size setting) and centered on its bounding-box
  center.
- `object_names.yaml` — the names to list in Monty's env interface configs.
- `object_manifest.yaml` — records what `{part: material}` map each name
  resolved to.
- `recipe.yaml` — a copy of the recipe that produced the build, so the dataset
  can be rebuilt or reloaded from its own directory.

Each object is named `<class>_<shape_num>_<hash>`, where `<hash>` is an 8-char
digest of the resolved `{part: material}` map (or a `name` you give the entry).
Objects with identical parts + materials — by composition or by hand, `fine` or
`coarse` — share one name and are built once.

The selection is a **recipe** (a YAML file) you can save and reload, so a
dataset is fully reproducible from one file.

Sanity-check one export before running experiments by opening the `.glb` in a
glTF viewer that renders textures (on macOS, Quick Look / Preview):

```bash
open "$MONTY_DATA/compat3d_habitat/objects/<name>/<name>.glb"
```

(Avoid `trimesh.load(...).show()` for this — its legacy-OpenGL viewer renders
glTF PBR textures as a flat gray, so it's not a reliable check.)

Note: the released zip only ships the `fine` and `coarse` semantic levels and
the `train` and `valid` splits (there is no `medium` level or `test` split).

### Alternatives: scripting the build

Both alternatives write the same `objects/…` layout and `object_names.yaml`.

**Interactive shell.** `compat3d_helper.py` is a text REPL with the same
capabilities as the web app (minus the embedded live preview — `viz <shape_id>`
opens a preview in a separate browser tab). Full walkthrough and command
reference in [`HELPER.md`](HELPER.md).

```bash
python compat3d_helper.py --zip ./3DCoMPaT_3D/<the_models_zip>.zip
```

A saved recipe rebuilds non-interactively for reproducibility:

```bash
python compat3d_helper.py --zip ... --recipe recipe.yaml --build
```

**Standalone converter.** `convert_compat3d_to_habitat.py` is a one-shot CLI for
when you already know the shape IDs and compositions you want. It names objects
`<class>_<shape_num>_c<comp>` and does not write `object_manifest.yaml`.

```bash
python convert_compat3d_to_habitat.py \
    --zip ./3DCoMPaT_3D/<the_models_zip>.zip \
    --outdir $MONTY_DATA/compat3d_habitat
```

## 3. Use from Monty

The output directory is a standard habitat object dataset, so integration is
pure configuration (no Monty code): copy
`src/tbp/monty/conf/environment/habitat_ycb_dist_agent_semantics0.yaml` to a
new environment config and change only its `data_path` to
`${path.expanduser:${oc.env:MONTY_DATA}/compat3d_habitat}`, then list the
names from `object_names.yaml` as `object_names` in the experiment's env
interface configuration — the same pattern the YCB experiments use.

## Notes / caveats

- The converter replicates the official style-application logic from
  [3DCoMPaT-v2 `utils3D/gltf.py`](https://github.com/Vision-CAIR/3DCoMPaT-v2/blob/main/loaders/3D/utils3D/gltf.py)
  for the `fine` semantic level (no part remapping). It has **not yet been run
  against real data** (download pending license approval) — expect to iterate
  on zip-internal paths if the released zip layout differs.
- Habitat renders glTF PBR materials; some 3DCoMPaT materials may look
  different than in their Blender-based renderer. The LTP features only need
  consistent texture contrast, not physically faithful rendering.
- Shape IDs come from
  [`metadata/split.json`](https://raw.githubusercontent.com/Vision-CAIR/3DCoMPaT-v2/main/metadata/split.json);
  class prefix is the hex class index in
  [`metadata/classes.json`](https://raw.githubusercontent.com/Vision-CAIR/3DCoMPaT-v2/main/metadata/classes.json).
