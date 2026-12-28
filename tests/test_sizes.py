"""
Every croppable strip type is outlined at its own size, and drags track.

strip.crop is measured in the strip's own pixels, and each type keeps its size
somewhere else: an image element, a movie clip, another scene's render settings,
or since 5.2 a color strip's own width and height. A type that is missed falls
back to the render resolution, which looks right until the two differ.

As in test_origin.py, Blender's render is the reference. Movies are left out for
want of a file to load, and pixel aspect cannot be seen in a render at all, only
in the preview; tests/spikes/strip_sizes_gui.py covers both on a real screen.

The drag test runs without a region. It moves a handle by some screen distance
and requires the handle to land that far away, which holds only while
compute_crop_delta is the exact inverse of res_to_screen.

    "/c/Program Files/Blender Foundation/Blender 5.2/blender.exe" -b \\
        --factory-startup --python tests/test_sizes.py
"""

# new_effect and friends are typed as returning the Strip base class, and scene
# and world settings as Optional; both are stub gaps here.
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false

import math
import sys
import tempfile
import traceback
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
for entry in (str(HERE), str(HERE.parents[1])):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import test_origin as render_check  # noqa: E402
from BL_EasyCrop.operators.crop_core import (  # noqa: E402
    apply_crop_changes, compute_crop_delta, get_strip_dimensions,
    get_strip_geometry_with_flip_support, get_strips, res_to_screen)

IMG_W, IMG_H = render_check.IMG_W, render_check.IMG_H
RES_X, RES_Y = render_check.RES_X, render_check.RES_Y

# Shared with the render check, so its findings and this file's report together.
failures = render_check.failures

TRANSFORM = ((0.3, 0.7), (60, 30, 40, 20), (0.7, 0.8), 0.3, (30, -20),
             (True, False))


def strips():
    return get_strips(bpy.context.scene.sequence_editor)


def clear():
    """Removing a strip takes its effects too, so re-read every time."""
    while len(strips()):
        strips().remove(strips()[0])


def new_effect(collection, kind, channel=1):
    try:
        return collection.new_effect(name=kind, type=kind, channel=channel,
                                     frame_start=1, frame_end=10)
    except TypeError:
        # new_effect(frame_end=...) became new_effect(length=...) in 5.1.
        return collection.new_effect(name=kind, type=kind, channel=channel,
                                     frame_start=1, length=9)


def white_image(folder, name, width, height):
    path = str(Path(folder) / name)
    image = bpy.data.images.new(name, width, height)
    image.pixels.foreach_set([1.0] * (width * height * 4))
    image.filepath_raw = path
    image.file_format = 'PNG'
    image.save()
    return path


def check(label, strip, folder, want_size):
    """Its size, and its outline both cropped and fully transformed."""
    got = tuple(get_strip_dimensions(strip, bpy.context.scene))
    if got != want_size:
        failures.append(f"{label}: expected size {want_size}, got {got}")
    render_check.configure(strip, (0.5, 0.5), (60, 30, 40, 20), (1.0, 1.0),
                           0.0, (0, 0), (False, False))
    render_check.check_outline(f"{label}, cropped", strip, folder)
    render_check.configure(strip, *TRANSFORM)
    render_check.check_outline(f"{label}, transformed", strip, folder)


def test_color(folder):
    """Created at one resolution, shown at another, then resized."""
    clear()
    render = bpy.context.scene.render
    render.resolution_x, render.resolution_y = IMG_W, IMG_H
    strip = new_effect(strips(), 'COLOR')
    strip.color = (1.0, 1.0, 1.0)
    render.resolution_x, render.resolution_y = RES_X, RES_Y

    if not hasattr(strip, "width"):
        check("color", strip, folder, (RES_X, RES_Y))
        return
    check("color, resolution changed afterwards", strip, folder, (IMG_W, IMG_H))
    strip.width, strip.height = 500, 260
    check("color, resized", strip, folder, (500, 260))


def test_movie_clip(folder):
    """A clip strip is the size of its footage."""
    clear()
    clip = bpy.data.movieclips.load(
        white_image(folder, "clip.png", IMG_W, IMG_H))
    strip = strips().new_clip("clip", clip, 1, 1)
    check("movie clip", strip, folder, (IMG_W, IMG_H))


def test_mixed_image_sequence(folder):
    """The size follows the image under the playhead, not the first one."""
    clear()
    strip = strips().new_image(
        "mixed", white_image(folder, "big.png", IMG_W, IMG_H), 1, 1)
    white_image(folder, "small.png", 260, 280)
    strip.elements.append("small.png")
    strip.frame_final_duration = 2

    scene = bpy.context.scene
    for frame, size in ((2, (260, 280)), (1, (IMG_W, IMG_H))):
        scene.frame_set(frame)
        # Loads the image, which is when Blender fills in the element's size.
        render_check.rendered_mask(folder)
        check(f"image sequence, frame {frame}", strip, folder, size)


