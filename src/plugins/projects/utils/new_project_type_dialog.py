from gui.gui_utils.new_item_dialog import NewNamedItemDialog


class NewProjectTypeDialog(NewNamedItemDialog):
    """Asks for the name or a description of a new project type, to be
    created by an agent. On accept, `name` and `description` hold them."""

    def __init__(self, parent):
        super().__init__(
            parent, 'New Project Type', 'New Project Type',
            description_placeholder='Describe the project type',
            detail='Either name or description is required',
            name_required=False,
        )
