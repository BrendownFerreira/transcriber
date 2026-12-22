import os
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
DEVICES = ("auto", "cuda", "cpu")
ENGINES = ("faster-whisper", "openai")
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
    allowed_hosts: tuple[str, ...] = LOCAL_HOSTS
    templates_dir: Path = PACKAGE_DIR / "templates"
    static_dir: Path = PACKAGE_DIR / "static"

    def __post_init__(self):
        if self.device not in DEVICES:
            raise ValueError(f"TRANSCRIPTION_DEVICE must be one of {', '.join(DEVICES)}.")
        if self.engine not in ENGINES:
            raise ValueError(f"ENGINE must be one of {', '.join(ENGINES)}.")

    @classmethod
    def from_env(cls) -> "Settings":
        def env(name: str, default: str) -> str:
            return os.environ.get(name, "").strip() or default

        hosts = env("ALLOWED_HOSTS", ",".join(LOCAL_HOSTS))
        engine = env("ENGINE", "faster-whisper").lower()
        return cls(
            storage_dir=Path(env("STORAGE_DIR", str(default_storage_dir()))).expanduser(),
            default_model=env("WHISPER_MODEL", "base"),
            device=env("TRANSCRIPTION_DEVICE", "auto").lower(),
            engine="openai" if engine == "openai-whisper" else engine,
            max_upload_mb=int(env("MAX_UPLOAD_MB", "4096")),
            allowed_hosts=tuple(h.strip() for h in hosts.split(",") if h.strip()),
        )
