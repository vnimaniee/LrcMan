"""Application stylesheet providing a clean, modern desktop appearance."""

APP_STYLESHEET = """
QMainWindow {
    background-color: #f6f7f9;
}

QToolBar {
    background-color: #ffffff;
    border-bottom: 1px solid #dcdfe6;
    spacing: 6px;
    padding: 4px 8px;
}

QToolButton {
    padding: 5px 10px;
    border: 1px solid transparent;
    border-radius: 4px;
    color: #1f2329;
}

QToolButton:hover {
    background-color: #eef1f6;
    border-color: #d0d5dd;
}

QToolButton:pressed {
    background-color: #e2e7f0;
}

QGroupBox {
    font-weight: 600;
    color: #1f2329;
    border: 1px solid #dcdfe6;
    border-radius: 6px;
    background-color: #ffffff;
    margin-top: 10px;
    padding: 10px 8px 8px 8px;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}

QTableWidget {
    background-color: #ffffff;
    border: 1px solid #dcdfe6;
    border-radius: 4px;
    gridline-color: #eef0f4;
    selection-background-color: #dce9ff;
    selection-color: #102a43;
}

QHeaderView::section {
    background-color: #f2f4f7;
    color: #344054;
    font-weight: 600;
    border: none;
    border-right: 1px solid #e4e7ec;
    border-bottom: 1px solid #dcdfe6;
    padding: 5px 6px;
}

QLineEdit, QComboBox {
    background-color: #ffffff;
    border: 1px solid #cfd5df;
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 22px;
}

QLineEdit:focus, QComboBox:focus {
    border-color: #2563eb;
}

QPlainTextEdit {
    background-color: #fbfcfe;
    border: 1px solid #dcdfe6;
    border-radius: 4px;
    font-family: "Consolas", "Cascadia Mono", "Malgun Gothic", monospace;
    font-size: 10pt;
    padding: 6px;
}

QPushButton {
    background-color: #ffffff;
    border: 1px solid #cfd5df;
    border-radius: 4px;
    padding: 6px 14px;
    color: #1f2329;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #eef1f6;
}

QPushButton#primaryButton {
    background-color: #2563eb;
    border-color: #1d4ed8;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#primaryButton:hover {
    background-color: #1d4ed8;
}

QPushButton#primaryButton:disabled {
    background-color: #93b4f8;
    border-color: #93b4f8;
    color: #eef4ff;
}

QLabel#warningBanner {
    background-color: #fff7ed;
    border: 1px solid #fed7aa;
    border-radius: 4px;
    color: #9a3412;
    padding: 5px 8px;
}

QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #dcdfe6;
    color: #475467;
}
"""
