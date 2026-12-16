def Scaffolded_Test(self, main, ui):
    with ui.feature('GUI/Media previews/Audio'):
        ui.run_on_main(lambda: self.set_filepath('/tmp/folder/clip.wav'))
        assert self.filename_label.text() == 'clip.wav'
