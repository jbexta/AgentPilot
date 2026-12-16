"""The Slopify page: artists, generation, the track queue, playlists and
the player. Audio goes to a fake media player, workflows are Text blocks
returning canned JSON, and Genius and providers are faked."""
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from types import SimpleNamespace

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton

from gui import demo, system
from gui.tests import _load_mirror
from plugins.workflows.utils.workflows import (
    merge_config_into_workflow_config)
from utils import sql

chs = _load_mirror('plugins.companies_house.pages.company_search')
search = _load_mirror('plugins.open_food.pages.product_search')
_right_click, _open_menu = search._right_click, search._open_menu
TABLES = ('slopify_tracks', 'slopify_artists', 'slopify_pending',
          'slopify_artist_songs', 'slopify_playlists',
          'slopify_playlist_tracks')


def test_slopify_artists(main, ui):
    with slopify(main, ui) as s:
        page, artists = s.page, s.page.artist_collection
        buttons = artists.table_buttons.inner_widget
        song_gen = system.manager.blocks['song_gen']
        song_gen_name = song_gen.get('name')
        try:
            _artist_steps(main, ui, page, artists, buttons, song_gen)
        finally:
            song_gen['name'] = song_gen_name
        _insert_artist_steps(ui, artists, buttons)


def _artist_steps(main, ui, page, artists, buttons, song_gen):
    with ui.feature('Plugins/slopify/Artists/add'):
        ui.click_widget(buttons.btn_add)
        ui.wait_for_modal(QDialog)
        ui.type_text('ZZ Slop Added')
        ui.press('enter')
        ui.wait_until(lambda: 'ZZ Slop Added' in _names(artists.table),
                      message="The new artist isn't listed")
        config = _config(_artist_id('ZZ Slop Added'))
        assert config['Generation']['members'] == song_gen['members'], (
            "The artist didn't get the Song gen workflow")

    with ui.feature('Plugins/slopify/Artists/select'):
        legacy = merge_config_into_workflow_config(
            {'_TYPE': 'text', 'data': 'legacy'})
        _artist('ZZ Slop Legacy', config=legacy)
        _artist('ZZ Slop Select', info={'genre': 'Jazz'})
        _reopen(main, ui)
        info = page.artist_config.info_tab.widgets[0]
        _select_artist(ui, page, 'ZZ Slop Legacy')
        ui.wait_until(lambda: info.name_wgt.get_value() == 'ZZ Slop Legacy',
                      message="The legacy artist didn't load")
        generation = ui.run_on_main(
            page.artist_config.generation_tab.get_config)
        assert [m['config'].get('data') for m in generation['members']] == [
            'legacy'], "A legacy config didn't load as the workflow"

    with ui.feature('Plugins/slopify/Artist settings/Info'):
        _select_artist(ui, page, 'ZZ Slop Select')
        ui.wait_until(lambda: info.name_wgt.get_value() == 'ZZ Slop Select',
                      message="The artist didn't load")
        artist_id = _artist_id('ZZ Slop Select')
        chs.type_into(ui, info.name_wgt, 'ZZ Slop Renamed')
        ui.wait_until(lambda: 'ZZ Slop Renamed' in _names(artists.table),
                      message="Renaming didn't update the artist list")
        config = _config(artist_id)
        assert (config['Info'].get('name'), config['Info'].get('genre')) == (
            'ZZ Slop Renamed', 'Jazz'), config['Info']

    with ui.feature('Plugins/slopify/Artists/delete'):
        _select_artist(ui, page, 'ZZ Slop Added')
        ui.click_widget(buttons.btn_delete)
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: 'ZZ Slop Added' not in _names(artists.table),
                      message="Delete didn't remove the artist")
        assert _artist_id('ZZ Slop Added') is None

    with ui.feature('Plugins/slopify/Artists/priority'):
        _select_artist(ui, page, 'ZZ Slop Legacy')
        ui.click_widget(buttons.btn_priority)
        ui.wait_until(lambda: sql.get_scalar(
            "SELECT b_prior FROM slopify_artists WHERE name = ?",
            ('ZZ Slop Legacy',)) == 1,
                      message="Priority didn't set the artist's priority")


