"""From table rows to API items, and from API answers to output attributes. Pure Python."""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

# The parts of an address that the API takes, in the order of the dialog.
ADDRESS_PARTS = ("address", "street", "unit", "city", "county", "state", "zip")

# Output fields added to every row: (name, type, description). Types: "str", "float", "int".
# New fields go only at the end: users' layers and scripts read them by position.
OUTPUT_FIELDS: List[Tuple[str, str, str]] = [
    ("mg_code", "str", "OK, APPROXIMATE, AMBIGUOUS, NO_MATCH, UNSUPPORTED or BAD_ADDRESS; empty when not answered"),
    (
        "mg_accuracy",
        "str",
        "Precision of the point: rooftop, address_point, parcel, range, street, zip, city "
        "(forward) or inside_parcel, nearest_address, nearest_street (reverse)",
    ),
    ("mg_confidence", "float", "0 to 1, how sure the match is (a rank, not a probability)"),
    ("mg_formatted", "str", "The matched address in one line"),
    ("mg_notes", "str", "Notes on the answer, comma-separated codes (see the API documentation)"),
    ("mg_house_number", "str", "Matched house number"),
    ("mg_street", "str", "Matched street"),
    ("mg_unit", "str", "Unit, as given"),
    ("mg_city", "str", "Matched city"),
    ("mg_state", "str", "Matched state"),
    ("mg_zip", "str", "Matched ZIP"),
    ("mg_county_fips", "str", "5-digit county FIPS of the point"),
    ("mg_lat", "float", "Latitude (WGS 84)"),
    ("mg_lon", "float", "Longitude (WGS 84)"),
    ("mg_distance_m", "float", "Reverse only: metres from the input point"),
    ("mg_parcel_id", "str", "Parcel id (key of GET /v1/parcels/{parcel_id})"),
    ("mg_mollusk_parcel_id", "str", "Mollusk's own parcel id, for joins with other Mollusk data"),
    ("mg_corrections", "str", "JSON list of what differs between the input and the match"),
    ("mg_candidates", "str", "JSON list of candidates of an AMBIGUOUS answer"),
    ("mg_error", "str", "Why the row has no answer: bad_request, empty_input, not_answered, ..."),
    ("mg_h3", "str", "H3 cell (resolution 15) of the point, 15 lower-case hex digits"),
]
OUTPUT_FIELD_NAMES = [f[0] for f in OUTPUT_FIELDS]


def clean_value(value: Any) -> Optional[str]:
    """A cell as text for the API, or None when it is empty. Whole floats lose their '.0' (a ZIP read as a
    number); NaN and None are empty. A ZIP that lost its leading zero is sent as is: the API adds it back."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        if math.isnan(value):
            return None
        if value.is_integer():
            value = int(value)
    text = str(value).strip()
    if not text or text.upper() == "NULL":
        return None
    return text


def build_geocode_item(parts: Mapping[str, Any]) -> Optional[Dict[str, str]]:
    """The item for POST /v1/geocode or /bulk from the row's parts, or None when there is nothing to look up.

    Either address (one line) or street is sent, never both: when both are mapped the line wins over the street
    unless the line is empty. The other parts go with either.
    """
    item: Dict[str, str] = {}
    for key in ADDRESS_PARTS:
        v = clean_value(parts.get(key))
        if v is not None:
            item[key] = v
    if "address" in item and "street" in item:
        del item["street"]
    if not any(k in item for k in ("address", "street", "zip", "city")):
        return None  # unit, county or state alone are not a lookup
    return item


def build_reverse_item(lat: Optional[float], lon: Optional[float]) -> Optional[Dict[str, float]]:
    if lat is None or lon is None:
        return None
    try:
        lat_f, lon_f = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if math.isnan(lat_f) or math.isnan(lon_f) or not (-90 <= lat_f <= 90) or not (-180 <= lon_f <= 180):
        return None
    return {"lat": round(lat_f, 7), "lon": round(lon_f, 7)}


def answer_to_attributes(answer: Optional[Mapping[str, Any]], error: str = "") -> Dict[str, Any]:
    """The mg_* attributes of one row. Missing values are None (NULL in QGIS)."""
    out: Dict[str, Any] = {name: None for name in OUTPUT_FIELD_NAMES}
    if error:
        out["mg_error"] = error
    if not answer:
        return out
    addr = answer.get("address") or {}
    out.update(
        mg_code=answer.get("code"),
        mg_accuracy=answer.get("accuracy"),
        mg_confidence=_num(answer.get("confidence")),
        mg_formatted=addr.get("formatted"),
        mg_notes=",".join(str(n) for n in answer.get("notes") or []) or None,
        mg_house_number=addr.get("house_number"),
        mg_street=addr.get("street"),
        mg_unit=addr.get("unit"),
        mg_city=addr.get("city"),
        mg_state=addr.get("state"),
        mg_zip=addr.get("zip"),
        mg_county_fips=answer.get("county_fips"),
        mg_lat=_num(answer.get("lat")),
        mg_lon=_num(answer.get("lon")),
        mg_distance_m=_num(answer.get("distance_m")),
        mg_parcel_id=answer.get("parcel_id"),
        mg_mollusk_parcel_id=answer.get("mollusk_parcel_id"),
        mg_corrections=json.dumps(answer["corrections"]) if answer.get("corrections") else None,
        mg_candidates=json.dumps(answer["candidates"]) if answer.get("candidates") else None,
        mg_h3=answer.get("h3"),
    )
    return out


def answer_point(answer: Optional[Mapping[str, Any]]) -> Optional[Tuple[float, float]]:
    """(lon, lat) of an answer that has a point."""
    if not answer:
        return None
    lat, lon = _num(answer.get("lat")), _num(answer.get("lon"))
    if lat is None or lon is None:
        return None
    return lon, lat


def unique_output_names(existing: Sequence[str]) -> Dict[str, str]:
    """mg_* name -> the name to use, suffixed _2, _3, ... where the input already has that name."""
    taken = {n.lower() for n in existing}
    mapping = {}
    for name in OUTPUT_FIELD_NAMES:
        new, k = name, 2
        while new.lower() in taken:
            new = f"{name}_{k}"
            k += 1
        taken.add(new.lower())
        mapping[name] = new
    return mapping


def zoom_scale_for(accuracy: Optional[str]) -> float:
    """Map scale to show an answer of this accuracy at."""
    return {
        "rooftop": 1500.0,
        "address_point": 1500.0,
        "parcel": 2000.0,
        "inside_parcel": 1500.0,
        "nearest_address": 1500.0,
        "range": 4000.0,
        "nearest_street": 4000.0,
        "street": 10000.0,
        "zip": 75000.0,
        "city": 100000.0,
    }.get(accuracy or "", 5000.0)


def describe(answer: Mapping[str, Any]) -> str:
    """One line for the search bar and messages: accuracy, confidence and notes."""
    bits = [str(answer.get("code") or "")]
    if answer.get("accuracy"):
        bits.append(str(answer["accuracy"]))
    conf = _num(answer.get("confidence"))
    if conf is not None:
        bits.append(f"confidence {conf:.2f}")
    if answer.get("notes"):
        bits.append("notes: " + ", ".join(answer["notes"]))
    return " - ".join(b for b in bits if b)


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
