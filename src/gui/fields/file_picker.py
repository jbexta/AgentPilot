from PySide6.QtWidgets import QSizePolicy, QWidget, QLineEdit, QFileDialog, QHBoxLayout

from gui.gui_utils.icon_button import IconButton


class FilePicker(QWidget):
    option_schema = [
        {
            'text': 'Mode',
            'key': 'f_mode',
            'type': ('open', 'save', 'directory'),
            'default': 'open',
        },
        {
            'text': 'File filter',
            'key': 'f_file_filter',
            'type': str,
            'default': 'All Files (*)',
        },
        {
            'text': 'Placeholder text',
            'key': 'f_placeholder',
            'type': str,
            'default': 'Select or enter path...',
        },
    ]

    def __init__(self, parent, **kwargs):
        super().__init__(parent)
        self.parent = parent
        width = kwargs.get('width', None)
        placeholder = kwargs.get('placeholder', 'Select or enter path...')
        self.file_filter = kwargs.get('file_filter', 'All Files (*)')
        self.mode = kwargs.get('mode', 'open')

        # Create layout
        self.layout = QHBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(4)

        # Create path input
        self.path_input = QLineEdit(self)
        self.path_input.setPlaceholderText(placeholder)
        self.path_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        
        # Create browse button
        self.browse_button = IconButton(self, icon_path=':/resources/icon-folder.png')
        self.browse_button.setProperty('class', 'plain-button')
        self.browse_button.setMaximumWidth(60)
        self.browse_button.clicked.connect(self.browse_path)
        
        # Add widgets to layout
        self.layout.addWidget(self.browse_button)
        self.layout.addWidget(self.path_input)
        
        # Set fixed width if specified
        if width:
            self.setFixedWidth(width)
            # Adjust path input width to fill remaining space
            button_width = self.browse_button.maximumWidth()
            spacing = self.layout.spacing()
            path_width = width - button_width - spacing - 10
            self.path_input.setFixedWidth(max(path_width, 100))
        
        # Connect signals
        self.path_input.textChanged.connect(parent.update_config)

    def get_value(self):
        return self.path_input.text()

    def set_value(self, value):
        if value:
            self.path_input.setText(str(value))

    def clear_value(self):
        self.path_input.clear()

    def browse_path(self):
        current_path = self.path_input.text()

        if self.mode == 'directory':
            path = QFileDialog.getExistingDirectory(
                self,
                'Select Directory',
                current_path
            )
        elif self.mode == 'save':
            path, _ = QFileDialog.getSaveFileName(
                self,
                'Save File',
                current_path,
                self.file_filter
            )
        else:
            path, _ = QFileDialog.getOpenFileName(
                self,
                'Select File',
                current_path,
                self.file_filter
            )

        if path:
            self.path_input.setText(path)