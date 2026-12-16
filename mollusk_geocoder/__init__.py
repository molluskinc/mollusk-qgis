"""Mollusk Geocoder for QGIS. Copyright (C) 2026 Mollusk, Inc. Licensed under the GNU GPL v2 or later."""


def classFactory(iface):  # noqa: N802 - the name QGIS looks for
    from .plugin import MolluskGeocoderPlugin

    return MolluskGeocoderPlugin(iface)