def _insert_artist_steps(ui, artists, buttons):
    with ui.feature('Plugins/slopify/Artists/insert artists'):
        _artist('ABBA')
        count = sql.get_scalar("SELECT COUNT(*) FROM slopify_artists")
        ui.click_widget(buttons.btn_insert_artists)
        ui.confirm(QMessageBox.Yes)
        ui.wait_until(lambda: 'Wu-Tang Clan' in _names(artists.table),
                      message="The artists weren't inserted")
        names = sql.get_results("SELECT name FROM slopify_artists",
                                return_type='list')
        assert names.count('ABBA') == 1, "An existing name was added again"
        assert len(names) > count + 100, len(names)


def test_slopify_songs(main, ui):
    with slopify(main, ui) as s:
        page = s.page
        songs = page.artist_config.songs_tab
        artist_id = _artist('ZZ Slop Singer')
        for name, lyrics in (('Zebra', 'zz'), ('Apple', 'Apple lyrics')):
            _song(artist_id, name, lyrics)
        _reopen(main, ui)
        _select_artist(ui, page, 'ZZ Slop Singer')
        ui.click_tab(page.artist_config.content, 'Songs')

        with ui.feature('Plugins/slopify/Artist settings/Songs'):
            ui.wait_until(lambda: _names(songs.table) == ['Apple', 'Zebra'],
                          message=f"Songs: {_names(songs.table)}")
            ui.click_coords(*ui.run_on_main(lambda: _cell_xy(songs.table, 0)))
            lyrics = songs.config_widget.lyrics_wgt
            ui.wait_until(lambda: lyrics.get_value() == 'Apple lyrics',
                          message="Selecting a song didn't show its lyrics")

        with genius(s) as fake:
            _sync_steps(ui, songs, artist_id, fake)


def _sync_steps(ui, songs, artist_id, fake):
    sync = ui.run_on_main(lambda: next(
        b for b in songs.findChildren(QPushButton)
        if b.text() == 'Sync from Genius'))

    with ui.feature('Plugins/slopify/Artist settings/Songs/sync from Genius'):
        os.environ['GENIUS_API_TOKEN'] = 'zz-token'
        fake.songs = [('Apple', 'New apple lyrics'), ('Mango', 'Mango')]
        ui.click_widget(sync)
        ui.wait_until(lambda: _names(songs.table) == [
            'Apple', 'Mango', 'Zebra'], message="Synced songs weren't listed")
        assert _songs(artist_id) == {'Apple': 'New apple lyrics',
                                     'Mango': 'Mango', 'Zebra': 'zz'}, (
            "Songs weren't updated and added without duplicates")


def test_slopify_generation(main, ui):
    with slopify(main, ui) as s, providers() as fake:
        page, queue = s.page, s.page.track_queue
        gen_id = _artist('ZZ Slop Gen', generation=_returns(
            f'{{"filepath": "{s.folder}/{{{{ artist }}}}.mp3"}}'))
        gen_path = _file(s.folder, 'ZZ Slop Gen.mp3')
        _reopen(main, ui)
        _set_int(ui, queue.cover_ratio_field, 0)
        _set_int(ui, queue.concurrent_field, 2)

        with ui.feature('Plugins/slopify/Track queue/generate'):
            chs.pick(ui, queue.artist_filter, 'ZZ Slop Gen')
            assert ui.run_on_main(page._pick_artist_id) == gen_id, (
                "The artist filter didn't pick the generating artist")
            _start(ui, queue)
            ui.wait_until(lambda: len(_tracks(gen_id)) == 3, timeout=15,
                          message="Generation didn't fill the slots")
            time.sleep(4.5)
            assert len(_tracks(gen_id)) == 3, (
                "Generated past Concurrent counting unplayed tracks")
            _stop(ui, page, queue)

        with ui.feature('Plugins/slopify/Track queue/generate/audio file'):
            assert _tracks(gen_id)[0][1] == gen_path, _tracks(gen_id)[0]
            assert s.player.sources == [gen_path], "It didn't auto-play once"

        _cover_steps(ui, page, queue, gen_id)
        _request_steps(main, ui, s, page, queue, fake)
        _pick_steps(main, ui, page, queue, gen_id)


