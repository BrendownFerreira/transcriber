"""Entry point of Transcriber.exe, built by .github/workflows/windows.yml."""

import os
import sys
import traceback

# Deno is packed with the program: yt-dlp needs it for YouTube links.
os.environ["PATH"] = sys._MEIPASS + os.pathsep + os.environ.get("PATH", "")


def run() -> bool:
    from transcriber.cli import main

    print("Transcriber is starting. Keep this window open; close it to stop.", flush=True)
    try:
        main()
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code)
        return not exc.code
    except Exception:
        traceback.print_exc()
        return False
    return True


if not run():
    # Opened with a double click, the window would close before anyone reads the reason.
    try:
        input("Press Enter to close.")
    except (EOFError, RuntimeError):
        pass
    sys.exit(1)
