"""Run a built Transcriber.exe, transcribe a second of sound and translate a sentence with it.

Usage: python tests/smoke/windows_exe.py dist/Transcriber.exe
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

PORT = "8765"
API = f"http://127.0.0.1:{PORT}/api/v1"


def call(path, data=None, headers=None, method=None):
    request = urllib.request.Request(API + path, data, headers or {}, method=method)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def wait(seconds, check):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if server.poll() is not None:
            sys.exit(f"The program stopped with code {server.returncode}")
        try:
            if result := check():
                return result
        except OSError:
            pass
        time.sleep(0.5)
    sys.exit(f"Nothing after {seconds} s")


def finished():
    job = json.loads(call(f"/jobs/{job_id}"))
    return job if job["status"] in ("completed", "failed", "cancelled") else None


sound = io.BytesIO()
with wave.open(sound, "wb") as out:
    out.setnchannels(1)
    out.setsampwidth(2)
    out.setframerate(16000)
    out.writeframes(bytes(32000))
body = b"".join(
    [
        b'--x\r\nContent-Disposition: form-data; name="model"\r\n\r\ntiny\r\n',
        b'--x\r\nContent-Disposition: form-data; name="language"\r\n\r\nen\r\n',
        b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n\r\n',
        sound.getvalue(),
        b"\r\n--x--\r\n",
    ]
)

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    env = {**os.environ, "STORAGE_DIR": folder, "TRANSCRIPTION_DEVICE": "cpu"}
    started = time.monotonic()
    program = os.path.abspath(sys.argv[1])
    server = subprocess.Popen([program, "--no-browser", "--port", PORT], env=env)
    try:
        wait(120, lambda: call("/system"))
        print(f"ready in {time.monotonic() - started:.0f} s")
        assert b"<html" in urllib.request.urlopen(f"http://127.0.0.1:{PORT}/").read()
        headers = {"Content-Type": "multipart/form-data; boundary=x"}
        job_id = json.loads(call("/jobs", body, headers))["id"]
        job = wait(300, finished)
        assert job["status"] == "completed", job["error"]
        call(f"/jobs/{job_id}/export?format=srt")
        print("transcription ok")
        # The sound is silence, so the sentence to translate is written by hand.
        typed = {"id": "s1", "start": 0, "end": 1, "text": "The house is blue."}
        text = json.dumps({"revision": 1, "segments": [typed]}).encode()
        json_type = {"Content-Type": "application/json"}
        call(f"/jobs/{job_id}/transcript", text, json_type, "PUT")
        call(f"/jobs/{job_id}/translations", b'{"language": "pt"}', json_type)
        job = wait(300, finished)
        assert job["translations"]["pt"]["ready"], job["translations"]
        srt = call(f"/jobs/{job_id}/export?format=srt&language=pt").decode()
        assert "casa" in srt.lower(), srt
        print("translation ok")
    finally:
        # The visible process is a launcher; its child is the server.
        subprocess.run(["taskkill", "/PID", str(server.pid), "/T", "/F"], capture_output=True)
