"""Hearing and speaking. All of it runs on this laptop."""

from __future__ import annotations

import logging
import os
import queue
import re
import sys
import threading
import time
import wave
from collections import deque
from pathlib import Path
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
LONGEST = 12.0  # a request is a sentence or two; longer is usually other people talking
BEFORE_WAKE = 1.6  # keep "Hey Jarvis" itself, so a command said in one breath is whole
BEFORE_SPEECH = 6  # chunks kept from before speech is noticed, since detection lags
WAKE_SCORE = 0.5
VAD_FRAME = 512  # the frame size the speech detector was trained on at 16 kHz
SPEECH_SCORE = 0.5
MAYBE_SPEECH = 0.15
LOUDER_THAN_ROOM = 4.0
UNSURE = -1.0  # Whisper's own line for a guess it should not trust
SHORTEST_BURST, LONGEST_BURST = 0.5, 6.0  # seconds of speech worth checking for "Hey Jarvis"
NEAR_MISS = 0.05
KEEP_RECORDINGS = 50

# "Hey Jarvis" as the quick model writes it, including its usual mishearings.
_WAKE_IN_TEXT = re.compile(r"\W*(?:(?:hey|hi|ok|okay|a|hay|he)\W+)?(?:jarvis|jarvi|jervis|jarvas|javis)\b\W*", re.I)
QUIETEST_SPEECH = 250  # RMS, so a silent room's tiny noise floor does not count as speech

_ONLY_WAKE_WORD = re.compile(r"\W*(?:(?:hey|hi|ok|okay)\W+)?(?:jarvis)?\W*", re.I)

Chunk = np.ndarray


def listen(
    read: Callable[[], Chunk | None],
    is_speech: Callable[[Chunk], bool],
    transcribe: Callable[[Chunk], str],
    understood: Callable[[str], bool],
    start: list[Chunk] | None = None,
    accurate: Callable[[Chunk], str] | None = None,
) -> str:
    """Listen to one request and return its text, or "" if nothing was said.

    At a short pause the words so far are checked with the quick model. If they
    already make sense the wait ends there, which is what makes common commands
    feel instant. Otherwise the accurate model, if any, hears it again at the
    end. read() returns None to give up.
    """
    accurate = accurate or transcribe
    audio = list(start or [])
    spoke = bool(audio)
    silence = waited = 0.0
    text: str | None = None
    while (chunk := read()) is not None:
        waited += CHUNK_SECONDS
        audio.append(chunk)
        if is_speech(chunk):
            spoke, silence, text = True, 0.0, None
            if len(audio) * CHUNK_SECONDS > LONGEST:
                return accurate(np.concatenate(audio))
            continue
        silence += CHUNK_SECONDS
        if not spoke:
            if waited > WAIT_FOR_SPEECH:
                return ""
            # Silence before the first word only slows transcription down.
            audio = audio[-BEFORE_SPEECH:]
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
            if accurate is transcribe:
                return text
            better = accurate(np.concatenate(audio))
            return "" if _ONLY_WAKE_WORD.fullmatch(better) else better
    return ""


