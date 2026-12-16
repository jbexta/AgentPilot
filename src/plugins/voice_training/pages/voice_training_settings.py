from gui.widgets.config_fields import ConfigFields

LOCATIONS = ('Local', 'Remote')


class Page_Voice_Training_Settings(ConfigFields):
    display_name = 'Voice training'
    icon_path = ':/resources/icon-mic.png'
    page_type = 'settings'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.conf_namespace = 'voice_training'
        self.propagate_config = True
        self.auto_label_width = True
        self.margin_left = 20
        self.schema = [
            {
                'text': 'Process on',
                'key': 'processing_on',
                'type': LOCATIONS,
                'default': 'Local',
                'tooltip': 'Where links are downloaded, cleaned, split by '
                           'speaker and transcribed. Slow on a CPU.',
            },
            {
                'text': 'Train on',
                'key': 'training_on',
                'type': LOCATIONS,
                'default': 'Remote',
                'tooltip': 'Training needs an NVIDIA GPU.',
            },
            {
                'text': 'Speak on',
                'key': 'inference_on',
                'type': LOCATIONS,
                'default': 'Local',
                'tooltip': 'Where newly trained voices generate speech. '
                           'Local runs on the CPU, a few seconds per '
                           'sentence.',
            },
            {
                'text': 'Local work dir',
                'type': str,
                'default': '~/agentpilot_tts',
                'tooltip': 'The worker venv, F5-TTS and every voice\'s '
                           'files live here.',
            },
            {
                'text': 'SSH host',
                'key': 'host',
                'type': str,
                'default': '',
                'tooltip': 'A GPU server, e.g. a RunPod or vast.ai box. '
                           'Needs python3, git and key-based SSH.',
            },
            {
                'text': 'SSH port',
                'key': 'port',
                'type': int,
                'minimum': 1,
                'maximum': 65535,
                'default': 22,
            },
            {
                'text': 'SSH user',
                'key': 'user',
                'type': str,
                'default': '',
            },
            {
                'text': 'Identity file',
                'type': str,
                'default': '',
                'tooltip': 'Private key path, e.g. ~/.ssh/id_ed25519. '
                           'Empty to use your SSH config.',
            },
            {
                'text': 'Remote work dir',
                'type': str,
                'default': '~/agentpilot_tts',
            },
        ]