def test_scene(folder):
    """A camera scene uses that scene's scaled size, a sequencer one the frame."""
    clear()
    other = bpy.data.scenes.new("other")
    other.render.resolution_x, other.render.resolution_y = IMG_W, IMG_H
    other.view_settings.view_transform = 'Standard'
    other.world = bpy.data.worlds.new("white")
    other.world.use_nodes = True
    other.world.node_tree.nodes["Background"].inputs[0].default_value = (1, 1, 1, 1)
    other.camera = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    other.collection.objects.link(other.camera)

    strip = strips().new_scene("scene", other, 1, 1)
    for percent, size in ((100, (IMG_W, IMG_H)),
                          (75, (IMG_W * 3 // 4, IMG_H * 3 // 4))):
        other.render.resolution_percentage = percent
        check(f"scene camera at {percent}%", strip, folder, size)

    inner = new_effect(get_strips(other.sequence_editor_create()), 'COLOR')
    inner.color = (1.0, 1.0, 1.0)
    if hasattr(inner, "width"):
        inner.width, inner.height = RES_X, RES_Y
    strip.scene_input = 'SEQUENCER'
    check("scene sequencer", strip, folder, (RES_X, RES_Y))


def test_missing_source_uses_the_frame():
    """A strip whose source is gone still answers, without a zero size."""
    clear()
    for label, strip in (
            ("image", strips().new_image("gone", "//gone.png", 1, 1)),
            ("scene", strips().new_scene(
                "gone", bpy.data.scenes.new("doomed"), 2, 1))):
        if label == "scene":
            bpy.data.scenes.remove(strip.scene)
        got = tuple(get_strip_dimensions(strip, bpy.context.scene))
        if got != (RES_X, RES_Y):
            failures.append(f"missing {label}: expected the frame, got {got}")


class FakeView2D:
    """A zoomed and panned view, invertible both ways."""

    def view_to_region(self, x, y, clip=False):
        return (x * 1.5 + 700.0, y * 1.5 + 500.0)

    def region_to_view(self, x, y):
        return ((x - 700.0) / 1.5, (y - 500.0) / 1.5)


def test_a_dragged_handle_stays_under_the_cursor(folder):
    """Move each corner by a screen distance; it must land that far away."""
    clear()
    scene = bpy.context.scene
    strip = strips().new_image(
        "drag", white_image(folder, "drag.png", IMG_W, IMG_H), 1, 1)
    view2d = FakeView2D()

    def corner(index):
        corners, _, _ = get_strip_geometry_with_flip_support(strip, scene)
        return res_to_screen(corners[index].x, corners[index].y, scene, view2d)

    for aspect in ((1.0, 1.0), (2.0, 1.0), (1.0, 1.5)):
        scene.render.pixel_aspect_x, scene.render.pixel_aspect_y = aspect
        for flip in ((False, False), (True, False), (False, True), (True, True)):
            for index in range(4):
                render_check.configure(
                    strip, (0.3, 0.7), (100, 100, 80, 80), (0.7, 0.8), 0.3,
                    (30, -20), flip)
                before = corner(index)
                dx, dy, flip_x, flip_y = compute_crop_delta(
                    18, -14, view2d, strip, scene)
                apply_crop_changes(
                    index, strip, dx, dy, (100.0, 100.0, 80.0, 80.0),
                    IMG_W, IMG_H, flip_x, flip_y)
                after = corner(index)
                # Crop is whole pixels, so up to one is lost on each axis.
                slack = 1.5 * 0.8 * math.sqrt(2) * max(
                    1.0, aspect[0] / aspect[1])
                miss = math.dist(
                    after, (before[0] + 18, before[1] - 14))
                if miss > slack:
                    failures.append(
                        f"drag, aspect {aspect}, flip {flip}, corner {index}: "
                        f"{miss:.1f}px off the cursor")
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1.0


def main():
    version = bpy.app.version_string
    with tempfile.TemporaryDirectory() as folder:
        render_check.make_strip(folder)
        test_color(folder)
        test_movie_clip(folder)
        test_mixed_image_sequence(folder)
        test_scene(folder)
        test_missing_source_uses_the_frame()
        test_a_dragged_handle_stays_under_the_cursor(folder)

    if failures:
        print(f"SIZES {version} FAIL")
        for line in failures:
            print(f"  - {line}")
        return 1

    print(f"SIZES {version} PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print(f"SIZES {bpy.app.version_string} ERROR")
        traceback.print_exc()
        sys.exit(1)
