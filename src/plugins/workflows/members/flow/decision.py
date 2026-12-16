import json

from gui import system
from plugins.workflows.members import Member
from utils.helpers import convert_model_json_to_obj, set_module_type


def get_branches(config, output=None):
    """The branches of a Condition or Decision member *config*, or only the
    ones its *output* took. With several Route questions a branch is
    prefixed with the question's output key, its tag or else its index."""
    if config.get('_TYPE') == 'condition':
        return ('True', 'False') if output is None else (output.title(),)
    if config.get('_TYPE') != 'decision':
        return ()
    routes = [
        (i, row) for i, row in enumerate(config.get('questions.data', []))
        if row.get('route') and row.get('type') != 'Score'
    ]
    branches = []
    for i, row in routes:
        if output is None:
            labels = ('Yes', 'No') if row['type'] == 'Yes/No' else row.get('options') or ()
        else:
            answer = output.get(row.get('tag') or str(i))
            if row['type'] == 'Yes/No' and answer is not None:
                answer = 'Yes' if answer >= 0.5 else 'No'
            labels = (answer,)
        branches += [f"{row.get('tag') or i}: {label}" if len(routes) > 1 else label for label in labels]
    return tuple(branches)


@set_module_type(module_type='Members', settings='decision_settings')
class Decision(Member):
    default_avatar = ':/resources/icon-condition.png'
    default_name = 'Decision'
    workflow_insert_mode = 'single'
    OUTPUT = None

    async def receive(self):
        if not self.config.get('model'):
            raise ValueError('Decision member has no model')
        questions = [
            {
                **row,
                'options': row.get('options') or [],
                'instructions': await system.manager.blocks.format_string(
                    row.get('instructions', ''), ref_workflow=self.workflow,
                ),
            }
            for row in self.config.get('questions.data', [])
        ]
        state = '\n\n'.join(self.workflow.members[i].last_output or '' for i in self.inputs)
        answers = await system.manager.models.run_model(
            self.config['model'], state=state, questions=questions,
        )
        output = json.dumps({q.get('tag') or str(i): a for i, (q, a) in enumerate(zip(questions, answers))})
        yield 'hidden', output
        self.save_output('hidden', output, {'model': convert_model_json_to_obj(self.config['model'])})