def _cover_steps(ui, page, queue, gen_id):
    with ui.feature('Plugins/slopify/Track queue/generate/covers'):
        other = _artist('ZZ Slop Other')
        _song(other, 'Hello (Live)', 'excluded')
        _song(other, 'Cover Me', 'la la la')
        _song(gen_id, 'Own Song', 'mine')
        _set_int(ui, queue.cover_ratio_field, 100)
        count = len(_tracks(gen_id))
        _start(ui, queue)
        ui.wait_until(lambda: len(_tracks(gen_id)) > count, timeout=10,
                      message="No cover was generated")
        _stop(ui, page, queue)
        titles = {t[2] for t in _tracks(gen_id)[count:]}
        assert titles == {'ZZ Slop Gen - Cover Me - ZZ Slop Other'}, titles
        _set_int(ui, queue.cover_ratio_field, 0)


def _request_steps(main, ui, s, page, queue, fake):
    request = {'request_id': 'zz-1', 'provider': 'zz_fake',
               'model_name': 'zz-model'}
    req_id = _artist('ZZ Slop Req', generation=_returns(json.dumps(request)))
    _reopen(main, ui)
    _set_int(ui, queue.concurrent_field, 1)

    with ui.feature('Plugins/slopify/Track queue/generate/pending request'):
        chs.pick(ui, queue.artist_filter, 'ZZ Slop Req')
        _start(ui, queue)
        ui.wait_until(lambda: _pending(req_id) and _pending(req_id)[0][1],
                      timeout=10, message="No pending request was recorded")
        _stop(ui, page, queue)
        assert len(_pending(req_id)) == 1, "Generated past Concurrent"
        ui.wait_until(lambda: ('zz-model', 'zz-1') in fake.checked,
                      timeout=5, message="The request wasn't checked")
        assert _pending(req_id), "A generating request was dropped"
        fake.status = 'completed'
        ui.wait_until(lambda: _tracks(req_id) and not _pending(req_id),
                      timeout=10, message="The request wasn't downloaded")
        assert s.downloads[0] == 'https://audio.invalid/zz-1.mp3'

    with ui.feature('Plugins/slopify/Track queue/generate/stale requests'):
        _add_pending(req_id, None)
        ui.run_on_main(lambda: (page._poll_timer.stop(),
                                setattr(page, '_polling', False)))
        _reopen(main, ui)
        ui.wait_until(lambda: not _pending(req_id),
                      message="A request-less pending track was kept")


def _pick_steps(main, ui, page, queue, gen_id):
    with ui.feature('Plugins/slopify/Track queue/generate/pick artist'):
        prior_id = _artist('ZZ Slop Prior', prior=1)
        _artist('ZZ Slop Fresh')  # an artist with no tracks
        _reopen(main, ui)
        chs.pick(ui, queue.artist_filter, 'All artists')
        picked = {ui.run_on_main(page._pick_artist_id) for _ in range(60)}
        least = picked - {prior_id}
        assert prior_id in picked and len(least) == 1, picked
        assert not _tracks(least.pop()), "Not an artist with the fewest tracks"
        assert gen_id not in picked, "Picked the most used artist"
        _set_int(ui, queue.priority_ratio_field, 100)
        picked = {ui.run_on_main(page._pick_artist_id) for _ in range(20)}
        assert picked == {prior_id}, picked


def test_slopify_manual_run(main, ui):
    with slopify(main, ui) as s:
        page = s.page
        path = _file(s.folder, 'ZZ Slop Manual.mp3')
        top = sql.get_scalar("SELECT COALESCE(MAX(id), 0) FROM slopify_tracks")
        _artist('ZZ Slop Manual', generation=_returns(
            f'{{"filepath": "{s.folder}/{{{{ name }}}}.mp3"}}'))
        _reopen(main, ui)
        _select_artist(ui, page, 'ZZ Slop Manual')
        ui.click_tab(page.artist_config.content, 'Generation')
        tab = page.artist_config.generation_tab
        workflow = tab.chattable_workflow

        with ui.feature(
                'Plugins/slopify/Artist settings/Generation/manual run'):
            ui.click_widget(workflow.input_widget.send_button)
            ui.wait_until(lambda: sql.get_scalar(
                "SELECT COUNT(*) FROM slopify_tracks WHERE id > ?", (top,)),
                timeout=15, message="Running by hand added no track")
            track = sql.get_results(
                "SELECT filepath, title FROM slopify_tracks "
                "ORDER BY id DESC LIMIT 1")[0]
            assert track == (path, 'Untitled'), track

        with ui.feature(
                'Plugins/slopify/Artist settings/Generation/default workflow'):
            artist_id = _artist_id('ZZ Slop Manual')
            use = tab.header.use_default_workflow_wgt
            ui.click_widget(use)
            ui.wait_until(lambda: not workflow.workflow_settings.isEnabled(),
                          message="Use didn't grey out the editor")
            ui.wait_until(lambda: _config(artist_id)['Generation'].get(
                'use_default_workflow') is True, message="Use wasn't saved")
            ui.click_widget(use)
            ui.wait_until(workflow.workflow_settings.isEnabled,
                          message="Unticking didn't enable the editor")


