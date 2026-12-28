"""Tests inside QGIS (run in the qgis/qgis Docker images). The API is a local fake server; QGIS's own
network stack (QgsBlockingNetworkRequest) talks to it."""

import configparser
import os

import processing
import pytest
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsFeedback,
    QgsGeometry,
    QgsPointXY,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsRectangle,
    QgsSettings,
    QgsVectorLayer,
)

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def address_layer(addresses):
    layer = QgsVectorLayer("None?field=id:integer&field=addr:string&field=mg_code:string", "addr", "memory")
    feats = []
    for i, a in enumerate(addresses):
        f = QgsFeature(layer.fields())
        f.setAttributes([i, a, "keep"])
        feats.append(f)
    layer.dataProvider().addFeatures(feats)
    return layer


def parts_layer(rows):
    layer = QgsVectorLayer(
        "None?field=street:string&field=city:string&field=state:string&field=zip:integer", "parts", "memory"
    )
    feats = []
    for r in rows:
        f = QgsFeature(layer.fields())
        f.setAttributes(list(r))
        feats.append(f)
    layer.dataProvider().addFeatures(feats)
    return layer


# -- metadata, plugin load --------------------------------------------------------------------------------


def test_metadata_has_what_the_plugin_repository_requires():
    cp = configparser.ConfigParser()
    cp.read(os.path.join(ROOT, "mollusk_geocoder", "metadata.txt"), encoding="utf-8")
    g = cp["general"]
    for key in ("name", "qgisMinimumVersion", "description", "about", "version", "author", "email", "repository"):
        assert g.get(key), key
    assert g["name"] == "Mollusk Geocoder" and g["author"] == "Mollusk, Inc."
    assert g["repository"] == "https://github.com/molluskinc/mollusk-qgis"
    assert os.path.exists(os.path.join(ROOT, "mollusk_geocoder", g["icon"]))
    assert os.path.exists(os.path.join(ROOT, "mollusk_geocoder", "LICENSE"))


def test_plugin_loads_and_unloads():
    from qgis.testing.mocked import get_iface

    import mollusk_geocoder

    iface = get_iface()
    plugin = mollusk_geocoder.classFactory(iface)
    plugin.initGui()
    reg = QgsApplication.processingRegistry()
    assert reg.providerById("mollusk") is not None
    assert reg.algorithmById("mollusk:geocodetable") is not None
    assert reg.algorithmById("mollusk:reversegeocodepoints") is not None
    assert plugin.locator_filter is not None and plugin.locator_filter.prefix() == "mg"
    plugin.unload()
    assert reg.providerById("mollusk") is None


# -- the key: only in the authentication database ------------------------------------------------------------


def test_api_key_stored_encrypted_not_in_settings():
    from mollusk_geocoder import settings

    secret = "mgk_live_supersecret_123"
    authcfg = settings.save_api_key(secret)
    assert authcfg and settings.stored_authcfg() == authcfg
    s = QgsSettings()
    s.sync()
    for k in s.allKeys():
        assert secret not in str(s.value(k)), k
    with open(s.fileName(), encoding="utf-8", errors="replace") as f:
        assert secret not in f.read()
    key, source = settings.load_api_key()
    assert key == secret and authcfg in source
    # saving again updates the same configuration
    assert settings.save_api_key("mgk_live_other") == authcfg
    assert settings.load_api_key()[0] == "mgk_live_other"
    settings.clear_api_key()
    assert settings.stored_authcfg() == ""
    assert settings.load_api_key() == ("", "")


# -- Geocode table -----------------------------------------------------------------------------------------


