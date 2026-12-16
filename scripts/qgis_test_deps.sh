#!/bin/sh
# Makes sure pytest is there in a qgis/qgis image (older images do not ship it).
set -e
python3 -c "import pytest" 2>/dev/null && exit 0
pip3 install --quiet pytest 2>/dev/null || pip3 install --quiet --break-system-packages pytest
