"""
BL Easy Crop - Operators

The secondary crop interface: a modal operator on Shift+C and in the Strip >
Transform menu, which draws handles for the duration of the operation and then
gets out of the way. The gizmo tool's center symbol hands over to it.

Unlike the gizmo, this carries bl_options {'REGISTER', 'UNDO'}, so Blender
pushes the undo step and only the auto-keying is done by hand.
"""

import bpy
from mathutils import Vector

from .crop_core import (
    is_crop_active, set_crop_active, get_draw_data, set_draw_data,
    get_draw_handle, set_draw_handle, clear_crop_state,
    get_handle_positions, is_strip_visible, point_in_polygon,
    get_sequencer_scene, get_open_container, get_strips, get_selected_strips,
    get_strip_dimensions, get_strip_flip_state,
    compute_crop_delta, apply_crop_changes, autokey_crop,
    handle_window_position, suppressed_handles_for_strip,
    CROP_PROPS, SELECT_RADIUS
)
from .crop_drawing import draw_crop_handles


def get_preview_keymap_name():
    """Get the correct preview keymap name for the current Blender version."""
    return "Preview" if bpy.app.version >= (4, 5, 0) else "SequencerPreview"


def get_sequencer_keymap_name():
    """Get the correct sequencer keymap name for the current Blender version."""
    return "Video Sequence Editor" if bpy.app.version >= (4, 5, 0) else "Sequencer"


