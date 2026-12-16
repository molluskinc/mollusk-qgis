"""Builds dist/mollusk_geocoder-<version>.zip: one top folder, mollusk_geocoder/, with the plugin's files only
(no tests, caches or dot files), as plugins.qgis.org and Plugins > Install from ZIP expect. Checks what the
plugin repository checks: metadata fields, icon, LICENSE, no compiled files."""

from __future__ import annotations

import configparser
import os
import sys
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGIN = "mollusk_geocoder"
REQUIRED = ("name", "qgisMinimumVersion", "description", "about", "version", "author", "email", "repository")
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
SKIP_EXT = {".pyc", ".pyo", ".orig", ".rej", ".swp"}


def main() -> int:
    src = os.path.join(ROOT, PLUGIN)
    cp = configparser.ConfigParser()
    cp.read(os.path.join(src, "metadata.txt"), encoding="utf-8")
    meta = cp["general"]
    missing = [k for k in REQUIRED if not meta.get(k)]
    if missing:
        print(f"metadata.txt lacks: {', '.join(missing)}", file=sys.stderr)
        return 1
    for needed in (meta.get("icon", ""), "LICENSE", "__init__.py"):
        if not needed or not os.path.exists(os.path.join(src, needed)):
            print(f"missing {needed!r} in {PLUGIN}/", file=sys.stderr)
            return 1
    version = meta["version"]
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out = os.path.join(ROOT, "dist", f"{PLUGIN}-{version}.zip")
    names = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for fn in sorted(filenames):
                if fn.startswith(".") or os.path.splitext(fn)[1] in SKIP_EXT:
                    continue
                full = os.path.join(dirpath, fn)
                arc = os.path.join(PLUGIN, os.path.relpath(full, src))
                info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))  # reproducible
                info.external_attr = 0o644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(full, "rb") as f:
                    z.writestr(info, f.read())
                names.append(arc)
    print(f"wrote {os.path.relpath(out, ROOT)} ({len(names)} files, version {version})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
