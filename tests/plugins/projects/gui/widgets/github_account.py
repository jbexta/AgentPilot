"""The GitHub account on the System page, with GitHub and the keyring
faked."""
from gui.tests import _load_mirror

gh = _load_mirror('plugins.projects.gui.gui_utils.github_sign_in')


def _account(main, ui):
    """The System page's GitHub account, once the page shows."""
    main_pages = main.main_pages
    settings = main_pages.pages['settings']
    if not ui.run_on_main(settings.isVisible):
        ui.click_widget(main_pages.settings_sidebar.page_buttons['settings'])
        ui.wait_until(settings.isVisible, message="The Settings page didn't open")
    page = ui.run_on_main(lambda: settings.pages['system'])
    if not ui.run_on_main(page.isVisible):
        ui.click_widget(ui.run_on_main(
            lambda: settings.settings_sidebar.page_buttons['system']))
        ui.wait_until(page.isVisible, message="The System page didn't open")
    return next(w for w in page.widgets if type(w).__name__ == 'GitHubAccount')


def _shows(ui, account, status, button):
    ui.wait_until(
        lambda: (account.status_lbl.text(), account.button.text()) == (status, button),
        message=f"The account doesn't show {status!r} with {button!r}")


def test_github_account(main, ui):
    account = _account(main, ui)
    with gh._fake_github() as state:
        try:
            with ui.feature('Plugins/projects/Version control/GitHub account'):
                ui.run_on_main(account.load)
                _shows(ui, account, 'Not signed in', 'Sign In')
                ui.click_widget(account.button)
                _shows(ui, account, 'Signed in as zz-user', 'Sign Out')
                assert state['signed_in'] == ['zz-token'], state['signed_in']
                ui.click_widget(account.button)
                _shows(ui, account, 'Not signed in', 'Sign In')
                assert state['token'] is None, "Sign Out didn't sign out"
        finally:
            ui.dismiss_modals()
            state['token'] = None
            ui.run_on_main(account.load)
