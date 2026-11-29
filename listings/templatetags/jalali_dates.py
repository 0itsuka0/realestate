from django import template

from listings.utils.dates import days_since, format_jalali_date

register = template.Library()


@register.filter(name="jalali_date")
def jalali_date_filter(value, date_format="%d %B %Y"):
    """Render a Gregorian date/datetime as a Jalali date in Persian locale."""
    return format_jalali_date(value, date_format)


@register.filter(name="days_since")
def days_since_filter(value):
    """Return local calendar days elapsed since a date/datetime."""
    return days_since(value)
