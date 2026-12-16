from gui import system

SHIPPED = {
    'studios': {'image_studio', 'text_studio', 'video_studio'},
    'image_tools': {
        'move', 'rect_marquee', 'ellipse_marquee', 'lasso', 'polygonal_lasso',
        'magic_wand', 'crop', 'eyedropper', 'brush', 'clone_stamp', 'eraser',
        'gradient', 'fill', 'blur', 'sharpen', 'dodge', 'burn', 'text',
        'rectangle', 'ellipse', 'line', 'hand', 'zoom', 'transform',
    },
    'image_effects': {'greyscale'},
    'audio_effects': {'pitch'},
    'video_operations': {'transcribe'},
    'audio_operations': {'transcribe'},
    'image_operations': set(),
    'text_operations': set(),
    '3d_operations': set(),
}


def test_module_types(main, ui):
    with ui.feature('Plugins/studio/Module types'):
        modules = system.manager.modules
        missing = set(SHIPPED) - set(modules.type_controllers)
        assert not missing, f"Module types {missing} aren't registered"
        for module_type, expected in SHIPPED.items():
            found = {name.lower() for name, _ in modules.get_modules_in_folder(
                module_type, fetch_keys=('name', 'class'))}
            assert expected <= found, \
                f"{module_type} lists {found}, missing {expected - found}"
        studios = {name: cls.__name__ for name, cls in
                   modules.get_modules_in_folder(
                       'studios', fetch_keys=('name', 'class'))}
        assert {studios.get(n) for n in SHIPPED['studios']} == {
            'ImageStudio', 'TextStudio', 'VideoStudio'}, studios
