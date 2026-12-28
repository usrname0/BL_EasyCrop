"""
Drive both crop interfaces with simulated events in a real window.

    blender.exe --factory-startup --enable-event-simulate \
        --python tests/spikes/interaction_gui.py [-- <workspace root>]

Prints one OK or WRONG line per check and quits by itself, in about 45 seconds.
The root defaults to this checkout; point it at an older copy to see a check
fail. Each step runs from its own timer tick, because Blender only handles an
event once the script has returned to its main loop.
"""

# The stubs' ContextTempOverride is not a context manager; see compare_shot.py.
# pyright: reportGeneralTypeIssues=false
# The addon's own operator, and strip types the stubs return as Strip.
# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false

import math
import sys
import traceback
from pathlib import Path

import bpy

ROOT = (sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv
        else str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, ROOT)
bpy.context.preferences.view.show_splash = False

import BL_EasyCrop as addon  # noqa: E402
from BL_EasyCrop.operators import crop_core as core  # noqa: E402

addon.register()
GROUP = addon.gizmos.EASYCROP_GGT_crop_handles
STATE = {}
START = (100, 100, 100, 100)
STEP = 0.2


def check(label, got, want):
    print(f"{'OK   ' if got == want else 'WRONG'} {label}: {got}"
          + ("" if got == want else f", expected {want}"), flush=True)


def window():
    return bpy.context.window_manager.windows[0]


def preview():
    return next(r for r in STATE["area"].regions if r.type == 'PREVIEW')


def override(**kwargs):
    context = dict(window=window(), area=STATE["area"], region=preview())
    context.update(kwargs)
    return bpy.context.temp_override(**context)


def space():
    return STATE["area"].spaces.active


def sequencer_scene():
    """Looked up by name, because undo frees every datablock."""
    return bpy.data.scenes[STATE["scene"]]


def strip():
    return core.get_strips(sequencer_scene().sequence_editor)[0]


def crop():
    c = strip().crop
    return (c.min_x, c.max_x, c.min_y, c.max_y)


def send(kind, value, at, **modifiers):
    window().event_simulate(type=kind, value=value, x=int(at[0]), y=int(at[1]),
                            **modifiers)


