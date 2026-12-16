import importlib.util
import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from unittest import SkipTest

from PySide6.QtCore import QMimeData, QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import (QApplication, QInputDialog, QMenu,
                               QMessageBox, QPushButton, QSlider)

from gui.gui_utils.icon_button import IconButton
from gui.tests import _load_mirror
from plugins.studio.studios import video_studio
from plugins.studio.studios.video_studio import (
    STUDIO_CLIPS_MIME_PREFIX, ClipDurationDialog, ProjectSettingsDialog,
    RenderDialog, RenderProgressDialog, VideoStudio, format_timecode,
)
from utils import sql

S = _load_mirror('plugins.studio.__init__')
F = 'Plugins/studio/Video studio'


# ---------- studio state ----------
@contextmanager
def _studio(main, ui):
    """The Videos page's studio with an empty, unsaved project and a temp
    dir, both cleaned up afterwards."""
    studio = S.videos_page(main, ui)
    tmp = tempfile.mkdtemp(prefix='ap_video_test_')
    _reset(ui, studio)
    try:
        yield studio, tmp
    finally:
        ui.dismiss_modals()
        _reset(ui, studio)
        shutil.rmtree(tmp, ignore_errors=True)


def _reset(ui, studio):
    def reset():
        timeline = studio.timeline
        timeline.cancel_new_entity()
        if timeline.loop_start_flag is not None:
            timeline.toggle_loop_flags()
        studio.clear_project()
        studio.load_config({})
        studio.load()
        timeline.resetTransform()
        timeline.set_playhead_frame(0)
        timeline.update_scene_rect()
        timeline.horizontalScrollBar().setValue(0)
        timeline.verticalScrollBar().setValue(0)
        studio.preview_tabs.setCurrentWidget(studio.preview_panel)
        if studio.preview_panel.mute_button.isChecked():
            studio.preview_panel.mute_button.click()
    ui.run_on_main(reset)
    ui.dismiss_modals()


def _add(ui, studio, path=None, media=None, start=0, track=0, **config):
    """Add a clip as setup, returning its id."""
    if path:
        ext = os.path.splitext(path)[1].lower()
        media = media or video_studio.get_media_type_from_ext(ext)
    config = {'_TYPE': media,
              'name': os.path.basename(path) if path else media.title(),
              **({'browse.path': path} if path else {}), **config}

    def add():
        clip = studio.timeline.add_clip(
            config, start_frame=start, track_index=track)
        studio.timeline.update_scene_rect()
        return clip.member_id
    return ui.run_on_main(add)


def _clips(ui, studio):
    """``{id: state}`` of every clip."""
    def states():
        return {cid: dict(
            start=c.start_frame, in_=c.in_frame, out=c.out_frame,
            track=c.track_index, type=c.member_type,
            path=c.member_config.get('browse.path'),
            volume=c.member_config.get('volume', 100),
        ) for cid, c in studio.timeline.clips.items()}
    return ui.run_on_main(states)


def _clip(ui, studio, cid):
    return _clips(ui, studio).get(cid)


def _new_ids(ui, studio, before):
    return sorted(set(_clips(ui, studio)) - set(before), key=int)


def _scene_xy(ui, studio, x, y):
    def coords():
        timeline = studio.timeline
        timeline.ensureVisible(QRectF(x - 1, y - 1, 2, 2), 40, 5)
        return S.view_coords(timeline, x, y)
    return ui.run_on_main(coords)


def _clip_xy(ui, studio, cid, at=0.5):
    """A point on a clip: ``at`` is the fraction across it, or 'right' for
    its trim handle."""
    def scene_point():
        rect = studio.timeline.clips[cid].sceneBoundingRect()
        x = rect.right() - 4 if at == 'right' else \
            rect.left() + rect.width() * at
        return x, rect.center().y()
    return _scene_xy(ui, studio, *ui.run_on_main(scene_point))


def _empty_xy(ui, studio, frame):
    """A point at ``frame`` in the gap under track 1's clips."""
    return _scene_xy(ui, studio, frame * 3 + 1.5, 55)


def _seek(ui, studio, frame):
    ui.click_coords(*_empty_xy(ui, studio, frame))
    ui.wait_until(lambda: studio.timeline.get_playhead_frame() == frame,
                  message=f"Clicking frame {frame} didn't move the playhead")


def _select(ui, studio, cid, at=0.3):
    ui.click_coords(*_clip_xy(ui, studio, cid, at))
    ui.wait_until(lambda: studio.timeline.clips[cid].isSelected(),
                  message=f"Clicking clip {cid} didn't select it")


