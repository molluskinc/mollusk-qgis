# Mollusk Geocoder for QGIS

A QGIS plugin for [Mollusk Geocoder](https://geocoder.mollusk.io): US addresses to points and points to
addresses, from public parcel, footprint and address data.

- **Processing Toolbox → Mollusk → Geocode table**: a table or layer of addresses to a point layer, with every
  input attribute and the match fields (precision, confidence, formatted address, notes and more).
- **Processing Toolbox → Mollusk → Reverse geocode points**: a point layer to addresses.
- **Search bar**: type `mg 10 Main St, Springfield, ZZ 00001` in the locator (Ctrl+K) to zoom to an address.

Rows go through the API's bulk endpoints in calls sized to your key's rate limit. The record estimate is logged
before each run, with progress and cancel. QGIS 3.28 or newer, Qt5 and Qt6 builds (QGIS 4). Pure Python, no extra
packages.

## Install from ZIP

1. Download `mollusk_geocoder-<version>.zip` (from a release, or build it: `make zip`, then look in `dist/`).
2. In QGIS: **Plugins → Manage and Install Plugins… → Install from ZIP**, choose the file, **Install Plugin**.
3. **Plugins → Mollusk Geocoder → Settings (API key)…**: paste your key and **Save**. **Test key** shows your
   plan and the records left this month.

Get a free API key at [accounts.mollusk.io](https://accounts.mollusk.io). A test key (`mgk_test_...`) answers from
sample data in an invented state, ZZ (`10 Main St, Springfield, ZZ 00001`), and is never counted: use it to try
the plugin.

### Where the key is kept

The key is stored in the QGIS authentication database, encrypted with your QGIS master password (QGIS asks you
to set one the first time). The plugin's settings hold only the id of that authentication configuration, never
the key. You can also pick any authentication configuration in the algorithms' **API key** parameter: the plugin
reads the password field of a Basic configuration.

For `qgis_process` and scripts without a saved key, the environment variable `MOLLUSK_API_KEY` is read as a last
resort.

## Geocode table

| Parameter | |
|---|---|
| Input table or layer | Any vector layer or table (CSV, spreadsheet, GeoPackage table, ...). |
| Whole address in one field | e.g. `10 Main St, Springfield, ZZ 00001`. |
| Street, Unit, City, County, State, ZIP | Or map the parts. Street with city, state or ZIP; street with county and state is enough. A one-line address can also be refined by the city, state or ZIP fields. |
| Only estimate | Logs the records the run would use and sends nothing. |
| API key | Empty: the key saved in Settings. |

Output: a point layer in WGS 84 (EPSG:4326) with the input attributes and these fields (a name the input already
has gets `_2`):

| Field | |
|---|---|
| `mg_code` | `OK`, `APPROXIMATE`, `AMBIGUOUS`, `NO_MATCH`, `UNSUPPORTED`, `BAD_ADDRESS` |
| `mg_accuracy` | The precision of the point: `rooftop`, `address_point`, `parcel`, `range`, `street`, `zip`, `city`. For building-level points keep `rooftop`, `address_point` and `parcel`. |
| `mg_confidence` | 0 to 1: how sure the match is (a rank, not a probability) |
| `mg_formatted` | The matched address in one line |
| `mg_notes` | Notes on the answer, comma-separated codes (see the API documentation) |
| `mg_house_number`, `mg_street`, `mg_unit`, `mg_city`, `mg_state`, `mg_zip` | The matched address's parts |
| `mg_county_fips` | 5-digit county FIPS code of the point |
| `mg_lat`, `mg_lon` | The point |
| `mg_parcel_id`, `mg_mollusk_parcel_id` | The parcel that holds the point, where known |
| `mg_corrections` | JSON: what differs between the input and the match |
| `mg_candidates` | JSON: the candidates of an `AMBIGUOUS` answer |
| `mg_error` | Why a row has no answer: `empty_input` (nothing to look up, not sent), `bad_request` (the API refused the item, not counted), `not_answered` or `internal` (sent twice without an answer, not counted) |
| `mg_h3` | The H3 cell (resolution 15) of the point, 15 lower-case hex digits; empty without a point |

Rows without a point keep their attributes and have no geometry.

## Reverse geocode points

Input: a point layer in any CRS. Output: the same points and attributes with the fields above;
`mg_accuracy` is `nearest_address`, `nearest_street` or (with **Address of the parcel at the point**)
`inside_parcel`, and `mg_distance_m` is the distance from the input point.

## Records, rate limit and batching

- Each address or point sent is one record of your plan, whatever the answer (`NO_MATCH` counts too). Rows with
  nothing to look up are not sent. Refused items and server errors are not counted.
- Before the first call the plugin logs the estimate (the rows it will send) and the records left this month
  (`GET /v1/usage`, which is free). It stops before sending anything when the month has too few records left.
- Calls hold up to two seconds of the key's rate (`X-RateLimit-Limit`), at most 1,000 items and 1 MB, and are
  paced to the rate. A `429` waits `Retry-After`; a server error is retried once; items the API marks
  `not_answered` or `internal` are sent once more.
- Cancel stops between calls (and aborts a call in flight); the output keeps the rows already done. A refused key
  or an exhausted month stops the run the same way, with the reason in the log.
- The log ends with the data attribution. Show it where you show or share the results.

## Search bar

Type `mg` and an address (at least 5 characters) in the locator. Each search is one record, so the filter runs
only with its `mg` prefix and after a pause in typing. An `AMBIGUOUS` answer lists its candidates; choosing one
looks it up (one more record) and zooms to it.

## Privacy

The plugin sends the mapped address fields (or the point coordinates) and your API key to
`https://geocoder.mollusk.io` over HTTPS, using QGIS's network settings (proxy, SSL). Other attributes stay on your
machine.

## Development

```sh
make test          # the pure-Python tests (HTTP client, batching, mapping): no QGIS needed
make test-qgis     # every test inside the official QGIS Docker image (QGIS_IMAGE=qgis/qgis:ltr by default)
make zip           # dist/mollusk_geocoder-<version>.zip
make lint
```

`mollusk_geocoder/core/` has no QGIS import; the QGIS parts (`network.py`, `settings.py`, `algorithms/`,
`locator.py`) are tested in CI inside `qgis/qgis:release-3_28`, `qgis/qgis:ltr` and `qgis/qgis:latest` (Qt6),
against a local fake of the API. `MOLLUSK_LIVE_TEST_KEY=mgk_test_...` also runs one test against the real API.

## License

GNU General Public License v2.0 or later (GPL-2.0-or-later), as plugins in the QGIS plugin repository must be.
See [LICENSE](LICENSE). Copyright (C) 2026 Mollusk, Inc.
