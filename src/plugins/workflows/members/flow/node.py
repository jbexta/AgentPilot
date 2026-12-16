from typing import Any

from plugins.workflows.members import Member
from utils.helpers import set_module_type


@set_module_type(module_type='Members')
class Node(Member):
    default_avatar = ':/resources/icon-split.png'
    default_name = 'Node'
    workflow_insert_mode = 'single'
    OUTPUT = None

    @property
    def INPUTS(self):
        return {'MESSAGE': Any}
