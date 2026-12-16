import asyncio
import json
from types import SimpleNamespace

from jinja2 import TemplateSyntaxError

from gui import system
from plugins.workflows.managers import blocks as blocks_module
from utils import sql

HELLO_BLOCK = 'zz_hello_block'
DOC_BLOCK = 'zz_doc_block'
PARAM_BLOCK = 'zz_param_block'
OUTPUTS = {
    DOC_BLOCK: lambda params: '# Title\n## Sub\nbody',
    PARAM_BLOCK: lambda params: f'params={params}',
}


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _member(member_id, config, last_output):
    return SimpleNamespace(member_id=member_id, config=config,
                           last_output=last_output)


def test_blocks(main, ui):
    blocks = system.manager.blocks
    max_context = sql.get_scalar("SELECT MAX(id) FROM contexts") or 0
    try:
        with ui.feature('Plugins/workflows/Managers/blocks/add()'):
            block_id = ui.run_on_main(lambda: blocks.add('ZZ test block'))
            config = json.loads(sql.get_scalar(
                "SELECT config FROM blocks WHERE id = ?", (block_id,)))
            assert config == {'_TYPE': 'text', 'name': 'ZZ test block'}, (
                f"New block config: {config}")
            assert 'ZZ_test_block' in blocks, (
                f"Spaces weren't loaded as underscores: {list(blocks)}")

        with ui.feature(
                'Plugins/workflows/Managers/blocks/compute_block_async()'):
            ui.run_on_main(lambda: blocks.add(HELLO_BLOCK, config={
                '_TYPE': 'text', 'data': 'Hello {{ who }}'}))
            output = _await(ui, blocks.compute_block_async(
                'zz-hello block', params={'who': 'World'}))
            assert output == 'Hello World', f"Block output: {output!r}"

        with ui.feature('Plugins/workflows/Managers/blocks'):
            sql.execute("INSERT INTO blocks (name, config) VALUES (?, ?)",
                        ('ZZ-dash block', '{"_TYPE": "text", "data": "d"}'))
            ui.run_on_main(blocks.load)
            assert blocks['ZZ_dash_block'] == {'_TYPE': 'text', 'data': 'd'}, (
                blocks.get('ZZ_dash_block'))
            names = sql.get_results("SELECT name FROM blocks",
                                    return_type='list')
            assert set(blocks) == {n.replace('-', '_').replace(' ', '_')
                                   for n in names}, sorted(blocks)
    finally:
        sql.execute("DELETE FROM blocks WHERE name IN (?, ?, ?)",
                    ('ZZ test block', HELLO_BLOCK, 'ZZ-dash block'))
        _delete_contexts_after(max_context)
        ui.run_on_main(blocks.load)


def _delete_contexts_after(context_id):
    ids = sql.get_results("SELECT id FROM contexts WHERE id > ?",
                          (context_id,), return_type='list')
    for cid in ids:
        sql.execute("DELETE FROM contexts_messages WHERE context_id = ?",
                    (cid,))
        sql.execute("DELETE FROM contexts WHERE id = ?", (cid,))