def test_slopify_queue(main, ui):
    with slopify(main, ui) as s:
        page, queue = s.page, s.page.track_queue
        a = _artist('ZZ Slop A')
        b = _artist('ZZ Slop B')
        one, _ = _track(s, 'Song One', a, 61000)
        _track(s, 'Song Two', b)
        three, three_path = _track(s, 'Song Three', a, 5000)
        _add_pending(a, {'note': 'waiting'})
        _reopen(main, ui)

        with ui.feature('Plugins/slopify/Track queue'):
            assert _queue(ui, page) == [
                ('Song One', 'ZZ Slop A', '1:01'),
                ('Song Two', 'ZZ Slop B', '0:00'),
                ('Song Three', 'ZZ Slop A', '0:05'),
                ('Generating...', 'ZZ Slop A', '')], _queue(ui, page)

        with ui.feature('Plugins/slopify/Track queue/play'):
            _double_click_track(ui, page, 'Song Two')
            ui.wait_until(lambda: s.player.sources[-1:] == [os.path.join(
                s.folder, 'Song Two.mp3')], message="Song Two didn't play")

        with ui.feature('Plugins/slopify/Track queue/artist filter'):
            chs.pick(ui, queue.artist_filter, 'ZZ Slop A')
            ui.wait_until(lambda: [r[0].replace('    ▶', '')
                                   for r in _queue(ui, page)] == [
                'Song One', 'Song Three', 'Generating...'],
                message=f"Filtered: {_queue(ui, page)}")
            chs.pick(ui, queue.artist_filter, 'All artists')
            ui.wait_until(lambda: len(_queue(ui, page)) == 4,
                          message="All artists didn't show every track")

        _context_menu_steps(ui, s, page, one, three_path)


def _context_menu_steps(ui, s, page, one, three_path):
    def menu(title, *actions):
        _right_click(ui, *ui.run_on_main(lambda: _cell_xy(
            page.track_queue.table, _row(page.track_queue.table, title))))
        for action in actions:
            ui.choose_menu_action(action)
            if action == 'Add to Playlist':
                ui.wait_until(lambda: _open_menu() is not None
                              and _open_menu().title() == action,
                              message="The playlist submenu didn't open")

    with ui.feature('Plugins/slopify/Track queue/context menu/add to playlist'):
        playlist = _playlist('ZZ Slop List')
        menu('Song One', 'Add to Playlist', 'ZZ Slop List')
        menu('Song Three', 'Add to Playlist', 'ZZ Slop List')
        ui.wait_until(lambda: _playlist_tracks(playlist) == [one, _track_id(
            'Song Three')], message="Tracks weren't added in order")

    with ui.feature('Plugins/slopify/Track queue/context menu/delete'):
        _double_click_track(ui, page, 'Song Three')
        ui.wait_until(lambda: page.current_track_index == 2,
                      message="Song Three didn't play")
        menu('Song One', 'Delete')
        ui.wait_until(lambda: _track_id('Song One') is None,
                      message="Delete didn't delete the track")
        assert ui.run_on_main(lambda: page.current_track_index) == 1, (
            "The playing track's position wasn't kept")
        menu('Song Three', 'Delete')
        ui.wait_until(lambda: _track_id('Song Three') is None,
                      message="Delete didn't delete the playing track")
        assert s.player.state == QMediaPlayer.StoppedState
        assert os.path.exists(three_path), "Delete removed the file"


