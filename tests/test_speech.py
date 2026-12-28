import io
import sys
import wave
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.architect import Architect, Empty, master_config
from arogo.errors import ArogoError
from arogo.speech import MAX_AUDIO_BYTES, OfflineSpeech
from arogo.store import Store


@pytest.fixture(autouse=True)
def isolated_speech_environment(monkeypatch):
    monkeypatch.delenv("AROGO_VOSK_MODEL", raising=False)


def wav_bytes(frames=1600, channels=1, rate=16000, width=2):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(b"\x00" * frames * channels * width)
    return output.getvalue()


class TestSpeech(OfflineSpeech):
    __test__ = False

    def __init__(self):
        super().__init__(None)
        self.text = "A transcribed message"
        self.calls = 0

    def status(self):
        return {"available": True, "reason": None, "max_seconds": 60}

    def _recognize(self, frames):
        self.calls += 1
        assert len(frames) == 3200
        return self.text


@pytest.mark.parametrize(
    "audio,code",
    [
        (b"not audio", "audio_format"),
        (wav_bytes(channels=2), "audio_format"),
        (wav_bytes(rate=44100), "audio_format"),
        (wav_bytes(width=1), "audio_format"),
        (wav_bytes(frames=0), "audio_format"),
        (wav_bytes(frames=960001), "audio_format"),
        (wav_bytes()[:-2], "audio_format"),
        (b"x" * (MAX_AUDIO_BYTES + 1), "audio_size"),
    ],
)
def test_invalid_audio_never_reaches_decoder(audio, code):
    speech = TestSpeech()
    with pytest.raises(ArogoError) as failure:
        speech.transcribe(audio)
    assert failure.value.code == code
    assert speech.calls == 0


def test_speech_is_optional_bounded_and_never_retained(tmp_path):
    db = tmp_path / "state.sqlite3"
    speech = TestSpeech()
    with TestClient(create_app(db, speech=speech), base_url="http://localhost") as api:
        before = api.get("/agents/pip/messages").json()
        reply = api.post(
            "/speech/transcriptions", content=wav_bytes(), headers={"Content-Type": "audio/wav"}
        )
        assert reply.status_code == 200 and reply.json() == {"text": "A transcribed message"}
        assert reply.headers["cache-control"] == "no-store"
        assert api.get("/agents/pip/messages").json() == before
        assert set(p.suffix for p in tmp_path.iterdir()) <= {
            ".sqlite3",
            ".lock",
            ".sqlite3-wal",
            ".sqlite3-shm",
        }
        assert api.post("/speech/transcriptions", content=b"audio").status_code == 415
        too_big = api.post(
            "/speech/transcriptions",
            content=b"x" * (MAX_AUDIO_BYTES + 1),
            headers={"Content-Type": "audio/wav"},
        )
        assert too_big.status_code == 413
        forbidden = api.post(
            "/speech/transcriptions",
            content=wav_bytes(),
            headers={"Content-Type": "audio/wav", "Origin": "https://example.invalid"},
        )
        assert forbidden.status_code == 403
    with TestClient(create_app(db), base_url="http://localhost") as api:
        assert api.get("/speech").json()["transcription"]["available"] is False
        assert (
            api.post("/agents/pip/messages", json={"content": "Text still works"}).status_code
            == 200
        )
        unavailable = api.post(
            "/speech/transcriptions", content=wav_bytes(), headers={"Content-Type": "audio/wav"}
        )
        assert unavailable.status_code == 503


def test_busy_silence_and_decoder_failures_are_actionable():
    speech = TestSpeech()
    speech._lock.acquire()
    with pytest.raises(ArogoError, match="busy"):
        speech.transcribe(wav_bytes())
    speech._lock.release()
    speech.text = ""
    with pytest.raises(ArogoError) as silent:
        speech.transcribe(wav_bytes())
    assert silent.value.code == "speech_empty"
    speech._recognize = lambda frames: 1 / 0
    with pytest.raises(ArogoError) as failed:
        speech.transcribe(wav_bytes())
    assert failed.value.code == "speech_failed"
    assert not speech._lock.locked()


def test_voice_preferences_are_validated_independent_and_persistent(tmp_path):
    db = tmp_path / "state.sqlite3"
    with TestClient(create_app(db), base_url="http://localhost") as api:
        store = api.app.state.engine.store
        original = store.agent("pip")
        store.seed(original.model_copy(update={"id": "euclid", "name": "Euclid"}))
        value = {"voice_uri": "Installed local voice", "auto_read": True}
        assert api.post("/agents/pip/voice", json=value).json() == value
        assert api.get("/speech").json()["preferences"] == {"pip": value}
        assert api.post("/agents/missing/voice", json=value).status_code == 404
        for invalid in (
            {"auto_read": "yes"},
            {"voice_uri": ""},
            {"voice_uri": "x" * 513},
            {"volume": 1},
        ):
            assert api.post("/agents/pip/voice", json=invalid).status_code == 422
        assert store.agent("pip") == original
    with TestClient(create_app(db), base_url="http://localhost") as api:
        assert api.get("/speech").json()["preferences"]["pip"] == value
        assert "euclid" not in api.get("/speech").json()["preferences"]


