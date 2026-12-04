"""Helpers for reading and validating environment configuration."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off"}

# Hostnames, IPv4 addresses, bracketed IPv6, and Django's leading-dot wildcard.
HOST_PATTERN = re.compile(
    r"^(\.?[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?|\[[0-9A-Fa-f:.]+\])$"
)


def get_secret_key(environ=os.environ):
    value = environ.get("DJANGO_SECRET_KEY", "").strip()
    if not value:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY is not set. Generate one with: python -c "
            "'from django.core.management.utils import get_random_secret_key; "
            "print(get_random_secret_key())' and export it before running."
        )
    return value


def get_debug(environ=os.environ):
    """Return DJANGO_DEBUG as a bool; unset means False."""
    raw = environ.get("DJANGO_DEBUG")
    if raw is None or not raw.strip():
        return False
    value = raw.strip().lower()
    if value in TRUE_VALUES:
        return True
    if value in FALSE_VALUES:
        return False
    raise ImproperlyConfigured(
        f"DJANGO_DEBUG has invalid value {raw!r}. Use one of: "
        + ", ".join(sorted(TRUE_VALUES | FALSE_VALUES))
        + "."
    )


def get_allowed_hosts(environ=os.environ):
    """Return DJANGO_ALLOWED_HOSTS as a list of validated, comma-separated hosts."""
    raw = environ.get("DJANGO_ALLOWED_HOSTS", "")
    hosts = [host.strip() for host in raw.split(",") if host.strip()]
    invalid = [host for host in hosts if not HOST_PATTERN.match(host)]
    if invalid:
        raise ImproperlyConfigured(
            "DJANGO_ALLOWED_HOSTS contains invalid entries: "
            + ", ".join(repr(host) for host in invalid)
            + ". Provide comma-separated hostnames or IP addresses without "
            "schemes, ports, or paths."
        )
    return hosts


def get_path(name, default, base_dir, environ=os.environ):
    """Return an optional path variable; relative paths resolve against base_dir."""
    raw = environ.get(name, "").strip()
    if not raw:
        return Path(default)
    path = Path(raw).expanduser()
    return path if path.is_absolute() else Path(base_dir) / path


def get_google_drive(environ=os.environ):
    """Return the Google settings as a dict, validating the combination.

    All four unset means Drive is not configured. The client ID and secret alone
    are valid, because drive_authorize needs them before the token and folder exist.
    """
    names = {
        "client_id": "GOOGLE_OAUTH_CLIENT_ID",
        "client_secret": "GOOGLE_OAUTH_CLIENT_SECRET",
        "refresh_token": "GOOGLE_DRIVE_REFRESH_TOKEN",
        "folder_id": "GOOGLE_DRIVE_FOLDER_ID",
    }
    config = {key: environ.get(name, "").strip() for key, name in names.items()}
    if (config["refresh_token"] or config["folder_id"]) and not (
        config["client_id"] and config["client_secret"]
    ):
        raise ImproperlyConfigured(
            "GOOGLE_DRIVE_REFRESH_TOKEN or GOOGLE_DRIVE_FOLDER_ID is set without "
            "both GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET."
        )
    return config


def get_phone_base_url(environ=os.environ):
    """Return HEIRLOOM_PHONE_BASE_URL without a trailing slash, or "" if unset."""
    raw = environ.get("HEIRLOOM_PHONE_BASE_URL", "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        parts = None
    if (
        parts is None
        or parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ImproperlyConfigured(
            f"HEIRLOOM_PHONE_BASE_URL has invalid value {raw!r}. Use an http or "
            "https URL with no path, such as http://192.168.1.20:8000."
        )
    return raw.rstrip("/")