def test_slopify_playlists(main, ui):
    with slopify(main, ui) as s:
        page = s.page
        sidebar = page.playlist_sidebar
        artist = _artist('ZZ Slop P')
        first, _ = _track(s, 'P One', artist, 1000)
        second, _ = _track(s, 'P Two', artist, 2000)
        _reopen(main, ui)

        with ui.feature('Plugins/slopify/Playlists/new playlist'):
            ui.click_widget(sidebar.btn_add)
            ui.wait_for_modal(QDialog)
            ui.type_text('ZZ Slop Mix')
            ui.press('enter')
            ui.wait_until(lambda: _playlist_names(ui, sidebar)[-1]
                          == 'ZZ Slop Mix', message="No new playlist")
            playlist = sql.get_scalar(
                "SELECT id FROM slopify_playlists WHERE name = 'ZZ Slop Mix'")

        tracks = page.playlist_track_list
        with ui.feature('Plugins/slopify/Playlists/open playlist'):
            for position, track in ((0, second), (1, first)):
                sql.execute(
                    "INSERT INTO slopify_playlist_tracks "
                    "(playlist_id, track_id, position) VALUES (?, ?, ?)",
                    (playlist, track, position))
            ui.click_coords(*ui.run_on_main(
                lambda: _playlist_xy(sidebar, 'ZZ Slop Mix')))
            ui.wait_until(lambda: page.content_stack.currentWidget()
                          is tracks, message="The playlist didn't open")
            assert _rows(ui, tracks.table) == [
                ('P Two', 'ZZ Slop P', '0:02'), ('P One', 'ZZ Slop P', '0:01')]

        with ui.feature('Plugins/slopify/Playlists/remove track'):
            ui.click_coords(*ui.run_on_main(lambda: _cell_xy(tracks.table, 0)))
            ui.click_widget(tracks.table_buttons.inner_widget.btn_delete)
            ui.wait_until(lambda: [r[0] for r in _rows(ui, tracks.table)]
                          == ['P One'], message="The track wasn't removed")
            assert _playlist_tracks(playlist) == [first]
            assert _track_id('P Two') == second, "The track was deleted"

        with ui.feature('Plugins/slopify/Playlists/delete playlist'):
            _right_click(ui, *ui.run_on_main(
                lambda: _playlist_xy(sidebar, 'ZZ Slop Mix')))
            ui.choose_menu_action('Delete Playlist')
            ui.wait_until(lambda: 'ZZ Slop Mix'
                          not in _playlist_names(ui, sidebar),
                          message="The playlist wasn't deleted")
            assert _playlist_tracks(playlist) == []


def test_slopify_player(main, ui):
    with slopify(main, ui) as s:
        page, controls, player = s.page, s.page.player_controls, s.player
        artist = _artist('ZZ Slop Player')
        paths = [_track(s, f'Tune {n}', artist, d)[1]
                 for n, d in ((1, 1000), (2, 0), (3, 3000))]
        _reopen(main, ui)

        def index():
            return ui.run_on_main(lambda: page.current_track_index)

        with ui.feature('Plugins/slopify/Player/play and pause'):
            ui.click_widget(controls.btn_play)
            ui.wait_until(lambda: player.sources == [paths[0]],
                          message="Play didn't play the first track")
            ui.click_widget(controls.btn_play)
            ui.wait_until(lambda: player.state == QMediaPlayer.PausedState,
                          message="Play didn't pause")
            ui.click_widget(controls.btn_play)
            ui.wait_until(lambda: player.state == QMediaPlayer.PlayingState,
                          message="Play didn't resume")
            assert player.sources == [paths[0]], "Resuming restarted"

        with ui.feature('Plugins/slopify/Player/previous and next'):
            for _ in range(3):
                ui.click_widget(controls.btn_next)
            time.sleep(0.3)
            assert index() == 2, "Next didn't stop at the last track"
            ui.click_widget(controls.btn_prev)
            ui.wait_until(lambda: page.current_track_index == 1,
                          message="Previous didn't go back")
            assert player.sources[-1] == paths[1]

        with ui.feature('Plugins/slopify/Player/now playing'):
            _select_artist(ui, page, 'ZZ Slop Player')
            info = page.artist_config.info_tab.widgets[0]
            ui.wait_until(lambda: info.name_wgt.get_value()
                          == 'ZZ Slop Player',
                          message="The artist didn't load")
            chs.type_into(ui, info.name_wgt, 'ZZ Slop Star')
            ui.wait_until(lambda: controls.now_playing_artist.text()
                          == 'ZZ Slop Star',
                          message="Editing the artist didn't update it")

        with ui.feature('Plugins/slopify/Player/duration'):
            ui.run_on_main(lambda: player.durationChanged.emit(65000))
            ui.wait_until(lambda: _queue(ui, page)[1][2] == '1:05',
                          message="The played track's duration wasn't shown")
            assert sql.get_scalar(
                "SELECT duration_ms FROM slopify_tracks WHERE title = ?",
                ('Tune 2',)) == 65000

        with ui.feature('Plugins/slopify/Player/progress'):
            slider = controls.progress_slider
            ui.run_on_main(lambda: player.durationChanged.emit(120000))
            player.positions.clear()
            ui.click_coords(*ui.run_on_main(lambda: _slider_xy(slider, 0.25)))
            ui.wait_until(lambda: player.positions,
                          message="Clicking the progress bar didn't seek")
            assert abs(player.positions[0] - 30000) < 12000, player.positions

        with ui.feature('Plugins/slopify/Player/auto advance'):
            ui.run_on_main(lambda: player.mediaStatusChanged.emit(
                QMediaPlayer.EndOfMedia))
            ui.wait_until(lambda: page.current_track_index == 2,
                          message="The next track didn't play")

        with ui.feature('Plugins/slopify/Player/volume'):
            output = player.output
            ui.click_coords(*ui.run_on_main(
                lambda: _slider_xy(controls.volume_slider, 0.25)))
            ui.wait_until(lambda: abs(output.volume() - 0.25) < 0.08,
                          message=f"Volume is {output.volume()}")
            ui.click_widget(controls.btn_volume)
            ui.wait_until(output.isMuted, message="The speaker didn't mute")
            ui.click_widget(controls.btn_volume)
            ui.wait_until(lambda: not output.isMuted(),
                          message="The speaker didn't unmute")