def _click_tool(ui, studio, name):
    ui.click_widget(getattr(studio.timeline_toolbar.inner_widget,
                            f'btn_{name}'))


def _button(ui, dialog, text):
    return ui.run_on_main(lambda: next(
        b for b in dialog.findChildren(QPushButton) if b.text() == text))


def _read(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _preview_item(ui, studio, cid):
    def info():
        item = studio.preview_panel._preview_item(cid)
        if item is None or item.pixmap().isNull():
            return None
        return item.pixmap().width(), item.pixmap().height(), item.zValue()
    return ui.run_on_main(info)


# ---------- projects ----------
def test_projects(main, ui):
    with _studio(main, ui) as (studio, tmp), S.recent_files_kept():
        video = S.make_video(tmp)
        project = os.path.join(tmp, 'project.agpm')
        dialogs = S.FileDialogs()
        with S.patched(video_studio, 'QFileDialog', dialogs):
            _projects(ui, studio, video, project, dialogs)


def _projects(ui, studio, video, project, dialogs):
    def path():
        return ui.run_on_main(lambda: studio.current_file_path)

    _add(ui, studio, video)
    with ui.feature(f'{F}/Projects/save as'):
        dialogs.answers = [project[:-len('.agpm')]]
        S.menu(ui, studio.menubar, 'File', 'Save As')
        ui.wait_until(lambda: os.path.isfile(project),
                      message="Save As didn't write the file with .agpm added")
        assert [c['member_config']['browse.path']
                for c in _read(project)['clips'].values()] == [video]
        assert path() == project, "Save As didn't open the saved file"

    with ui.feature(f'{F}/Projects/project settings'):
        S.menu(ui, studio.menubar, 'Edit', 'Project Settings')
        dialog = ui.wait_for_modal(ProjectSettingsDialog)
        fields = dialog.config_fields
        S.replace_text(ui, fields.width_wgt.inner_widget, '640')
        S.replace_text(ui, fields.height_wgt.inner_widget, '360')
        ui.click_widget(_button(ui, dialog, 'OK'))
        ui.wait_until(lambda: (studio.project_width, studio.project_height)
                      == (640, 360),
                      message="OK didn't apply the project settings")

    with ui.feature(f'{F}/Projects/save'):
        S.menu(ui, studio.menubar, 'File', 'Save')
        ui.wait_until(lambda: _read(project)['project_width'] == 640,
                      message="Save didn't write the open project")

    with ui.feature(f'{F}/Projects/open project'):
        _reset(ui, studio)
        dialogs.answers = [project]
        S.menu(ui, studio.menubar, 'File', 'Open')
        ui.wait_until(lambda: path() == project,
                      message="Open didn't open the project")
        assert [c['path'] for c in _clips(ui, studio).values()] == [video]
        assert ui.run_on_main(lambda: studio.project_width) == 640

    with ui.feature(f'{F}/Projects/new'):
        S.menu(ui, studio.menubar, 'File', 'New')
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: not studio.timeline.clips,
                      message="New didn't empty the timeline")
        assert path() is None, "New kept the project file"

    with ui.feature(f'{F}/Projects/open media file'):
        dialogs.answers = [video]
        S.menu(ui, studio.menubar, 'File', 'Open')
        ui.wait_until(
            lambda: [c['path'] for c in _clips(ui, studio).values()]
            == [video], message="Opening the video didn't add its clip")
        assert ui.run_on_main(lambda: (studio.project_width,
                                       studio.project_height)) == (160, 90)

    with ui.feature(f'{F}/Projects/open recent'):
        S.set_recent_files([project])
        _reset(ui, studio)
        S.open_menubar(ui, studio.menubar, 'File')
        S.hover(ui, 'Open Recent')
        S.choose(ui, 'project.agpm')
        ui.wait_until(lambda: path() == project,
                      message="Choosing a recent file didn't open it")


def test_edits_saved(main, ui):
    with _studio(main, ui) as (studio, tmp), S.recent_files_kept():
        with ui.feature(F):
            project = os.path.join(tmp, 'auto.agpm')
            cid = _add(ui, studio, S.make_image(tmp))
            with S.patched(video_studio, 'QFileDialog',
                           S.FileDialogs(project)):
                S.menu(ui, studio.menubar, 'File', 'Save As')
            ui.wait_until(lambda: os.path.isfile(project),
                          message="Save As didn't write the project")
            _select(ui, studio, cid, at=0.5)
            _click_tool(ui, studio, 'lock')
            ui.wait_until(lambda: _read(project)['clips'][cid]['is_locked'],
                          message="Locking a clip didn't save the project")