def test_voice_migration_preserves_existing_identities_and_history(tmp_path):
    db = tmp_path / "state.sqlite3"
    store = Store(db)
    config = master_config("deterministic", "deterministic-v1")
    store.seed(config)
    run = store.start("arogo", "Preserve this conversation")
    store.finish(run, "succeeded")
    before = store.history("arogo")
    with store.connect() as connection:
        for table in (
            "executions",
            "tool_grant_proposals",
            "knowledge",
            "knowledge_fts",
            "tool_resources",
            "cloud_attempts",
            "spending_decisions",
            "cloud_authorizations",
            "spending_policy",
        ):
            connection.execute(f"DROP TABLE {table}")
        connection.execute("DROP INDEX provider_calls_by_prompt")
        connection.execute("ALTER TABLE provider_calls DROP COLUMN prompt_key")
        connection.execute("ALTER TABLE provider_calls DROP COLUMN context_first_id")
        connection.execute("ALTER TABLE provider_calls DROP COLUMN context_last_id")
        connection.execute("ALTER TABLE provider_calls DROP COLUMN context_count")
        connection.execute("ALTER TABLE provider_calls DROP COLUMN estimate_basis")
        connection.execute("DROP TABLE context_starts")
        connection.execute("DROP TABLE model_preferences")
        connection.execute("ALTER TABLE runs DROP COLUMN selection")
        connection.execute("ALTER TABLE provider_calls DROP COLUMN estimated_input_tokens")
        connection.execute("ALTER TABLE provider_calls DROP COLUMN duration_ms")
        connection.execute("DROP TABLE voice_preferences")
        connection.execute("DROP TABLE skill_assignments")
        connection.execute("DROP TABLE skill_revisions")
        connection.execute("DROP INDEX one_run_per_handoff")
        connection.execute("DROP INDEX one_review_per_handoff")
        connection.execute("ALTER TABLE runs DROP COLUMN handoff_id")
        connection.execute("ALTER TABLE runs DROP COLUMN reviews_handoff")
        connection.execute("DROP TABLE handoffs")
        connection.execute("DROP INDEX one_lesson_per_run")
        connection.execute("ALTER TABLE runs DROP COLUMN learned_from")
        connection.execute("ALTER TABLE runs DROP COLUMN skills")
        connection.execute("PRAGMA user_version=2")
    migrated = Store(db)
    assert migrated.agent("arogo") == config
    assert migrated.history("arogo") == before
    assert migrated.voice_preferences() == {}


def test_catalog_encourages_distinct_names_without_rewriting_profiles(tmp_path):
    import asyncio

    with TestClient(
        create_app(
            tmp_path / "state.sqlite3", master=master_config("deterministic", "deterministic-v1")
        ),
        base_url="http://localhost",
    ) as api:
        engine = api.app.state.engine
        before = engine.store.agents()
        catalog = asyncio.run(Architect(engine).catalog(Empty()))
        assert "Preserve any user-specified name" in catalog.data["naming"]
        assert "distinct" in catalog.data["naming"]
        assert engine.store.agents() == before


def test_decoder_uses_only_explicit_local_path_caches_model_and_checks_deadline(
    tmp_path, monkeypatch
):
    loaded = []
    logs = []

    class Recognizer:
        def __init__(self, model, rate):
            assert rate == 16000

        def AcceptWaveform(self, frames):
            return True

        def Result(self):
            return '{"text":"one two"}'

        def FinalResult(self):
            return '{"text":"three"}'

    monkeypatch.setitem(
        sys.modules,
        "vosk",
        SimpleNamespace(
            Model=lambda path: loaded.append(path) or object(),
            KaldiRecognizer=Recognizer,
            SetLogLevel=logs.append,
        ),
    )
    speech = OfflineSpeech(tmp_path)
    monkeypatch.setattr(speech, "status", lambda: {"available": True})
    assert speech.transcribe(wav_bytes()) == "one two three"
    assert speech.transcribe(wav_bytes()) == "one two three"
    assert loaded == [str(tmp_path)]
    assert logs == [-1, -1]
    times = iter([0, 31])
    monkeypatch.setattr("arogo.speech.time.monotonic", lambda: next(times))
    with pytest.raises(ArogoError) as deadline:
        speech.transcribe(wav_bytes())
    assert deadline.value.code == "speech_timeout"
    assert not speech._lock.locked()
