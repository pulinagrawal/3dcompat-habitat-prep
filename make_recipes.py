# Copyright 2026 Thousand Brains Project
#
# Use of this source code is governed by the MIT
# license that can be found in the LICENSE file or at
# https://opensource.org/licenses/MIT.

"""Write the recipe YAMLs for the journal datasets 3DC-Texture and 3DC-Mixed.

The recipes are consumed by ``compat3d_helper.py --recipe <r>.yaml --build``.

* **3DC-Texture** -- for each ``(class, family)`` in ``TEXTURE_PLAN``: one shape
  and one of the dataset's own compositions (so the object is realistic), then
  ``--variants - 1`` copies that differ only in the material of one *slot* --
  the set of parts sharing a material in the composition. The slot is the one
  covering the most *visible* surface (see ``part_visible_fractions``), and
  must belong to ``family`` and cover at least ``--min-slot-area`` of it. Replacement materials come from the
  same family (e.g. other woods on the same wooden parts), have texture energy
  >= ``--energy-floor``, and are the ones closest in mean color to the original,
  so center-pixel color separates the variants as little as possible.
* **3DC-Mixed** -- ``--mixed-per-class`` random shapes from each of
  ``MIXED_CLASSES``, dataset composition 0 (multi-material, as shipped).
* **Phase 2 subsets** -- ``--phase2-shapes`` 3DC-Texture shapes (all variants)
  from distinct families: per family, the shape whose varied slot has the
  largest visible share; then the families whose best share is largest. One
  recipe per ``--phase2-sizes`` value.

Material statistics come from ``material_stats.py``. Everything is fixed by
``--seed``.

    python make_recipes.py --zip ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip
"""

import argparse
import csv
import json
import math
import random
import zipfile
from collections import Counter
from pathlib import Path

import numpy as np
import yaml
import trimesh

import compat3d_helper as helper

conv = helper.conv

# (class, family of the varied slot). Families follow what the dataset's own
# compositions put on each class's largest parts.
TEXTURE_PLAN = [
    ("dresser", "wood"), ("table", "wood"), ("cabinet", "wood"),
    ("sofa", "fabric"), ("bed", "fabric"),
    ("chair", "leather"), ("ottoman", "leather"),
    ("vase", "metal"), ("jug", "metal"),
    ("toilet", "marble"),
]
# All 42 classes minus 12 thin / open-frame ones (wires, rods, cloth, frames).
EXCLUDED_FROM_MIXED = [
    "airplane", "bbq_grill", "bicycle", "coat_rack", "curtain", "fan",
    "faucet", "gazebo", "ladder", "parasol", "shower", "trolley",
]
MIXED_CLASSES = [c for c in conv.CLASS_NAMES if c not in EXCLUDED_FROM_MIXED]


def load_stats(path):
    """``material -> stats row`` for every material."""
    stats = {}
    with open(path) as f:
        for row in csv.DictReader(f):
            for k in ("mean_h", "mean_s", "mean_v", "texture_energy"):
                row[k] = float(row[k])
            stats[row["material"]] = row
    return stats


def color_dist(a, b):
    """Euclidean distance in the HSV cylinder (S*cos H, S*sin H, V)."""
    def xyz(m):
        h = math.radians(m["mean_h"]) if not math.isnan(m["mean_h"]) else 0.0
        return m["mean_s"] * math.cos(h), m["mean_s"] * math.sin(h), m["mean_v"]
    return math.dist(xyz(a), xyz(b))


def _view_dirs(n):
    """``n`` roughly uniform unit vectors on the sphere (Fibonacci lattice)."""
    i = np.arange(n) + 0.5
    phi, theta = np.arccos(1 - 2 * i / n), np.pi * (1 + 5 ** 0.5) * i
    return np.stack([np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi),
                     np.cos(phi)], axis=1)


