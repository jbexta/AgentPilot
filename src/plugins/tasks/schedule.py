"""UTC schedule storage, with wall-clock recurrence in the originating zone."""
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr
from dateutil.tz import resolve_imaginary, tzlocal

UTC = timezone.utc
STAMP = '%Y%m%dT%H%M%S'
START = re.compile(r'DTSTART:(\d{8}T\d{6}Z?)')


def task_zone(name=None):
    if name is None:
        from gui import system
        name = getattr(system.manager, 'config', {}).get('system.timezone', 'Local')
    if name == 'Local':
        from PySide6.QtCore import QTimeZone
        name = bytes(QTimeZone.systemTimeZoneId()).decode()
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return tzlocal()


def utc_stamp(dt):
    return dt.astimezone(UTC).strftime(STAMP + 'Z')


def read_stamp(stamp, zone):
    if stamp.endswith('Z'):
        return datetime.strptime(stamp[:-1], STAMP).replace(tzinfo=UTC)
    local = datetime.strptime(stamp, STAMP).replace(tzinfo=zone)
    return resolve_imaginary(local)


def normalize(text, zone):
    """Convert floating times from the editor or the natural-language block."""
    return re.sub(r'(DTSTART:|UNTIL=)(\d{8}T\d{6}Z?)',
                  lambda m: m[1] + utc_stamp(read_stamp(m[2], zone)), text)


def rule_for(text, zone_name=None, since=None):
    match = START.search(text)
    if re.search(r'(?:^|[;:])INTERVAL=(?:0+|-\d+)(?:;|$)', text, re.MULTILINE):
        raise ValueError('Invalid recurrence interval')
    if not match:
        return rrulestr(normalize(text, UTC), dtstart=datetime.now(UTC))
    zone = task_zone(zone_name or ('UTC' if match[1].endswith('Z') else 'Local'))
    start = read_stamp(match[1], zone).astimezone(zone)
    body = normalize(START.sub('', text).strip(), zone)
    # Avoid replaying years of simple high-frequency schedules. Preserve
    # the interval phase and the number of remaining occurrences.
    freq = re.search(r'FREQ=(SECONDLY|MINUTELY|HOURLY|DAILY|WEEKLY)', body)
    interval = re.search(r'(?:^|[;:])INTERVAL=(\d+)', body)
    count = re.search(r'COUNT=(\d+)', body)
    simple = 'BY' not in body
    can_skip = simple or (not count and freq and freq[1] in ('SECONDLY', 'MINUTELY', 'HOURLY'))
    if since and freq and can_skip and since > start:
        seconds = dict(SECONDLY=1, MINUTELY=60, HOURLY=3600, DAILY=86400, WEEKLY=604800)
        step = timedelta(seconds=seconds[freq[1]] * (int(interval[1]) if interval else 1))
        skip = max(0, (since.astimezone(zone) - start) // step - 1)
        if count:
            skip = min(skip, max(0, int(count[1]) - 1))
            body = body.replace(count[0], f'COUNT={int(count[1]) - skip}')
        start += step * skip
    return rrulestr(body, dtstart=start)


def occurrences(text, zone_name, begin, end, display_zone):
    """First occurrence on each visible day, in the calendar's timezone."""
    cursor = begin
    # For dense unrestricted rules seek directly to the next visible day.
    # Sparse rules share one iterator so a historical COUNT is only consumed once.
    dense = (START.search(text) and re.search(r'FREQ=(SECONDLY|MINUTELY|HOURLY)(?:;|$)', text)
             and ('BY' not in text or 'COUNT=' not in text))
    rule = rule_for(text, zone_name, cursor)
    stream = rule.xafter(cursor, inc=True)
    seen = None
    while (dt := next(stream, None)) is not None:
        local = dt.astimezone(UTC).astimezone(display_zone)
        if local.astimezone(UTC) >= end.astimezone(UTC):
            return
        if local.date() != seen:
            seen = local.date()
            yield local
        if dense:
            cursor = datetime.combine(seen + timedelta(days=1), datetime.min.time(), display_zone)
            if cursor >= end:
                return
            stream = rule_for(text, zone_name, cursor).xafter(cursor, inc=True)
