"""
Compare every croppable strip type's outline with what the preview shows.

    blender.exe --factory-startup --python tests/spikes/strip_sizes_gui.py \
        -- <scratch dir> <a movie> <a movie with rotation metadata>

Each case puts white content in the preview, screenshots it, and compares the
lit pixels with the addon's outline in region pixels. Needs a window, because
a render and the preview can disagree - the preview draws scene strips through
the viewport, and applies the pixel aspect ratio.

`image` is the control: if it is not ok, nothing else in the run means anything.
"""

# The stubs' ContextTempOverride is not a context manager; see compare_shot.py.
# pyright: reportGeneralTypeIssues=false
# new_effect and friends are typed as returning the Strip base class, and scene
# and world settings as Optional; both are stub gaps here.
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false

import sys
import traceback
from pathlib import Path

import bpy
import numpy as np

OUT, MOVIE, MOVIE_ROTATED = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from BL_EasyCrop.operators import crop_core as core  # noqa: E402

bpy.context.preferences.view.show_splash = False
STATE = {}


def white_png(name, width, height):
    path = str(Path(OUT) / name)
    image = bpy.data.images.new(name, width, height)
    image.pixels.foreach_set([1.0] * (width * height * 4))
    image.filepath_raw, image.file_format = path, 'PNG'
    image.save()
    bpy.data.images.remove(image)
    return path


def other_scene(percent=100):
    """A 400x300 scene that is white both rendered and in the viewport."""
    scene = bpy.data.scenes.new("other")
    scene.render.resolution_x, scene.render.resolution_y = 400, 300
    scene.render.resolution_percentage = percent
    scene.view_settings.view_transform = 'Standard'
    world = bpy.data.worlds.new("white")
    world.color = (1, 1, 1)
    scene.world = world
    scene.display.shading.background_type = 'WORLD'
    camera = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    return scene


def strips():
    return core.get_strips(STATE["scene"].sequence_editor)


def new_effect(collection, kind, channel=1, under=None):
    """new_effect, whose arguments were renamed in 5.0 and again in 5.1."""
    names = collection.bl_rna.functions["new_effect"].parameters.keys()
    args = {"length": 9} if "length" in names else {"frame_end": 10}
    if under:
        args["input1" if "input1" in names else "seq1"] = under
    return collection.new_effect(kind, kind, channel, 1, **args)


def set_size(strip, width, height):
    """Before 5.2 a color strip has no size and always fills the frame."""
    if hasattr(strip, "width"):
        strip.width, strip.height = width, height


def color(width=400, height=300, channel=1):
    strip = new_effect(strips(), 'COLOR', channel)
    strip.color = (1, 1, 1)
    set_size(strip, width, height)
    return strip


def image():
    return strips().new_image("image", STATE["png"], 1, 1)


def mixed_sequence():
    """Second frame a different size from the first; the playhead is on it."""
    strip = strips().new_image("mixed", STATE["png"], 1, 0)
    strip.elements.append(Path(STATE["small"]).name)
    strip.frame_final_duration = 2
    return strip


def clip():
    return strips().new_clip("clip", bpy.data.movieclips.load(STATE["png"]), 1, 1)


def scene_camera(percent=100):
    return strips().new_scene("scene", other_scene(percent), 1, 1)


def scene_sequencer():
    other = other_scene()
    inner = new_effect(core.get_strips(other.sequence_editor_create()), 'COLOR')
    inner.color = (1, 1, 1)
    set_size(inner, 800, 600)
    strip = strips().new_scene("scene", other, 1, 1)
    strip.scene_input = 'SEQUENCER'
    return strip


def mask():
    data = bpy.data.masks.new("mask")
    spline = data.layers.new().splines.new()
    spline.points.add(4 - len(spline.points))
    for point, co in zip(spline.points, ((-1, -1), (-1, 2), (2, 2), (2, -1))):
        point.co = co
        point.handle_left_type = point.handle_right_type = 'VECTOR'
    spline.use_cyclic = spline.use_fill = True
    return strips().new_mask("mask", data, 1, 1)


def text():
    strip = new_effect(strips(), 'TEXT')
    strip.text, strip.color = "I", (1, 1, 1, 1)
    strip.use_box, strip.box_color, strip.box_margin = True, (1, 1, 1, 1), 1.0
    return strip


def meta():
    inner = color(800, 600)
    strip = strips().new_meta("meta", 2, 1)
    inner.move_to_meta(strip)
    strip.frame_final_duration = 9
    return strip


def effect(kind):
    under = color(800, 600)
    strip = new_effect(strips(), kind, 3, under)
    under.mute = False
    return strip


def movie(path):
    return strips().new_movie("movie", path, 1, 1)


def setting(build, percent=100, aspect=(1.0, 1.0), proxy='SCENE'):
    """A case with something other than the strip changed."""
    def run():
        render = STATE["scene"].render
        render.resolution_percentage = percent
        render.pixel_aspect_x, render.pixel_aspect_y = aspect
        STATE["space"].proxy_render_size = proxy
        return build()
    return run


