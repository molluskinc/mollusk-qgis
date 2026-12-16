"""The search bar filter: type `mg <address>` in the locator (Ctrl+K) to geocode one address and zoom to it.

Each search is one record, so the filter runs only with its prefix (not on every keystroke of every search)
and waits for a pause in typing."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsLocatorFilter,
    QgsLocatorResult,
    QgsPointXY,
    QgsProject,
)
from qgis.PyQt.QtGui import QIcon

from . import network, settings
from .compat import enum_value
from .core.api import ApiError, Cancelled, TransportError
from .core.mapping import answer_point, describe, zoom_scale_for

MIN_LENGTH = 5


class MolluskLocatorFilter(QgsLocatorFilter):
    def __init__(self, iface, key_provider) -> None:
        super().__init__()
        self.iface = iface
        self.key_provider = key_provider  # callable -> api key ("" if none); main thread only
        self._api_key = ""
        if hasattr(self, "setFetchResultsDelay"):
            self.setFetchResultsDelay(700)
        if hasattr(self, "setUseWithoutPrefix"):
            self.setUseWithoutPrefix(False)  # every search costs a record: only with the prefix "mg"

    def clone(self):
        f = MolluskLocatorFilter(self.iface, self.key_provider)
        f._api_key = self.key_provider() or ""  # clone() runs on the main thread, before the search thread
        return f

    def name(self) -> str:
        return "mollusk_geocoder"

    def displayName(self) -> str:
        return "Mollusk Geocoder (US addresses, 1 record a search)"

    def prefix(self) -> str:
        return "mg"

    def priority(self):
        return enum_value(QgsLocatorFilter, "Priority.Medium", "Medium")

    def hasConfigWidget(self) -> bool:
        return False

    def fetchResults(self, string: str, context, feedback) -> None:
        text = (string or "").strip()
        if len(text) < MIN_LENGTH:
            return
        if not self._api_key:
            self._emit_message("Set your Mollusk API key in Plugins > Mollusk Geocoder > Settings.")
            return
        client = network.make_client(self._api_key, feedback)
        try:
            answer = client.geocode({"address": text})
        except Cancelled:
            return
        except (ApiError, TransportError) as e:
            self._emit_message(f"Mollusk Geocoder: {e}")
            return
        self.emit_answer(answer)

    def emit_answer(self, answer: Dict[str, Any]) -> None:
        if answer_point(answer) is not None:
            addr = (answer.get("address") or {}).get("formatted") or "(no address)"
            self._emit(addr, describe(answer), {"answer": answer}, 1.0)
            return
        cands = answer.get("candidates") or []
        if cands:
            for c in cands:
                addr = (c.get("address") or {}).get("formatted") or c.get("candidate_id")
                self._emit(
                    addr,
                    f"one of {len(cands)} candidates ({c.get('accuracy', '')}); choose to look it up (1 record)",
                    {"candidate_id": c.get("candidate_id")},
                    0.5,
                )
            return
        self._emit_message(f"No match: {describe(answer)}")

    def _emit(self, display: str, description: str, data: Dict[str, Any], score: float) -> None:
        # userData is plain JSON text: a Python object in it can crash older QGIS (3.28) when read back
        r = QgsLocatorResult(self, display, json.dumps(data))
        r.description = description
        r.score = score
        r.icon = QIcon(settings.ICON_PATH)
        self.resultFetched.emit(r)

    def _emit_message(self, text: str) -> None:
        r = QgsLocatorResult(self, text, json.dumps({"message": text}))
        r.score = 0.0
        self.resultFetched.emit(r)

    def triggerResult(self, result) -> None:
        raw = result.userData() if callable(getattr(result, "userData", None)) else result.userData
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        answer: Optional[Dict[str, Any]] = data.get("answer")
        if data.get("candidate_id"):
            api_key = self._api_key or self.key_provider()
            try:
                answer = network.make_client(api_key).geocode({"candidate_id": data["candidate_id"]})
            except (ApiError, TransportError) as e:
                self._bar(f"Mollusk Geocoder: {e}", warning=True)
                return
        if answer:
            self.zoom_to(answer)

    def zoom_to(self, answer: Dict[str, Any]) -> None:
        pt = answer_point(answer)
        if pt is None:
            self._bar(f"No point for this answer: {describe(answer)}", warning=True)
            return
        canvas = self.iface.mapCanvas()
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        dest = canvas.mapSettings().destinationCrs()
        xform = QgsCoordinateTransform(wgs84, dest, QgsProject.instance())
        p = xform.transform(QgsPointXY(pt[0], pt[1]))
        canvas.setCenter(p)
        canvas.zoomScale(zoom_scale_for(answer.get("accuracy")))
        canvas.refresh()
        canvas.flashGeometries([QgsGeometry.fromPointXY(p)], dest)
        addr = (answer.get("address") or {}).get("formatted") or ""
        self._bar(f"{addr} ({describe(answer)})")

    def _bar(self, text: str, warning: bool = False) -> None:
        level = (
            enum_value(Qgis, "MessageLevel.Warning", "Warning")
            if warning
            else enum_value(Qgis, "MessageLevel.Info", "Info")
        )
        self.iface.messageBar().pushMessage("Mollusk Geocoder", text, level, 6)
