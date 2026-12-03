"""Helpers for reading and validating environment configuration."""

import os
import re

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
