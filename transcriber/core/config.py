import os
from dataclasses import dataclass, field, replace
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
DEVICES = ("auto", "cuda", "cpu")
ENGINES = ("faster-whisper", "openai")
FOREVER = "forever"
MAX_DAYS = 3650
MAX_IDLE_MINUTES = 24 * 60
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def default_storage_dir() -> Path:
    checkout = PACKAGE_DIR.parent
    if (checkout / "pyproject.toml").is_file():
        return checkout / "storage"
    return Path.home() / ".transcriber"


@dataclass
class Settings:
    storage_dir: Path = field(default_factory=default_storage_dir)
    default_model: str = "base"
    device: str = "auto"
    engine: str = "faster-whisper"
    max_upload_mb: int = 4096
    media_days: int | str = FOREVER  # 0 removes the media when the job finishes
    job_days: int | str = FOREVER
    model_idle_minutes: int = 10  # 0 keeps the model in memory
    locked: frozenset[str] = frozenset()  # set by the environment, so not changed by the app
    allowed_hosts: tuple[str, ...] = LOCAL_HOSTS
    templates_dir: Path = PACKAGE_DIR / "templates"
    static_dir: Path = PACKAGE_DIR / "static"

    def __post_init__(self):
        if self.device not in DEVICES:
            raise ValueError(f"TRANSCRIPTION_DEVICE must be one of {', '.join(DEVICES)}.")
        if self.engine not in ENGINES:
            raise ValueError(f"ENGINE must be one of {', '.join(ENGINES)}.")
        if not (isinstance(self.default_model, str) and self.default_model):
            raise ValueError("WHISPER_MODEL must be the name of a model.")
        for name, value, least in (("MEDIA", self.media_days, 0), ("JOB", self.job_days, 1)):
            if value != FOREVER and not (type(value) is int and least <= value <= MAX_DAYS):
                raise ValueError(f"KEEP_{name}_DAYS must be forever or {least} to {MAX_DAYS}.")
        idle = self.model_idle_minutes
        if not (type(idle) is int and 0 <= idle <= MAX_IDLE_MINUTES):
            raise ValueError(f"MODEL_IDLE_MINUTES must be 0 to {MAX_IDLE_MINUTES}.")

    def replace(self, **changes) -> None:
        """Change values in place, all or none."""
        replace(self, **changes)  # raises before anything changes
        for name, value in changes.items():
            setattr(self, name, value)

    @classmethod
    def from_env(cls) -> "Settings":
        def env(name: str, default: str) -> str:
            return os.environ.get(name, "").strip() or default

        def days(name: str) -> int | str:
            value = env(name, FOREVER).lower()
            return value if value == FOREVER else int(value)

        changeable = {
            "default_model": "WHISPER_MODEL",
            "media_days": "KEEP_MEDIA_DAYS",
            "job_days": "KEEP_JOB_DAYS",
            "model_idle_minutes": "MODEL_IDLE_MINUTES",
        }
        hosts = env("ALLOWED_HOSTS", ",".join(LOCAL_HOSTS))
        engine = env("ENGINE", "faster-whisper").lower()
        return cls(
            storage_dir=Path(env("STORAGE_DIR", str(default_storage_dir()))).expanduser(),
            default_model=env("WHISPER_MODEL", "base"),
            device=env("TRANSCRIPTION_DEVICE", "auto").lower(),
            engine="openai" if engine == "openai-whisper" else engine,
            max_upload_mb=int(env("MAX_UPLOAD_MB", "4096")),
            media_days=days("KEEP_MEDIA_DAYS"),
            job_days=days("KEEP_JOB_DAYS"),
            model_idle_minutes=int(env("MODEL_IDLE_MINUTES", "10")),
            locked=frozenset(name for name, variable in changeable.items() if env(variable, "")),
            allowed_hosts=tuple(h.strip() for h in hosts.split(",") if h.strip()),
        )
