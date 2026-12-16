from gui.widgets.config_db_tree import ConfigDBTree


class Page_Secrets_Settings(ConfigDBTree):
    display_name = 'Secrets'
    icon_path = ':/resources/icon-eye-cross.png'
    page_type = 'settings'

    def __init__(self, parent):
        super().__init__(
            parent=parent,
            table_name='secrets',
            query="""
                SELECT
                    name,
                    id,
                    json_extract(config, '$.description'),
                    name,
                    kind
                FROM secrets
                ORDER BY kind, name""",
            schema=[
                {
                    'text': 'Name',
                    'key': 'name',
                    'type': str,
                    'width': 200,
                },
                {
                    'text': 'id',
                    'key': 'id',
                    'type': int,
                    'visible': False,
                },
                {
                    'text': 'Description',
                    'key': 'description',
                    'type': str,
                    'stretch': True,
                },
                {
                    'text': 'Value',
                    'key': 'value',
                    'type': 'secret',
                    'width': 250,
                },
            ],
            readonly=True,
            show_tree_buttons=False,
            items_pinnable=False,
            items_bakeable=False,
            group_by_kind=True,
        )
        self.manager.llm_crud = False
