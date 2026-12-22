import sys
import types

import pytest

from transcriber.core.errors import AppError, Cancelled
from transcriber.services import engine as engines


class Stub(engines.Engine):
    def __init__(self, device, cuda, broken=()):
        super().__init__(device)
        self.cuda, self.broken, self.created = cuda, broken, []

    def cuda_available(self):
        return self.cuda

    def _create(self, model, device):
        self.created.append((model, device))
        if device in self.broken:
            raise RuntimeError("broken")
        return object()


def test_model_is_cached_between_jobs():
    engine = Stub("auto", cuda=True)
    for model in ("base", "base", "tiny"):
        engine.load(model)
    assert engine.created == [("base", "cuda"), ("tiny", "cuda")]


def test_auto_falls_back_to_cpu():
    engine = Stub("auto", cuda=True, broken=("cuda",))
    engine.load("base")
    assert engine.created == [("base", "cuda"), ("base", "cpu")]


def test_explicit_cuda_never_falls_back():
    with pytest.raises(AppError) as caught:
        Stub("cuda", cuda=False).load("base")
    assert caught.value.code == "cuda_unavailable"
    engine = Stub("cuda", cuda=True, broken=("cuda",))
    with pytest.raises(RuntimeError):
        engine.load("base")
    assert engine.created == [("base", "cuda")]


@pytest.fixture
def fake_openai(monkeypatch):
    module = types.ModuleType("whisper.transcribe")
    module.tqdm = "original"

    class Model:
        device = types.SimpleNamespace(type="cpu")

        def transcribe(self, audio, **options):
            with module.tqdm.tqdm(total=100) as bar:
                bar.update(50)
                bar.update(50)
            words = [{"start": 0, "end": 1, "word": " Hi"}]
            return {"language": "en", "segments": [dict(start=0, end=1, text=" Hi", words=words)]}

    audio = types.ModuleType("faster_whisper.audio")
    audio.decode_audio = lambda path, sampling_rate: [0.0] * sampling_rate * 2
    monkeypatch.setitem(sys.modules, "whisper", types.ModuleType("whisper"))
    monkeypatch.setitem(sys.modules, "whisper.transcribe", module)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.ModuleType("faster_whisper"))
    monkeypatch.setitem(sys.modules, "faster_whisper.audio", audio)
    monkeypatch.setattr(engines, "_has_video", lambda path: False)
    engine = engines.OpenAIWhisperEngine("cpu")
    engine._model = Model()
    return engine, module


def test_openai_engine_reports_progress(fake_openai):
    engine, module = fake_openai
    seen = []
    result = engine.transcribe("x", None, "transcribe", seen.append)
    assert seen == [0.5, 1.0] and result["duration"] == 2 and result["kind"] == "audio"
    assert result["segments"][0]["words"] == [{"start": 0, "end": 1, "text": " Hi"}]
    assert module.tqdm == "original"


def test_openai_engine_can_be_cancelled(fake_openai):
    engine, module = fake_openai

    def stop(fraction):
        raise Cancelled

    with pytest.raises(Cancelled):
        engine.transcribe("x", None, "transcribe", stop)
    assert module.tqdm == "original"


def test_a_playlist_named_as_media_is_refused_before_it_is_read(tmp_path):
    import wave

    import av

    with wave.open(str(tmp_path / "other.wav"), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(b"\0\0" * 16000)
    assert engines._has_video(tmp_path / "other.wav") is False
    trap = tmp_path / "clip.mp4"
    trap.write_text("ffconcat version 1.0\nfile other.wav\n")
    with av.open(str(trap)) as container:  # the decoder alone follows it
        assert container.format.name == "concat"
    with pytest.raises(av.error.FFmpegError):
        engines._has_video(trap)