# ---------- timeline ----------
def test_timeline(main, ui):
    with _studio(main, ui) as (studio, tmp):
        timeline = studio.timeline
        video = S.make_video(tmp)

        with ui.feature(f'{F}/Timeline/add clip'):
            target = _scene_xy(ui, studio, 300, 90)
            _click_tool(ui, studio, 'add')
            S.choose(ui, 'Image')
            ui.wait_until(lambda: timeline.new_members,
                          message="The clip didn't follow the mouse")
            ui.move_mouse(target[0] - 30, target[1])
            ui.click_coords(*target)
            ui.wait_until(lambda: not timeline.new_members and timeline.clips,
                          message="Clicking didn't place the clip")
            (clip,) = _clips(ui, studio).values()
            assert clip['type'] == 'image' and clip['track'] == 1, clip

        with ui.feature(f'{F}/Timeline/select clip'):
            _reset(ui, studio)
            cid = _add(ui, studio, video)
            section = studio.left_panel_tabs.sections['Properties']
            _select(ui, studio, cid, at=0.5)
            ui.wait_until(section.isVisible,
                          message="Selecting a clip didn't show Properties")

        with ui.feature(f'{F}/Timeline/move clip'):
            S.drag(ui, _scene_xy(ui, studio, 90, 25),
                   _scene_xy(ui, studio, 150, 85))
            clip = _clip(ui, studio, cid)
            assert (clip['track'], abs(clip['start'] - 20) <= 1) == \
                (1, True), f"Dragging moved the clip to {clip}"

        with ui.feature(f'{F}/Timeline/lock'):
            _reset(ui, studio)
            cid = _add(ui, studio, video, start=20)
            _select(ui, studio, cid)
            _click_tool(ui, studio, 'lock')
            ui.wait_until(lambda: timeline.clips[cid].is_locked,
                          message="Lock didn't lock the clip")
            start = _clip_xy(ui, studio, cid)
            S.drag(ui, start, (start[0] + 90, start[1]))
            assert _clip(ui, studio, cid)['start'] == 20, \
                "A locked clip was moved"
            _click_tool(ui, studio, 'lock')
            ui.wait_until(lambda: not timeline.clips[cid].is_locked,
                          message="Lock didn't unlock the clip")

        with ui.feature(f'{F}/Timeline/disable'):
            _click_tool(ui, studio, 'disable')
            ui.wait_until(lambda: timeline.clips[cid].is_disabled,
                          message="Disable didn't disable the clip")
            assert cid not in ui.run_on_main(lambda: [
                c.member_id for c in timeline.clips_at_frame(30)])

        with ui.feature(f'{F}/Timeline/split'):
            _reset(ui, studio)
            cid = _add(ui, studio, video)
            _seek(ui, studio, 30)
            _select(ui, studio, cid, at=0.2)
            _click_tool(ui, studio, 'split')
            ui.wait_until(lambda: len(timeline.clips) == 2,
                          message="Split didn't cut the clip")
            clips = sorted(_clips(ui, studio).values(),
                           key=lambda c: c['start'])
            assert [(c['start'], c['in_'], c['out']) for c in clips] == [
                (0, 0, 30), (30, 30, 60)], f"Split gave {clips}"

        with ui.feature(f'{F}/Timeline/delete'):
            _select(ui, studio, cid, at=0.5)
            ui.press('delete')
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: cid not in timeline.clips,
                          message="Yes didn't delete the clip")


def test_trim_and_duration(main, ui):
    with _studio(main, ui) as (studio, tmp):
        video = S.make_video(tmp)

        with ui.feature(f'{F}/Timeline/trim clip'):
            cid = _add(ui, studio, video, start=10)
            _select(ui, studio, cid, at=0.5)
            handle = _clip_xy(ui, studio, cid, 'right')
            S.drag(ui, handle, (handle[0] - 30, handle[1]))
            assert abs(_clip(ui, studio, cid)['out'] - 50) <= 1, \
                "Dragging the end didn't trim the clip"

        with ui.feature(f'{F}/Timeline/set duration'):
            _reset(ui, studio)
            cid = _add(ui, studio, video, start=30)
            _select(ui, studio, cid, at=0.5)
            _click_tool(ui, studio, 'set_duration')
            dialog = ui.wait_for_modal(ClipDurationDialog)
            S.replace_text(ui, dialog.duration_spin, '1')
            ui.click_widget(dialog.btn_ok)
            ui.wait_until(lambda: studio.timeline.clips[cid].out_frame == 30,
                          message="OK didn't set the duration")


