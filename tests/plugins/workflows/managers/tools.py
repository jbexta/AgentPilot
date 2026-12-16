import asyncio
import json
from types import SimpleNamespace

from gui import system
from utils import sql

TOOL_A = 'ZZ tool a'
TOOL_B = 'ZZ tool b'
FOLDER = 'ZZ_tools_folder'
SUBFOLDER = 'ZZ_tools_subfolder'
TOOL_CONFIG = {
    '_TYPE': 'text',
    'data': 'Tool says {{ msg }}',
    'params': [
        {'name': 'msg', 'type': 'String', 'req': True,
         'description': 'Message'},
        {'name': 'count', 'type': 'Int', 'req': False},
        {'name': '< Enter a parameter name >', 'type': 'String'},
    ],
}


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _tool(tools, tool_id):
    return next(t for t in tools if t['id'] == tool_id)


def test_tools(main, ui):
    manager = system.manager.tools
    max_context = sql.get_scalar("SELECT MAX(id) FROM contexts") or 0
    try:
        folder_id = sql.execute(
            "INSERT INTO folders (name, type) VALUES (?, 'tools')", (FOLDER,))
        subfolder_id = sql.execute(
            "INSERT INTO folders (name, type, parent_id) "
            "VALUES (?, 'tools', ?)", (SUBFOLDER, folder_id))
        for name, folder in ((TOOL_A, folder_id), (TOOL_B, subfolder_id)):
            sql.execute(
                "INSERT INTO tools (name, config, folder_id) VALUES (?, ?, ?)",
                (name, json.dumps(TOOL_CONFIG), folder))
        uuid_a, uuid_b = (sql.get_scalar(
            "SELECT uuid FROM tools WHERE name = ?", (n,))
            for n in (TOOL_A, TOOL_B))

        with ui.feature('Plugins/workflows/Managers/tools/load()'):
            ui.run_on_main(manager.load)
            assert manager[TOOL_A] == TOOL_CONFIG, manager.get(TOOL_A)
            assert manager.tool_id_names[uuid_a] == TOOL_A

        tools = ui.run_on_main(manager.get_method_tools)

        with ui.feature('Plugins/workflows/Managers/tools/get_method_tools()'):
            view_ui = _tool(tools, 'method:main.MainPages.view_ui')
            assert (view_ui['name'], view_ui['folder'], view_ui['is_root']) \
                == ('view_ui', 'Application/main', True), view_ui
            switch = _tool(tools,
                           'method:config_collection.ConfigCollection.switch_page')
            assert (switch['name'], switch['is_root']) == (
                'config_collection_switch_page', False), switch
            assert any(t['id'] == 'method:managers.blocks.list'
                       for t in tools), "Manager tools aren't included"
            assert not any(t['name'].startswith('base_manager')
                           for t in tools), "BaseManager tools listed"

        with ui.feature(
                'Plugins/workflows/Managers/tools/get_manager_tools()'):
            manager_tools = ui.run_on_main(manager.get_manager_tools)
            add = _tool(manager_tools, 'method:managers.blocks.add')
            assert (add['name'], add['is_root'], add['manager'],
                    add['folder']) == ('blocks_add', True, 'blocks',
                                       'Application/managers/blocks'), add
            names = {t['name'] for t in manager_tools}
            assert {'agents_list', 'skills_get'} <= names, sorted(names)
            assert not names & {'venvs_list', 'mcp_server_list',
                                'apis_list', 'models_add'}, sorted(names)

        with ui.feature('Plugins/workflows/Managers/tools/entry_name()'):
            assert manager.entry_name('folder:Application/main') == (
                'Application/main')
            assert manager.entry_name(f'folder:{folder_id}') == FOLDER
            assert ui.run_on_main(lambda: manager.entry_name(
                'method:managers.blocks.list')) == 'blocks_list'
            assert ui.run_on_main(
                lambda: manager.entry_name('method:zz.nope')) is None

        with ui.feature(
                'Plugins/workflows/Managers/tools/resolve_selection()'):
            uuids, methods = ui.run_on_main(lambda: manager.resolve_selection([
                'method:managers.blocks.list',
                'folder:Application/managers/blocks',
                f'folder:{folder_id}',
                uuid_a,
                'zz-raw-uuid',
            ]))
            assert uuids == [uuid_a, uuid_b, 'zz-raw-uuid'], uuids
            ids = [t['id'] for t in methods]
            assert len(ids) == len(set(ids)), f"Duplicate tools: {ids}"
            assert set(ids) == {t['id'] for t in tools
                                if t['folder'] == 'Application/managers/'
                                                  'blocks'}, ids
            uuids, _ = manager.resolve_selection([f'folder:{subfolder_id}'])
            assert uuids == [uuid_b], uuids

        with ui.feature(
                'Plugins/workflows/Managers/tools/method_tool_schema()'):
            schema = manager.method_tool_schema(
                _tool(tools, 'method:managers.blocks.add'))
            assert schema['required'] == ['name'], schema
            assert {k: v['type'] for k, v in schema['properties'].items()} \
                == {'name': 'string', 'config': 'string',
                    'folder_id': 'integer'}, schema
            assert schema['properties']['name']['description'] == (
                'Name of the new item')
            schema = manager.method_tool_schema(switch)
            assert schema['required'][0] == 'widget', schema
            assert schema['properties']['widget']['type'] == 'string'

        with ui.feature(
                'Plugins/workflows/Managers/tools/call_method_tool()'):
            result = json.loads(_await(ui, manager.call_method_tool(
                _tool(tools, 'method:managers.blocks.list'),
                {'search': 'ZZ_no_such_block'}, refs=[])))
            assert result == {'output': '[]', 'status': 'success'}, result
            stale = object()
            refs = [stale]
            result = json.loads(_await(ui, manager.call_method_tool(
                view_ui, {}, refs=refs)))
            assert result['status'] == 'success', result
            assert refs and stale not in refs, (
                "view_ui didn't renumber the widgets in the caller's refs")

        with ui.feature(
                'Plugins/workflows/Managers/tools/call_method_tool()/errors'):
            def call(tool, args, call_refs):
                return json.loads(_await(ui, manager.call_method_tool(
                    tool, args, refs=call_refs)))

            result = call(switch, {'widget': 'w999', 'page_name': 'x'}, refs)
            assert result['status'] == 'error' and 'Unknown widget' in (
                result['output']), result
            result = call(switch, {'widget': 'w1', 'page_name': 'x'},
                          [SimpleNamespace()])
            assert 'no longer in view' in result['output'], result
            other = next(i for i, w in enumerate(refs)
                         if not ui.run_on_main(
                             lambda: isinstance(w, switch['owner'])))
            result = call(switch, {'widget': f'w{other + 1}',
                                   'page_name': 'x'}, refs)
            assert 'has no tool' in result['output'], result
            result = call(_tool(tools, 'method:managers.blocks.get'),
                          {'id': -1}, [])
            assert result == {'output': 'No item with id -1',
                              'status': 'error'}, result

        with ui.feature(
                'Plugins/workflows/Managers/tools/get_param_schema()'):
            schema = manager.get_param_schema(uuid_a)
            assert [(f['key'], f['type'], f['default']) for f in schema] == [
                ('msg', str, ''), ('count', int, 0)], schema
            assert schema[0]['tooltip'] == 'Message'
            assert schema[1]['has_toggle'] and 'has_toggle' not in schema[0]

        with ui.feature(
                'Plugins/workflows/Managers/tools/compute_tool_async()'):
            result = json.loads(_await(ui, manager.compute_tool_async(
                uuid_a, params={'msg': 'hi'})))
            assert result == {'output': 'Tool says hi', 'status': 'success',
                              'tool_uuid': uuid_a}, result

        with ui.feature('Plugins/workflows/Managers/tools'):
            assert manager[TOOL_B] == TOOL_CONFIG, manager.get(TOOL_B)
            uuids, methods = ui.run_on_main(lambda: manager.resolve_selection(
                [uuid_b, 'method:managers.blocks.list']))
            assert uuids == [uuid_b], uuids
            assert [t['id'] for t in methods] == [
                'method:managers.blocks.list'], methods
            result = json.loads(_await(ui, manager.compute_tool_async(
                uuid_b, params={'msg': 'both'})))
            assert result['output'] == 'Tool says both', result
            result = json.loads(_await(ui, manager.call_method_tool(
                methods[0], {'search': TOOL_A}, refs=[])))
            assert result == {'output': '[]', 'status': 'success'}, result
    finally:
        sql.execute("DELETE FROM tools WHERE name IN (?, ?)", (TOOL_A, TOOL_B))
        sql.execute("DELETE FROM folders WHERE name IN (?, ?)",
                    (FOLDER, SUBFOLDER))
        ids = sql.get_results("SELECT id FROM contexts WHERE id > ?",
                              (max_context,), return_type='list')
        for cid in ids:
            sql.execute("DELETE FROM contexts_messages WHERE context_id = ?",
                        (cid,))
            sql.execute("DELETE FROM contexts WHERE id = ?", (cid,))
        ui.run_on_main(manager.load)
