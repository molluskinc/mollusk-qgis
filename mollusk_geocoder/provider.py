"""The Processing provider "Mollusk"."""

from __future__ import annotations

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from . import settings
from .algorithms.geocode_table import GeocodeTableAlgorithm
from .algorithms.reverse_points import ReversePointsAlgorithm


class MolluskProvider(QgsProcessingProvider):
    def id(self) -> str:
        return "mollusk"

    def name(self) -> str:
        return "Mollusk"

    def longName(self) -> str:
        return f"Mollusk Geocoder {settings.PLUGIN_VERSION}"

    def icon(self) -> QIcon:
        return QIcon(settings.ICON_PATH)

    def loadAlgorithms(self) -> None:
        self.addAlgorithm(GeocodeTableAlgorithm())
        self.addAlgorithm(ReversePointsAlgorithm())
