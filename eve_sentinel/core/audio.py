"""Local alarm sound generator/player and Windows SAPI5 TTS speaker thread."""

from __future__ import annotations

import math
from pathlib import Path
import queue
import struct
import threading
from typing import Optional
import wave

from ..config import AudioConfig, get_user_data_dir
from ..models import AlertEvent, AlertSeverity

try:
    import winsound
except ImportError:  # pragma: no cover - Windows only
    winsound = None  # type: ignore[assignment]


def _write_tone_wav(path: Path, segments: list[tuple[float, float, float]], sample_rate: int = 22050) -> None:
    """Synthesize a crisp multi-segment alert WAV file (freq_hz, duration_sec, volume 0..1)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = bytearray()
    for freq, dur, vol in segments:
        n_samples = int(sample_rate * dur)
        fade = max(1, int(sample_rate * 0.008))
        for i in range(n_samples):
            if freq <= 0.0:
                sample = 0.0
            else:
                # Slight harmonic mix gives a clean sci-fi alert ping
                t = i / sample_rate
                env = 1.0
                if i < fade:
                    env = i / fade
                elif i > n_samples - fade:
                    env = max(0.0, (n_samples - i) / fade)
                raw = (
                    0.75 * math.sin(2.0 * math.pi * freq * t)
                    + 0.25 * math.sin(2.0 * math.pi * freq * 2.0 * t)
                )
                sample = raw * vol * env
            val = max(-32767, min(32767, int(sample * 32767)))
            frames.extend(struct.pack("<h", val))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


def ensure_default_sounds(sounds_dir: Optional[Path] = None) -> dict[AlertSeverity, Path]:
    """Ensure built-in WAV alert tones exist under user data sounds directory."""
    base = sounds_dir or (get_user_data_dir() / "sounds")
    mapping = {
        AlertSeverity.CRITICAL: base / "critical.wav",
        AlertSeverity.HIGH: base / "high.wav",
        AlertSeverity.MEDIUM: base / "medium.wav",
    }
    if not mapping[AlertSeverity.CRITICAL].exists():
        # Urgent 3-pulse sci-fi siren beep
        _write_tone_wav(
            mapping[AlertSeverity.CRITICAL],
            [
                (1180, 0.11, 0.72),
                (0, 0.05, 0.0),
                (1560, 0.13, 0.78),
                (0, 0.06, 0.0),
                (1180, 0.11, 0.72),
                (0, 0.05, 0.0),
                (1560, 0.18, 0.80),
            ],
        )
    if not mapping[AlertSeverity.HIGH].exists():
        # Clear two-tone high alert ping
        _write_tone_wav(
            mapping[AlertSeverity.HIGH],
            [
                (880, 0.11, 0.65),
                (0, 0.06, 0.0),
                (1174, 0.16, 0.70),
            ],
        )
    if not mapping[AlertSeverity.MEDIUM].exists():
        # Soft single ping
        _write_tone_wav(
            mapping[AlertSeverity.MEDIUM],
            [
                (660, 0.12, 0.45),
            ],
        )
    return mapping


class AudioManager:
    """Thread-safe local alert tone & Windows SAPI5 TTS announcer."""

    def __init__(self, config: AudioConfig) -> None:
        self._config = config
        self._muted = False
        self._lock = threading.Lock()
        self._sounds = ensure_default_sounds()
        self._tts_queue: queue.Queue[Optional[tuple[str, bool, Optional[AudioConfig]]]] = queue.Queue()
        self._tts_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        if self._tts_thread and self._tts_thread.is_alive():
            return
        self._stop_event.clear()
        self._tts_thread = threading.Thread(
            target=self._tts_worker, name="EVE-TTSWorker", daemon=True
        )
        self._tts_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._tts_queue.put_nowait(None)
        except Exception:
            pass
        if self._tts_thread and self._tts_thread.is_alive():
            self._tts_thread.join(timeout=2.0)
        self._tts_thread = None

    def update_config(self, config: AudioConfig) -> None:
        with self._lock:
            self._config = config

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self._muted = muted

    def is_muted(self) -> bool:
        with self._lock:
            return self._muted

    def handle_alert(self, event: AlertEvent) -> None:
        with self._lock:
            cfg = self._config
            muted = self._muted

        if muted or not cfg.enabled:
            return
        if event.severity == AlertSeverity.INFO and not event.tts_text:
            return

        if cfg.sound_enabled and event.severity.rank >= AlertSeverity.MEDIUM.rank:
            self.play_sound(event.severity)

        if cfg.tts_enabled and event.tts_text:
            if (
                event.severity.rank >= AlertSeverity.HIGH.rank
                or (event.severity == AlertSeverity.MEDIUM and cfg.speak_medium)
                or (event.is_clear and event.tts_text)
            ):
                urgent = event.severity == AlertSeverity.CRITICAL
                self.speak(event.tts_text, urgent=urgent)

    def play_sound(
        self, severity: AlertSeverity, config: Optional[AudioConfig] = None
    ) -> None:
        if winsound is None:
            return
        with self._lock:
            cfg = config or self._config

        wav_path: Optional[Path] = None
        if severity == AlertSeverity.CRITICAL and cfg.custom_critical_wav:
            cand = Path(cfg.custom_critical_wav)
            if cand.exists():
                wav_path = cand
        elif severity == AlertSeverity.HIGH and cfg.custom_high_wav:
            cand = Path(cfg.custom_high_wav)
            if cand.exists():
                wav_path = cand

        if wav_path is None:
            wav_path = self._sounds.get(severity)

        if wav_path and wav_path.exists():
            try:
                winsound.PlaySound(
                    str(wav_path),
                    winsound.SND_FILENAME | winsound.SND_ASYNC,
                )
            except Exception:
                pass

    def speak(
        self, text: str, urgent: bool = False, config: Optional[AudioConfig] = None
    ) -> None:
        """Queue an announcement; `config` overrides the live settings for this item only."""
        if not text.strip():
            return
        if urgent:
            # Flush queued lower-priority announcements
            while True:
                try:
                    self._tts_queue.get_nowait()
                except queue.Empty:
                    break
        self._tts_queue.put((text.strip(), urgent, config))

    def speak_text(self, text: str, severity: AlertSeverity = AlertSeverity.HIGH) -> None:
        """Public helper for Mods to announce TTS while respecting mute/audio config."""
        with self._lock:
            cfg = self._config
            muted = self._muted
        if muted or not cfg.enabled or not cfg.tts_enabled:
            return
        self.speak(text, urgent=(severity == AlertSeverity.CRITICAL))

    def play_sound_effect(
        self, severity: AlertSeverity = AlertSeverity.HIGH, wav_path: str = ""
    ) -> None:
        """Public helper for Mods to play built-in severity tone or a custom WAV file."""
        with self._lock:
            cfg = self._config
            muted = self._muted
        if muted or not cfg.enabled or not cfg.sound_enabled:
            return
        if wav_path and winsound is not None:
            p = Path(wav_path)
            if p.exists():
                try:
                    winsound.PlaySound(str(p), winsound.SND_FILENAME | winsound.SND_ASYNC)
                    return
                except Exception:
                    pass
        self.play_sound(severity)

    def test_audio(
        self,
        severity: AlertSeverity = AlertSeverity.HIGH,
        config: Optional[AudioConfig] = None,
    ) -> None:
        """Play a sample. With `config`, audition those unsaved settings (including their
        switches) without touching the live configuration."""
        if config is not None and (self.is_muted() or not config.enabled):
            return
        if config is None or config.sound_enabled:
            self.play_sound(severity, config)
        if config is None or config.tts_enabled:
            self.speak(
                "EVE Sentinel 预警语音测试正常，随时准备守护你的星系", urgent=True, config=config
            )

    def _tts_worker(self) -> None:
        voice = None
        com_initialized = False
        SVSFlagsAsync = 1
        SVSFPurgeBeforeSpeak = 2

        try:
            while not self._stop_event.is_set():
                try:
                    item = self._tts_queue.get(timeout=2.0)
                except queue.Empty:
                    continue
                if item is None:
                    break
                text, urgent, override = item
                with self._lock:
                    cfg = override or self._config
                    muted = self._muted
                if muted or not cfg.enabled or not cfg.tts_enabled:
                    continue
                if voice is None:
                    try:
                        import pythoncom
                        import win32com.client

                        if not com_initialized:
                            pythoncom.CoInitialize()
                            com_initialized = True
                        voice = win32com.client.Dispatch("SAPI.SpVoice")
                    except Exception:
                        voice = None
                        continue
                try:
                    voice.Rate = max(-10, min(10, int(cfg.tts_rate)))
                    voice.Volume = max(0, min(100, int(cfg.tts_volume)))
                    flags = SVSFlagsAsync | (SVSFPurgeBeforeSpeak if urgent else 0)
                    voice.Speak(text, flags)
                except Exception:
                    pass
        finally:
            # Release COM object reference BEFORE CoUninitialize to prevent access violations
            voice = None
            if com_initialized:
                try:
                    import gc
                    import pythoncom

                    gc.collect()
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
