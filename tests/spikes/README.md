# Spikes

Not part of `tests/run.py`. These need a GUI, and some need a hand on the
mouse, so none can run in the headless suite. They are kept because the questions
they answer come back, and because reviving one should start from the
measurement rather than from an argument.

`/tests/` is in the manifest's `paths_exclude_pattern`, so nothing here ships.

## `gizmo_callbacks_gui.py`

Counts every callback on both gizmo classes in a live session. Settled
`REFACTOR.md` R1, R4 and R7 on 2026-09-04.

    blender.exe --factory-startup --python tests/spikes/gizmo_callbacks_gui.py \
        -- <output dir> [hold]

Default mode arms a quit timer and answers everything a redraw alone can settle.
`hold` leaves the window open and logs each counter change as it happens, for the
questions that need a click or a drag.

Reach for it when a gizmo method's status is in doubt and
`bpy.types.Gizmo.bl_rna.functions` has not already settled it - **ask RNA first**,
on *both* classes. It proves a name dead in a minute; only a UI proves a live
name unused, and the three suspects here needed one screen between them.

Two things it exists to stop you getting wrong:

- **The controls matter more than the subject.** `Gizmo.draw`, `Group.refresh`
  and, for anything drag-gated, `invoke`/`modal`/`exit` all have to be loud in
  the same run. A silent callback in a run where nothing fired says nothing.
- **A screen assembled by script needs `workspace.sequencer_scene` set** on
  Blender 5.x, or the preview is black and the gizmo group is never polled -
  while the toolbar still draws with the tool correctly selected. That failure
  mode reads exactly like a broken addon.

## `collapse_hold.py`

Two questions a script cannot answer, in one held-open session.

    blender.exe --factory-startup <a .blend with a croppable strip> \
        --python tests/spikes/collapse_hold.py

**Does one Ctrl+Z undo a gizmo drag?** `_commit` pushes undo from `exit()`, and
`test_commit.py` proves the push restores a crop and proves the wiring by
reading the source - but a gizmo drag cannot be driven from a script, so the
end-to-end path has never run. If Blender's gizmo tweak operator pushes a step
of its own after ours, the first Ctrl+Z lands on an identical state and reads as
"undo did nothing".

**At a collapsed crop, which handle does a click take?** Part 1 sets a normal
crop; `part2()` in the Python console restores the collapsed values from the
blend this was written for. Every crop change is logged as it happens, tagged
with what caused it, and `GRABBED` names the handle actually picked.

Not answerable by warping the pointer: see `../../BLENDER.md` -> *A scripted
hover cannot be trusted without a call-count control*.

## `interaction_gui.py`

Drives real drags, sessions, ESC and Ctrl+Z through both interfaces with
simulated events, and prints one `OK` or `WRONG` line per check.

    blender.exe --factory-startup --enable-event-simulate \
        --python tests/spikes/interaction_gui.py [-- <workspace root>]

Covers what a stand-in `self` cannot: which view and which editor the tools
answer in, the sequencer showing another scene than the window, and what ESC and
undo leave behind. Give it an older checkout to confirm a check can fail.

## `strip_sizes_gui.py`

Draws every croppable strip type in the preview and compares what is lit with
the outline the addon computes.

    blender.exe --factory-startup --python tests/spikes/strip_sizes_gui.py \
        -- <scratch dir> <a movie> <a movie with rotation metadata>

Quits by itself and prints one `SIZE` line per case. `tests/test_sizes.py` checks
most of this against a render; this one adds what a render cannot show - pixel
aspect, the preview's own render size, and scene strips drawn by the viewport -
plus movies. Run it when Blender gains a strip type or changes how one is sized.

## `compare_shot.py`

Shoots the crop handles from whichever copy of the addon it is pointed at, with
the pointer parked so hover state cannot differ between runs.

    blender.exe --factory-startup --python tests/spikes/compare_shot.py \
        -- <workspace root containing BL_EasyCrop> <out dir> <name>

Used to prove a change to drawing code changed nothing on screen, which nothing
headless can do. Get the "before" tree with `git archive HEAD | tar -x -C ...`,
shoot both, diff the PNGs. **Include a third shot with a palette constant
deliberately altered** and require it to be non-zero - otherwise a zero diff is
equally consistent with a stale screenshot. `../../BLENDER.md` -> *Comparing two
builds by screenshot* has the full method.
