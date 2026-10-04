# Copyright 2026 Thousand Brains Project
#
# Use of this source code is governed by the MIT
# license that can be found in the LICENSE file or at
# https://opensource.org/licenses/MIT.

"""Per-material color/texture statistics for the 3DCoMPaT++ materials.

For every material in ``textures_map.json`` this loads its diffuse texture from
the zip and records:

* ``mean_h`` -- circular mean hue in degrees [0, 360)
* ``hue_spread`` -- circular standard deviation of hue in degrees
* ``mean_s``, ``mean_v`` -- mean saturation / value in [0, 1]
* ``texture_energy`` -- std of the grayscale image in [0, 255]; near zero means
  a flat color with nothing for an LTP feature to see
* ``duplicate_of`` -- the alphabetically first earlier material whose diffuse
  image is near-identical (mean absolute RGB difference below
  ``--dup-threshold`` at 256x256), else empty. Several 3DCoMPaT++ materials
  ship the same image under two names.

Hue is undefined for gray pixels, so the hue statistics are weighted by
saturation (a gray pixel contributes nothing). Images are downsampled to
``--max-side`` pixels on their longest side before measuring.

    python material_stats.py --zip ./3DCoMPaT_3D/3DCoMPaT_ZIP.zip \
        --out material_stats.csv
"""

import argparse
import csv
import json
import re
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

FIELDS = [
    "material", "family", "width", "height", "mean_h", "hue_spread",
    "mean_s", "mean_v", "texture_energy", "duplicate_of",
]
DUP_SIDE = 256


def family_of(material):
    """``wood_04`` -> ``wood`` (same rule as ``compat3d_helper.Catalog``)."""
    return re.sub(r"_?\d+$", "", material)


def image_stats(img, max_side):
    """Color/texture statistics of one PIL image, and a thumbnail for
    duplicate detection (see module docstring)."""
    width, height = img.size
    img = img.convert("RGB")
    thumb = np.asarray(
        img.resize((DUP_SIDE, DUP_SIDE), Image.Resampling.BOX), dtype=np.float64
    )
    img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    hsv = np.asarray(img.convert("HSV"), dtype=np.float64) / 255.0
    gray = np.asarray(img.convert("L"), dtype=np.float64)

    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    angle = 2 * np.pi * h
    w = s.sum()
    if w > 0:
        c, sn = (s * np.cos(angle)).sum() / w, (s * np.sin(angle)).sum() / w
        r = min(np.hypot(c, sn), 1.0)
        mean_h = np.degrees(np.arctan2(sn, c)) % 360
        hue_spread = np.degrees(np.sqrt(-2 * np.log(max(r, 1e-12))))
    else:
        mean_h, hue_spread = float("nan"), float("nan")
    return thumb, {
        "width": width,
        "height": height,
        "mean_h": round(float(mean_h), 2),
        "hue_spread": round(float(hue_spread), 2),
        "mean_s": round(float(s.mean()), 4),
        "mean_v": round(float(v.mean()), 4),
        "texture_energy": round(float(gray.std()), 3),
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--zip", required=True, help="Path to the 3DCoMPaT++ 3D zip.")
    parser.add_argument("--out", default="material_stats.csv")
    parser.add_argument("--max-side", type=int, default=512)
    parser.add_argument("--dup-threshold", type=float, default=1.5)
    args = parser.parse_args()

    rows, thumbs = [], []
    with zipfile.ZipFile(Path(args.zip).expanduser()) as zip_f:
        textures_map = json.load(zip_f.open("textures_map.json"))
        for mat in sorted(textures_map):
            if mat == "placeholder":
                continue
            with zip_f.open(textures_map[mat]["diffuse"][0]) as f:
                thumb, stats = image_stats(Image.open(f), args.max_side)
            dup = next(
                (r["material"] for r, t in zip(rows, thumbs)
                 if not r["duplicate_of"]
                 and np.abs(t - thumb).mean() < args.dup_threshold),
                "",
            )
            rows.append({"material": mat, "family": family_of(mat), **stats,
                         "duplicate_of": dup})
            thumbs.append(thumb)

    with open(args.out, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} materials to {args.out}")


if __name__ == "__main__":
    main()
