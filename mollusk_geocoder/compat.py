"""Small helpers so one code base runs on QGIS 3.28+ (Qt5) and QGIS 3.x/4.x built with Qt6."""

from __future__ import annotations

from typing import Any

from qgis.core import Qgis, QgsField

try:  # QGIS >= 3.38 builds fields from QMetaType; Qt6 builds have no QVariant.Type
    from qgis.PyQt.QtCore import QMetaType

    _HAS_METATYPE = Qgis.QGIS_VERSION_INT >= 33800
except ImportError:  # pragma: no cover
    QMetaType = None  # type: ignore
    _HAS_METATYPE = False


def enum_value(owner: Any, *paths: str) -> Any:
    """The first of several dotted names that exists on owner, e.g.
    enum_value(QNetworkRequest, "Attribute.HttpStatusCodeAttribute", "HttpStatusCodeAttribute")."""
    for path in paths:
        obj = owner
        try:
            for part in path.split("."):
                obj = getattr(obj, part)
            return obj
        except AttributeError:
            continue
    raise AttributeError(f"{owner!r} has none of {paths}")


def make_field(name: str, kind: str, comment: str = "") -> QgsField:
    """A QgsField of kind "str", "float" or "int"."""
    if _HAS_METATYPE:
        t = {
            "str": QMetaType.Type.QString,
            "float": QMetaType.Type.Double,
            "int": QMetaType.Type.Int,
        }[kind]
    else:
        from qgis.PyQt.QtCore import QVariant

        t = {"str": QVariant.String, "float": QVariant.Double, "int": QVariant.Int}[kind]
    f = QgsField(name, t)
    if comment:
        f.setComment(comment)
    return f


def is_null(value: Any) -> bool:
    """True for None and for QGIS NULL (a null QVariant in Qt5 builds)."""
    if value is None:
        return True
    try:
        from qgis.PyQt.QtCore import QVariant

        if isinstance(value, QVariant):
            return value.isNull()
    except ImportError:  # pragma: no cover
        pass
    return False


def to_python(value: Any) -> Any:
    """A feature attribute as a plain Python value (None for NULL)."""
    if is_null(value):
        return None
    return value


# Processing enums: QGIS 3.36 moved them to Qgis.*; QGIS 4 drops the old names.
def source_type(name: str) -> Any:
    """name: Vector, VectorPoint, VectorAnyGeometry ..."""
    if hasattr(Qgis, "ProcessingSourceType"):
        return getattr(Qgis.ProcessingSourceType, name)
    from qgis.core import QgsProcessing

    return getattr(QgsProcessing, f"Type{name}")


def field_type_any() -> Any:
    if hasattr(Qgis, "ProcessingFieldParameterDataType"):
        return Qgis.ProcessingFieldParameterDataType.Any
    from qgis.core import QgsProcessingParameterField

    return QgsProcessingParameterField.Any


def point_wkb_type() -> Any:
    if hasattr(Qgis, "WkbType"):
        return Qgis.WkbType.Point
    from qgis.core import QgsWkbTypes

    return QgsWkbTypes.Point


def fast_insert() -> Any:
    from qgis.core import QgsFeatureSink

    return enum_value(QgsFeatureSink, "Flag.FastInsert", "FastInsert")