def test_geocode_table_single_field(server, provider, api_key):
    addrs = [f"{i} Main St, Springfield, ZZ 00001" for i in range(25)] + ["", "7 NOMATCH Rd, Springfield, ZZ"]
    layer = address_layer(addrs)
    res = processing.run("mollusk:geocodetable", {"INPUT": layer, "ADDRESS_FIELD": "addr", "OUTPUT": "memory:"})
    out = res["OUTPUT"]
    assert res["RECORDS"] == 26
    assert out.featureCount() == 27
    assert out.crs().authid() == "EPSG:4326"
    names = out.fields().names()
    assert names[:3] == ["id", "addr", "mg_code"]
    assert "mg_code_2" in names and "mg_accuracy" in names and "mg_formatted" in names and "mg_notes" in names
    feats = sorted(out.getFeatures(), key=lambda f: f["id"])
    ok = feats[0]
    assert ok["mg_code"] == "keep" and ok["mg_code_2"] == "OK" and ok["mg_accuracy"] == "rooftop"
    assert ok["mg_confidence"] == pytest.approx(0.95)
    assert names[-1] == "mg_h3" and ok["mg_h3"] == "8f489e464c15925"
    assert ok.geometry().asPoint().y() == pytest.approx(30.0)
    empty = feats[25]
    assert empty["mg_error"] == "empty_input" and empty.geometry().isNull()
    nomatch = feats[26]
    assert nomatch["mg_code_2"] == "NO_MATCH" and nomatch["mg_notes"] == "unknown_street"
    assert nomatch.geometry().isNull()

    reqs = server.requests()
    assert reqs[0]["path"] == "/v1/usage"
    bulk = [r for r in reqs if r["path"] == "/v1/geocode/bulk"]
    assert [len(r["payload"]["addresses"]) for r in bulk] == [20, 6]  # two seconds of the free rate
    assert all(r["auth"] == f"Bearer {api_key}" for r in reqs)
    assert reqs[0]["client"].startswith("mollusk-qgis/") and "QGIS/" in reqs[0]["client"]


def test_geocode_table_parts(server, provider, api_key):
    layer = parts_layer([("10 Main St", "Springfield", "ZZ", 1), ("12 Main St", None, "ZZ", None)])
    res = processing.run(
        "mollusk:geocodetable",
        {
            "INPUT": layer,
            "STREET_FIELD": "street",
            "CITY_FIELD": "city",
            "STATE_FIELD": "state",
            "ZIP_FIELD": "zip",
            "OUTPUT": "memory:",
        },
    )
    assert res["OUTPUT"].featureCount() == 2
    bulk = [r for r in server.requests() if r["path"] == "/v1/geocode/bulk"]
    items = bulk[0]["payload"]["addresses"]
    assert items[0] == {"street": "10 Main St", "city": "Springfield", "state": "ZZ", "zip": "1", "id": "0"}
    assert items[1] == {"street": "12 Main St", "state": "ZZ", "id": "1"}


def test_geocode_table_429_is_waited_out(server, provider, api_key):
    layer = address_layer(["1 RATE429 St, Springfield, ZZ", "2 Main St, Springfield, ZZ"])
    res = processing.run("mollusk:geocodetable", {"INPUT": layer, "ADDRESS_FIELD": "addr", "OUTPUT": "memory:"})
    assert res["OUTPUT"].featureCount() == 2
    statuses = [r["status"] for r in server.requests() if r["path"] == "/v1/geocode/bulk"]
    assert statuses == [429, 200]


def test_geocode_table_estimate_only_sends_nothing(server, provider, api_key):
    layer = address_layer(["1 Main St, Springfield, ZZ", "", "3 Main St, Springfield, ZZ"])
    res = processing.run(
        "mollusk:geocodetable",
        {"INPUT": layer, "ADDRESS_FIELD": "addr", "ESTIMATE_ONLY": True, "OUTPUT": "memory:"},
    )
    assert res["RECORDS"] == 2
    assert [r["path"] for r in server.requests()] == ["/v1/usage"]


def test_geocode_table_stops_before_start_when_quota_too_small(low_quota_server, provider, api_key):
    from mollusk_geocoder import settings

    settings.save_api_key("mgk_live_quota_test")  # a live key: the quota applies
    layer = address_layer([f"{i} Main St, Springfield, ZZ" for i in range(5)])
    with pytest.raises(QgsProcessingException) as ei:
        processing.run("mollusk:geocodetable", {"INPUT": layer, "ADDRESS_FIELD": "addr", "OUTPUT": "memory:"})
    assert "left this month" in str(ei.value)
    assert all(r["path"] == "/v1/usage" for r in low_quota_server.requests())


def test_geocode_table_parameter_check(provider, api_key):
    layer = parts_layer([("10 Main St", "Springfield", "ZZ", 1)])
    with pytest.raises(QgsProcessingException):
        processing.run("mollusk:geocodetable", {"INPUT": layer, "STATE_FIELD": "state", "OUTPUT": "memory:"})


