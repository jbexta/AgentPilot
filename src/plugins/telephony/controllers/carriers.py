from core.managers.modules import ModulesController


class CarriersController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='carriers',
            load_to_path='plugins.telephony.carriers',
            class_based=True,
            inherit_from='Carrier',
            description="Phone call providers",
            long_description="Carrier modules place and receive phone calls "
                             "and bridge them to the OpenAI SIP endpoint for live agents",
        )
