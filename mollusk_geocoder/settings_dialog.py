"""The settings dialog: the API key (stored in QGIS's encrypted authentication database) and the API URL."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from . import network, settings
from .compat import enum_value
from .core.api import ApiError, TransportError, is_test_key

KEY_PLACEHOLDER = "mgk_live_... or mgk_test_..."


class SettingsDialog(QDialog):
    def __init__(self, parent=None, on_saved=None) -> None:
        super().__init__(parent)
        self.on_saved = on_saved
        self.setWindowTitle("Mollusk Geocoder settings")
        self.setMinimumWidth(520)

        intro = QLabel(
            "Your API key is stored in the QGIS authentication database, encrypted with your master password. "
            'Get a free key at <a href="https://accounts.mollusk.io">accounts.mollusk.io</a>. '
            "A test key (mgk_test_...) answers from sample data and is never counted."
        )
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(True)

        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(enum_value(QLineEdit, "EchoMode.Password", "Password"))
        has_key = bool(settings.stored_authcfg())
        self.key_edit.setPlaceholderText("(saved; type a new key to replace it)" if has_key else KEY_PLACEHOLDER)
        self.url_edit = QLineEdit(settings.base_url())

        form = QFormLayout()
        form.addRow("API key", self.key_edit)
        form.addRow("API URL", self.url_edit)

        self.status = QLabel("Saved key: " + ("yes" if has_key else "none"))
        self.status.setWordWrap(True)

        test_btn = QPushButton("Test key")
        test_btn.clicked.connect(self.test_key)
        clear_btn = QPushButton("Remove saved key")
        clear_btn.clicked.connect(self.clear_key)
        row = QHBoxLayout()
        row.addWidget(test_btn)
        row.addWidget(clear_btn)
        row.addStretch(1)

        sb = QDialogButtonBox
        buttons = QDialogButtonBox(
            enum_value(sb, "StandardButton.Save", "Save") | enum_value(sb, "StandardButton.Cancel", "Cancel")
        )
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addLayout(row)
        layout.addWidget(self.status)
        layout.addWidget(buttons)

    def _key_for_test(self) -> str:
        typed = self.key_edit.text().strip()
        if typed:
            return typed
        key, _src = settings.load_api_key()
        return key

    def test_key(self) -> None:
        key = self._key_for_test()
        if not key:
            self.status.setText("No key to test.")
            return
        settings.set_base_url(self.url_edit.text())
        try:
            usage = network.make_client(key).usage()
        except (ApiError, TransportError) as e:
            self.status.setText(f"The key did not work: {e}")
            return
        kind = "test key (never counted)" if is_test_key(key) else f"plan {usage.get('plan', '?')}"
        self.status.setText(
            f"The key works: {kind}; records used this month {usage.get('records_used', 0):,} of "
            f"{usage.get('records_limit', 0):,}; {usage.get('records_remaining', 0):,} left."
        )

    def clear_key(self) -> None:
        settings.clear_api_key()
        self.key_edit.clear()
        self.key_edit.setPlaceholderText(KEY_PLACEHOLDER)
        self.status.setText("Saved key removed.")
        if self.on_saved:
            self.on_saved()

    def save(self) -> None:
        settings.set_base_url(self.url_edit.text())
        typed = self.key_edit.text().strip()
        if typed:
            if not typed.startswith("mgk_"):
                QMessageBox.warning(self, "Mollusk Geocoder", "API keys start with mgk_live_ or mgk_test_.")
                return
            try:
                settings.save_api_key(typed)
            except (RuntimeError, ValueError) as e:
                QMessageBox.warning(self, "Mollusk Geocoder", str(e))
                return
        if self.on_saved:
            self.on_saved()
        self.accept()
