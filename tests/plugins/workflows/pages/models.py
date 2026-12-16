import json

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMessageBox

from gui.tests import _load_mirror
from utils import sql
from utils.helpers import convert_to_safe_case

h = _load_mirror('plugins.workflows.pages.__init__')
API = 'ZZ_api'
MODEL = 'ZZ_model'
TABS = ('Chat', 'Video', 'Image', 'Audio', 'Text', '3D')


def test_models(main, ui):
    page = h.open_page(main, ui, 'models')
    tabs = page.config_widget
    # a model with input parameters, of a kind that has a tab
    model_id, model_name, kind, api_id, api_name = sql.get_results(f"""
        SELECT m.id, m.name, m.kind, a.id, a.name
        FROM models m JOIN apis a ON a.id = m.api_id
        WHERE m.kind IN ({','.join('?' * len(TABS))})
            AND json_array_length(m.metadata, '$.input_schema') > 0
        ORDER BY a.id LIMIT 1""", tuple(t.upper() for t in TABS),
        return_type='tuple')
    tab = next(t for t in TABS if t.upper() == kind)
    models = tabs.pages[tab].pages['Models']
    try:
        _clean_up(ui, page)

        with ui.feature('Plugins/workflows/Pages/Models'):
            apis = sql.get_results("SELECT name FROM apis", return_type='list')
            assert set(apis) <= set(ui.tree_names(page.tree)), (
                "The tree doesn't list the providers")
            headers = ui.run_on_main(lambda: [
                page.tree.headerItem().text(i)
                for i in range(page.tree.columnCount())
                if not page.tree.isColumnHidden(i)])
            assert headers == ['Provider', 'Client Key', 'API Key'], (
                f"The provider columns are {headers}")
            assert ui.run_on_main(
                lambda: page.config_widget.mapToGlobal(QPoint()).y()
                > page.tree.mapToGlobal(QPoint()).y()), (
                "The provider's models aren't below the providers")

        with ui.feature('Plugins/workflows/Pages/Models/client key'):
            h.add_item(page, ui, API)
            ui.wait_until(lambda: page.get_selected_item_id() == _api_id(),
                          message="Add didn't add and select the API")
            row = ui.run_on_main(lambda: page.tree.indexOfTopLevelItem(
                page.tree.items_mapping[_api_id()]))
            ui.click_tree_item_cell(page.tree, row, 'client_key', double=True)
            ui.type_text('zz-client')
            ui.press('enter')
            ui.wait_until(lambda: (sql.get_scalar(
                "SELECT client_key FROM apis WHERE name = ?", (API,)) or '').startswith('keyring:provider_'), message="The client key didn't save")

        with ui.feature('Plugins/workflows/Pages/Models/kind tabs'):
            assert _tab_names(ui, tabs) == [], "An API without models has tabs"
            h.select(page, ui, api_name)
            kinds = sql.get_results(
                "SELECT DISTINCT kind FROM models WHERE api_id = ?", (api_id,),
                return_type='list')
            expected = [t for t in TABS if t.upper() in kinds]
            ui.wait_until(lambda: _tab_names(ui, tabs) == expected,
                          message=f"The tabs aren't {expected}")
            ui.click_tab(tabs.content, tab)
            ui.wait_until(models.isVisible, message="The Models tab isn't shown")

        with ui.feature('Plugins/workflows/Pages/Models/models list'):
            names = sql.get_results(
                "SELECT name FROM models WHERE api_id = ? AND kind = ?",
                (api_id, kind), return_type='list')
            assert sorted(ui.tree_names(models.tree)) == sorted(names), (
                f"The {tab} tab doesn't list the API's {kind} models")

        with ui.feature('Plugins/workflows/Pages/Models/model parameters'):
            h.select(models, ui, model_name)
            metadata = sql.get_scalar("SELECT metadata FROM models WHERE id = ?",
                                      (model_id,), load_json=True)
            keys = [convert_to_safe_case(p.get('key', p['text'].lower()))
                    for p in metadata['input_schema']]
            params = models.config_widget.model_params
            ui.wait_until(lambda: all(hasattr(params, f'{k}_wgt') for k in keys),
                          message="The model's parameter fields aren't shown")

        with ui.feature('Plugins/workflows/Pages/Models/add model'):
            h.add_item(models, ui, MODEL)
            ui.wait_until(lambda: _model() is not None,
                          message="Add didn't add the model")
            assert _model()[1:] == (api_id, kind), (
                "The model isn't of the selected API and kind")
            ui.wait_until(lambda: models.get_selected_item_id() == _model()[0],
                          message="The new model isn't selected")
            ui.wait_until(lambda: not params.schema,
                          message="A model without parameters shows some")

        header, generate = models.config_widget.widgets[0], \
            models.config_widget.widgets[2]
        with ui.feature('Plugins/workflows/Pages/Models/model name'):
            h.type_into(ui, header._model_name_wgt, 'zz-model-name')
            ui.wait_until(lambda: _model_config().get('_model_name')
                          == 'zz-model-name', timeout=5,
                          message="The model name didn't save")

        with ui.feature('Plugins/workflows/Pages/Models/current model'):
            provider = sql.get_scalar(
                "SELECT provider_plugin FROM models WHERE id = ?", (_model()[0],))
            assert ui.run_on_main(generate.get_current_model) == {
                'model_name': 'zz-model-name', 'kind': kind,
                'provider': provider, 'model_params': {},
            }, "Generate doesn't use the selected model"
            h.type_into(ui, header._model_name_wgt, '')
            ui.wait_until(lambda: generate.get_current_model() is None,
                          message="A model without a name is still used")

        with ui.feature('Plugins/workflows/Pages/Models/delete model'):
            ui.click_widget(models.tree_buttons.inner_widget.btn_delete)
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: _model() is None,
                          message="Delete didn't delete the model")
    finally:
        _clean_up(ui, page)