def part_visible_fractions(catalog, shape_id, n_points=60000, n_views=42, res=160):
    """``fine part -> fraction of the object's surface visible from outside``.

    Raw surface area counts hidden faces (inner shelves, the inside of a
    drawer). Instead, sample points on the surface, view them orthographically
    from ``n_views`` directions over the whole sphere (eval rotations are
    random), keep the points nearest the camera in each ``res x res`` pixel,
    and count visible points per part.
    """
    gltf = json.load(catalog.zip_f.open(f"{conv.MODELS_DIR}{shape_id}.gltf"))
    part_of = {
        m["name"]: gltf["images"][gltf["textures"][
            m["pbrMetallicRoughness"]["baseColorTexture"]["index"]]["source"]]["name"]
        for m in gltf["materials"]
    }
    parts = catalog.parts(shape_id, "fine")
    any_mat = next(iter(catalog.textures_map))
    scene, _ = conv.build_styled_scene(  # scaled to max extent 1
        catalog.zip_f, catalog.textures_map, shape_id,
        {p: any_mat for p in parts}, 1.0,
    )
    meshes = scene.dump(concatenate=False)
    total = sum(m.area for m in meshes)
    points, labels = [], []
    for m in meshes:
        p, _ = trimesh.sample.sample_surface(
            m, max(1, int(n_points * m.area / total)), seed=0)
        points.append(p)
        labels += [parts.index(part_of[m.visual.material.name])] * len(p)
    points, labels = np.concatenate(points), np.array(labels)

    visible = np.zeros(len(parts))
    for d in _view_dirs(n_views):
        u = np.cross(d, [0, 0, 1] if abs(d[2]) < 0.9 else [1, 0, 0])
        u /= np.linalg.norm(u)
        v = np.cross(d, u)
        px = ((points @ u + 0.6) / 1.2 * res).astype(int).clip(0, res - 1)
        py = ((points @ v + 0.6) / 1.2 * res).astype(int).clip(0, res - 1)
        cell, depth = px * res + py, -(points @ d)
        zbuf = np.full(res * res, np.inf)
        np.minimum.at(zbuf, cell, depth)
        front = depth <= zbuf[cell] + 1.5 / res
        visible += np.bincount(labels[front], minlength=len(parts))
    return dict(zip(parts, visible / visible.sum()))


class Compositions:
    """Cached ``comp_fine_<k>.json`` lookups."""

    def __init__(self, zip_f):
        self.zip_f, self.cache = zip_f, {}

    def get(self, shape_id, split, k):
        if (split, k) not in self.cache:
            self.cache[(split, k)] = json.load(
                self.zip_f.open(f"{conv.STYLES_DIR}{split}/comp_fine_{k}.json"))
        prefix = shape_id + "__"
        return next((v for key, v in self.cache[(split, k)].items()
                     if key.startswith(prefix)), None)


def iter_candidates(catalog, comps, stats, all_stats, cls, family, rng, args):
    """Qualifying (shape, composition) candidates in seeded order, with variants.

    At most one candidate per shape (its first qualifying composition): the
    Habitat checks that follow (``select_dataset_shapes.py``) reject mostly on
    geometry, which a second composition of the same shape would not fix.
    """
    shapes = sorted(catalog.shapes_by_class[cls])
    rng.shuffle(shapes)
    for shape_id in shapes[: args.max_shapes]:
        split = catalog.split_for(shape_id, "train")
        area = None
        for k in range(args.max_comps):
            comp = comps.get(shape_id, split, k)
            if comp is None:
                continue
            if area is None:
                area = part_visible_fractions(catalog, shape_id)
            slot_area = Counter()
            for part, frac in area.items():
                slot_area[comp[part]] += frac
            material, frac = slot_area.most_common(1)[0]
            if (material not in stats or stats[material]["family"] != family
                    or stats[material]["texture_energy"] < args.energy_floor
                    or frac < args.min_slot_area):
                continue
            # Skip materials already on the object's other parts (or images
            # identical to them), so the varied slot stays distinct.
            present = set(comp.values()) | {
                row["duplicate_of"] for row in all_stats.values()
                if row["material"] in comp.values()}
            pool = [m for m in stats.values()
                    if m["family"] == family and m["material"] not in present
                    and m["texture_energy"] >= args.energy_floor]
            if len(pool) < args.variants - 1:
                continue
            pool.sort(key=lambda m: (color_dist(m, stats[material]), m["material"]))
            variants = [material] + [m["material"] for m in pool[: args.variants - 1]]
            yield shape_id, k, comp, material, frac, variants
            break  # next shape


def find_base(catalog, comps, stats, all_stats, cls, family, rng, args):
    """First qualifying candidate (see ``iter_candidates``)."""
    for candidate in iter_candidates(
            catalog, comps, stats, all_stats, cls, family, rng, args):
        return candidate
    raise ValueError(f"no {cls} shape with a dominant {family} slot found")