class _Feedback(QgsProcessingFeedback):
    def __init__(self):
        super().__init__()
        self.errors = []

    def reportError(self, error, fatalError=False):  # noqa: N802, N803
        self.errors.append(error)


def test_no_key_is_a_clear_error(provider):
    layer = address_layer(["1 Main St"])
    fb = _Feedback()
    with pytest.raises(QgsProcessingException):
        processing.run(
            "mollusk:geocodetable", {"INPUT": layer, "ADDRESS_FIELD": "addr", "OUTPUT": "memory:"}, feedback=fb
        )
    assert any("No API key" in e for e in fb.errors)


# -- Reverse geocode points ----------------------------------------------------------------------------------


def test_reverse_points_from_web_mercator(server, provider, api_key):
    layer = QgsVectorLayer("Point?crs=EPSG:3857&field=name:string", "pts", "memory")
    f = QgsFeature(layer.fields())
    f.setAttributes(["a"])
    f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(-10801469.34, 3503549.84)))  # about -97.03, 30.0
    g = QgsFeature(layer.fields())
    g.setAttributes(["empty"])
    layer.dataProvider().addFeatures([f, g])
    res = processing.run("mollusk:reversegeocodepoints", {"INPUT": layer, "INSIDE_PARCEL": True, "OUTPUT": "memory:"})
    out = res["OUTPUT"]
    assert out.crs().authid() == "EPSG:3857" and out.featureCount() == 2
    feats = {x["name"]: x for x in out.getFeatures()}
    a = feats["a"]
    assert a["mg_accuracy"] == "nearest_address" and a["mg_distance_m"] == pytest.approx(3.5)
    assert a["mg_lat"] == pytest.approx(30.0, abs=0.01) and a["mg_lon"] == pytest.approx(-97.03, abs=0.01)
    assert a["mg_h3"] == "8f489e464c15925"
    assert a.geometry().asPoint().x() == pytest.approx(-10801469.34)
    assert feats["empty"]["mg_error"] == "empty_input"
    bulk = [r for r in server.requests() if r["path"] == "/v1/reverse/bulk"]
    assert bulk[0]["payload"]["inside_parcel"] is True and len(bulk[0]["payload"]["points"]) == 1


# -- Search bar -----------------------------------------------------------------------------------------------


class _Collector:
    def __init__(self, flt):
        self.results = []
        flt.resultFetched.connect(self.results.append)


def _user_data(r):
    import json

    return json.loads(r.userData() if callable(getattr(r, "userData", None)) else r.userData)


def test_locator_geocodes_and_zooms(server, api_key):
    from qgis.gui import QgsMapCanvas
    from qgis.testing.mocked import get_iface

    from mollusk_geocoder.locator import MolluskLocatorFilter

    iface = get_iface()
    canvas = QgsMapCanvas()
    canvas.resize(400, 400)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    canvas.setExtent(QgsRectangle(-11e6, 3.4e6, -10.5e6, 3.6e6))
    iface.mapCanvas.return_value = canvas
    base = MolluskLocatorFilter(iface, lambda: api_key)
    flt = base.clone()
    col = _Collector(flt)
    flt.fetchResults("ab", None, QgsFeedback())
    assert col.results == []  # too short: nothing sent
    flt.fetchResults("10 Main St, Springfield, ZZ 00001", None, QgsFeedback())
    assert len(col.results) == 1
    r = col.results[0]
    assert r.displayString == "10 Main St, Springfield, ZZ 00001"
    assert "rooftop" in r.description
    flt.triggerResult(r)
    c = canvas.center()
    assert c.x() == pytest.approx(-10797990.0, abs=50) and c.y() == pytest.approx(3503549.8, abs=50)
    assert canvas.scale() == pytest.approx(1500, rel=0.2)


def test_locator_ambiguous_lists_candidates(server, api_key):
    from qgis.testing.mocked import get_iface

    from mollusk_geocoder.locator import MolluskLocatorFilter

    base = MolluskLocatorFilter(get_iface(), lambda: api_key)
    flt = base.clone()
    col = _Collector(flt)
    flt.fetchResults("AMBIG", None, QgsFeedback())
    assert len(col.results) == 2
    assert _user_data(col.results[0])["candidate_id"].startswith("c1.ZZ.99001")


