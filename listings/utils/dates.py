from datetime import date, datetime

from django.utils import timezone
from persiantools.jdatetime import JalaliDate, JalaliDateTime


DEFAULT_JALALI_DATE_FORMAT = "%d %B %Y"


def _as_local_date(value):
    """Return a date/datetime's calendar date in Django's active time zone."""
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value, timezone.get_current_timezone())
        else:
            value = timezone.localtime(value)
        return value.date()

    if isinstance(value, date):
        return value

    return None


def format_jalali_date(value, date_format=DEFAULT_JALALI_DATE_FORMAT):
    """
    Format a Python date or datetime using the Jalali calendar and Persian locale.

    Aware datetimes are converted to Django's active time zone before the
    calendar date is calculated. Gregorian values remain unchanged in storage.
    """
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value, timezone.get_current_timezone())
        else:
            value = timezone.localtime(value)
        return JalaliDateTime(value).strftime(date_format, locale="fa")

    if isinstance(value, date):
        return JalaliDate(value).strftime(date_format, locale="fa")

    return ""


def days_since(value, today=None):
    """
    Return the number of local calendar days since a date/datetime.

    This intentionally compares dates, not elapsed 24-hour periods. Future
    timestamps are clamped to zero to avoid displaying a negative age.
    """
    created_date = _as_local_date(value)
    if created_date is None:
        return None

    reference_date = timezone.localdate() if today is None else _as_local_date(today)
    if reference_date is None:
        return None

    return max((reference_date - created_date).days, 0)