def test_copy_paste(main, ui):
    clipboard = ui.run_on_main(lambda: QApplication.clipboard().text())
    try:
        with _studio(main, ui) as (studio, tmp), \
                ui.feature(f'{F}/Timeline/copy and paste'):
            timeline = studio.timeline
            video = S.make_video(tmp)
            first = _add(ui, studio, video, start=0, track=0)
            second = _add(ui, studio, video, start=90, track=1)
            _select(ui, studio, first, at=0.5)
            S.ctrl_click(ui, *_clip_xy(ui, studio, second, 0.5))
            ui.wait_until(lambda: len(timeline.selected_clips()) == 2)
            ui.hotkey('ctrl', 'c')
            ui.wait_until(lambda: QApplication.clipboard().text().startswith(
                STUDIO_CLIPS_MIME_PREFIX),
                message="Ctrl+C didn't copy the clips")

            before = _clips(ui, studio)
            ui.hotkey('ctrl', 'v')
            ui.wait_until(lambda: len(timeline.new_members or ()) == 2,
                          message="Ctrl+V didn't attach the copies to the "
                                  "mouse")
            target = _scene_xy(ui, studio, 500, 25)
            ui.move_mouse(target[0] - 30, target[1])
            ui.click_coords(*target)
            ui.wait_until(lambda: len(timeline.clips) == 4,
                          message="Clicking didn't place the pasted clips")
            pasted = sorted((_clip(ui, studio, cid) for cid in
                             _new_ids(ui, studio, before)),
                            key=lambda c: c['start'])
            assert abs(pasted[1]['start'] - pasted[0]['start'] - 90) <= 1 \
                and (pasted[0]['track'], pasted[1]['track']) == (0, 1), \
                f"Pasted clips lost their relative positions: {pasted}"
    finally:
        ui.run_on_main(lambda: QApplication.clipboard().setText(clipboard))