CASES = [
    ("image (control)", image),
    ("image, project 50%", setting(image, percent=50)),
    ("image, preview 50%", setting(image, proxy='PROXY_50')),
    ("image, pixel aspect 2:1", setting(image, aspect=(2.0, 1.0))),
    ("image, pixel aspect 1:1.5", setting(image, aspect=(1.0, 1.5))),
    ("image, turned", image),
    ("image, turned, pixel aspect 2:1", setting(image, aspect=(2.0, 1.0))),
    ("image, turned, pixel aspect 1:1.5", setting(image, aspect=(1.0, 1.5))),
    ("image sequence, mixed sizes", mixed_sequence),
    ("color", color),
    ("color, project 50%", setting(color, percent=50)),
    ("movie", lambda: movie(MOVIE)),
    ("movie, rotated", lambda: movie(MOVIE_ROTATED)),
    ("clip", clip),
    ("clip, preview 50%", setting(clip, proxy='PROXY_50')),
    ("scene camera", scene_camera),
    ("scene camera at 50%", lambda: scene_camera(50)),
    ("scene camera at 200%", lambda: scene_camera(200)),
    ("scene camera, project 50%", setting(scene_camera, percent=50)),
    ("scene camera, preview 50%", setting(scene_camera, proxy='PROXY_50')),
    ("scene sequencer", scene_sequencer),
    ("mask", mask),
    ("text", text),
    ("meta", meta),
    ("speed", lambda: effect('SPEED')),
    ("glow", lambda: effect('GLOW')),
]


def start():
    scene = STATE["scene"] = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = 800, 600
    scene.view_settings.view_transform = 'Standard'
    scene.sequence_editor_create()
    STATE["png"] = white_png("white.png", 400, 300)
    STATE["small"] = white_png("small.png", 200, 260)
    if hasattr(bpy.context.window.workspace, "sequencer_scene"):
        bpy.context.window.workspace.sequencer_scene = scene
    area = max(bpy.context.window.screen.areas, key=lambda a: a.width * a.height)
    area.type = 'SEQUENCE_EDITOR'
    STATE["area"] = area
    return 1.0


def configure_view():
    space = STATE["space"] = STATE["area"].spaces.active
    space.view_type, space.display_mode = 'PREVIEW', 'IMAGE'
    space.show_overlays = space.show_gizmo = False
    space.show_region_ui = space.show_region_toolbar = False
    return 1.0


def override():
    area = STATE["area"]
    region = next(r for r in area.regions if r.type == 'PREVIEW')
    return region, bpy.context.temp_override(
        window=bpy.context.window, area=area, region=region)


def prepare(label, build):
    def step():
        # Removing a strip takes the effects built on it too, so re-read the
        # collection each time rather than walk a list of freed strips.
        while len(strips()):
            strips().remove(strips()[0])
        setting(lambda: None)()
        STATE["strip"] = None
        try:
            strip = build()
            strip.crop.min_x, strip.crop.max_y = 40, 20
            strip.transform.scale_x = strip.transform.scale_y = 0.5
            strip.transform.offset_x = 60
            if "turned" in label:
                strip.transform.rotation = 0.5
                strip.transform.origin = (0.2, 0.8)
                strip.use_flip_x = True
            STATE["strip"] = strip
        except Exception:
            traceback.print_exc()
        STATE["scene"].frame_set(1)
        _, ctx = override()
        with ctx:
            bpy.ops.sequencer.view_all_preview()
            bpy.ops.sequencer.refresh_all()
        STATE["area"].tag_redraw()
        return 0.9
    return step


def measure(label):
    def step():
        strip, scene = STATE["strip"], STATE["scene"]
        if strip is None:
            print(f"SIZE {label}: NOT BUILT", flush=True)
            return 0.1
        path = str(Path(OUT) / "shot.png")
        region, ctx = override()
        with ctx:
            bpy.ops.screen.screenshot_area(filepath=path)
        shot = bpy.data.images.load(path, check_existing=False)
        width, height = shot.size
        pixels = np.empty(width * height * 4, dtype=np.float32)
        shot.pixels.foreach_get(pixels)
        bpy.data.images.remove(shot)
        x0, y0 = region.x - STATE["area"].x, region.y - STATE["area"].y
        lit = pixels.reshape(height, width, 4)[
            y0:y0 + region.height - 60, x0:x0 + region.width, :3].min(axis=2) > 0.9
        corners, _, _ = core.get_strip_geometry_with_flip_support(strip, scene)
        points = [core.res_to_screen(c.x, c.y, scene, region.view2d)
                  for c in corners]
        depth = depth_inside(points, lit.shape)
        # Region pixels, at about two to an image pixel. A rotated edge blends
        # over nearly two image pixels, measured 3.8 deep at worst.
        stray = int((lit & (depth < -5)).sum())
        missing = int((~lit & (depth > 5)).sum())
        deepest = float(depth[~lit].max())
        ok = lit.sum() > 5000 and stray == 0 and missing == 0
        print(f"SIZE {label}: {'ok' if ok else 'MISMATCH'} lit {int(lit.sum())} "
              f"stray {stray} missing {missing} deepest {deepest:.1f}px "
              f"size {tuple(core.get_strip_dimensions(strip, scene))}", flush=True)
        return 0.1
    return step


def depth_inside(points, shape):
    """How far each pixel is inside the quad, negative outside."""
    ys, xs = np.mgrid[0:shape[0], 0:shape[1]] + 0.5
    mid_x, mid_y = np.mean([p[0] for p in points]), np.mean([p[1] for p in points])
    depth = np.full(shape, np.inf)
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        length = np.hypot(bx - ax, by - ay)
        nx, ny = -(by - ay) / length, (bx - ax) / length
        if (mid_x - ax) * nx + (mid_y - ay) * ny < 0:
            nx, ny = -nx, -ny
        depth = np.minimum(depth, (xs - ax) * nx + (ys - ay) * ny)
    return depth


def finish():
    bpy.ops.wm.quit_blender()
    return 0.1


QUEUE = [start, configure_view]
for name, builder in CASES:
    QUEUE += [prepare(name, builder), measure(name)]
QUEUE.append(finish)


def tick():
    try:
        return QUEUE.pop(0)() if QUEUE else None
    except Exception:
        traceback.print_exc()
        return 0.1


bpy.app.timers.register(tick, first_interval=1.5, persistent=True)
