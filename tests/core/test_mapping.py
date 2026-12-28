import json
import math

from mollusk_geocoder.core.mapping import (
    OUTPUT_FIELD_NAMES,
    OUTPUT_FIELDS,
    answer_point,
    answer_to_attributes,
    build_geocode_item,
    build_reverse_item,
    clean_value,
    describe,
    unique_output_names,
    zoom_scale_for,
)
from tests.fakes import answer_ok


def test_clean_value():
    assert clean_value(None) is None
    assert clean_value("  ") is None
    assert clean_value("NULL") is None
    assert clean_value(float("nan")) is None
    assert clean_value(2134.0) == "2134"  # a ZIP read as a number
    assert clean_value(78701) == "78701"
    assert clean_value(" 10 Main St ") == "10 Main St"
    assert clean_value(True) is None


def test_build_geocode_item_line():
    assert build_geocode_item({"address": "10 Main St, Springfield, ZZ"}) == {"address": "10 Main St, Springfield, ZZ"}


def test_build_geocode_item_parts():
    item = build_geocode_item({"street": "10 Main St", "city": "Springfield", "state": "ZZ", "zip": 1.0, "unit": None})
    assert item == {"street": "10 Main St", "city": "Springfield", "state": "ZZ", "zip": "1"}


def test_build_geocode_item_line_wins_over_street():
    item = build_geocode_item({"address": "10 Main St, Springfield", "street": "10 Main St", "zip": "00001"})
    assert item == {"address": "10 Main St, Springfield", "zip": "00001"}
    # an empty line falls back to the street
    assert build_geocode_item({"address": "", "street": "10 Main St"}) == {"street": "10 Main St"}


def test_build_geocode_item_nothing_to_look_up():
    assert build_geocode_item({}) is None
    assert build_geocode_item({"address": None, "street": " "}) is None
    assert build_geocode_item({"state": "TX", "unit": "4"}) is None
    assert build_geocode_item({"zip": "78701"}) == {"zip": "78701"}
    assert build_geocode_item({"city": "Austin", "state": "TX"}) == {"city": "Austin", "state": "TX"}


def test_build_reverse_item():
    assert build_reverse_item(30.1234567891, -97.5) == {"lat": 30.1234568, "lon": -97.5}
    assert build_reverse_item(None, 1) is None
    assert build_reverse_item(91, 0) is None
    assert build_reverse_item(0, 181) is None
    assert build_reverse_item(math.nan, 0) is None
    assert build_reverse_item("x", 0) is None


def test_answer_to_attributes_ok():
    a = answer_ok(
        notes=["zip_differs", "street_spelling"],
        corrections=[{"field": "zip", "from": "2", "to": "1"}],
        parcel_id="99001.12-0034",
        mollusk_parcel_id="mp_1",
    )
    attrs = answer_to_attributes(a)
    assert set(attrs) == set(OUTPUT_FIELD_NAMES)
    assert attrs["mg_code"] == "OK"
    assert attrs["mg_accuracy"] == "rooftop"
    assert attrs["mg_confidence"] == 0.95
    assert attrs["mg_formatted"] == "10 Main St, Springfield, ZZ 00001"
    assert attrs["mg_notes"] == "zip_differs,street_spelling"
    assert attrs["mg_lat"] == 30.0 and attrs["mg_lon"] == -97.0
    assert json.loads(attrs["mg_corrections"])[0]["field"] == "zip"
    assert attrs["mg_parcel_id"] == "99001.12-0034" and attrs["mg_mollusk_parcel_id"] == "mp_1"
    assert attrs["mg_error"] is None and attrs["mg_candidates"] is None
    assert attrs["mg_h3"] == "8f489e464c15925"


def test_answer_to_attributes_ambiguous_and_error():
    a = {
        "code": "AMBIGUOUS",
        "confidence": 0,
        "candidates": [{"candidate_id": "c1.ZZ.99001.x.10.00001"}],
        "notes": ["statewide_search"],
    }
    attrs = answer_to_attributes(a)
    assert attrs["mg_code"] == "AMBIGUOUS" and attrs["mg_lat"] is None and attrs["mg_h3"] is None
    assert "c1.ZZ" in attrs["mg_candidates"]
    assert answer_point(a) is None
    err = answer_to_attributes(None, "bad_request")
    assert err["mg_error"] == "bad_request" and err["mg_code"] is None and err["mg_h3"] is None


def test_new_output_fields_are_appended():
    # Users' layers and scripts read the mg_* fields by position: new ones only ever go at the end.
    assert OUTPUT_FIELD_NAMES[-2:] == ["mg_error", "mg_h3"]
    assert OUTPUT_FIELDS[-1][1] == "str"


def test_answer_point():
    assert answer_point(answer_ok(lat=1.5, lon=2.5)) == (2.5, 1.5)
    assert answer_point(None) is None
    assert answer_point({"code": "NO_MATCH", "confidence": 0}) is None


def test_unique_output_names():
    m = unique_output_names(["id", "MG_CODE", "mg_code_2"])
    assert m["mg_code"] == "mg_code_3"
    assert m["mg_accuracy"] == "mg_accuracy"
    assert len(set(m.values())) == len(OUTPUT_FIELD_NAMES)


def test_zoom_and_describe():
    assert zoom_scale_for("rooftop") < zoom_scale_for("street") < zoom_scale_for("city")
    assert zoom_scale_for(None) == 5000.0
    s = describe(answer_ok(notes=["zip_differs"]))
    assert s == "OK - rooftop - confidence 0.95 - notes: zip_differs"
