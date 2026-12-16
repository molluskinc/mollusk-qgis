"""The HTTP transport of the plugin: QgsBlockingNetworkRequest, so QGIS's proxy, SSL and network settings apply
and calls can run in Processing's and the locator's background threads."""

from __future__ import annotations

from typing import Callable, Dict, Optional

from qgis.core import Qgis, QgsBlockingNetworkRequest, QgsFeedback
from qgis.PyQt.QtCore import QByteArray, QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

from .compat import enum_value
from .core.api import Cancelled, Client, Response, TransportError
from .settings import PLUGIN_VERSION, base_url

_STATUS_ATTR = enum_value(QNetworkRequest, "Attribute.HttpStatusCodeAttribute", "HttpStatusCodeAttribute")


def make_transport(feedback: Optional[QgsFeedback] = None) -> Callable[..., Response]:
    def transport(method: str, url: str, headers: Dict[str, str], body: Optional[bytes]) -> Response:
        req = QNetworkRequest(QUrl(url))
        for k, v in headers.items():
            req.setRawHeader(k.encode("latin-1"), v.encode("utf-8"))
        if "User-Agent" in headers:  # QGIS sets its own User-Agent; name the plugin in a header of its own
            req.setRawHeader(b"X-Mollusk-Client", headers["User-Agent"].encode("utf-8"))
        blocking = QgsBlockingNetworkRequest()
        if method == "GET":
            err = blocking.get(req, True, feedback)
        elif method == "POST":
            err = blocking.post(req, QByteArray(body or b""), True, feedback)
        else:  # pragma: no cover
            raise ValueError(method)
        if feedback is not None and feedback.isCanceled():
            raise Cancelled()
        reply = blocking.reply()
        status = reply.attribute(_STATUS_ATTR)
        try:
            status = int(status) if status is not None else 0
        except (TypeError, ValueError):
            status = 0
        if not status:  # an HTTP error is read from the status; no status means no answer
            raise TransportError(blocking.errorMessage() or f"network error {err}")
        hdrs = {}
        for name in reply.rawHeaderList():
            key = bytes(name).decode("latin-1")
            hdrs[key.lower()] = bytes(reply.rawHeader(name)).decode("latin-1")
        return Response(status=status, headers=hdrs, body=bytes(reply.content()))

    return transport


def user_agent() -> str:
    return f"mollusk-qgis/{PLUGIN_VERSION} QGIS/{Qgis.QGIS_VERSION.split('-')[0]}"


def make_client(api_key: str, feedback: Optional[QgsFeedback] = None) -> Client:
    return Client(
        api_key,
        make_transport(feedback),
        base_url=base_url(),
        user_agent=user_agent(),
        is_cancelled=(feedback.isCanceled if feedback is not None else None),
    )
