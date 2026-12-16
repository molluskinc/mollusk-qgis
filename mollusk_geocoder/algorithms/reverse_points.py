"""Processing algorithm: Reverse geocode points (points -> addresses)."""

from __future__ import annotations

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
)

from ..compat import source_type
from ..core.mapping import build_reverse_item
from .base import MolluskAlgorithm


class ReversePointsAlgorithm(MolluskAlgorithm):
    INPUT = "INPUT"
    INSIDE_PARCEL = "INSIDE_PARCEL"
    OUTPUT = "OUTPUT"

    def name(self) -> str:
        return "reversegeocodepoints"

    def displayName(self) -> str:
        return "Reverse geocode points"

    def shortHelpString(self) -> str:
        return (
            "Finds the address at each point of a point layer with Mollusk Geocoder. The output keeps the "
            "points and every input attribute and adds the address fields: mg_code, mg_accuracy "
            "(nearest_address, nearest_street, or inside_parcel), mg_distance_m, mg_formatted, mg_notes and "
            "more.<br><br>"
            "With 'Address of the parcel at the point', the parcel under the point is read first and the "
            "answer has its parcel id.<br><br>"
            "Points go through the bulk endpoint in calls sized to your key's rate limit. Each point sent is one "
            "record; empty geometries are not sent. A multipoint is looked up by its first point."
        )

    def initAlgorithm(self, config=None) -> None:
        self.addParameter(
            QgsProcessingParameterFeatureSource(self.INPUT, "Input point layer", [source_type("VectorPoint")])
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.INSIDE_PARCEL, "Address of the parcel at the point (inside_parcel)", defaultValue=False
            )
        )
        self.add_common_parameters()
        self.addParameter(
            QgsProcessingParameterFeatureSink(self.OUTPUT, "Reverse geocoded", source_type("VectorPoint"))
        )

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.INPUT, context)
        if source is None:
            raise QgsProcessingException(self.invalidSourceError(parameters, self.INPUT))
        estimate_only = self.parameterAsBool(parameters, self.ESTIMATE_ONLY, context)
        inside_parcel = self.parameterAsBool(parameters, self.INSIDE_PARCEL, context)

        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        xform = QgsCoordinateTransform(source.sourceCrs(), wgs84, context.transformContext())

        def item_of(f: QgsFeature):
            g = f.geometry()
            if g is None or g.isNull() or g.isEmpty():
                return None
            try:
                pts = g.asMultiPoint() if g.isMultipart() else [g.asPoint()]
                if not pts:
                    return None
                p = xform.transform(pts[0])
            except Exception:  # noqa: BLE001 - a point outside the transform's domain
                return None
            return build_reverse_item(p.y(), p.x())

        total = source.featureCount()
        records = sum(1 for f in source.getFeatures() if item_of(f) is not None)
        if feedback.isCanceled():
            return {}

        client = self.client_for(self._api_key, feedback)
        self.check_estimate(client, records, estimate_only, feedback)
        if estimate_only:
            return {"RECORDS": records}

        out_fields, names = self.output_fields(source.fields())
        sink, dest_id = self.parameterAsSink(
            parameters, self.OUTPUT, context, out_fields, source.wkbType(), source.sourceCrs()
        )
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))

        rows = ((item_of(f), f) for f in source.getFeatures())
        for outcome in self.run_rows(client, "reverse", rows, total, feedback, inside_parcel=inside_parcel):
            f_in = outcome.context
            f_out = QgsFeature(out_fields)
            values = list(f_in.attributes())
            extra = self.attributes_for(outcome, names)
            values.extend(extra[out_fields.at(i).name()] for i in range(len(values), out_fields.count()))
            f_out.setAttributes(values)
            f_out.setGeometry(f_in.geometry())
            sink.addFeature(f_out)
        return {self.OUTPUT: dest_id, "RECORDS": records}
