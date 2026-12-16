import re

import celpy
import celpy.celtypes

from plugins.workflows.members import Member
from utils.helpers import convert_to_safe_case, set_module_type, try_parse_json


def evaluate_condition(expression, context):
    """The CEL *expression* evaluated against *context*, False on any error."""
    try:
        env = celpy.Environment()
        prog = env.program(env.compile(expression), functions={'count': _count})
        return bool(prog.evaluate({k: celpy.json_to_cel(v) for k, v in context.items()}))
    except Exception:
        return False


def build_condition_context(workflow):
    """The CEL context of *workflow*: each member's output by placeholder,
    plus ``members`` and ``params``."""
    members_ctx = {}
    placeholders_ctx = {}
    for m_id, member in workflow.members.items():
        output = member.last_output or ''
        if member.config.get('_TYPE') == 'decision':
            output = try_parse_json(output)[1]
        members_ctx[m_id] = {
            'output': output,
            'name': member.config.get('info.name', ''),
            'type': member.config.get('_TYPE', ''),
        }
        placeholder = (
            member.config.get('group.output_placeholder')
            or f"{member.config.get('name', 'Assistant')}_{m_id}"
        )
        placeholders_ctx[convert_to_safe_case(placeholder).lower()] = member.last_output or ''

    return {
        **placeholders_ctx,
        'members': members_ctx,
        'params': dict(workflow.params) if workflow.params else {},
    }


def _count(text, pattern):
    """CEL `count(text, regex)`: the number of non-overlapping matches."""
    return celpy.celtypes.IntType(len(re.findall(str(pattern), str(text))))


@set_module_type(module_type='Members', settings='condition_settings')
class Condition(Member):
    default_avatar = ':/resources/icon-condition.png'
    default_name = 'Condition'
    workflow_insert_mode = 'single'
    OUTPUT = None

    async def receive(self):
        expression = self.config.get('expression', 'true')
        ctx = build_condition_context(self.workflow)
        if self.inputs:
            ctx['input_member'] = ctx['members'][self.inputs[0]]
        result = str(evaluate_condition(expression, ctx)).lower()
        yield 'hidden', result
        self.save_output('hidden', result)