def test_drop_files(main, ui):
    with _studio(main, ui) as (studio, tmp):
        video = S.make_video(tmp)
        image = S.make_image(tmp)
        with ui.feature(f'{F}/Timeline/drop files'):
            def drop():
                timeline = studio.timeline
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(p) for p in (video, image)])
                event = QDropEvent(
                    QPointF(timeline.mapFromScene(QPointF(31.5, 85))),
                    Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                timeline.dropEvent(event)
                return event.isAccepted()
            assert ui.run_on_main(drop), "Drop was refused"
            clips = sorted(_clips(ui, studio).values(),
                           key=lambda c: c['start'])
            assert [(c['path'], c['start'], c['track']) for c in clips] == [
                (video, 10, 1), (image, 70, 1)], f"Drop added {clips}"


def test_playhead_loop_zoom(main, ui):
    with _studio(main, ui) as (studio, tmp):
        timeline = studio.timeline
        cid = _add(ui, studio, S.make_video(tmp))

        with ui.feature(f'{F}/Timeline/playhead'):
            _seek(ui, studio, 30)
            ui.wait_until(lambda: studio.preview_panel.time_label.text()
                          == format_timecode(30, 30),
                          message="The time label didn't follow the playhead")
            ui.wait_until(lambda: _preview_item(ui, studio, cid), timeout=10,
                          message="The preview didn't show the clip")

        with ui.feature(f'{F}/Timeline/loop region'):
            _click_tool(ui, studio, 'loop')
            ui.wait_until(lambda: timeline.loop_start_flag is not None
                          and (timeline.get_loop_start_frame(),
                               timeline.get_loop_end_frame()) == (30, 180),
                          message="Loop didn't add flags around 5 seconds")
            _click_tool(ui, studio, 'loop')
            ui.wait_until(lambda: timeline.loop_start_flag is None,
                          message="Loop didn't remove the flags")

        with ui.feature(f'{F}/Timeline/zoom'):
            start = ui.run_on_main(lambda: timeline.transform().m11())
            _click_tool(ui, studio, 'zoom_in')
            ui.wait_until(lambda: timeline.transform().m11() > start,
                          message="Zoom In didn't")


def test_clip_menus(main, ui):
    with _studio(main, ui) as (studio, tmp):
        timeline = studio.timeline
        video = S.make_video(tmp)
        speech = S.make_video(tmp, 'speech.mp4', audio=True)

        with ui.feature(f'{F}/Timeline/volume'):
            cid = _add(ui, studio, speech)
            _select(ui, studio, cid, at=0.5)
            _click_tool(ui, studio, 'volume')
            slider = ui.wait_until(lambda: isinstance(
                QApplication.activePopupWidget(), QMenu)
                and QApplication.activePopupWidget().findChild(QSlider),
                message="Volume didn't show a slider")

            def ends():
                rect = slider.rect()
                centre = slider.mapToGlobal(rect.center())
                right = slider.mapToGlobal(rect.topRight())
                return (centre.x(), centre.y()), (right.x() + 30, centre.y())
            S.drag(ui, *ui.run_on_main(ends))
            ui.wait_until(lambda: timeline.clips[cid].member_config.get(
                'volume') == 200, message="The slider didn't set 200%")
            ui.dismiss_modals()

        with ui.feature(f'{F}/Timeline/extract audio track'):
            _reset(ui, studio)
            cid = _add(ui, studio, speech, start=20)
            _select(ui, studio, cid, at=0.5)
            before = _clips(ui, studio)
            _click_tool(ui, studio, 'video_extract')
            S.choose(ui, 'Audio Track')
            new = ui.wait_until(lambda: _new_ids(ui, studio, before),
                                message="Audio Track added no clip")
            clip = _clip(ui, studio, new[0])
            assert (clip['type'], clip['start'], clip['path']) == (
                'audio', 20, speech), f"Extracted {clip}"
            assert _clip(ui, studio, cid)['volume'] == 0, \
                "The video wasn't muted"

        with ui.feature(f'{F}/Timeline/extract frame'):
            _reset(ui, studio)
            cid = _add(ui, studio, video)
            _seek(ui, studio, 15)
            _select(ui, studio, cid, at=0.75)
            before = _clips(ui, studio)
            _click_tool(ui, studio, 'video_extract')
            S.choose(ui, 'Frame', 'Current Frame')
            png = os.path.join(tmp, 'clip_frame_15.png')
            new = ui.wait_until(lambda: _new_ids(ui, studio, before),
                                timeout=15,
                                message="Current Frame added no clip")
            clip = _clip(ui, studio, new[0])
            assert (clip['type'], clip['start'], clip['path']) == \
                ('image', 15, png), f"Current Frame added {clip}"

        with ui.feature(f'{F}/Timeline/add to collection'):
            name = sql.get_scalar(
                "SELECT name FROM project_collections "
                "ORDER BY ordr, name COLLATE NOCASE")
            _select(ui, studio, cid, at=0.75)
            _click_tool(ui, studio, 'video_add_to_collection')
            S.choose(ui, name)

            def items():
                return [item_id for item_id, config in sql.get_results(
                    "SELECT id, config FROM project_collection_items")
                    if json.loads(config or '{}').get('path') == video]
            try:
                ui.wait_until(items, message=(
                    "The clip's file wasn't added to the collection"))
            finally:
                for item_id in items():
                    sql.execute("DELETE FROM project_collection_items "
                                "WHERE id = ?", (item_id,))


def test_split_at_transitions(main, ui):
    if importlib.util.find_spec('cv2') is None:
        raise SkipTest("Scene detection needs OpenCV, which isn't installed")
    with _studio(main, ui) as (studio, tmp):
        with ui.feature(f'{F}/Timeline/split at transitions'):
            cid = _add(ui, studio, S.make_cut_video(tmp))
            _select(ui, studio, cid, at=0.5)
            _click_tool(ui, studio, 'video_extract')
            S.choose(ui, 'Transitions')
            ui.wait_until(lambda: len(studio.timeline.clips) == 2, timeout=30,
                          message="The clip wasn't split at its cut")
            clips = sorted(_clips(ui, studio).values(),
                           key=lambda c: c['start'])
            assert abs(clips[1]['start'] - 60) <= 2 and \
                clips[0]['out'] == clips[1]['in_'], f"Split into {clips}"


# ---------- tracks ----------
def test_tracks(main, ui):
    with _studio(main, ui) as (studio, tmp):
        panel = studio.track_control_panel
        timeline = studio.timeline

        with ui.feature(f'{F}/Tracks/add track'):
            ui.click_widget(panel.add_track_btn)
            ui.wait_until(lambda: len(panel.track_controls) == 3,
                          message="+ Add Track didn't add a track control")
            assert ui.run_on_main(lambda: len(timeline.tracks)) == 3

        with ui.feature(f'{F}/Tracks/delete track'):
            ui.click_widget(ui.run_on_main(
                lambda: panel.track_controls[2]._wgt))
            S.choose(ui, 'Delete Track')
            ui.wait_until(lambda: len(panel.track_controls) == 2,
                          message="Delete Track didn't remove the track")
            assert ui.run_on_main(lambda: len(timeline.tracks)) == 2

        with ui.feature(f'{F}/Tracks/track settings'):
            first = ui.run_on_main(lambda: panel.track_controls[0])
            S.replace_text(ui, first.track_name_wgt.widget, 'Dialog')
            track = ui.run_on_main(studio.get_config)['tracks'][0]
            assert track.get('track_name') == 'Dialog', \
                f"Track 1 saves as {track}"


# ---------- preview ----------
def test_preview(main, ui):
    with _studio(main, ui) as (studio, tmp):
        panel = studio.preview_panel
        timeline = studio.timeline
        ui.run_on_main(lambda: studio.resize_canvas(640, 360))
        video = _add(ui, studio, S.make_video(tmp), start=0, track=0)
        image = _add(ui, studio, S.make_image(tmp, size=(320, 180)),
                     start=0, track=1)
        tone = _add(ui, studio, S.make_wav(tmp, seconds=3), start=0, track=1)

        with ui.feature(f'{F}/Preview/shows the frame at the playhead'):
            _seek(ui, studio, 10)
            ui.wait_until(lambda: _preview_item(ui, studio, video)
                          and _preview_item(ui, studio, image), timeout=10,
                          message="The preview didn't show the clips")
            assert _preview_item(ui, studio, image) == (320, 180, 1)
            assert _preview_item(ui, studio, tone) is None, \
                "An audio clip showed in the preview"

        with ui.feature(f'{F}/Preview/transform clips'):
            def at(x, y):
                return ui.run_on_main(
                    lambda: S.view_coords(panel.preview_view, x, y))
            S.drag(ui, at(160, 90), at(360, 140))
            config = ui.run_on_main(lambda: dict(
                timeline.clips[image].member_config))
            assert abs(config['pos_x'] - 200) <= 4 and \
                abs(config['pos_y'] - 50) <= 4, \
                f"Dragging moved it to {config}"

        with ui.feature(f'{F}/Preview/mute'):
            ui.click_widget(panel.mute_button)
            ui.wait_until(lambda: panel.audio_player._muted,
                          message="Mute didn't mute")

        with ui.feature(f'{F}/Preview/playback'):
            _seek(ui, studio, 5)
            ui.click_widget(panel.play_button)
            ui.wait_until(lambda: panel.is_playing
                          and timeline.get_playhead_frame() > 20, timeout=5,
                          message="The playhead didn't move while playing")
            ui.click_widget(panel.play_button)
            ui.wait_until(lambda: not panel.is_playing,
                          message="Pause didn't stop playback")


def test_open_in_studio(main, ui):
    with S.studio_window(main, ui, lambda window: VideoStudio(
            parent=window, full_screen=True)) as studio:
        with ui.feature(f'{F}/Preview/open in studio'):
            assert ui.run_on_main(lambda: (
                studio.menubar.isVisible(), studio.timeline_panel.isVisible(),
                studio.preview_panel.isVisible(),
            )) == (False, False, True), \
                "The preview shows more than the preview"
            ui.hover_widget(studio.preview_panel.preview_view)
            button = studio.preview_panel.studio_button
            ui.wait_until(button.isVisible,
                          message="Hovering didn't show 'Open in studio'")
            ui.click_widget(button)
            ui.wait_until(lambda: not studio.full_screen
                          and studio.timeline_panel.isVisible()
                          and studio.menubar.isVisible(),
                          message="'Open in studio' didn't open the editor")


# ---------- render ----------
def test_render(main, ui):
    with _studio(main, ui) as (studio, tmp):
        _add(ui, studio, S.make_video(tmp, seconds=1, audio=True))
        ui.run_on_main(lambda: studio.resize_canvas(160, 90))
        output = os.path.join(tmp, 'out.mp4')

        with ui.feature(f'{F}/Render/renders the timeline'):
            S.menu(ui, studio.menubar, 'File', 'Render')
            dialog = ui.wait_for_modal(RenderDialog)
            S.replace_text(ui, dialog.config_fields.output_path_wgt.path_input,
                           output)
            ui.click_widget(_button(ui, dialog, 'Render'))
            progress = ui.wait_for_modal(RenderProgressDialog)
            ui.wait_until(lambda: progress.status_label.text()
                          == 'Render complete!', timeout=60,
                          message="The render didn't complete")
            assert os.path.getsize(output) > 0, "The render wrote no video"
            ui.click_widget(progress.btn_cancel)
            ui.wait_until(lambda: not progress.isVisible(),
                          message="Close didn't close the progress dialog")

        with ui.feature(f'{F}/Render/resolved settings'):
            def resolve():
                dialog = RenderDialog(studio)
                try:
                    fields = dialog.config_fields
                    fields.format_wgt.set_value('WebM (VP9)')
                    fields.resolution_wgt.set_value('Custom')
                    fields.custom_width_wgt.set_value(320)
                    fields.custom_height_wgt.set_value(240)
                    return dialog.get_config()
                finally:
                    dialog.deleteLater()
            config = ui.run_on_main(resolve)
            assert (config['vcodec'], config['ext'], config['width'],
                    config['height']) == ('libvpx-vp9', '.webm', 320, 240), \
                config


# ---------- collections ----------
def _icon_button(ui, widget, tooltip):
    return ui.run_on_main(lambda: next(
        b for b in widget.findChildren(IconButton) if b.toolTip() == tooltip))


def _answer(ui, text):
    """Type ``text`` into the open name prompt and accept it."""
    ui.wait_for_modal(QInputDialog)
    ui.hotkey('ctrl', 'a')
    ui.type_text(text)
    ui.press('enter')
    time.sleep(0.3)


def test_collections(main, ui):
    with _studio(main, ui) as (studio, tmp):
        panel = studio.characters_panel
        base = os.path.join(tmp, 'characters')
        os.makedirs(base)
        old_base = panel.base_path
        dialogs = S.FileDialogs()
        try:
            ui.run_on_main(lambda: setattr(panel, 'base_path', base))
            ui.click_tab(studio.preview_tabs, 'Collections')
            ui.click_tab(studio.collections_tabs, 'Characters')
            ui.run_on_main(panel._reload)
            with S.patched(video_studio, 'QFileDialog', dialogs):
                _collections(ui, panel, base, tmp, dialogs)
        finally:
            ui.dismiss_modals()
            ui.run_on_main(lambda: setattr(panel, 'base_path', old_base))
            ui.run_on_main(panel._reload)


def test_collections_shared(main, ui):
    with _studio(main, ui) as (studio, tmp):
        with ui.feature(f'{F}/Collections'):
            def paths():
                return ui.run_on_main(lambda: (
                    studio.characters_panel.base_path,
                    studio.scenes_panel.base_path))
            before = paths()
            assert before == (os.path.join('collections', 'characters'),
                              os.path.join('collections', 'scenes')), before
            S.menu(ui, studio.menubar, 'File', 'New')
            ui.confirm(QMessageBox.Yes)
            assert paths() == before, "A new project changed the collections"


def _collections(ui, panel, base, tmp, dialogs):
    kid = os.path.join(base, 'Kid')

    with ui.feature(f'{F}/Collections/add item'):
        ui.click_widget(_icon_button(ui, panel, 'Add character'))
        _answer(ui, 'Alice')
        ui.wait_until(lambda: os.path.isdir(os.path.join(base, 'Alice')),
                      message="Add didn't make the item's folder")

    with ui.feature(f'{F}/Collections/rename item'):
        ui.click_tree_item_cell(panel.items_tree, 'Alice', 0)
        ui.press('f2')
        time.sleep(0.3)
        ui.hotkey('ctrl', 'a')
        ui.type_text('Kid')
        ui.press('enter')
        ui.wait_until(lambda: os.path.isdir(kid),
                      message="Renaming didn't rename the folder")

    with ui.feature(f'{F}/Collections/add file'):
        ui.click_tree_item_cell(panel.items_tree, 'Kid', 0)
        dialogs.answers = [S.make_image(tmp, 'portrait.png')]
        ui.click_widget(_icon_button(ui, panel, 'Add file'))
        _answer(ui, 'side')
        ui.wait_until(lambda: os.path.isfile(os.path.join(kid, 'side.png')),
                      message="The file wasn't copied as side.png")
        ui.wait_until(lambda: ui.tree_names(panel.files_tree) == ['side'],
                      message="The file isn't listed")

    with ui.feature(f'{F}/Collections/remove file'):
        ui.click_tree_item_cell(panel.files_tree, 'side', 0)
        ui.click_widget(_icon_button(ui, panel, 'Remove file'))
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: not os.path.exists(os.path.join(kid,
                                                              'side.png')),
                      message="Yes didn't remove the file")

    with ui.feature(f'{F}/Collections/delete item'):
        ui.click_tree_item_cell(panel.items_tree, 'Kid', 0)
        ui.click_widget(_icon_button(ui, panel, 'Delete character'))
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: not os.path.exists(kid),
                      message="Yes didn't delete the item")


