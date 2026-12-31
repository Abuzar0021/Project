"""Hearing and speaking. All of it runs on this laptop."""

from __future__ import annotations

import logging
import queue
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np

log = logging.getLogger("jarvis.voice")

RATE = 16000
CHUNK = 1280  # 80 ms, the size the wake word model expects
CHUNK_SECONDS = CHUNK / RATE
QUICK_PAUSE = 0.35  # first look at what was said
FULL_PAUSE = 0.8  # the user has finished
WAIT_FOR_SPEECH = 5.0
LONGEST = 20.0
BEFORE_WAKE = 1.6  # keep "Hey Jarvis" itself, so a command said in one breath is whole
WAKE_SCORE = 0.5

_ONLY_WAKE_WORD = re.compile(r"\W*(?:(?:hey|hi|ok|okay)\W+)?(?:jarvis)?\W*", re.I)

Chunk = np.ndarray


def listen(
    read: Callable[[], Chunk | None],
    is_speech: Callable[[Chunk], bool],
    transcribe: Callable[[Chunk], str],
    understood: Callable[[str], bool],
    start: list[Chunk] | None = None,
) -> str:
    """Listen to one request and return its text, or "" if nothing was said.

    At a short pause the words so far are checked. If they already make sense
    the wait ends there, which is what makes common commands feel instant.
    read() returns None to give up.
    """
    audio = list(start or [])
    spoke = bool(audio)
    silence = waited = 0.0
    text: str | None = None
    while (chunk := read()) is not None:
        waited += CHUNK_SECONDS
        audio.append(chunk)
        if is_speech(chunk):
            spoke, silence, text = True, 0.0, None
            waited = max(waited, 0.0)
            if len(audio) * CHUNK_SECONDS > LONGEST:
                return transcribe(np.concatenate(audio))
            continue
        silence += CHUNK_SECONDS
        if not spoke:
            if waited > WAIT_FOR_SPEECH:
                return ""
            # Silence before the first word only slows transcription down.
            audio = audio[-4:]
            continue
        if text is None and silence >= QUICK_PAUSE:
            text = transcribe(np.concatenate(audio))
            if _ONLY_WAKE_WORD.fullmatch(text):
                # They said "Hey Jarvis" and are about to go on, or it was noise.
                spoke, text, audio = False, None, []
                continue
            if understood(text):
                return text
        if text is not None and silence >= FULL_PAUSE:
            return text
    return ""


class Ears:
    """Microphone, wake word and speech recognition."""

    def __init__(self, speech_model: str = "base.en") -> None:
        import openwakeword
        from faster_whisper import WhisperModel
        from openwakeword.utils import download_models

        download_models(["hey_jarvis"])
        self._wake = openwakeword.Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        self._vad = openwakeword.VAD()
        self._whisper = WhisperModel(speech_model, device="cpu", compute_type="int8")
        self.transcribe(np.zeros(RATE, dtype=np.int16))  # the first run is slow, so do it now
        self._chunks: queue.Queue[Chunk] = queue.Queue(maxsize=400)
        self._recent: deque[Chunk] = deque(maxlen=round(BEFORE_WAKE / CHUNK_SECONDS))
        self._stream: Any = None
        self._closed = threading.Event()

    def open(self) -> None:
        import sounddevice

        def received(data: Chunk, *_: object) -> None:
            try:
                self._chunks.put_nowait(data[:, 0].copy())
            except queue.Full:
                pass

        self._stream = sounddevice.InputStream(
            samplerate=RATE, channels=1, dtype="int16", blocksize=CHUNK, callback=received
        )
        self._stream.start()

    def close(self) -> None:
        self._closed.set()
        if self._stream:
            self._stream.close()

    def clear(self) -> None:
        """Forget what was heard, for example Jarvis' own voice."""
        while not self._chunks.empty():
            self._chunks.get_nowait()
        self._recent.clear()
        self._wake.reset()

    def _read(self, stop: threading.Event) -> Chunk | None:
        while not (stop.is_set() or self._closed.is_set()):
            try:
                return self._chunks.get(timeout=0.2)
            except queue.Empty:
                continue
        return None

    def wait_for_wake_word(self, interrupt: threading.Event) -> bool:
        """True when "Hey Jarvis" is heard, False if interrupted."""
        while (chunk := self._read(interrupt)) is not None:
            self._recent.append(chunk)
            if self.is_wake_word(chunk):
                self._wake.reset()
                return True
        return False

    def is_wake_word(self, chunk: Chunk) -> bool:
        return max(self._wake.predict(chunk).values()) >= WAKE_SCORE

    def is_speech(self, chunk: Chunk) -> bool:
        return float(self._vad.predict(chunk, frame_size=640)) >= 0.4

    def listen(self, understood: Callable[[str], bool], stop: threading.Event, after_wake: bool = False) -> str:
        self._vad.reset_states()
        start = list(self._recent) if after_wake else []
        self._recent.clear()
        return listen(lambda: self._read(stop), self.is_speech, self.transcribe, understood, start)

    def transcribe(self, audio: Chunk) -> str:
        began = time.perf_counter()
        segments, _ = self._whisper.transcribe(
            audio.astype(np.float32) / 32768,
            language="en",
            beam_size=1,
            temperature=0,
            without_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt="Hey Jarvis, open Notepad. Set the volume to 30%.",
        )
        # Whisper invents words for silence, but marks them as unlikely speech.
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()
        log.info("transcribed %.1f s in %.0f ms", len(audio) / RATE, (time.perf_counter() - began) * 1000)
        return text


class Mouth:
    """Speaks replies with the voice built into Windows."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._quiet = threading.Event()
        self._quiet.set()
        self._hush = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text: str) -> None:
        self._quiet.clear()
        self._queue.put(text)

    def hush(self) -> None:
        self._hush.set()

    def wait(self, timeout: float = 30) -> None:
        self._quiet.wait(timeout)

    def _run(self) -> None:
        voice = _windows_voice()
        while True:
            text = self._queue.get()
            self._hush.clear()
            if voice is not None and text:
                try:
                    voice.Speak(text[:400], 1 | 16)  # in the background, as plain text
                    while not voice.WaitUntilDone(30):
                        if self._hush.is_set():
                            voice.Speak("", 1 | 2)
                except Exception:
                    log.exception("Could not speak")
            if self._queue.empty():
                self._quiet.set()


def _windows_voice() -> Any:
    if sys.platform != "win32":
        return None
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    try:
        voice = comtypes.client.CreateObject("SAPI.SpVoice")
        voice.Rate = 2
        return voice
    except OSError:
        log.exception("No Windows voice")
        return None
