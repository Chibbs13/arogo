"""Optional, bounded, in-memory offline dictation; separate from agent inference."""

import io
import json
import threading
import time
import wave
from importlib.util import find_spec
from pathlib import Path

from .errors import ArogoError

MAX_SECONDS = 60
SAMPLE_RATE = 16_000
MAX_AUDIO_BYTES = 2 * 1024 * 1024


class OfflineSpeech:
    def __init__(self, model_path: Path | None):
        self.path = model_path
        self._model = None
        self._lock = threading.Lock()

    def status(self) -> dict:
        if self.path is None:
            reason = "Install local dictation and set AROGO_VOSK_MODEL to its model directory."
        elif not (self.path / "am/final.mdl").is_file():
            reason = "Local dictation model is missing. Check AROGO_VOSK_MODEL."
        elif find_spec("vosk") is None:
            reason = "Install the optional local dictation dependency: pip install '.[voice]'."
        else:
            reason = None
        return {"available": reason is None, "reason": reason, "max_seconds": MAX_SECONDS}

    def transcribe(self, audio: bytes) -> str:
        if len(audio) > MAX_AUDIO_BYTES:
            raise ArogoError("audio_size", "Recording exceeds the 2 MiB audio limit.", 413)
        try:
            with wave.open(io.BytesIO(audio), "rb") as wav:
                count = wav.getnframes()
                if (
                    wav.getnchannels() != 1
                    or wav.getsampwidth() != 2
                    or wav.getframerate() != SAMPLE_RATE
                    or wav.getcomptype() != "NONE"
                    or not 0 < count <= SAMPLE_RATE * MAX_SECONDS
                ):
                    raise ValueError
                frames = wav.readframes(count)
                if len(frames) != count * 2:
                    raise ValueError
        except (wave.Error, EOFError, ValueError) as exc:
            raise ArogoError(
                "audio_format", "Use mono 16-bit PCM WAV at 16 kHz, up to 60 seconds."
            ) from exc
        status = self.status()
        if not status["available"]:
            raise ArogoError("speech_unavailable", status["reason"], 503)
        if not self._lock.acquire(blocking=False):
            raise ArogoError("speech_busy", "Local dictation is busy. Try again shortly.", 409)
        try:
            text = self._recognize(frames).strip()
            if not text:
                raise ArogoError(
                    "speech_empty", "No speech was recognized. Try recording again.", 422
                )
            if len(text) > 16_384:
                raise ArogoError(
                    "speech_length", "The transcription is too long. Record less audio."
                )
            return text
        except ArogoError:
            raise
        except Exception as exc:
            raise ArogoError(
                "speech_failed", "Local dictation failed. Check the installed Vosk model.", 503
            ) from exc
        finally:
            self._lock.release()

    def _recognize(self, frames: bytes) -> str:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        # An explicit path avoids Vosk's language/name-based automatic downloader.
        SetLogLevel(-1)
        deadline = time.monotonic() + 30
        if self._model is None:
            self._model = Model(str(self.path))
        recognizer = KaldiRecognizer(self._model, SAMPLE_RATE)
        parts = []
        for offset in range(0, len(frames), 8000):
            if time.monotonic() >= deadline:
                raise ArogoError(
                    "speech_timeout", "Local dictation took too long. Record less audio.", 504
                )
            if recognizer.AcceptWaveform(frames[offset : offset + 8000]):
                parts.append(json.loads(recognizer.Result())["text"])
        parts.append(json.loads(recognizer.FinalResult())["text"])
        return " ".join(parts)
