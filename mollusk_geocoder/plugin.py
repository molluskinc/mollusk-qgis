"""The plugin object QGIS loads: registers the Processing provider, the search bar filter and the menu."""

from __future__ import annotations

from qgis.core import QgsApplication
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from . import settings
from .locator import MolluskLocatorFilter
from .provider import MolluskProvider

MENU = "&Mollusk Geocoder"


class MolluskGeocoderPlugin:
    def __init__(self, iface) -> None:
        self.iface = iface
        self.provider = None
        self.locator_filter = None
        self.actions = []
        self._key_cache = None  # loaded once on the main thread, refreshed when settings are saved

    # Processing providers should be registered in initProcessing (also called by qgis_process).
    def initProcessing(self) -> None:  # noqa: N802
        self.provider = MolluskProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self) -> None:  # noqa: N802
        self.initProcessing()
        icon = QIcon(settings.ICON_PATH)

        a_settings = QAction(icon, "Settings (API key)...", self.iface.mainWindow())
        a_settings.triggered.connect(self.show_settings)
        a_geocode = QAction(icon, "Geocode table...", self.iface.mainWindow())
        a_geocode.triggered.connect(lambda: self._open_algorithm("mollusk:geocodetable"))
        a_reverse = QAction(icon, "Reverse geocode points...", self.iface.mainWindow())
        a_reverse.triggered.connect(lambda: self._open_algorithm("mollusk:reversegeocodepoints"))
        for a in (a_geocode, a_reverse, a_settings):
            self.iface.addPluginToMenu(MENU, a)
            self.actions.append(a)

        self.locator_filter = MolluskLocatorFilter(self.iface, self.api_key)
        self.iface.registerLocatorFilter(self.locator_filter)

    def unload(self) -> None:
        for a in self.actions:
            self.iface.removePluginMenu(MENU, a)
        self.actions = []
        if self.locator_filter is not None:
            self.iface.deregisterLocatorFilter(self.locator_filter)
            self.locator_filter = None
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

    # -- helpers -----------------------------------------------------------------------------------------

    def api_key(self) -> str:
        if self._key_cache is None:
            try:
                self._key_cache, _src = settings.load_api_key()
            except RuntimeError:
                self._key_cache = ""
        return self._key_cache

    def _forget_key(self) -> None:
        self._key_cache = None

    def show_settings(self) -> None:
        from .settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.iface.mainWindow(), on_saved=self._forget_key)
        (getattr(dlg, "exec", None) or dlg.exec_)()

    def _open_algorithm(self, alg_id: str) -> None:
        from processing import execAlgorithmDialog

        execAlgorithmDialog(alg_id, {})
