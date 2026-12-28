"""
Which strips count as showing, and what a modal session leaves behind.

Blender's own render is the reference for visibility: handles on a strip the
preview is not drawing are handles on nothing. The session half drives the
operator's methods with a stand-in self, since a modal cannot run without a
window; tests/spikes/interaction_gui.py runs the real one.

    "/c/Program Files/Blender Foundation/Blender 5.2/blender.exe" -b \\
        --factory-startup --python tests/test_visibility.py
"""

# new_effect and friends are typed as returning the Strip base class.
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false

import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import bpy

HERE = Path(__file__).resolve().parent
for entry in (str(HERE), str(HERE.parents[1])):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from test_sizes import new_effect  # noqa: E402
from BL_EasyCrop.operators.crop_core import (  # noqa: E402
    get_open_container, get_sequencer_scene, get_strip_range, get_strips,
    is_strip_visible)
from BL_EasyCrop.operators.crop_operators import EASYCROP_OT_crop  # noqa: E402

# Unbound, so the methods accept a stand-in self.
OPERATOR = cast(Any, EASYCROP_OT_crop)

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: expected {want!r}, got {got!r}")


def fresh_strip():
    """A white strip on channel 1 covering frames 1 to 9."""
    scene = bpy.context.scene
    scene.sequence_editor_clear()
    strip = new_effect(get_strips(scene.sequence_editor_create()), 'COLOR')
    strip.color = (1.0, 1.0, 1.0)
    scene.sequence_editor.active_strip = strip
    return scene, strip


def is_rendered(scene, folder):
    path = str(Path(folder) / "frame.png")
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(path, check_existing=False)
    lit = cast(Any, image.pixels)[0] > 0.5
    bpy.data.images.remove(image)
    return lit


def test_visible_is_what_blender_renders(folder):
    scene, strip = fresh_strip()
    scene.render.resolution_x = scene.render.resolution_y = 32
    channel = scene.sequence_editor.channels[strip.channel]

    seen = set()
    for frame in (0, 1, 9, 10):
        for strip.mute, channel.mute in ((False, False), (True, False),
                                         (False, True)):
            scene.frame_set(frame)
            want = is_rendered(scene, folder)
            seen.add(want)
            check(f"frame {frame}, strip mute {strip.mute}, channel mute "
                  f"{channel.mute}", is_strip_visible(strip, scene), want)
    check("the render showed the strip in some cases only", seen, {True, False})


def test_range_matches_the_old_names():
    """The 5.1 names have to give what the frame_final ones do, trimmed too."""
    _, strip = fresh_strip()
    for start, end in ((1, 10), (3, 10), (3, 7), (-4, 20)):
        strip.frame_final_start, strip.frame_final_end = start, end
        check(f"range {start} to {end}", tuple(get_strip_range(strip)),
              (strip.frame_final_start, strip.frame_final_end))


def test_an_open_meta_is_what_gets_searched():
    editor = SimpleNamespace(meta_stack=[])
    check("no meta open", get_open_container(editor), editor)
    outer, inner = object(), object()
    editor.meta_stack = [outer, inner]
    check("innermost open meta", get_open_container(editor), inner)


def test_the_sequencer_scene_wins():
    window, sequencer = object(), object()
    both = SimpleNamespace(scene=window, sequencer_scene=sequencer)
    check("two scenes", get_sequencer_scene(both), sequencer)
    unset = SimpleNamespace(scene=window, sequencer_scene=None)
    check("none pinned", get_sequencer_scene(unset), window)
    before_5 = SimpleNamespace(scene=window)
    check("no such member", get_sequencer_scene(before_5), window)


def make_session(strip):
    """A stand-in self for a session with nothing dragged yet."""
    session = SimpleNamespace(active_corner=-1, dragged_handles=set())
    session._read_crop = OPERATOR._read_crop
    session._note_dragged_handle = (
        lambda s: OPERATOR._note_dragged_handle(session, s))
    session.crop_start = session._read_crop(strip)
    return session


def curves(scene):
    """How many crop channels are animated."""
    data = scene.animation_data
    if not data or not data.action:
        return 0
    action = data.action
    if hasattr(action, "fcurves"):
        return len(action.fcurves)
    return sum(len(bag.fcurves) for layer in action.layers
               for part in layer.strips for bag in part.channelbags)


def test_keys_wait_for_the_session_to_end():
    scene, strip = fresh_strip()
    scene.frame_set(5)
    bpy.context.tool_settings.use_keyframe_insert_auto = True
    session = make_session(strip)

    # A click on a handle that moves nothing, then a drag of the left edge.
    session.active_corner = 6
    session._note_dragged_handle(strip)
    session.active_corner = 4
    strip.crop.min_x = 20
    session._note_dragged_handle(strip)
    check("only the handle that moved is noted", session.dragged_handles, {4})
    check("nothing keyed during the session", curves(scene), 0)

    # A second drag, still held when the session ends.
    session.crop_start = session._read_crop(strip)
    session.active_corner = 5
    strip.crop.max_y = 10
    OPERATOR._autokey_dragged_handles(session, bpy.context)
    check("both edges keyed at the end", curves(scene), 2)
    bpy.context.tool_settings.use_keyframe_insert_auto = False


def main():
    version = bpy.app.version_string
    with tempfile.TemporaryDirectory() as folder:
        test_visible_is_what_blender_renders(folder)
    test_range_matches_the_old_names()
    test_an_open_meta_is_what_gets_searched()
    test_the_sequencer_scene_wins()
    test_keys_wait_for_the_session_to_end()

    if failures:
        print(f"VISIBILITY {version} FAIL")
        for line in failures:
            print(f"  - {line}")
        return 1

    print(f"VISIBILITY {version} PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print(f"VISIBILITY {bpy.app.version_string} ERROR")
        traceback.print_exc()
        sys.exit(1)
