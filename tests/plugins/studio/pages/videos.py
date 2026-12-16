import json
import os
import shutil
import tempfile

from gui import system
from gui.gui_utils.helpers import Attention
from gui.tests import _load_mirror
from plugins.studio.pages.videos import Page_Videos
from plugins.studio.studios.video_studio import VideoStudio

S = _load_mirror('plugins.studio.__init__')
F = 'Plugins/studio/Videos page'


def _container(main, page):
    """The pages collection holding the Videos page (pinned or settings)."""
    pages = main.main_pages
    return pages if pages.pages.get('videos') is page \
        else pages.pages['settings']


def _leave(main, ui, page):
    """Show another page of the Videos page's collection."""
    container = _container(main, page)
    other = next(name for name in container.settings_sidebar.page_buttons
                 if name != 'videos' and container.pages.get(name)
                 is not None)
    ui.click_widget(container.settings_sidebar.page_buttons[other])
    ui.wait_until(lambda: not page.isVisible(),
                  message="Leaving the Videos page didn't hide it")


def test_videos_page(main, ui):
    page = S.videos_page(main, ui)

    with ui.feature(F):
        assert isinstance(page, Page_Videos) and \
            isinstance(page, VideoStudio)
        assert Page_Videos.page_type == 'any', \
            "The Videos page can't be pinned"
        assert ui.run_on_main(lambda: page.full_screen) is False, \
            "The page shows the studio as a preview, not an editor"

    with ui.feature(f'{F}/opens the editor'):
        assert ui.run_on_main(lambda: (
            page.menubar.isVisible(), page.timeline_toolbar.isVisible(),
            page.timeline.isVisible(), page.track_control_panel.isVisible(),
        )) == (True, True, True, True), "The editor isn't all shown"
        tabs = ui.run_on_main(lambda: [
            page.preview_tabs.tabText(i)
            for i in range(page.preview_tabs.count())])
        assert tabs == ['Preview', 'Collections', 'Script', 'Storyboard'], \
            f"The tabs are {tabs}"


def test_restores_last_project(main, ui):
    page = S.videos_page(main, ui)
    tmp = tempfile.mkdtemp(prefix='ap_videos_page_')
    project = os.path.join(tmp, 'last.agpm')
    image = S.make_image(tmp)
    with open(project, 'w', encoding='utf-8') as f:
        json.dump({'project_width': 320, 'project_height': 240, 'clips': {
            '1': {'member_config': {'_TYPE': 'image', 'name': 'image.png',
                                    'browse.path': image},
                  'start_frame': 0, 'in_frame': 0, 'out_frame': 30}}}, f)
    try:
        with S.recent_files_kept(), ui.feature(
                f'{F}/restores the last project'):
            S.set_recent_files([project])
            _leave(main, ui, page)
            ui.run_on_main(
                lambda: setattr(page, 'recent_file_restored', False))
            S.videos_page(main, ui)
            ui.wait_until(lambda: page.current_file_path == project,
                          message="The page didn't open the recent project")
            assert ui.run_on_main(lambda: (
                page.project_width, list(page.timeline.clips))) \
                == (320, ['1']), "The project's settings and clips"

            other = os.path.join(tmp, 'other.agpm')
            with open(project, encoding='utf-8') as f, \
                    open(other, 'w', encoding='utf-8') as g:
                g.write(f.read())
            S.set_recent_files([other])
            _leave(main, ui, page)
            S.videos_page(main, ui)
            assert ui.run_on_main(lambda: page.current_file_path) \
                == project, "The page reopened a project a second time"
    finally:
        def reset():
            page.clear_project()
            page.load_config({})
            page.load()
        ui.run_on_main(reset)
        shutil.rmtree(tmp, ignore_errors=True)


def test_generation_badge(main, ui):
    page = S.videos_page(main, ui)
    gens = system.manager.gens
    key = ('zz_test_project', 'zz_clip')
    button = _container(main, page).settings_sidebar.page_buttons['videos']
    try:
        with ui.feature(f'{F}/generation badge'):
            _leave(main, ui, page)
            assert ui.run_on_main(lambda: button.notification_dot) \
                == Attention.NONE

            def finish_generation():
                gens.unread[key] = Attention.DONE
                gens.signals.changed.emit()
            ui.run_on_main(finish_generation)
            ui.wait_until(lambda: button.notification_dot == Attention.DONE,
                          message="An unseen result didn't badge the page")

            def see_result():
                gens.unread.pop(key, None)
                gens.signals.changed.emit()
            ui.run_on_main(see_result)
            ui.wait_until(lambda: button.notification_dot == Attention.NONE,
                          message="The badge stayed after the result was "
                                  "seen")
    finally:
        def clean():
            if key in gens.unread:
                gens.unread.pop(key)
                gens.signals.changed.emit()
        ui.run_on_main(clean)
