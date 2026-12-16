import json

from gui import system
from plugins.workflows.managers.providers import Provider
from utils.helpers import convert_model_json_to_obj


class TrainedVoiceProvider(Provider):
    """Serves the voices fine-tuned on the Voice training page."""

    async def run_model(self, model_obj, **kwargs):
        model_obj = convert_model_json_to_obj(model_obj)
        params = model_obj.get('model_params', {})
        text = params.get('text', '').strip()
        if not text:
            raise ValueError('There is no text to speak')
        filepath = await system.manager.voice_training.generate(
            model_obj['_model_name'],
            text,
            speed=params.get('speed', 1.0),
            nfe_step=params.get('nfe_step', 32),
        )
        return iter([json.dumps({'filepath': filepath})])
