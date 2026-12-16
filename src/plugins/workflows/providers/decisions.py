import aiohttp

from gui import system
from plugins.workflows.managers.providers import Provider
from utils import sql
from utils.reset import reset_table


class DecisionsProvider(Provider):
    """Decision models score a fixed set of answers instead of generating
    text. Answers are in question order: the chosen label, the probability
    of yes, the score, or None if the model refused."""
    ENDPOINTS = {
        'openai': 'https://api.openai.com/v1/decisions',
        'typesafe': 'https://api.typesafe.ai/v1/systemone',
        'openrouter': 'https://openrouter.ai/api/alpha/decisions',
    }
    MODELS = {
        'Openai': {'GPT-6 Luna Decisions': 'gpt-6-luna'},
        'TypeSafe': {'Jev Latest': 'jev-latest', 'Jev 1.14': 'jev-1.14.0', 'Jev 1.13': 'jev-1.13.0'},
        'Openrouter': {
            'TypeSafe Jev 1.13': 'typesafe/jev-1.13',
            'Microsoft Decision 1': 'microsoft/microsoft-decision-1',
        },
    }

    async def run_model(self, model_obj, state='', questions=()):
        model_name, api_key, _ = self._prepare_model(model_obj)
        models = system.manager.models
        model_key = (model_obj['provider'], model_obj['kind'], model_name)
        api_name = models.api_ids[models.model_api_ids[model_key]].lower()
        is_openai = api_name == 'openai'

        api_questions = [self._question(q, is_openai) for q in questions]
        body = {
            'model': model_name,
            'input' if is_openai else 'state': state,
            'questions': api_questions if is_openai else {f'q{i}': q for i, q in enumerate(api_questions)},
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(
                self.ENDPOINTS[api_name], headers=self._headers(api_key), json=body,
            ) as response:
                if response.status != 200:
                    raise ValueError(f"Decision request failed ({response.status}): {await response.text()}")
                answers = (await response.json())['answers']

        if not is_openai:
            answers = [answers.get(f'q{i}', {}) for i in range(len(questions))]
        return [a.get({'predicate': 'probability'}.get(a.get('type'), a.get('type'))) for a in answers]

    @staticmethod
    def _question(question, is_openai):
        options, q_type = question['options'], question['type']
        api_q = {'type': q_type.lower(), 'instructions': question['instructions']}
        if q_type == 'Yes/No':
            api_q['type'] = 'predicate' if is_openai else 'noul'
        elif is_openai:
            key, field = ('choices', 'value') if q_type == 'Choice' else ('levels', 'label')
            api_q[key] = [{field: o} for o in options]
        else:
            api_q['criteria'] = {o: o for o in options} if q_type == 'Choice' else options
        return api_q

    def sync_models(self):
        """Store the decision models in the DB, they have no list endpoints."""
        reset_table('apis', {(('name', 'TypeSafe'),): {}}, delete_existing=False, case_insensitive=True)
        for api_name, models in self.MODELS.items():
            api_id = sql.get_scalar("SELECT id FROM apis WHERE LOWER(name) = ?", (api_name.lower(),))
            reset_table('models', {
                (('name', name), ('kind', 'DECISION'), ('api_id', api_id), ('provider_plugin', 'decisions')): {
                    '_model_name': model_id,
                }
                for name, model_id in models.items()
            }, delete_existing=False, match_on=('name', 'api_id'))
