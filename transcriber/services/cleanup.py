"""Decides what is old enough to remove. Reads and writes nothing."""

from datetime import datetime

from ..core.config import FOREVER

DAY = 24 * 60 * 60
FINISHED = ("completed", "failed", "cancelled")


def _due(days: int | str, since: float, finished: float) -> float | None:
    if days == FOREVER:
        return None
    if days == 0:
        # "When it finishes" is only for jobs that finish after the rule began.
        return finished if finished >= int(since) else None
    return max(finished, since) + days * DAY


def expiry(
    record: dict,
    media_rule: tuple[int | str, float],
    job_rule: tuple[int | str, float],
    grace: bool = True,
) -> tuple[float | None, float | None]:
    """When the media and the whole job may be removed; None is never."""
    if record["status"] not in FINISHED or record.get("keep") or record.get("legacy_file"):
        return None, None
    finished = datetime.fromisoformat(record["finished_at"]).timestamp()
    own = record.get("retention") or {}
    media_rule = (own["media_days"], 0) if "media_days" in own else media_rule
    job_rule = (own["job_days"], 0) if "job_days" in own else job_rule
    media = _due(*media_rule, finished)
    if grace and media is not None and media_rule[0] == 0 and record["status"] != "completed":
        media = finished + DAY  # time to try again
    return media, None if record.get("edited") else _due(*job_rule, finished)
