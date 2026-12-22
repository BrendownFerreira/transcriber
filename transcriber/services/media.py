"""Media files and link downloads."""

import ipaddress
import logging
import socket
import threading
from pathlib import Path
from urllib.parse import urlsplit

from ..core.errors import AppError, Cancelled

logger = logging.getLogger(__name__)

MEDIA_TYPES = {
    "aac": "audio/aac",
    "aiff": "audio/aiff",
    "amr": "audio/amr",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "mp3": "audio/mpeg",
    "oga": "audio/ogg",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
    "wma": "audio/x-ms-wma",
    "3gp": "video/3gpp",
    "avi": "video/x-msvideo",
    "flv": "video/x-flv",
    "m4v": "video/mp4",
    "mkv": "video/x-matroska",
    "mov": "video/quicktime",
    "mp4": "video/mp4",
    "mpeg": "video/mpeg",
    "mpg": "video/mpeg",
    "ogv": "video/ogg",
    "ts": "video/mp2t",
    "webm": "video/webm",
    "wmv": "video/x-ms-wmv",
}

BAD_LINK = "Use a public http or https link to a single video."
FAILED = "The link could not be downloaded; check that the video is public, or upload the file."
UNSUPPORTED = (
    "This site is not supported; download the file yourself and upload it, "
    "or use a link from a supported video site."
)


def media_extension(name: str) -> str:
    ext = Path(name).suffix.lower().lstrip(".")
    return ext if ext.isascii() and ext.isalnum() and len(ext) <= 8 else "bin"


def media_kind(ext: str) -> str:
    return "video" if MEDIA_TYPES.get(ext, "").startswith("video/") else "audio"


_resolve = socket.getaddrinfo
_guard = threading.local()


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _guarded_getaddrinfo(host, *args, **kwargs):
    result = _resolve(host, *args, **kwargs)
    if getattr(_guard, "active", False) and not all(_is_public(r[4][0]) for r in result):
        _guard.blocked = True
        raise socket.gaierror(f"refused non-public address for {host}")
    return result


# Applies only to the thread that is running a download, so redirects are covered too.
socket.getaddrinfo = _guarded_getaddrinfo


def check_url(url: str) -> str:
    """Return the trimmed link, or refuse it when it is not a public web address."""
    url = url.strip()
    try:
        parts = urlsplit(url)
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            raise ValueError("scheme or host")
        addresses = _resolve(parts.hostname, parts.port or 80, type=socket.SOCK_STREAM)
        if not all(_is_public(a[4][0]) for a in addresses):
            raise ValueError("non-public address")
    except (ValueError, OSError) as exc:
        logger.info("Refused link %r: %s", url, exc)
        raise AppError("url_not_allowed", BAD_LINK, 422) from None
    return url


def ydl_options(dest: Path, max_bytes: int, hook) -> dict:
    def only_plain_downloads(info, *, incomplete=False):
        if info.get("is_live"):
            return "live stream"
        protocol = info.get("protocol") or "https"
        # Other protocols are handed to external programs that skip the address guard.
        if not all(p.startswith(("http", "m3u8")) for p in protocol.split("+")):
            return "unsupported protocol"
        return None

    return {
        # The generic extractor would fetch any address, so only site extractors stay.
        "allowed_extractors": ["default", "-generic"],
        "outtmpl": str(dest).replace("%", "%%") + "/media.%(ext)s",
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "noplaylist": True,
        "extract_flat": "in_playlist",
        "playlist_items": "1",
        "max_filesize": max_bytes,
        "match_filter": only_plain_downloads,
        "progress_hooks": [hook],
        "hls_prefer_native": True,
        # ffmpeg fetches on its own, outside the address guard, so it is given no binary.
        "ffmpeg_location": str(dest / "no-ffmpeg"),
        "fixup": "never",
        "proxy": "",  # a proxy would resolve names where the guard cannot see them
        "js_runtimes": {"deno": {}, "node": {}},
        "cachedir": False,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": logging.getLogger("transcriber.yt_dlp"),
    }


def download(url: str, dest: Path, progress, max_bytes: int) -> dict:
    """Fetch one video's audio into `dest`; `progress(fraction | None)` may raise Cancelled."""
    import yt_dlp
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor

    url = check_url(url)
    stopped: list[Exception] = []

    def hook(status):
        if status.get("status") != "downloading":
            return
        done = status.get("downloaded_bytes") or 0
        total = status.get("total_bytes") or status.get("total_bytes_estimate")
        try:
            if done > max_bytes:
                raise AppError("file_too_large", "This video is over the size limit.")
            progress(min(done / total, 1) if total else None)
        except (AppError, Cancelled) as exc:
            stopped.append(exc)
            raise

    _guard.active, _guard.blocked = True, False
    # Some availability checks ignore the option above and read only this variable.
    token = FFmpegPostProcessor._ffmpeg_location.set(str(dest / "no-ffmpeg"))
    try:
        with yt_dlp.YoutubeDL(ydl_options(dest, max_bytes, hook)) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:
        if stopped:
            raise stopped[0] from None
        logger.warning("Download of %r failed: %s", url, exc)
        if _guard.blocked:
            raise AppError("url_not_allowed", BAD_LINK) from None
        if "Unsupported URL" in str(exc) or "No suitable extractor" in str(exc):
            raise AppError("unsupported_link", UNSUPPORTED) from None
        raise AppError("download_failed", FAILED) from None
    finally:
        _guard.active = False
        FFmpegPostProcessor._ffmpeg_location.reset(token)

    if stopped:
        raise stopped[0]
    if not info:
        raise AppError("download_failed", FAILED)
    if info.get("_type") in ("playlist", "multi_video"):
        raise AppError("not_a_single_video", "Paste the link of one video, not of a list.")
    files = [p for p in dest.glob("media.*") if p.suffix not in (".part", ".ytdl")]
    if not files:
        raise AppError(
            "download_failed", "Nothing was downloaded; live streams and huge files are skipped."
        )
    return {"path": files[0], "title": info.get("title"), "duration": info.get("duration")}