def variant_entries(shape_id, k, comp, material, variants):
    """Recipe entries: the composition with ``material``'s slot swapped per variant."""
    return [
        {
            "shape_id": shape_id,
            "level": "fine",
            "materials": {p: (new if m == material else m) for p, m in comp.items()},
            "name": f"c{k}_{new}",
        }
        for new in variants
    ]


def write_candidates(catalog, stats, all_stats, args, out):
    """Ranked candidates per class for the Habitat-based selection step.

    ``candidates_texture.yaml``: per 3DC-Texture class, up to ``--candidates``
    (shape, composition, slot, variants) candidates, each with its recipe
    entries. ``candidates_mixed.yaml``: per 3DC-Mixed class, up to
    ``--mixed-candidates`` composition-0 entries in seeded order.
    """
    comps = Compositions(catalog.zip_f)
    rng = random.Random(args.seed)
    texture = {}
    extra = [tuple(x.split(":")) for x in args.extra_classes.split(",") if x]
    for cls, family in TEXTURE_PLAN + extra:
        texture[cls] = []
        for shape_id, k, comp, material, frac, variants in iter_candidates(
                catalog, comps, stats, all_stats, cls, family, rng, args):
            texture[cls].append({
                "shape_id": shape_id, "comp": k, "family": family,
                "slot": sorted(p for p, m in comp.items() if m == material),
                "slot_visible_fraction": round(float(frac), 3),
                "entries": variant_entries(shape_id, k, comp, material, variants),
            })
            if len(texture[cls]) >= args.candidates:
                break
        print(f"  {cls}: {len(texture[cls])} texture candidates")
    mrng = random.Random(args.seed + 1)
    mixed = {}
    for cls in MIXED_CLASSES:
        shapes = mrng.sample(catalog.shapes_by_class[cls],
                             min(args.mixed_candidates, len(catalog.shapes_by_class[cls])))
        mixed[cls] = [{
            "shape_id": sid, "level": "fine",
            "materials": catalog.composition(
                sid, 0, catalog.split_for(sid, "train"), "fine"),
        } for sid in shapes]
    header = (f"# Generated by make_recipes.py --candidates (seed={args.seed}); "
              "input to select_dataset_shapes.py.\n")
    for name, data in (("candidates_texture.yaml", texture),
                       ("candidates_mixed.yaml", mixed)):
        (out / name).write_text(header + yaml.safe_dump(data, sort_keys=False))
        print(f"wrote {out / name}")


def texture_entries(catalog, stats, all_stats, args):
    """3DC-Texture recipe entries and a per-shape summary."""
    comps = Compositions(catalog.zip_f)
    rng = random.Random(args.seed)
    entries, summary = [], []
    for cls, family in TEXTURE_PLAN:
        shape_id, k, comp, material, frac, variants = find_base(
            catalog, comps, stats, all_stats, cls, family, rng, args)
        slot = sorted(p for p, m in comp.items() if m == material)
        entries.extend(variant_entries(shape_id, k, comp, material, variants))
        summary.append((cls, shape_id, k, family, slot, frac, comp, variants))
    return entries, summary


def mixed_entries(catalog, rng, per_class):
    entries = []
    for cls in MIXED_CLASSES:
        for shape_id in sorted(rng.sample(catalog.shapes_by_class[cls], per_class)):
            split = catalog.split_for(shape_id, "train")
            entries.append({
                "shape_id": shape_id,
                "level": "fine",
                "materials": catalog.composition(shape_id, 0, split, "fine"),
            })
    return entries


