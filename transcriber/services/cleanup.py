"""Decides what is old enough to remove. Reads and writes nothing."""

from datetime import datetime

from ..core.config import FOREVER, MAX_DAYS

DAY = 24 * 60 * 60
LAST_MOMENT = 2e11  # about the year 8300; a date needs room to add days
FINISHED = ("completed", "failed", "cancelled")


def _due(days: int | str, since: float, finished: float) -> float | None:
    if days == FOREVER:
        return None
    if days == 0:
        # "When it finishes" is only for jobs that finish after the rule began.
        return finished if finished >= int(since) else None
    return max(finished, since) + days * DAY


def _own(days, least: int) -> int | str:
    """The rule a job brought; one that makes no sense removes nothing."""
    return days if type(days) is int and least <= days <= MAX_DAYS else FOREVER


def expiry(
    record: dict,
    media_rule: tuple[int | str, float],
    job_rule: tuple[int | str, float],
) -> tuple[float | None, float | None]:
    """When the media and the whole job may be removed; None is never."""
    if record["status"] not in FINISHED or record.get("keep") or record.get("legacy_file"):
        return None, None
    try:
        moment = datetime.fromisoformat(record["finished_at"])
        finished = moment.timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None, None
    if moment.year > 9000:  # no room left to add days
        return None, None
    own = record.get("retention")
    own = own if isinstance(own, dict) else {}
    media_rule = (_own(own["media_days"], 0), 0) if "media_days" in own else media_rule
    job_rule = (_own(own["job_days"], 1), 0) if "job_days" in own else job_rule
    media = _due(*media_rule, finished)
    if media is not None and media_rule[0] == 0 and record["status"] != "completed":
        media = finished + DAY  # time to try again
    callback = record.get("callback")
    waiting = isinstance(callback, dict) and callback.get("status") == "pending"
    if record.get("edited") or waiting:
        return media, None
    # The other system needs time to fetch the text, also when it was told late.
    told = callback.get("ended_at", 0) if isinstance(callback, dict) else 0
    translated = record.get("translated_at", 0)
    sane = type(translated) in (int, float) and 0 <= translated < LAST_MOMENT
    translated = translated if sane else 0
    return media, _due(*job_rule, max(finished, told, translated))
