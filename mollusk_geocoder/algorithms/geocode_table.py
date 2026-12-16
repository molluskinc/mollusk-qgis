"""Processing algorithm: Geocode table (addresses -> points)."""

from __future__ import annotations

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsFeatureRequest,
    QgsGeometry,
    QgsPointXY,
    QgsProcessingException,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterField,
)

from ..compat import field_type_any, point_wkb_type, source_type, to_python
from ..core.mapping import answer_point, build_geocode_item
from .base import MolluskAlgorithm

PART_PARAMS = [
    ("ADDRESS_FIELD", "address", "Whole address in one field (or use the parts below)"),
    ("STREET_FIELD", "street", "Street (house number and street)"),
    ("UNIT_FIELD", "unit", "Unit (returned as given, not matched)"),
    ("CITY_FIELD", "city", "City"),
    ("COUNTY_FIELD", "county", "County (name or 5-digit FIPS)"),
    ("STATE_FIELD", "state", "State"),
    ("ZIP_FIELD", "zip", "ZIP"),
]


class GeocodeTableAlgorithm(MolluskAlgorithm):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"

    def name(self) -> str:
        return "geocodetable"

    def displayName(self) -> str:
        return "Geocode table"

    def shortHelpString(self) -> str:
        return (
            "Geocodes the US addresses of a table or layer with Mollusk Geocoder and writes a point layer "
            "(WGS 84) with every input attribute and the match fields: mg_code, mg_accuracy (the precision of "
            "the point: rooftop, address_point, parcel, range, street, zip, city), mg_confidence, "
            "mg_formatted, mg_notes and more.<br><br>"
            "Map either the whole address in one field, or the street with any of city, state, ZIP, county "
            "and unit. A one-line address may also be refined by the city, state or ZIP fields.<br><br>"
            "Rows go through the bulk endpoint in calls sized to your key's rate limit. Each row sent is one "
            "record (NO_MATCH counts too); rows with nothing to look up are not sent. The estimate is logged "
            "before the first call; tick 'Only estimate' to see it without sending anything.<br><br>"
            "Rows without a match keep their attributes and have no geometry."
        )

    def initAlgorithm(self, config=None) -> None:
        self.addParameter(
            QgsProcessingParameterFeatureSource(self.INPUT, "Input table or layer", [source_type("Vector")])
        )
        for pid, _part, label in PART_PARAMS:
            self.addParameter(
                QgsProcessingParameterField(pid, label, None, self.INPUT, field_type_any(), optional=True)
            )
        self.add_common_parameters()
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Geocoded", source_type("VectorPoint")))

    def checkParameterValues(self, parameters, context):
        ok, msg = super().checkParameterValues(parameters, context)
        if not ok:
            return ok, msg
        chosen = {part: self.parameterAsString(parameters, pid, context) for pid, part, _ in PART_PARAMS}
        if chosen["address"] and chosen["street"]:
            return False, "Choose either the whole-address field or the street field, not both."
        if not (chosen["address"] or chosen["street"] or chosen["zip"] or chosen["city"]):
            return False, "Choose the whole-address field, or the street field (with city, state or ZIP)."
        return True, ""

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, self.INPUT, context)
        if source is None:
            raise QgsProcessingException(self.invalidSourceError(parameters, self.INPUT))
        estimate_only = self.parameterAsBool(parameters, self.ESTIMATE_ONLY, context)

        fields = source.fields()
        idx = {}
        for pid, part, _label in PART_PARAMS:
            name = self.parameterAsString(parameters, pid, context)
            if name:
                i = fields.lookupField(name)
                if i < 0:
                    raise QgsProcessingException(f"Field {name} is not in the input.")
                idx[part] = i

        def item_of(f: QgsFeature):
            attrs = f.attributes()
            return build_geocode_item({part: to_python(attrs[i]) for part, i in idx.items()})

        req = QgsFeatureRequest().setFlags(_no_geometry_flag())
        total = source.featureCount()
        records = 0
        for f in source.getFeatures(req):
            if feedback.isCanceled():
                return {}
            if item_of(f) is not None:
                records += 1

        client = self.client_for(self._api_key, feedback)
        self.check_estimate(client, records, estimate_only, feedback)
        if estimate_only:
            return {"RECORDS": records}

        out_fields, names = self.output_fields(fields)
        crs = QgsCoordinateReferenceSystem("EPSG:4326")
        sink, dest_id = self.parameterAsSink(parameters, self.OUTPUT, context, out_fields, point_wkb_type(), crs)
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))

        rows = ((item_of(f), f) for f in source.getFeatures(req))
        for outcome in self.run_rows(client, "geocode", rows, total, feedback):
            f_in = outcome.context
            f_out = QgsFeature(out_fields)
            values = list(f_in.attributes())
            extra = self.attributes_for(outcome, names)
            values.extend(extra[out_fields.at(i).name()] for i in range(len(values), out_fields.count()))
            f_out.setAttributes(values)
            pt = answer_point(outcome.answer)
            if pt is not None:
                f_out.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(pt[0], pt[1])))
            sink.addFeature(f_out)
        return {self.OUTPUT: dest_id, "RECORDS": records}


def _no_geometry_flag():
    from qgis.core import QgsFeatureRequest as R

    try:
        from qgis.core import Qgis

        return Qgis.FeatureRequestFlag.NoGeometry
    except AttributeError:
        return R.NoGeometry