@contextmanager
def slopify(main, ui):
    """The Slopify page with a fake media player, recorded messages and
    downloads into a temp folder. Rows added to its tables are deleted
    afterwards."""
    page = _open_slopify(main, ui)
    mod = sys.modules[type(page).__module__]
    folder = tempfile.mkdtemp(prefix='ap_slopify_')
    tops = {t: sql.get_scalar(f"SELECT COALESCE(MAX(id), 0) FROM {t}")
            for t in TABLES}
    top_context = sql.get_scalar("SELECT COALESCE(MAX(id), 0) FROM contexts")
    s = SimpleNamespace(page=page, mod=mod, folder=folder, messages=[],
                        downloads=[])

    async def download(url, base_dir, filename_without_ext):
        s.downloads.append(url)
        return _file(base_dir, f'{filename_without_ext}.mp3')

    patched = {'display_message': lambda message, **_: s.messages.append(
                   message),
               'get_application_path': lambda: folder,
               'download_url_to_file': download}
    real = {name: getattr(mod, name) for name in patched}
    for name, value in patched.items():
        setattr(mod, name, value)
    s.player, real_player = ui.run_on_main(lambda: _install_player(page))
    try:
        yield s
    finally:
        ui.run_on_main(lambda: page.is_generating
                       and page.on_start_stop_clicked())
        ui.wait_until(lambda: not page._gen_running, timeout=15,
                      message="A generation didn't finish")
        ui.run_on_main(lambda: _restore(page, real_player))
        for name, value in real.items():
            setattr(mod, name, value)
        for table, top in tops.items():
            sql.execute(f"DELETE FROM {table} WHERE id > ?", (top,))
        contexts = ("SELECT id FROM contexts WHERE id > ? "
                    "AND kind = 'SLOPIFY'")
        sql.execute(f"DELETE FROM contexts_messages WHERE context_id IN "
                    f"({contexts})", (top_context,))
        sql.execute(f"DELETE FROM contexts WHERE id IN ({contexts})",
                    (top_context,))
        ui.run_on_main(page.load)
        shutil.rmtree(folder, ignore_errors=True)


class _FakePlayer(QObject):
    """Stands in for the page's QMediaPlayer, recording what it's told."""
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    mediaStatusChanged = Signal(object)

    def __init__(self):
        super().__init__()
        self.output = QAudioOutput(self)
        self.state = QMediaPlayer.StoppedState
        self.sources, self.positions = [], []

    def audioOutput(self):
        return self.output

    def playbackState(self):
        return self.state

    def setSource(self, url):
        self.sources.append(url.toLocalFile())

    def play(self):
        self.state = QMediaPlayer.PlayingState

    def pause(self):
        self.state = QMediaPlayer.PausedState

    def stop(self):
        self.state = QMediaPlayer.StoppedState

    def setPosition(self, ms):
        self.positions.append(ms)


