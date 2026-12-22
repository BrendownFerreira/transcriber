import argparse
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from . import __version__
from .main import create_app
from .services.jobs import StorageInUse


def open_when_ready(host: str, port: int) -> None:
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    url = f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"
    for _ in range(600):
        try:
            with socket.create_connection((host, port), timeout=1):
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.2)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="transcriber", description="Audio, video and links to text, on your computer.")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    try:
        app = create_app()
    except StorageInUse as exc:
        sys.exit(f"{exc}; use the window already open (usually http://127.0.0.1:8000) or close it.")
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(args.host, args.port), daemon=True).start()
    # An open media stream would otherwise keep Ctrl+C waiting.
    uvicorn.run(app, host=args.host, port=args.port, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
