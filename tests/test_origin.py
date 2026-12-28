"""
The handle outline has to be where Blender puts the image, origin included.

strip.transform.origin is the point a strip scales and rotates about, as a
fraction of the uncropped image. It is (0.5, 0.5) until someone moves it, and it
changes nothing at scale 1 with no rotation - so geometry that ignores it looks
right until the strip is scaled, and then every handle is adrift. That was
GitHub issue #4.

Blender is the reference here rather than a second copy of the formula: each
case renders a white image through the sequencer and compares the lit pixels
with the quad crop_core returns. Whole masks, not bounding boxes, so a rotation
the wrong way cannot pass by having the same extents.

The center symbol is checked separately. It marks the middle of the uncropped
image, not the origin, which can be off screen.

    "/c/Program Files/Blender Foundation/Blender 5.2/blender.exe" -b \
        --factory-startup --python tests/test_origin.py
"""

import math
import sys
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np

WORKSPACE = str(Path(__file__).resolve().parents[2])
if WORKSPACE not in sys.path:
    sys.path.insert(0, WORKSPACE)

from BL_EasyCrop.operators.crop_core import (  # noqa: E402
    CROP_PROPS, get_strip_geometry_with_flip_support, get_strips)

RES_X, RES_Y = 800, 600
IMG_W, IMG_H = 400, 300

# How far, in pixels, a lit pixel may sit outside the quad or a dark one inside
# it. Covers edge filtering and Blender's own rounding, nothing more.
TOLERANCE = 1.5

NO_CROP = (0, 0, 0, 0)
CROP = (100, 40, 120, 20)      # lopsided, so no mirrored case is symmetric
CENTERED = (0.5, 0.5)
MOVED = (0.2, 0.8)
OUTSIDE = (-0.25, 0.5)         # the origin need not lie on the image

#   label, origin, crop, (scale_x, scale_y), rotation, offset, (flip_x, flip_y)
CASES = [
    ("default", CENTERED, CROP, (0.5, 0.5), 0.0, (0, 0), (False, False)),
    ("default, everything", CENTERED, CROP, (0.6, 0.9), 0.4, (30, -20), (True, False)),
    ("moved, scale 1", MOVED, CROP, (1.0, 1.0), 0.0, (0, 0), (False, False)),
    ("moved, scaled down", MOVED, CROP, (0.5, 0.5), 0.0, (0, 0), (False, False)),
    ("moved, scaled up", MOVED, CROP, (1.3, 1.3), 0.0, (0, 0), (False, False)),
    ("moved, uncropped", MOVED, NO_CROP, (0.5, 0.5), 0.0, (0, 0), (False, False)),
    ("moved, rotated", MOVED, CROP, (1.0, 1.0), 0.5, (0, 0), (False, False)),
    ("moved, uneven scale and rotation", MOVED, CROP, (0.6, 0.9), 0.4, (30, -20), (False, False)),
    ("moved, flip x", MOVED, CROP, (0.6, 0.9), 0.4, (30, -20), (True, False)),
    ("moved, flip y", MOVED, CROP, (0.6, 0.9), 0.4, (30, -20), (False, True)),
    ("moved, flip both", MOVED, CROP, (0.6, 0.9), 0.4, (30, -20), (True, True)),
    ("outside, scaled and rotated", OUTSIDE, CROP, (0.7, 0.7), -0.3, (-40, 25), (False, False)),
]

failures = []


def make_strip(folder):
    """A white image strip smaller than the frame, on a fresh editor."""
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = RES_X, RES_Y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.view_settings.view_transform = 'Standard'

    path = str(Path(folder) / "white.png")
    image = bpy.data.images.new("white", IMG_W, IMG_H)
    image.pixels.foreach_set([1.0] * (IMG_W * IMG_H * 4))
    image.filepath_raw = path
    image.file_format = 'PNG'
    image.save()

    editor = scene.sequence_editor_create()
    strip = get_strips(editor).new_image("white", path, channel=1, frame_start=1)
    scene.frame_set(1)
    return strip