def _install_player(page):
    real = page.__dict__.pop('media_player', None)
    if real is not None:
        real.stop()
    fake = _FakePlayer()
    fake.positionChanged.connect(page.player_controls.on_position_changed)
    fake.durationChanged.connect(page.player_controls.on_duration_changed)
    fake.durationChanged.connect(page._update_track_duration)
    fake.mediaStatusChanged.connect(page._on_media_status_changed)
    page.__dict__['media_player'] = fake
    return fake, real


def _restore(page, real_player):
    page.stop_playback()
    queue = page.track_queue
    for field, value in ((queue.concurrent_field, 3),
                         (queue.cover_ratio_field, 95),
                         (queue.priority_ratio_field, 95),
                         (queue.include_unplayed_field, True)):
        field.set_value(value)
    page.player_controls.volume_slider.setValue(50)
    page.audio_output.setMuted(False)
    queue.artist_filter.setCurrentIndex(0)
    page.__dict__.pop('media_player')
    if real_player is not None:
        page.__dict__['media_player'] = real_player


@contextmanager
def genius(s):
    """Answer the page's lyricsgenius searches with ``songs``."""
    fake = SimpleNamespace(songs=[])

    class Genius:
        def __init__(self, token, **_):
            self.verbose = True

        def search_artist(self, name, **_):
            return SimpleNamespace(songs=[
                SimpleNamespace(title=title, lyrics=lyrics)
                for title, lyrics in fake.songs])

    real, token = s.mod.lyricsgenius, os.environ.get('GENIUS_API_TOKEN')
    s.mod.lyricsgenius = SimpleNamespace(Genius=Genius)
    try:
        yield fake
    finally:
        s.mod.lyricsgenius = real
        os.environ.pop('GENIUS_API_TOKEN', None)
        if token is not None:
            os.environ['GENIUS_API_TOKEN'] = token


@contextmanager
def providers():
    """A 'zz_fake' audio provider whose requests have ``status``."""
    fake = SimpleNamespace(status='pending', checked=[])

    class Provider:
        async def get_request_status(self, model_name, request_id):
            fake.checked.append((model_name, request_id))
            return {'status': fake.status}

        async def get_request_result(self, model_name, request_id):
            return [f'https://audio.invalid/{request_id}.mp3']

    manager = system.manager.providers
    manager['zz_fake'] = Provider()
    try:
        yield fake
    finally:
        manager.pop('zz_fake', None)


def _returns(text):
    """A generation workflow of a Text block giving ``text``."""
    return merge_config_into_workflow_config({'_TYPE': 'text', 'data': text})


def _file(folder, name):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, 'wb') as f:
        f.write(b'not really audio')
    return path


def _artist(name, prior=0, generation=None, info=None, config=None):
    config = config or {'Info': info or {}, 'Generation': generation or {}}
    sql.execute("INSERT INTO slopify_artists (name, config, b_prior) "
                "VALUES (?, ?, ?)", (name, json.dumps(config), prior))
    return sql.get_scalar("SELECT MAX(id) FROM slopify_artists")


def _track(s, title, artist_id, duration_ms=0):
    path = _file(s.folder, f'{title}.mp3')
    sql.execute("INSERT INTO slopify_tracks (filepath, title, duration_ms, "
                "artist_id) VALUES (?, ?, ?, ?)",
                (path, title, duration_ms, artist_id))
    return sql.get_scalar("SELECT MAX(id) FROM slopify_tracks"), path


def _song(artist_id, name, lyrics):
    sql.execute("INSERT INTO slopify_artist_songs (artist_id, name, config) "
                "VALUES (?, ?, ?)",
                (artist_id, name, json.dumps({'lyrics': lyrics})))


def _songs(artist_id):
    return {name: json.loads(config)['lyrics'] for name, config in
            sql.get_results("SELECT name, config FROM slopify_artist_songs "
                            "WHERE artist_id = ?", (artist_id,))}


