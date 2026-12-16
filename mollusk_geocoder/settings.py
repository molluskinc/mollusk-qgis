"""Plugin settings. The API key lives only in QGIS's encrypted authentication database (QgsAuthManager);
QgsSettings holds only the id of that authentication configuration and the (non-secret) API URL."""

from __future__ import annotations

import configparser
import os
from typing import Optional, Tuple

from qgis.core import QgsApplication, QgsAuthMethodConfig, QgsSettings

from .core.api import DEFAULT_BASE_URL

KEY_AUTHCFG = "mollusk_geocoder/authcfg"
KEY_BASE_URL = "mollusk_geocoder/base_url"
AUTH_NAME = "Mollusk Geocoder API key"
AUTH_METHOD = "Basic"  # always available; the key is its password, the username is a fixed label
AUTH_USERNAME = "mollusk-api-key"

_here = os.path.dirname(__file__)


def _read_version() -> str:
    cp = configparser.ConfigParser()
    cp.read(os.path.join(_here, "metadata.txt"), encoding="utf-8")
    return cp.get("general", "version", fallback="0")


PLUGIN_VERSION = _read_version()
ICON_PATH = os.path.join(_here, "icon.svg")


def base_url() -> str:
    """The API URL: MOLLUSK_BASE_URL, else the setting, else production."""
    env = os.environ.get("MOLLUSK_BASE_URL")
    if env:
        return env.rstrip("/")
    value = QgsSettings().value(KEY_BASE_URL, "", type=str)
    return (value or DEFAULT_BASE_URL).rstrip("/")


def set_base_url(url: str) -> None:
    url = (url or "").strip().rstrip("/")
    if not url or url == DEFAULT_BASE_URL:
        QgsSettings().remove(KEY_BASE_URL)
    else:
        QgsSettings().setValue(KEY_BASE_URL, url)


def stored_authcfg() -> str:
    return QgsSettings().value(KEY_AUTHCFG, "", type=str) or ""


def _auth_manager():
    am = QgsApplication.authManager()
    if am is None or am.isDisabled():
        raise RuntimeError(
            "The QGIS authentication system is not available, so the API key cannot be stored securely. "
            "See Settings > Options > Authentication."
        )
    return am


def save_api_key(api_key: str) -> str:
    """Stores the key in the authentication database (encrypted with the master password, which QGIS asks for
    if it is not set yet) and remembers its configuration id. Returns that id."""
    api_key = (api_key or "").strip()
    if not api_key:
        raise ValueError("Empty API key.")
    am = _auth_manager()
    cfg = QgsAuthMethodConfig(AUTH_METHOD)
    cfg.setName(AUTH_NAME)
    cfg.setUri(DEFAULT_BASE_URL)
    cfg.setConfig("username", AUTH_USERNAME)
    cfg.setConfig("password", api_key)
    existing = stored_authcfg()
    if existing and existing in am.configIds():
        cfg.setId(existing)
        ok = am.updateAuthenticationConfig(cfg)
        authcfg = existing
    else:
        res = am.storeAuthenticationConfig(cfg)
        ok = res[0] if isinstance(res, tuple) else res
        if isinstance(res, tuple) and len(res) > 1 and hasattr(res[1], "id"):
            cfg = res[1]
        authcfg = cfg.id()
    if not ok or not authcfg:
        raise RuntimeError("QGIS could not store the API key (is the master password set?).")
    QgsSettings().setValue(KEY_AUTHCFG, authcfg)
    return authcfg


def load_api_key(authcfg: Optional[str] = None) -> Tuple[str, str]:
    """(api key, where it came from). Order: the given auth config, the plugin's stored one, MOLLUSK_API_KEY.
    Call it on the main thread: QGIS may ask for the master password."""
    for cfg_id in (authcfg, stored_authcfg()):
        if not cfg_id:
            continue
        am = _auth_manager()
        cfg = QgsAuthMethodConfig()
        res = am.loadAuthenticationConfig(cfg_id, cfg, True)
        ok = res[0] if isinstance(res, tuple) else res
        if isinstance(res, tuple) and len(res) > 1 and hasattr(res[1], "config"):
            cfg = res[1]
        if ok:
            key = (cfg.config("password") or "").strip()
            if key:
                return key, f"authentication configuration {cfg_id}"
    env = os.environ.get("MOLLUSK_API_KEY", "").strip()
    if env:
        return env, "environment variable MOLLUSK_API_KEY"
    return "", ""


def clear_api_key() -> None:
    existing = stored_authcfg()
    if existing:
        try:
            _auth_manager().removeAuthenticationConfig(existing)
        except RuntimeError:
            pass
    QgsSettings().remove(KEY_AUTHCFG)
