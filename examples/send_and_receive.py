"""Use Transcriber as a service: send a file, wait for the callback, save the subtitles.

    WEBHOOK_SECRET=... python examples/send_and_receive.py talk.mp4 --callback http://localhost:9000/done

The server needs WEBHOOK_HOSTS=localhost and the same WEBHOOK_SECRET. If it has an API_KEY,
set it here too. Only the standard library is used, so the code can be copied as it is.
"""

import argparse
import hashlib
import hmac
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def is_genuine(headers, body: bytes, secret: str) -> bool:
    """Refuse a callback that was not signed with the secret, or that is older than 5 minutes."""
    delivery = headers.get("X-Transcriber-Delivery", "")
    timestamp = headers.get("X-Transcriber-Timestamp", "")
    message = f"{delivery}.{timestamp}.".encode() + body
    expected = "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    given = headers.get("X-Transcriber-Signature", "")
    if not hmac.compare_digest(given.encode(), expected.encode()):
        return False
    return abs(time.time() - int(timestamp)) < 300


def listen(port: int, secret: str) -> tuple[HTTPServer, queue.Queue]:
    received: queue.Queue = queue.Queue()

    class Receiver(BaseHTTPRequestHandler):
        timeout = 10

        def do_POST(self):
            length = self.headers.get("Content-Length", "")
            if not (length.isdecimal() and int(length) <= 1024 * 1024):
                return self.send_error(400)
            body = self.rfile.read(int(length))
            genuine = is_genuine(self.headers, body, secret)
            # Answer fast, and work later: a slow answer counts as a failure and is sent again.
            self.send_response(204 if genuine else 401)
            self.end_headers()
            if genuine:
                received.put(json.loads(body))

        def log_message(self, *args):
            pass

    server = HTTPServer(("", port), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, received


def wait_for(received: queue.Queue, job_id: str, seconds: float) -> dict | None:
    """The event of this job. Others may arrive too, and the same one may arrive twice."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        try:
            event = received.get(timeout=left)
        except queue.Empty:
            break
        if event["job"]["id"] == job_id:
            return event
    return None


def call(url: str, data=None, **headers) -> bytes:
    if os.environ.get("API_KEY"):
        headers["Authorization"] = f"Bearer {os.environ['API_KEY']}"
    request = urllib.request.Request(url, data, headers)
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        sys.exit(f"HTTP {error.code}: {error.read().decode()}")


def upload(api: str, path: Path, key: str, **fields) -> dict:
    boundary = uuid.uuid4().hex
    parts = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in fields.items()
    )
    name = path.name.replace('"', "%22")
    parts += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n\r\n'
    )
    start, end = parts.encode(), f"\r\n--{boundary}--\r\n".encode()

    def body():
        yield start
        with path.open("rb") as file:
            while chunk := file.read(1024 * 1024):
                yield chunk
        yield end

    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(start) + path.stat().st_size + len(end)),
        "Idempotency-Key": key,
    }
    return json.loads(call(f"{api}/jobs", body(), **headers))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("--api", default="http://localhost:8000/api/v1")
    parser.add_argument("--callback", required=True, help="address the server can reach here")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--model", default="base")
    parser.add_argument("--language", help="translate the subtitles to it, such as pt")
    parser.add_argument("--key", help="name of this work: sent again, it gives the same job")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--wait", type=float, default=3600, help="seconds")
    args = parser.parse_args()
    secret = os.environ.get("WEBHOOK_SECRET") or sys.exit("Set WEBHOOK_SECRET.")

    # Asked before the upload: a refusal in the middle of a large file may not reach us.
    call(f"{args.api}/system")
    server, received = listen(args.port, secret)
    try:
        job = upload(
            args.api,
            args.file,
            args.key or uuid.uuid4().hex,
            model=args.model,
            callback_url=args.callback,
            **({"target_language": args.language} if args.language else {}),
        )
        print(f"Sent as job {job['id']}")
        event = wait_for(received, job["id"], args.wait) or sys.exit("No callback came in time.")
    finally:
        server.shutdown()
    if event["event"] != "job.completed":
        sys.exit(f"{event['event']}: {event['job']['error']}")
    output = args.output or args.file.with_suffix(".srt")
    export = f"{args.api}/jobs/{job['id']}/export?format=srt&preset=youtube"
    if args.language:
        translation = event["job"]["translations"].get(args.language)
        if translation and not translation["ready"]:  # none: it was spoken in that language
            sys.exit(f"No translation, it was {translation['status']}: {translation['error']}")
        export += f"&language={args.language}"
    output.write_bytes(call(export))
    print(f"Saved {output}")


if __name__ == "__main__":
    main()