def key(kind, **modifiers):
    def step():
        # Low in the preview, clear of every handle.
        at = (preview().x + preview().width // 2, preview().y + 30)
        send('MOUSEMOVE', 'NOTHING', at)
        send(kind, 'PRESS', at, **modifiers)
        send(kind, 'RELEASE', at, **modifiers)
    return step


def drag(handle, dx, dy):
    """Hover, press, move and release, then check the handle kept up."""
    def grab():
        x, y = core.handle_window_position(
            strip(), sequencer_scene(), preview(), handle)
        area = preview()
        if not (area.x < x < area.x + area.width - 1
                and area.y < y < area.y + area.height - 1):
            print("WRONG handle is off screen, so nothing can grab it")
        STATE["from"] = (x, y)

    def move(share):
        def step():
            x, y = STATE["from"]
            send('MOUSEMOVE', 'NOTHING', (x + dx * share, y + dy * share))
        return step

    def button(value, share):
        def step():
            x, y = STATE["from"]
            send('LEFTMOUSE', value, (x + dx * share, y + dy * share))
        return step

    def landed():
        x, y = STATE["from"]
        at = core.handle_window_position(
            strip(), sequencer_scene(), preview(), handle)
        # Crop is whole pixels, so the handle can stop a little short.
        check(f"handle {handle} is under the pointer",
              at is not None and math.dist(at, (x + dx, y + dy)) < 3, True)

    return [grab, move(0), move(0), button('PRESS', 0), move(.3), move(.6),
            move(1), move(1), button('RELEASE', 1), None, landed]


def expect_crop(label, moved):
    return lambda: check(f"{label}, crop moved", crop() != START, moved)


def animated():
    data = sequencer_scene().animation_data
    return bool(data and data.action)


def use_tool(name):
    def step():
        with override():
            bpy.ops.wm.tool_set_by_id(name=name)
    return step


def reset():
    c = strip().crop
    c.min_x, c.max_x, c.min_y, c.max_y = START
    with override():
        bpy.ops.ed.undo_push(message="base")


def auto_key(on):
    def step():
        sequencer_scene().tool_settings.use_keyframe_insert_auto = on
    return step


def build():
    scene = bpy.context.scene
    STATE["scene"] = scene.name
    collection = core.get_strips(scene.sequence_editor_create())
    names = collection.bl_rna.functions["new_effect"].parameters.keys()
    length = {"length": 50} if "length" in names else {"frame_end": 51}
    new = collection.new_effect("strip", 'COLOR', 1, 1, **length)
    new.color, new.select = (.15, .35, .75), True
    scene.sequence_editor.active_strip = new
    scene.frame_set(10)
    # Turned, scaled and pivoting off center, so a wrong pivot cannot pass.
    new.transform.origin = (.4, .6)
    new.transform.scale_x = new.transform.scale_y = .6
    new.transform.rotation = .3
    if hasattr(window().workspace, "sequencer_scene"):
        window().workspace.sequencer_scene = scene
    area = max(window().screen.areas, key=lambda a: a.width * a.height)
    area.type = 'SEQUENCE_EDITOR'
    STATE["area"] = area


def view(kind):
    def step():
        space().view_type = kind
    return step


def frame_view():
    with override():
        bpy.ops.sequencer.view_all_preview()


def polls_by_view():
    with override():
        check("tool active, handles shown", GROUP.poll(bpy.context), True)
    other = next(a for a in window().screen.areas if a.type != 'SEQUENCE_EDITOR')
    region = next(r for r in other.regions if r.type == 'WINDOW')
    with override(area=other, region=region):
        check("operator offered in another editor",
              bpy.ops.sequencer.crop.poll(), False)


def poll_combined():
    with override():
        check("handles shown under the combined view's own tool",
              GROUP.poll(bpy.context), False)


def count_redraws():
    STATE["redraws"] = 0

    def count():
        STATE["redraws"] += 1
    STATE["counter"] = bpy.types.SpaceSequenceEditor.draw_handler_add(
        count, (), 'PREVIEW', 'POST_PIXEL')


def redraws_when_still():
    check("redraws nothing while the pointer is still",
          STATE["redraws"] < 10, True)
    bpy.types.SpaceSequenceEditor.draw_handler_remove(
        STATE["counter"], 'PREVIEW')


def session_active(want):
    def step():
        with override():
            check("tool stands down for a session" if want else
                  "tool is back after a session", GROUP.poll(bpy.context),
                  not want)
    return step


def another_window_scene():
    """The strips stay in the sequencer's scene; the window shows an empty one."""
    if hasattr(window().workspace, "sequencer_scene"):
        window().scene = bpy.data.scenes.new("window scene")
        window().workspace.sequencer_scene = sequencer_scene()


def disable():
    space().show_gizmo = False
    addon.unregister()
    check("disabling the addon leaves gizmos hidden",
          space().show_gizmo, False)


CROP_TOOL = use_tool("sequencer.crop_handles_tool")
SHIFT_C = key('C', shift=True)
UNDO = key('Z', ctrl=True)
QUEUE = [
    build, view('PREVIEW'), frame_view, CROP_TOOL, None, polls_by_view,
    view('SEQUENCER_PREVIEW'), None, poll_combined, view('PREVIEW'), None,

    reset, *drag(3, -60, 40), expect_crop("tool drag", True),
    UNDO, None, expect_crop("one undo of a tool drag", False),

    reset, SHIFT_C, None, session_active(True), *drag(3, -60, 40),
    *drag(0, 50, 40), key('RET'), None, session_active(False),
    expect_crop("session", True),
    UNDO, None, expect_crop("one undo of a session", False),

    reset, auto_key(True), SHIFT_C, None, *drag(3, -60, 40), *drag(0, 50, 40),
    key('ESC'), None, expect_crop("ESC after two drags", False),
    lambda: check("ESC leaves keyframes", animated(), False), auto_key(False),

    SHIFT_C, None, count_redraws, None, None, None, None, None,
    redraws_when_still, key('ESC'), None,

    another_window_scene, None, None, CROP_TOOL, None, reset,
    *drag(3, -60, 40), expect_crop("tool drag, other window scene", True),
    reset, SHIFT_C, None, *drag(0, 50, 40), key('RET'), None,
    expect_crop("session, other window scene", True),

    disable, bpy.ops.wm.quit_blender,
]


def tick():
    if not QUEUE:
        return None
    step = QUEUE.pop(0)
    try:
        if step:
            step()
    except Exception:
        print("WRONG step raised", flush=True)
        traceback.print_exc()
    return STEP


bpy.app.timers.register(tick, first_interval=1.5, persistent=True)
