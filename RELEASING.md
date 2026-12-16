# Releasing

The repository is private and the plugin is not on plugins.qgis.org. Publishing it is the owner's decision; these
are the steps when it is made.

## Every release

1. Set `version=` and `changelog=` in `mollusk_geocoder/metadata.txt`; add the entry to `CHANGELOG.md`.
2. CI green on `main` (lint, pure-Python tests, and the QGIS tests in 3.28, LTR and latest/Qt6).
3. `make zip` → `dist/mollusk_geocoder-<version>.zip`. Install it in a desktop QGIS from ZIP and try both
   algorithms and the search bar with a test key.
4. Tag `v<version>` and attach the ZIP to a GitHub release.

## First submission to plugins.qgis.org

1. The repository must be public first: `homepage`, `tracker` and `repository` in `metadata.txt` must open
   for anyone, and the plugin repository requires a public code repository and issue tracker.
2. An OSGeo ID (the login of plugins.qgis.org): create one at https://www.osgeo.org/community/getting-started-osgeo/osgeo_userid/
   for the account that will own the plugin (a company account, not a person's, is better for handover).
3. Log in at https://plugins.qgis.org, **Plugins → Upload a plugin**, upload the ZIP. The site checks
   `metadata.txt`, the LICENSE file and the ZIP layout (one folder, no compiled files).
4. `experimental=True` is set for the first versions: the plugin is listed only for users who tick "Show also
   experimental plugins". Set it to `False` for a release that should be offered to everyone.
5. A new plugin waits for approval by the plugin repository's reviewers (usually days); later versions of an
   approved plugin are published at upload.
6. Optional: add other OSGeo IDs as maintainers on the plugin's page, and set up token upload for CI
   (`qgis-plugin-ci`) later.

Reviewers look for: GPL-2.0-or-later compatible licence (the LICENSE file in the ZIP), no binaries, a working
homepage/tracker/repository, a clear `about` that states that an account and API key at a paid service are needed
(it does, with the free plan), and no data sent anywhere the user has not chosen.
