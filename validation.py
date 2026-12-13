"""Input validation helpers + the HttpError used everywhere to signal 400/403/404/409."""
import re
from datetime import datetime


class HttpError(Exception):
    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def is_date(s):
    if not isinstance(s, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return False
    try:
        datetime.strptime(s, "%Y-%m-%d")      # rejects 2099-02-31
        return True
    except ValueError:
        return False


def is_time(s):
    return isinstance(s, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s) is not None


def to_int(v, msg="Invalid id."):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise HttpError(400, msg)


def validate_slot(date, start, end):
    if not is_date(date):
        raise HttpError(400, "Please enter a valid date.")
    if not (is_time(start) and is_time(end)):
        raise HttpError(400, "Please enter valid start and end times (HH:MM).")
    if end <= start:
        raise HttpError(400, "End time must be after start time.")
    if datetime.strptime(f"{date} {start}", "%Y-%m-%d %H:%M") <= datetime.now():
        raise HttpError(400, "The start must be in the future.")