def test_models_sync(main, ui):
    page = h.open_page(main, ui, 'models')
    model_id, model_name, api_id = sql.get_results("""
        SELECT id, name, api_id FROM models
        WHERE json_array_length(metadata, '$.input_schema') > 0
        ORDER BY id LIMIT 1""", return_type='tuple')
    old_key = sql.get_scalar("SELECT api_key FROM apis WHERE id = ?", (api_id,))

    def restored():
        return sql.get_scalar(
            "SELECT id FROM models WHERE name = ? AND api_id = ?",
            (model_name, api_id))
    try:
        from gui import system
        reference = system.manager.apis.save_credential(api_id, 'api_key', 'zz-key')
        sql.execute("DELETE FROM models WHERE id = ?", (model_id,))

        with ui.feature('Plugins/workflows/Pages/Models/sync models/cancel'):
            ui.click_widget(page.tree_buttons.inner_widget.btn_sync_models)
            ui.confirm(QMessageBox.No)
            assert restored() is None, "Cancelling synced the models"

        with ui.feature('Plugins/workflows/Pages/Models/sync models/confirm'):
            h.clear_notifications(main, ui)
            ui.click_widget(page.tree_buttons.inner_widget.btn_sync_models)
            ui.confirm(QMessageBox.Yes)
            h.wait_notified(main, ui, 'Models synced successfully', timeout=60)
            assert restored(), "Syncing didn't restore the known model"
            assert sql.get_scalar("SELECT api_key FROM apis WHERE id = ?",
                                  (api_id,)) == reference, (
                "Syncing didn't keep the API key")
    finally:
        ui.dismiss_modals()
        sql.execute("UPDATE apis SET api_key = ? WHERE id = ?", (old_key, api_id))


def _tab_names(ui, tabs):
    return ui.run_on_main(lambda: [
        tabs.content.tabText(i) for i in range(tabs.content.count())])


def _api_id():
    return sql.get_scalar("SELECT id FROM apis WHERE name = ?", (API,))


def _model():
    """``(id, api_id, kind)`` of the test model."""
    return sql.get_results(
        "SELECT id, api_id, kind FROM models WHERE name = ?", (MODEL,),
        return_type='tuple')


def _model_config():
    return json.loads(sql.get_scalar(
        "SELECT config FROM models WHERE name = ?", (MODEL,)) or '{}')


def _clean_up(ui, page):
    ui.dismiss_modals()
    sql.execute("DELETE FROM models WHERE name = ?", (MODEL,))
    sql.execute("DELETE FROM apis WHERE name = ?", (API,))
    ui.run_on_main(page.load)
