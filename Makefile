# Mollusk Geocoder QGIS plugin.
#   make test         pure-Python tests (no QGIS needed)
#   make test-qgis    all tests inside the official QGIS Docker image (QGIS_IMAGE=qgis/qgis:ltr by default)
#   make zip          the release ZIP in dist/, as plugins.qgis.org and "Install from ZIP" take it
#   make lint         ruff

PLUGIN := mollusk_geocoder
VERSION := $(shell sed -n 's/^version=//p' $(PLUGIN)/metadata.txt)
QGIS_IMAGE ?= qgis/qgis:ltr
PYTHON ?= python3

.PHONY: test test-qgis zip lint clean icon

test:
	$(PYTHON) -m pytest tests/core

test-qgis:
	docker run --rm -v "$(CURDIR)":/src -w /src -e QT_QPA_PLATFORM=offscreen -e PYTHONDONTWRITEBYTECODE=1 $(QGIS_IMAGE) \
	  sh -c 'scripts/qgis_test_deps.sh && python3 -m pytest -p no:cacheprovider tests'

zip:
	$(PYTHON) scripts/build_zip.py

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .

icon:
	docker run --rm -v "$(CURDIR)":/src -e QT_QPA_PLATFORM=offscreen $(QGIS_IMAGE) python3 /src/scripts/render_icon.py 64

clean:
	rm -rf dist build .pytest_cache
