"""Partial-date validation and bounds shared by Item date fields."""

import calendar
import datetime
import re

from django.core.exceptions import ValidationError

MIN_YEAR = 1
MAX_YEAR = 9999


def validate_partial_date(year, month, day):
    """Raise ValidationError unless the components form a valid partial date.

    Allowed shapes: nothing, year, year+month, or year+month+day.
    """
    if year is None and month is None and day is None:
        return
    if year is None:
        raise ValidationError("A year is required when a month or day is given.")
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise ValidationError(f"Year must be between {MIN_YEAR} and {MAX_YEAR}.")
    if month is None:
        if day is not None:
            raise ValidationError("A month is required when a day is given.")
        return
    if not 1 <= month <= 12:
        raise ValidationError("Month must be between 1 and 12.")
    if day is None:
        return
    last_day = calendar.monthrange(year, month)[1]
    if not 1 <= day <= last_day:
        raise ValidationError(
            f"Day must be between 1 and {last_day} for {year}-{month:02d}."
        )


_PARTIAL_DATE = re.compile(r"^(\d{1,4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$")


def parse_partial_date(text):
    """Parse YYYY, YYYY-MM or YYYY-MM-DD into (year, month, day) components.

    Raises ValidationError for unrecognised text or an invalid calendar date.
    """
    match = _PARTIAL_DATE.match(text.strip())
    if match is None:
        raise ValidationError("Enter a date as YYYY, YYYY-MM or YYYY-MM-DD.")
    parts = tuple(int(g) if g is not None else None for g in match.groups())
    validate_partial_date(*parts)
    return parts


def date_bounds(year, month, day):
    """Return (earliest, latest) dates for a partial date, or (None, None)."""
    validate_partial_date(year, month, day)
    if year is None:
        return None, None
    if month is None:
        return datetime.date(year, 1, 1), datetime.date(year, 12, 31)
    if day is None:
        last_day = calendar.monthrange(year, month)[1]
        return datetime.date(year, month, 1), datetime.date(year, month, last_day)
    exact = datetime.date(year, month, day)
    return exact, exact


def format_partial_date(year, month, day):
    """Display a partial date at its entered precision (e.g. 1950, 1950-03)."""
    if year is None:
        return ""
    if month is None:
        return f"{year:04d}"
    if day is None:
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}"