def _playlist(name):
    sql.execute("INSERT INTO slopify_playlists (name) VALUES (?)", (name,))
    return sql.get_scalar("SELECT MAX(id) FROM slopify_playlists")


def _playlist_tracks(playlist_id):
    return sql.get_results(
        "SELECT track_id FROM slopify_playlist_tracks WHERE playlist_id = ? "
        "ORDER BY position", (playlist_id,), return_type='list')


def _add_pending(artist_id, request):
    sql.execute("INSERT INTO slopify_pending (artist_id, request_data, "
                "title) VALUES (?, ?, 'Generating...')",
                (artist_id, json.dumps(request) if request else ''))


def _pending(artist_id):
    return sql.get_results("SELECT id, request_data FROM slopify_pending "
                           "WHERE artist_id = ?", (artist_id,))


def _tracks(artist_id):
    return sql.get_results("SELECT id, filepath, title FROM slopify_tracks "
                           "WHERE artist_id = ? ORDER BY id", (artist_id,))


def _track_id(title):
    return sql.get_scalar("SELECT id FROM slopify_tracks WHERE title = ?",
                          (title,))


def _artist_id(name):
    return sql.get_scalar("SELECT id FROM slopify_artists WHERE name = ?",
                          (name,))


def _config(artist_id):
    return json.loads(sql.get_scalar(
        "SELECT config FROM slopify_artists WHERE id = ?", (artist_id,)))


def _open_slopify(main, ui):
    return chs.open_page(main, ui, 'slopify')


def _reopen(main, ui):
    """Leave the page and come back, which loads it again."""
    chs.open_page(main, ui, 'settings' if 'slopify' in main.main_pages.pages
                  else 'system')
    return _open_slopify(main, ui)


def _start(ui, queue):
    ui.click_widget(queue.btn_start)
    ui.wait_until(lambda: queue.btn_start.text() == 'Stop',
                  message="Start didn't start generating")


def _stop(ui, page, queue):
    ui.click_widget(queue.btn_start)
    ui.wait_until(lambda: queue.btn_start.text() == 'Start'
                  and not page._gen_running, timeout=10,
                  message="Stop didn't stop generating")


def _set_int(ui, field, value):
    chs.type_into(ui, field, str(value))
    ui.wait_until(lambda: field.get_value() == value,
                  message=f"Couldn't set {value}")


def _select_artist(ui, page, name):
    table = page.artist_collection.table
    ui.click_coords(*ui.run_on_main(lambda: _cell_xy(table, _row(table,
                                                                 name))))
    artist_id = _artist_id(name)
    ui.wait_until(lambda: page.artist_collection.get_selected_item_id()
                  == artist_id, message=f"Couldn't select {name}")


def _double_click_track(ui, page, title):
    table = page.track_queue.table
    ui.click_coords(*ui.run_on_main(lambda: _cell_xy(table, _row(table,
                                                                 title))),
                    double=True)


def _row(view, text, column=1):
    model = view.model()
    return next(r for r in range(model.rowCount())
                if str(model.index(r, column).data()).replace(
                    '    ▶', '') == text)


def _cell_xy(view, row, column=1):
    index = view.model().index(row, column)
    view.scrollTo(index)
    point = view.viewport().mapToGlobal(view.visualRect(index).center())
    return point.x(), point.y()


def _names(view, column=1):
    return demo._run_on_main(lambda: [
        view.model().index(r, column).data()
        for r in range(view.model().rowCount())])


def _rows(ui, view):
    return ui.run_on_main(lambda: [
        tuple(view.model().index(r, c).data() for c in (1, 2, 3))
        for r in range(view.model().rowCount())])


def _queue(ui, page):
    return _rows(ui, page.track_queue.table)


def _playlist_names(ui, sidebar):
    lw = sidebar.list_widget
    return ui.run_on_main(lambda: [lw.item(i).text()
                                   for i in range(lw.count())])


def _playlist_xy(sidebar, name):
    lw = sidebar.list_widget
    item = next(lw.item(i) for i in range(lw.count())
                if lw.item(i).text() == name)
    point = lw.viewport().mapToGlobal(lw.visualItemRect(item).center())
    return point.x(), point.y()


def _slider_xy(slider, fraction):
    point = slider.mapToGlobal(QPoint(int(slider.width() * fraction),
                                      slider.height() // 2))
    return point.x(), point.y()