class EASYCROP_OT_crop(bpy.types.Operator):
    """Crop strips in the preview window"""
    bl_idname = "sequencer.crop"
    bl_label = "Crop"
    bl_description = "Crop a strip in the Image Preview"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: bpy.types.Context):
        space = context.space_data
        if not space or space.type != 'SEQUENCE_EDITOR':
            return False
        if space.view_type not in {'PREVIEW', 'SEQUENCER_PREVIEW'}:
            return False

        scene = get_sequencer_scene(context)
        if not scene.sequence_editor:
            return False

        if scene.sequence_editor.active_strip and hasattr(scene.sequence_editor.active_strip, 'crop'):
            return True

        for strip in get_selected_strips(context):
            if hasattr(strip, 'crop'):
                return True

        return False

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        if is_crop_active():
            self.report({'WARNING'}, "Crop mode already active")
            return {'CANCELLED'}

        # poll() cannot ask this: a menu polls with its own region. In the
        # combined view, operator search can start here from the timeline, whose
        # view2d would put every hit test in the wrong place.
        if not context.region or context.region.type != 'PREVIEW':
            self.report({'WARNING'}, "Move the pointer over the preview to crop")
            return {'CANCELLED'}

        scene = get_sequencer_scene(context)
        strip = scene.sequence_editor.active_strip

        has_suitable_active = (strip and
                              hasattr(strip, 'crop') and
                              is_strip_visible(strip, scene))

        if not has_suitable_active:
            # Try to find a strip under the mouse
            mouse_pos = Vector((event.mouse_region_x, event.mouse_region_y))
            strips = self._get_visible_strips(context)

            clicked_strip = None
            for s in strips:
                if self._is_mouse_over_strip(context, s, mouse_pos):
                    clicked_strip = s
                    break

            if clicked_strip:
                if not event.shift:
                    bpy.ops.sequencer.select_all(action='DESELECT')
                clicked_strip.select = True
                scene.sequence_editor.active_strip = clicked_strip
                strip = clicked_strip
            else:
                self.report({'INFO'}, "No croppable strip found")
                return {'CANCELLED'}

        self.active_corner = -1
        # The cursor the next delta is measured from.
        self.mouse_last = (0.0, 0.0)
        # Three crops: what ESC goes back to, what this drag started from, and
        # what it has accepted so far.
        self.session_start = self._read_crop(strip)
        self.crop_start = self.session_start
        self.crop_current = self.session_start
        # Handles that changed the crop, for finish() to key.
        self.dragged_handles = set()
        # True between hiding the pointer for a drag and putting it back.
        # finish() consults it, because a session can end mid-drag.
        self.cursor_hidden = False

        self.prev_show_gizmo = None
        if context.space_data:
            self.prev_show_gizmo = context.space_data.show_gizmo
            context.space_data.show_gizmo = False

        # Clean up any existing handler. ValueError means it was already
        # removed by whichever path tore the last crop session down.
        if get_draw_handle() is not None:
            try:
                bpy.types.SpaceSequenceEditor.draw_handler_remove(get_draw_handle(), 'PREVIEW')
            except ValueError:
                pass
            set_draw_handle(None)

        set_crop_active(True)
        set_draw_data({'active_corner': -1,
                       'mouse_x': event.mouse_region_x,
                       'mouse_y': event.mouse_region_y})

        handler = bpy.types.SpaceSequenceEditor.draw_handler_add(
            draw_crop_handles, (), 'PREVIEW', 'POST_PIXEL')
        set_draw_handle(handler)

        context.area.tag_redraw()

        context.window_manager.modal_handler_add(self)

        return {'RUNNING_MODAL'}

    @staticmethod
    def _read_crop(strip):
        """The strip's crop as the float tuple a drag accumulates onto."""
        crop = strip.crop
        return (float(crop.min_x), float(crop.max_x),
                float(crop.min_y), float(crop.max_y))

    def modal(self, context: bpy.types.Context, event: bpy.types.Event):
        draw_data = get_draw_data()

        draw_data['mouse_x'] = event.mouse_region_x
        draw_data['mouse_y'] = event.mouse_region_y

        scene = get_sequencer_scene(context)
        strip = scene.sequence_editor.active_strip
        if not strip or not hasattr(strip, 'crop'):
            return self.finish(context)

        # The highlight follows the pointer, and every other event here can
        # change what is drawn.
        if not event.type.startswith('TIMER'):
            context.area.tag_redraw()

        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            corner = self._get_corner_at_mouse(context, event)

            if corner >= 0:
                self.active_corner = corner
                draw_data['active_corner'] = corner
                self.mouse_last = (event.mouse_region_x, event.mouse_region_y)
                self._hide_cursor(context)

                self.crop_start = self._read_crop(strip)
                self.crop_current = self.crop_start
            else:
                mouse_pos = Vector((event.mouse_region_x, event.mouse_region_y))
                strips = self._get_visible_strips(context)
                clicked_strip = None

                for s in strips:
                    if self._is_mouse_over_strip(context, s, mouse_pos):
                        clicked_strip = s
                        break

                if clicked_strip and clicked_strip != strip:
                    self.finish(context)
                    if not event.shift:
                        bpy.ops.sequencer.select_all(action='DESELECT')
                    clicked_strip.select = True
                    scene.sequence_editor.active_strip = clicked_strip
                    # This addon's own operator, registered into Blender's
                    # own namespace, so no type stub knows about it.
                    bpy.ops.sequencer.crop('INVOKE_DEFAULT')  # pyright: ignore[reportAttributeAccessIssue]
                    return {'FINISHED'}
                else:
                    return self.finish(context)

        elif event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self._note_dragged_handle(strip)
            self._restore_cursor(context, self.active_corner)
            self.active_corner = -1
            draw_data['active_corner'] = -1

        elif event.type == 'MOUSEMOVE' and self.active_corner >= 0:
            self._update_crop(context, event, strip)

        elif event.type in {'RET', 'NUMPAD_ENTER'}:
            return self.finish(context)

        elif event.type == 'ESC':
            # Back to the start of the session, not of the last drag: a
            # canceled operator pushes no undo step, so whatever it leaves
            # behind cannot be undone.
            for prop, value in zip(CROP_PROPS, self.session_start):
                setattr(strip.crop, prop, int(value))
            return self.finish(context, cancelled=True)

        elif event.type == 'C' and event.alt and event.value == 'PRESS':
            for prop in CROP_PROPS:
                setattr(strip.crop, prop, 0)
            self.crop_start = (0.0, 0.0, 0.0, 0.0)
            self.crop_current = self.crop_start

        elif event.type in {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            return {'PASS_THROUGH'}

        elif event.value == 'PRESS':
            transform_op = self._find_transform_operator(context, event)
            if transform_op:
                self.finish(context)
                category, name = transform_op.split('.')
                try:
                    op = getattr(getattr(bpy.ops, category), name)
                    op('INVOKE_DEFAULT')
                except AttributeError:
                    pass
                return {'FINISHED'}

        return {'RUNNING_MODAL'}

    def finish(self, context, cancelled=False):
        """Key what was dragged, and take down the draw handler and overlays.

        Reachable from modal(), from cancel(), and from the branch that hands
        over to a click on another strip, so everything it removes is checked
        for having gone already.
        """
        set_crop_active(False)

        if not cancelled:
            self._autokey_dragged_handles(context)

        # A session can end mid-drag - ESC, or a handover to another strip -
        # and an unrestored pointer stays invisible for the rest of the session.
        self._restore_cursor(context, -1)

        # None means invoke() found no show_gizmo to save, which is not the same
        # as having saved False.
        if self.prev_show_gizmo is not None and context.space_data:
            context.space_data.show_gizmo = self.prev_show_gizmo

        if get_draw_handle() is not None:
            try:
                bpy.types.SpaceSequenceEditor.draw_handler_remove(get_draw_handle(), 'PREVIEW')
            except ValueError:
                pass
            set_draw_handle(None)

        clear_crop_state()
        self.active_corner = -1

        for window in context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'SEQUENCE_EDITOR':
                    for region in area.regions:
                        region.tag_redraw()

        return {'CANCELLED'} if cancelled else {'FINISHED'}

    def _hide_cursor(self, context):
        """Hide the pointer for the duration of a handle drag.

        The crop can refuse a move, and the drag accumulates per-event deltas
        rather than reading the cursor's absolute position, so a handle held
        against a limit stops while the pointer carries on. Left visible, the
        pointer would sit somewhere the handle is not while still driving it.

        WARNING: only _restore_cursor undoes this, and every path out of a drag
        has to reach it - finish() calls it too, for the session that ends
        mid-drag. A missed restore leaves the pointer invisible for the rest of
        the session, not just the crop.
        """
        if self.cursor_hidden or not context.window:
            return
        context.window.cursor_modal_set('NONE')
        self.cursor_hidden = True

    def _restore_cursor(self, context, handle_index):
        """Show the pointer again, on the handle if we know which one it was.

        handle_index is the handle the drag was on, or -1 to just show the
        pointer where it lies. The warp stops it reappearing across the preview
        from the handle after a drag that spent time against a limit.

        The warp is inline, where the gizmo's _warp_cursor_to_handle defers on a
        timer: that one has use_grab_cursor set, so Blender restores the pointer
        itself after exit() returns and overwrites an inline warp. This operator
        never grabs the cursor, so nothing is competing.
        """
        if not self.cursor_hidden or not context.window:
            return

        if handle_index >= 0:
            scene = get_sequencer_scene(context)
            position = handle_window_position(
                scene.sequence_editor.active_strip,
                scene, context.region, handle_index)
            if position:
                context.window.cursor_warp(*position)

        context.window.cursor_modal_restore()
        self.cursor_hidden = False

    def _get_corner_at_mouse(self, context, event):
        """The handle nearest the cursor within SELECT_RADIUS, or -1.

        Nearest rather than first: at a 25px grab radius the corners and edge
        midpoints of a crop rect narrower than 100px on screen sit inside each
        other's radius, and first-match would hand every such click to a corner.

        WARNING: this must agree with _get_hovered_corner in crop_drawing on
        the radius, the nearest-wins rule *and* the suppressed set. This one
        decides what a click grabs, that one what lights up.
        """
        mouse_pos = Vector((event.mouse_region_x, event.mouse_region_y))
        positions, suppressed = self._get_handles(context)

        best, best_distance = -1, SELECT_RADIUS
        for i, pos in enumerate(positions):
            if i in suppressed:
                continue
            distance = (pos - mouse_pos).length
            if distance <= best_distance:
                best, best_distance = i, distance

        return best

    def _get_handles(self, context):
        """The active strip's (positions, suppressed), both from one read of it.

        A suppressed set computed separately can disagree with the distances
        the hit test then measures.
        """
        scene = get_sequencer_scene(context)
        strip = scene.sequence_editor.active_strip
        positions, _ = get_handle_positions(strip, scene, context.region.view2d)
        return positions, suppressed_handles_for_strip(strip, scene, positions)

    def cancel(self, context: bpy.types.Context):
        """Called when operator is canceled by Blender."""
        return self.finish(context, cancelled=True)

    def _note_dragged_handle(self, strip):
        """Remember the handle just released, if it moved anything.

        A click that moved nothing must not leave a keyframe behind.
        """
        if self.active_corner >= 0 and self._read_crop(strip) != self.crop_start:
            self.dragged_handles.add(self.active_corner)

    def _autokey_dragged_handles(self, context):
        """Key the channels this session's drags moved, if auto-key is on.

        WARNING: call this when the session ends, not at each release. ESC puts
        the crop back, and keys inserted along the way would outlive it. The
        undo step Blender pushes when the modal finishes takes these in.
        """
        strip = get_sequencer_scene(context).sequence_editor.active_strip
        if not strip or not hasattr(strip, 'crop'):
            return

        # Enter ends a session with the button still down.
        self._note_dragged_handle(strip)

        flip_x, flip_y = get_strip_flip_state(strip)
        for handle_index in sorted(self.dragged_handles):
            autokey_crop(context, strip, handle_index, flip_x, flip_y)

    def _update_crop(self, context, event, strip):
        """Update crop values based on mouse drag with flip support."""
        scene = get_sequencer_scene(context)

        # Movement since the previous event, not since the grab -
        # apply_crop_changes has the accumulation contract.
        dx = event.mouse_region_x - self.mouse_last[0]
        dy = event.mouse_region_y - self.mouse_last[1]
        self.mouse_last = (event.mouse_region_x, event.mouse_region_y)

        dx_res, dy_res, flip_x, flip_y = compute_crop_delta(
            dx, dy, context.region.view2d, strip, scene)
        strip_width, strip_height = get_strip_dimensions(strip, scene)
        self.crop_current = apply_crop_changes(
            self.active_corner, strip, dx_res, dy_res,
            self.crop_current, strip_width, strip_height, flip_x, flip_y)

    def _find_transform_operator(self, context, event):
        """Find if the pressed key is bound to a transform operator.

        Returns the operator idname (e.g. 'transform.translate') or None.
        """
        wm = context.window_manager
        transform_ops = ['transform.translate', 'transform.resize', 'transform.rotate']

        for kc in [wm.keyconfigs.user, wm.keyconfigs.active]:
            keymaps_to_check = []

            preview_km = kc.keymaps.find(get_preview_keymap_name(),
                                         space_type='SEQUENCE_EDITOR', region_type='WINDOW')
            if preview_km:
                keymaps_to_check.append(preview_km)

            sequencer_km = kc.keymaps.find(get_sequencer_keymap_name(),
                                           space_type='SEQUENCE_EDITOR', region_type='WINDOW')
            if sequencer_km:
                keymaps_to_check.append(sequencer_km)

            window_km = kc.keymaps.find('Window', space_type='EMPTY', region_type='WINDOW')
            if window_km:
                keymaps_to_check.append(window_km)

            for km in keymaps_to_check:
                for kmi in km.keymap_items:
                    if (kmi.active and
                        kmi.idname in transform_ops and
                        kmi.type == event.type and
                        kmi.shift == event.shift and
                        kmi.ctrl == event.ctrl and
                        kmi.alt == event.alt and
                        kmi.oskey == event.oskey):
                        return kmi.idname

        return None

    def _get_visible_strips(self, context):
        """Croppable strips the preview is showing, sorted top to bottom.

        WARNING: the crop filter is load-bearing, not tidiness. A strip with no
        crop also has no transform, and get_strip_geometry_with_flip_support
        guards neither, so an unfiltered sound strip raises AttributeError out
        of a click test. Guarding the geometry instead is the wrong repair: that
        hands such a strip the whole render rectangle, and a sound strip on a
        higher channel then swallows every click-through test.
        """
        scene = get_sequencer_scene(context)
        if not scene.sequence_editor:
            return []

        strips = [strip for strip
                  in get_strips(get_open_container(scene.sequence_editor))
                  if hasattr(strip, 'crop') and is_strip_visible(strip, scene)]
        strips.sort(key=lambda s: s.channel, reverse=True)
        return strips

    def _is_mouse_over_strip(self, context, strip, mouse_pos):
        """Check if mouse is over the given strip with flip support."""
        positions, _ = get_handle_positions(
            strip, get_sequencer_scene(context), context.region.view2d)
        return point_in_polygon(mouse_pos, positions[:4])
