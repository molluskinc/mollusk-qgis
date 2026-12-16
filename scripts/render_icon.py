"""Renders mollusk_geocoder/icon.svg to icon.png (run inside a QGIS/Qt environment: make icon)."""

import os
import sys

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QGuiApplication, QImage, QPainter
from qgis.PyQt.QtSvg import QSvgRenderer

here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mollusk_geocoder")
app = QGuiApplication(sys.argv)
size = int(sys.argv[1]) if len(sys.argv) > 1 else 64
fmt = getattr(QImage, "Format_ARGB32", None) or QImage.Format.Format_ARGB32
img = QImage(size, size, fmt)
img.fill(getattr(Qt, "transparent", None) or Qt.GlobalColor.transparent)
p = QPainter(img)
QSvgRenderer(os.path.join(here, "icon.svg")).render(p)
p.end()
out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "icon.png")
img.save(out)
print("wrote", out)
