# Changelog

## 0.1.0 (unreleased)

- Processing provider "Mollusk": Geocode table and Reverse geocode points, through the bulk endpoints in calls
  sized to the key's rate limit, with Retry-After on 429, a record estimate before the run, progress and cancel.
- Search bar filter (`mg <address>`) that zooms to the result and lists the candidates of an ambiguous answer.
- API key stored in the QGIS authentication database.
- QGIS 3.28+ (Qt5) and Qt6 builds (QGIS 4).