# ---------- storyboard ----------
def test_storyboard(main, ui):
    with _studio(main, ui) as (studio, tmp), S.recent_files_kept():
        board = studio.storyboard_panel
        scenes = os.path.join(tmp, 'scenes')
        os.makedirs(os.path.join(scenes, 'Beach'))
        for name in ('a.png', 'b.png'):
            S.make_image(os.path.join(scenes, 'Beach'), name)
        old_root = board.scenes_root
        dialogs = S.FileDialogs()
        try:
            ui.run_on_main(lambda: setattr(board, 'scenes_root', scenes))
            ui.click_tab(studio.preview_tabs, 'Storyboard')
            with S.patched(video_studio, 'QFileDialog', dialogs):
                _storyboard(ui, studio, board, scenes, tmp, dialogs)
        finally:
            ui.dismiss_modals()
            ui.run_on_main(lambda: setattr(board, 'scenes_root', old_root))


def _storyboard(ui, studio, board, scenes, tmp, dialogs):
    def panels():
        return ui.run_on_main(board.get_panels)

    with ui.feature(f'{F}/Storyboard'):
        assert ui.run_on_main(lambda: (
            board.grid.isVisible(), board.grid.count())) == (True, 0), \
            "The storyboard doesn't show an empty grid"

    with ui.feature(f'{F}/Storyboard/add panel'):
        ui.click_widget(_icon_button(ui, board, 'Add panel'))
        ui.wait_until(lambda: board.grid.count() == 1,
                      message="Add didn't add a panel")
        assert panels() == [{'scene': '', 'image': '', 'description': ''}]

    with ui.feature(f'{F}/Storyboard/choose scene'):
        S.pick_combo(ui, board.scene_combo, 'Beach')
        ui.wait_until(lambda: panels()[0]['scene'] == 'Beach',
                      message="The scene wasn't set on the panel")

    with ui.feature(f'{F}/Storyboard/choose image'):
        S.pick_combo(ui, board.image_combo, 'b.png')
        ui.wait_until(lambda: panels()[0]['image'] == 'b.png',
                      message="The image wasn't set on the panel")

    with ui.feature(f'{F}/Storyboard/description'):
        ui.click_widget(board.description_edit)
        ui.type_text('Wide shot')
        ui.wait_until(lambda: panels()[0]['description'] == 'Wide shot',
                      message="The description wasn't saved on the panel")

    with ui.feature(f'{F}/Storyboard/duplicate panel'):
        ui.click_widget(_icon_button(ui, board, 'Duplicate panel'))
        ui.wait_until(lambda: board.grid.count() == 2,
                      message="Duplicate didn't add a panel")
        assert panels()[1] == panels()[0], "The copy differs"

    with ui.feature(f'{F}/Storyboard/delete panel'):
        ui.click_widget(_icon_button(ui, board, 'Delete panel'))
        ui.wait_until(lambda: board.grid.count() == 1,
                      message="Delete didn't remove the panel")

    with ui.feature(f'{F}/Storyboard/new scene from image'):
        ui.run_on_main(lambda: board.grid.setCurrentRow(0))
        dialogs.answers = [S.make_image(tmp, 'Shot.PNG')]
        ui.click_widget(board.btn_new_scene)
        _answer(ui, 'Harbour')
        ui.wait_until(lambda: os.path.isfile(
            os.path.join(scenes, 'Harbour', 'Shot.png')),
            message="The image wasn't copied into a new scene")
        ui.wait_until(lambda: panels()[0]['scene'] == 'Harbour',
                      message="The new scene wasn't picked for the panel")

    with ui.feature(f'{F}/Storyboard/saved with the project'):
        saved = panels()
        project = os.path.join(tmp, 'board.agpm')
        dialogs.answers = [project]
        S.menu(ui, studio.menubar, 'File', 'Save As')
        ui.wait_until(lambda: os.path.isfile(project))
        _reset(ui, studio)
        dialogs.answers = [project]
        S.menu(ui, studio.menubar, 'File', 'Open')
        ui.wait_until(lambda: panels() == saved,
                      message="Opening the project didn't restore its panels")


# ---------- agent ----------
def test_agent_visualisation(main, ui):
    with _studio(main, ui) as (studio, tmp):
        with ui.feature(f'{F}/agent_visualisation()'):
            cid = _add(ui, studio, S.make_video(tmp), start=0, track=0)
            _select(ui, studio, cid, at=0.5)
            lines = ui.run_on_main(studio.agent_visualisation).splitlines()
            expected = [
                'Video project: (unsaved)',
                'Resolution: 1920x1080 @ 30fps',
                f'  [clip:{cid}] video "clip.mp4" start=0 in=0 out=60'
                ' SELECTED',
            ]
            missing = [line for line in expected if line not in lines]
            assert not missing, f"Missing {missing} from:\n" + '\n'.join(lines)