class Ears:
    """Microphone, wake word and speech recognition."""

    def __init__(self, speech_model: str = "base.en", quick_model: str = "tiny.en") -> None:
        import openwakeword
        from openwakeword.utils import download_models

        download_models(["hey_jarvis"])
        self._wake = openwakeword.Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        self._vad = openwakeword.VAD()
        self._whisper = _whisper(speech_model)
        self._quick = _whisper(quick_model) if quick_model and quick_model != speech_model else self._whisper
        silence = np.zeros(RATE, dtype=np.int16)
        self.transcribe(silence)  # the first run is slow, so do it now
        self.transcribe_quick(silence)
        self._chunks: queue.Queue[Chunk] = queue.Queue(maxsize=400)
        self._recent: deque[Chunk] = deque(maxlen=round(BEFORE_WAKE / CHUNK_SECONDS))
        self._stream: Any = None
        self._closed = threading.Event()
        self._vad_rest = np.zeros(0, dtype=np.int16)
        self._room: deque[float] = deque(maxlen=round(5 / CHUNK_SECONDS))
        self.on_level: Callable[[float], None] = lambda _: None
        self.sure = True  # whether the last transcription was confident
        self.recordings: Path | None = None  # where to keep what was heard, if anywhere
        # Reading every burst of speech costs a slow laptop a lot, so it is off unless asked for.
        self.wake_from_words = False
        self._pending: tuple[str, Chunk] | None = None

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
                chunk = self._chunks.get(timeout=0.2)
            except queue.Empty:
                continue
            self.on_level(_rms(chunk))
            return chunk
        return None

    def wait_for_wake_word(self, interrupt: threading.Event) -> bool:
        """True when "Hey Jarvis" is heard, False if interrupted.

        The wake word model misses some voices and accents. So each short burst
        of speech it did not wake for is also read by the quick model, and
        words that start with "Hey Jarvis" count too. A command said in the
        same breath is kept for listen().
        """
        self._pending = None
        self._vad.reset_states()
        burst: list[Chunk] = []
        quiet = 0
        best = 0.0
        while (chunk := self._read(interrupt)) is not None:
            self._recent.append(chunk)
            self._room.append(_rms(chunk))
            score = self.wake_score(chunk)
            best = max(best, score)
            if score >= WAKE_SCORE:
                self._wake.reset()
                log.info("heard the wake word (%.2f)", score)
                return True
            if not self.wake_from_words:
                continue
            if self.is_speech(chunk):
                burst = burst or list(self._recent)[-BEFORE_SPEECH:]
                if burst[-1] is not chunk:
                    burst.append(chunk)
                quiet = 0
                continue
            if not burst:
                continue
            burst.append(chunk)
            quiet += 1
            if quiet * CHUNK_SECONDS < QUICK_PAUSE:
                continue
            audio, burst, quiet = np.concatenate(burst), [], 0
            peak, best = best, 0.0
            if not SHORTEST_BURST <= len(audio) / RATE <= LONGEST_BURST:
                continue
            text = self.transcribe_quick(audio)
            if match := _WAKE_IN_TEXT.match(text):
                log.info("heard the wake word in the words (model gave %.2f)", peak)
                self._wake.reset()
                self._pending = (text[match.end() :].strip(), audio)
                return True
            if peak >= NEAR_MISS:
                self.keep("missed wake word", audio, f"model {peak:.2f}, heard {text!r}")
        return False

    def wake_score(self, chunk: Chunk) -> float:
        return float(max(self._wake.predict(chunk).values()))

    def is_wake_word(self, chunk: Chunk) -> bool:
        return self.wake_score(chunk) >= WAKE_SCORE

    def keep(self, kind: str, audio: Chunk, note: str) -> None:
        """Save what was heard, for working out why Jarvis misunderstood. Off unless asked for."""
        if not self.recordings:
            return
        try:
            self.recordings.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            with wave.open(str(self.recordings / f"{stamp} {kind}.wav"), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(RATE)
                out.writeframes(audio.astype(np.int16).tobytes())
            with (self.recordings / "heard.txt").open("a", encoding="utf-8") as index:
                index.write(f"{stamp} {kind}: {note}\n")
            for old in sorted(self.recordings.glob("*.wav"))[:-KEEP_RECORDINGS]:
                old.unlink()
        except OSError:
            log.exception("Could not keep the recording")

    def is_speech(self, chunk: Chunk) -> bool:
        """The speech detector, or clearly louder than the room.

        The detector alone missed quiet commands on this laptop's microphone,
        and it notices the start of speech late.
        """
        samples = np.concatenate([self._vad_rest, chunk])
        whole = len(samples) // VAD_FRAME * VAD_FRAME
        self._vad_rest = samples[whole:]
        score = max(
            (float(self._vad.predict(samples[i : i + VAD_FRAME], frame_size=VAD_FRAME)) for i in range(0, whole, VAD_FRAME)),
            default=0.0,
        )
        if score >= SPEECH_SCORE:
            return True
        # Loud alone is not enough: a fan, music or typing would keep it listening.
        if score < MAYBE_SPEECH or len(self._room) < 10:
            return False
        room = float(np.percentile(self._room, 20))
        return _rms(chunk) >= max(room * LOUDER_THAN_ROOM, QUIETEST_SPEECH)

    def listen(self, understood: Callable[[str], bool], stop: threading.Event, after_wake: bool = False) -> str:
        pending, self._pending = self._pending, None
        if after_wake and pending and pending[0]:
            # The command came in the same breath as "Hey Jarvis", and was already heard.
            text, audio = pending
            if not understood(text):
                text = self.transcribe(audio)
            self.keep("request", audio, f"heard {text!r}{'' if self.sure else ', unsure'}")
            return text
        self._vad.reset_states()
        self._vad_rest = np.zeros(0, dtype=np.int16)
        start = list(self._recent) if after_wake and not pending else []
        self._recent.clear()
        heard: list[Chunk] = list(start)

        def read() -> Chunk | None:
            chunk = self._read(stop)
            if chunk is not None:
                heard.append(chunk)
            return chunk

        text = listen(read, self.is_speech, self.transcribe_quick, understood, start, self.transcribe)
        if heard:
            self.keep("request", np.concatenate(heard), f"heard {text!r}{'' if self.sure else ', unsure'}")
        return text

    def transcribe(self, audio: Chunk) -> str:
        return self._transcribe(self._whisper, audio)

    def transcribe_quick(self, audio: Chunk) -> str:
        return self._transcribe(self._quick, audio)

    def _transcribe(self, model: Any, audio: Chunk) -> str:
        began = time.perf_counter()
        segments, _ = model.transcribe(
            audio.astype(np.float32) / 32768,
            language="en",
            beam_size=1,
            temperature=0,
            without_timestamps=True,
            condition_on_previous_text=False,
            # Only the name. Example commands here made it "hear" them in unclear audio.
            initial_prompt="Hey Jarvis.",
        )
        # Whisper invents words for silence, but marks them as unlikely speech.
        kept = [s for s in segments if s.no_speech_prob < 0.6]
        text = " ".join(s.text.strip() for s in kept).strip()
        self.sure = bool(kept) and min(s.avg_logprob for s in kept) >= UNSURE
        took = (time.perf_counter() - began) * 1000
        kind = "quick" if model is self._quick else "accurate"
        log.info("transcribed %.1f s in %.0f ms (%s%s)", len(audio) / RATE, took, kind, "" if self.sure else ", unsure")
        return text


def _rms(chunk: Chunk) -> float:
    return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))


def _whisper(name: str) -> Any:
    from faster_whisper import WhisperModel

    # One thread per real core is faster than one per hyper-thread.
    options = {"device": "cpu", "compute_type": "int8", "cpu_threads": max(1, (os.cpu_count() or 2) // 2)}
    try:
        # Without this, every start asks the internet whether the model changed.
        return WhisperModel(name, local_files_only=True, **options)
    except Exception:
        return WhisperModel(name, **options)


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