def test_format_string(main, ui):
    blocks = system.manager.blocks
    variables = system.manager.variables
    calls = []
    shown = []
    old_display = blocks_module.display_message

    async def fake_compute(name, params=None):
        calls.append((name, params))
        return OUTPUTS[name](params)

    def render(content, **kwargs):
        return _await(ui, blocks.format_string(content, **kwargs))

    try:
        for name in (DOC_BLOCK, PARAM_BLOCK):
            ui.run_on_main(lambda: blocks.add(name, skip_load=True))
        ui.run_on_main(blocks.load)
        blocks.compute_block_async = fake_compute
        blocks_module.display_message = (
            lambda message, **kw: shown.append(message))

        with ui.feature(
                'Plugins/workflows/Managers/blocks/format_string()/variables'):
            ui.run_on_main(lambda: variables.__setitem__('zz_var', 'global'))
            assert render('A {{ zz_var }} B') == 'A global B'
            assert render('{{zz_extra}}', additional_blocks={
                'zz_extra': 'extra'}) == 'extra'

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'member outputs'):
            workflow = SimpleNamespace(params={}, members={
                '2': _member('2', {'name': 'Writer'}, 'draft'),
                '3': _member('3', {'name': 'Summ',
                                   'group.output_placeholder': 'Summary'},
                             'short'),
                '4': _member('4', {'_TYPE': 'workflow', 'options': {
                    'group.output_placeholder': 'Nested'}}, 'deep'),
                '5': _member('5', {'name': 'Idle'}, ''),
            })
            assert render(
                '{{ writer_2 }}|{{ summary }}|{{ nested }}|{{ idle_5 }}',
                ref_workflow=workflow) == 'draft|short|deep|{{ idle_5 }}'

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'workflow params'):
            workflow = SimpleNamespace(params={'zz_var': 'param'}, members={})
            assert render('{{ zz_var }}', ref_workflow=workflow) == 'param'

        with ui.feature(
                'Plugins/workflows/Managers/blocks/format_string()/blocks'):
            calls.clear()
            assert render(f'> {{{{ {DOC_BLOCK} }}}}') == (
                '> # Title\n## Sub\nbody')
            assert calls == [(DOC_BLOCK, None)], calls

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'block params'):
            calls.clear()
            assert render(f"{{{{ {PARAM_BLOCK}(topic='dogs') }}}}") == (
                "params={'topic': 'dogs'}")
            assert calls == [(PARAM_BLOCK, {'topic': 'dogs'})], calls

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'positional params'):
            calls.clear()
            render(f'{{{{ {PARAM_BLOCK}(zz_topic) }}}}',
                   additional_blocks={'zz_topic': 'cats'})
            assert calls == [(PARAM_BLOCK, {'zz_topic': 'cats'})], calls

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'block results cached'):
            calls.clear()
            render(f"{{{{ {DOC_BLOCK} }}}} {{{{ {DOC_BLOCK} }}}} "
                   f"{{{{ {PARAM_BLOCK}(a='1') }}}} "
                   f"{{{{ {PARAM_BLOCK}(a='1') }}}} "
                   f"{{{{ {PARAM_BLOCK}(a='2') }}}}")
            assert calls == [(DOC_BLOCK, None), (PARAM_BLOCK, {'a': '1'}),
                             (PARAM_BLOCK, {'a': '2'})], calls

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'header nesting'):
            assert render(f'### {{{{ {DOC_BLOCK} }}}}') == (
                '### Title\n#### Sub\nbody')
            assert render(f"# {{{{ {PARAM_BLOCK}(a='3') }}}}") == (
                "# params={'a': '3'}")

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'header nesting for values'):
            assert render('## {{ zz_doc }}', additional_blocks={
                'zz_doc': '# A\n## B\ntext'}) == '## A\n### B\ntext'

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'headerless content'):
            assert render('## {{ zz_var }}') == '## global'

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'unknown placeholders'):
            assert render('x {{ zz_nothing_here }} y') == (
                'x {{ zz_nothing_here }} y')

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'system object'):
            assert render('{{ system.__class__.__name__ }}') == (
                'SystemManager')

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()/'
                        'template errors'):
            assert render('{% if %}') == '{% if %}'
            assert len(shown) == 1, f"No warning shown: {shown}"
            try:
                render('{% if %}', raise_errors=True)
            except TemplateSyntaxError:
                pass
            else:
                raise AssertionError("raise_errors didn't raise")

        with ui.feature('Plugins/workflows/Managers/blocks/format_string()'):
            workflow = SimpleNamespace(
                params={'zz_param': 'P'},
                members={'2': _member('2', {'name': 'Writer'}, 'W')})
            assert render(
                f"{{{{ zz_var }}}}/{{{{ writer_2 }}}}/{{{{ zz_param }}}}/"
                f"{{{{ {PARAM_BLOCK}(a='9') }}}}",
                ref_workflow=workflow) == "global/W/P/params={'a': '9'}"
    finally:
        blocks_module.display_message = old_display
        vars(blocks).pop('compute_block_async', None)
        if 'zz_var' in variables:
            ui.run_on_main(lambda: (variables.pop('zz_var'),
                                    variables.save()))
        sql.execute("DELETE FROM blocks WHERE name IN (?, ?)",
                    (DOC_BLOCK, PARAM_BLOCK))
        ui.run_on_main(blocks.load)