def test_locator_without_key_says_so():
    from qgis.testing.mocked import get_iface

    from mollusk_geocoder.locator import MolluskLocatorFilter

    base = MolluskLocatorFilter(get_iface(), lambda: "")
    flt = base.clone()
    col = _Collector(flt)
    flt.fetchResults("10 Main St, Springfield", None, QgsFeedback())
    assert len(col.results) == 1 and "API key" in col.results[0].displayString


# -- Settings dialog -----------------------------------------------------------------------------------------


def test_settings_dialog_saves_key(server):
    from mollusk_geocoder import settings
    from mollusk_geocoder.settings_dialog import SettingsDialog

    saved = []
    dlg = SettingsDialog(on_saved=lambda: saved.append(1))
    dlg.key_edit.setText("mgk_test_from_dialog")
    dlg.test_key()
    assert "The key works" in dlg.status.text()
    dlg.save()
    assert saved and settings.load_api_key()[0] == "mgk_test_from_dialog"
    dlg.clear_key()
    assert settings.load_api_key() == ("", "")


# -- the release ZIP, loaded the way QGIS loads an installed plugin --------------------------------------------


def test_release_zip_loads_with_qgis_plugin_loader(tmp_path):
    import glob
    import subprocess
    import sys
    import zipfile

    subprocess.check_call([sys.executable, os.path.join(ROOT, "scripts", "build_zip.py")])
    (zpath,) = glob.glob(os.path.join(ROOT, "dist", "mollusk_geocoder-*.zip"))
    plugins_dir = tmp_path / "plugins"
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        assert all(n.startswith("mollusk_geocoder/") for n in names)
        assert not any("test" in n or n.endswith(".pyc") for n in names)
        z.extractall(plugins_dir)

    import qgis.utils
    from qgis.testing.mocked import get_iface

    qgis.utils.iface = get_iface()
    saved = [m for m in list(sys.modules) if m == "mollusk_geocoder" or m.startswith("mollusk_geocoder.")]
    stash = {m: sys.modules.pop(m) for m in saved}  # load the extracted copy, not the source tree
    sys.path.insert(0, str(plugins_dir))
    try:
        assert qgis.utils.loadPlugin("mollusk_geocoder")
        assert qgis.utils.startPlugin("mollusk_geocoder")
        loaded = sys.modules["mollusk_geocoder"].__file__
        assert loaded.startswith(str(plugins_dir)), loaded
        assert QgsApplication.processingRegistry().algorithmById("mollusk:geocodetable") is not None
        if hasattr(qgis.utils, "_plugin_modules"):  # filled by QGIS's import hook, which tests do not install
            qgis.utils._plugin_modules.setdefault("mollusk_geocoder", set())
        assert qgis.utils.unloadPlugin("mollusk_geocoder")
    finally:
        sys.path.remove(str(plugins_dir))
        for m in [m for m in list(sys.modules) if m == "mollusk_geocoder" or m.startswith("mollusk_geocoder.")]:
            del sys.modules[m]
        sys.modules.update(stash)


# -- opt-in: the real API with a test key (never counted) -------------------------------------------------------


@pytest.mark.skipif(not os.environ.get("MOLLUSK_LIVE_TEST_KEY"), reason="set MOLLUSK_LIVE_TEST_KEY=mgk_test_...")
def test_live_api_with_test_key(monkeypatch):
    from mollusk_geocoder import network

    monkeypatch.delenv("MOLLUSK_BASE_URL", raising=False)
    key = os.environ["MOLLUSK_LIVE_TEST_KEY"]
    assert key.startswith("mgk_test_"), "use a test key: it is never counted"
    client = network.make_client(key)
    answer = client.geocode({"address": "10 Main St, Springfield, ZZ 00001"})
    assert answer["code"] in ("OK", "APPROXIMATE")
    results = client.geocode_bulk([{"id": "1", "address": "10 Main St, Springfield, ZZ 00001"}])
    assert results[0]["id"] == "1"
    assert client.last_rate.rate_limit
