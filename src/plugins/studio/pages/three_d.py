from importlib import import_module

from utils.helpers import set_module_type

ThreeDStudio = import_module('plugins.studio.studios.3d_studio').ThreeDStudio


@set_module_type('Pages')
class Page_ThreeD(ThreeDStudio):
    display_name = '3D Studio'
    icon_path = ':/resources/icon-modules.png'
    page_type = 'any'