def write_recipe(path, outdir, target_size, entries, header):
    recipe = helper.Recipe()
    recipe.level, recipe.target_size, recipe.outdir = "fine", target_size, outdir
    recipe.entries = entries
    recipe.save(path)
    path.write_text("".join(f"# {line}\n" for line in header) + path.read_text())
    print(f"wrote {path} ({len(entries)} objects)")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--zip", required=True)
    parser.add_argument("--stats", default="material_stats.csv")
    parser.add_argument("--outdir", default="recipes")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--target-size", type=float, default=0.12,
                        help="Placeholder until the Phase 2 decision.")
    parser.add_argument("--variants", type=int, default=5,
                        help="Objects per shape, including the base composition.")
    parser.add_argument("--energy-floor", type=float, default=5.0)
    parser.add_argument("--min-slot-area", type=float, default=0.4)
    parser.add_argument("--max-shapes", type=int, default=40,
                        help="Shapes tried per class before giving up.")
    parser.add_argument("--max-comps", type=int, default=20,
                        help="Compositions tried per shape.")
    parser.add_argument("--mixed-per-class", type=int, default=2)
    parser.add_argument("--phase2-shapes", type=int, default=3)
    parser.add_argument("--phase2-sizes", default="0.12,0.25,0.5")
    parser.add_argument("--candidates", type=int, default=0,
                        help="Write ranked candidates (this many per 3DC-Texture "
                             "class) for select_dataset_shapes.py, and exit.")
    parser.add_argument("--mixed-candidates", type=int, default=20)
    parser.add_argument("--extra-classes", default="",
                        help="With --candidates: extra class:family pairs (e.g. "
                             "love_seat:wood) appended after TEXTURE_PLAN, as "
                             "replacements for classes with no passing shape.")
    args = parser.parse_args()

    all_stats = load_stats(args.stats)
    # Candidates exclude materials whose image duplicates another material's.
    stats = {m: row for m, row in all_stats.items() if not row["duplicate_of"]}
    out = Path(args.outdir)
    out.mkdir(exist_ok=True)
    common = [f"Generated by make_recipes.py (seed={args.seed}); do not hand-edit."]

    if args.candidates:
        with zipfile.ZipFile(Path(args.zip).expanduser()) as zip_f:
            write_candidates(helper.Catalog(zip_f), stats, all_stats, args, out)
        return

    with zipfile.ZipFile(Path(args.zip).expanduser()) as zip_f:
        catalog = helper.Catalog(zip_f)
        tex, summary = texture_entries(catalog, stats, all_stats, args)
        mixed = mixed_entries(catalog, random.Random(args.seed + 1), args.mixed_per_class)

    tex_header = common + [
        f"3DC-Texture: dataset composition + {args.variants - 1} same-family swaps "
        f"of the largest slot (>= {args.min_slot_area:.0%} of visible surface), "
        f"texture-energy floor {args.energy_floor}",
    ] + [
        f"  {cls} {sid} comp {k}: {family} slot {slot} ({frac:.0%}) -> {variants}"
        for cls, sid, k, family, slot, frac, _, variants in summary
    ]
    write_recipe(out / "compat3d_texture.yaml", "~/tbp/data/compat3d_texture",
                 args.target_size, tex, tex_header)
    write_recipe(out / "compat3d_mixed.yaml", "~/tbp/data/compat3d_mixed",
                 args.target_size, mixed,
                 common + [f"3DC-Mixed: {args.mixed_per_class} shapes x "
                           f"{len(MIXED_CLASSES)} classes, composition 0"])
    best_per_family = {}
    for cls, sid, _, family, _, frac, _, _ in summary:
        if frac > best_per_family.get(family, ("", "", -1))[2]:
            best_per_family[family] = (cls, sid, frac)
    p2 = sorted(best_per_family.values(), key=lambda b: -b[2])[: args.phase2_shapes]
    p2_shapes = {sid for _, sid, _ in p2}
    p2_entries = [e for e in tex if e["shape_id"] in p2_shapes]
    for size in (float(s) for s in args.phase2_sizes.split(",")):
        tag = f"{round(size * 100):03d}"
        write_recipe(out / f"compat3d_texture_p2_{tag}.yaml",
                     f"~/tbp/data/compat3d_texture_p2_{tag}", size, p2_entries,
                     tex_header + ["Phase 2 subset: " + ", ".join(
                         f"{cls} {sid} ({frac:.0%})" for cls, sid, frac in p2)])

    print("\n3DC-Texture (variant: H deg / S / V / energy):")
    for cls, sid, k, family, slot, frac, comp, variants in summary:
        others = sorted({m for m in comp.values() if m != variants[0]})
        print(f"  {cls} {sid} comp {k}: {family} slot {slot} = {frac:.0%} of visible surface; "
              f"other materials {others}")
        for m in variants:
            s = stats[m]
            print(f"    {m:12s} {s['mean_h']:6.1f} / {s['mean_s']:.2f} / "
                  f"{s['mean_v']:.2f} / {s['texture_energy']:5.1f}")


if __name__ == "__main__":
    main()
