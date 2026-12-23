"""Settings that change while the app runs: environment first, then saved, then default."""

import logging
import time

from ..core.config import FOREVER, Settings
from ..core.errors import AppError
from .storage import read_json, write_json

logger = logging.getLogger(__name__)

RULES = ("media_days", "job_days")
NAMES = ("default_model", *RULES, "model_idle_minutes")


class Preferences:
    """Keeps `settings` up to date, so the rest of the app reads only that."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.path = settings.storage_dir / "settings.json"
        self._saved: dict = {}
        self._since: dict = {}
        if self.path.is_file():
            try:
                data = read_json(self.path)
                saved = {k: v for k, v in data["values"].items() if k in NAMES}
                since = {k: (v["value"], float(v["at"])) for k, v in data["since"].items()}
                # A start that cannot be is dropped, and the rule counts from now.
                since = {k: v for k, v in since.items() if 0 <= v[1] <= time.time()}
                settings.replace(**self._unlocked(saved))
                self._saved, self._since = saved, since
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                logger.error("Ignoring the unreadable %s", self.path, exc_info=True)
        since = self._started()
        if since != self._since:
            try:
                self._write(self._saved, since)
            except OSError:
                logger.error("Could not save %s", self.path, exc_info=True)
                self._since = since

    def _unlocked(self, values: dict) -> dict:
        return {k: v for k, v in values.items() if k not in self.settings.locked}

    def _started(self) -> dict:
        """When each rule began. A new one is now, so that turning it on removes nothing at once."""
        current = {rule: getattr(self.settings, rule) for rule in RULES}
        changed = {
            rule: (value, time.time())
            for rule, value in current.items()
            if value != self._since.get(rule, (FOREVER, 0))[0]
        }
        return {**self._since, **changed}

    def _write(self, saved: dict, since: dict) -> None:
        dates = {rule: {"value": value, "at": at} for rule, (value, at) in since.items()}
        write_json(self.path, {"values": saved, "since": dates})
        self._saved, self._since = saved, since

    def rule(self, name: str) -> tuple[int | str, float]:
        return getattr(self.settings, name), self._since.get(name, (FOREVER, 0))[1]

    def public(self) -> dict:
        return {
            "values": {name: getattr(self.settings, name) for name in NAMES},
            "locked": [name for name in NAMES if name in self.settings.locked],
        }

    def update(self, changes: dict) -> dict:
        locked = [name for name in changes if name in self.settings.locked]
        if locked:
            raise AppError(
                "setting_locked", f"The server sets {locked[0]}; change it where it starts.", 409
            )
        before = {name: getattr(self.settings, name) for name in changes}
        self.settings.replace(**changes)
        try:
            self._write({**self._saved, **changes}, self._started())
        except OSError:
            self.settings.replace(**before)
            raise
        return self.public()
