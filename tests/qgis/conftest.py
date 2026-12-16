"""Fixtures for the tests that need QGIS. They are skipped where qgis cannot be imported; CI runs them in the
official qgis/qgis Docker images (see .github/workflows/ci.yml and `make test-qgis`)."""

import os
import socket
import subprocess
import sys
import tempfile
import time

import pytest

qgis = pytest.importorskip("qgis.core")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.mkdtemp(prefix="mollusk-qgis-test-")
os.environ["QGIS_AUTH_DB_DIR_PATH"] = _tmp  # a fresh authentication database for the run
os.environ.pop("MOLLUSK_API_KEY", None)

from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsApplication  # noqa: E402

# Processing is a core plugin: put the core plugins folder on the path, as QGIS does.
sys.path.append(os.path.join(QgsApplication.pkgDataPath(), "python", "plugins"))
MASTER_PASSWORD = "test-master-password"


@pytest.fixture(scope="session", autouse=True)
def qgis_app():
    from qgis.core import QgsApplication

    am = QgsApplication.authManager()
    assert am.setMasterPassword(MASTER_PASSWORD, True), "could not set the master password"
    from processing.core.Processing import Processing

    Processing.initialize()
    yield APP


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    def __init__(self, remaining=199000):
        self.port = _free_port()
        fd, self.log = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        here = os.path.dirname(os.path.abspath(__file__))
        self.proc = subprocess.Popen(
            [sys.executable, os.path.join(here, "fake_server.py"), str(self.port), self.log, str(remaining)],
            stdout=subprocess.PIPE,
        )
        assert self.proc.stdout.readline().strip() == b"ready"
        self.url = f"http://127.0.0.1:{self.port}"

    def requests(self):
        import json

        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)


@pytest.fixture
def server(monkeypatch):
    s = Server()
    monkeypatch.setenv("MOLLUSK_BASE_URL", s.url)
    time.sleep(0.05)
    yield s
    s.stop()


@pytest.fixture
def low_quota_server(monkeypatch):
    s = Server(remaining=3)
    monkeypatch.setenv("MOLLUSK_BASE_URL", s.url)
    yield s
    s.stop()


@pytest.fixture
def provider():
    from qgis.core import QgsApplication

    from mollusk_geocoder.provider import MolluskProvider

    p = MolluskProvider()
    QgsApplication.processingRegistry().addProvider(p)
    yield p
    QgsApplication.processingRegistry().removeProvider(p)


@pytest.fixture
def api_key():
    from mollusk_geocoder import settings

    settings.save_api_key("mgk_test_qgis_suite")
    yield "mgk_test_qgis_suite"
    settings.clear_api_key()
