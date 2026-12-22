"""Fails when a new PyAV release breaks faster-whisper. No model needed."""

import io
import wave

from faster_whisper.audio import decode_audio

f = io.BytesIO()
with wave.open(f, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(16000)
    w.writeframes(bytes(32000))
f.seek(0)
assert len(decode_audio(f)) == 16000
print("decode ok")