def configure(strip, origin, crop, scale, rotation, offset, flip):
    """Put one CASES row on the strip."""
    strip.transform.origin = origin
    for prop, value in zip(CROP_PROPS, crop):
        setattr(strip.crop, prop, value)
    strip.transform.scale_x, strip.transform.scale_y = scale
    strip.transform.rotation = rotation
    strip.transform.offset_x, strip.transform.offset_y = offset
    strip.use_flip_x, strip.use_flip_y = flip


def rendered_mask(folder):
    """Which frame pixels the strip covers, as a (RES_Y, RES_X) bool array."""
    path = str(Path(folder) / "out.png")
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(path, check_existing=False)
    pixels = np.empty(RES_X * RES_Y * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    return pixels.reshape(RES_Y, RES_X, 4)[:, :, 0] > 0.5


def depth_inside(corners):
    """Signed distance of each pixel center into the quad, negative outside.

    The largest half-plane violation rather than true distance, which is the
    same thing everywhere except beyond a corner.
    """
    ys, xs = np.mgrid[0:RES_Y, 0:RES_X] + 0.5
    mid_x = sum(c.x for c in corners) / 4
    mid_y = sum(c.y for c in corners) / 4
    depth = np.full((RES_Y, RES_X), np.inf)
    for i in range(4):
        a, b = corners[i], corners[(i + 1) % 4]
        length = math.hypot(b.x - a.x, b.y - a.y)
        nx, ny = -(b.y - a.y) / length, (b.x - a.x) / length
        if (mid_x - a.x) * nx + (mid_y - a.y) * ny < 0:
            nx, ny = -nx, -ny
        depth = np.minimum(depth, (xs - a.x) * nx + (ys - a.y) * ny)
    return depth


def check_outline(label, strip, folder):
    """The strip's quad covers exactly the pixels Blender lit."""
    lit = rendered_mask(folder)
    if lit.sum() < 1000:
        failures.append(f"{label}: control - only {lit.sum()} pixels lit")
        return
    corners, _, _ = get_strip_geometry_with_flip_support(
        strip, bpy.context.scene)
    depth = depth_inside(corners)
    stray = int((lit & (depth < -TOLERANCE)).sum())
    missing = int((~lit & (depth > TOLERANCE)).sum())
    if stray or missing:
        failures.append(f"{label}: {stray} lit pixels outside the outline, "
                        f"{missing} dark ones inside")


def test_outline_matches_the_render(strip, folder):
    """Every case holds for an image strip."""
    for label, *settings in CASES:
        configure(strip, *settings)
        check_outline(label, strip, folder)


def test_center_is_the_middle_of_the_image(strip):
    """The center symbol sits mid-image, whatever the crop or the origin."""
    scene = bpy.context.scene
    for label, origin, _crop, *rest in CASES:
        configure(strip, origin, NO_CROP, *rest)
        corners, _, _ = get_strip_geometry_with_flip_support(strip, scene)
        want = (sum(c.x for c in corners) / 4, sum(c.y for c in corners) / 4)
        configure(strip, origin, CROP, *rest)
        _, got, _ = get_strip_geometry_with_flip_support(strip, scene)
        if math.dist(got, want) > 0.01:
            failures.append(f"center, {label}: expected {want}, got {tuple(got)}")


def main():
    version = bpy.app.version_string
    with tempfile.TemporaryDirectory() as folder:
        strip = make_strip(folder)
        test_outline_matches_the_render(strip, folder)
        test_center_is_the_middle_of_the_image(strip)

    if failures:
        print(f"ORIGIN {version} FAIL")
        for line in failures:
            print(f"  - {line}")
        return 1

    print(f"ORIGIN {version} PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print(f"ORIGIN {bpy.app.version_string} ERROR")
        traceback.print_exc()
        sys.exit(1)
