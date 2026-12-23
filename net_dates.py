"""
Which calendar day it is for a net. A schedule's weekday, and the date on a
sign-up, are in the schedule's own time zone: at 7:30 PM Tuesday in California
it's already Wednesday in UTC. Also used by send_reminders.py, which doesn't
import anything under routers/.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def schedule_zone(schedule) -> ZoneInfo:
    try:
        return ZoneInfo(schedule.timezone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):   # it's free text
        return ZoneInfo("UTC")


def schedule_day(schedule, moment: datetime) -> date:
    """The date at `moment` (which must have a time zone) where the net is."""
    return moment.astimezone(schedule_zone(schedule)).date()
