"""Public Mod SDK for EVE-Sentinel: full freedom for custom detectors, rules, HUD and UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import threading
import time
from typing import Any, Callable, Optional

import cv2
import mss
import numpy as np

from ..core.chatlog import ChatMessage
from ..core.gamelog import GamelogEntry
from ..core.starmap import StarMap
from ..core.window_capture import (
    WindowCaptureSession,
    capture_window_bgr,
    find_window_by_title,
    list_capture_windows,
)
from ..models import (
    AlertEvent,
    AlertSeverity,
    AlertSource,
    CharacterLocation,
    LocalVisionSnapshot,
    LocalWatchZone,
    RectRegion,
)

MOD_API_VERSION = "1.0"


@dataclass
class ModManifest:
    """Metadata describing a discoverable Mod (from `mod.json` or single-file `MOD_META`)."""

    id: str
    name: str
    version: str = "1.0.0"
    author: str = "Community"
    description: str = ""
    entry: str = "main.py"
    api_version: str = MOD_API_VERSION
    tags: list[str] = field(default_factory=list)
    source_path: Optional[Path] = None
    is_single_file: bool = False


@dataclass
class SettingField:
    """Declarative setting field auto-rendered in the Mod Center UI.

    Supported types:
    - "bool": checkbox
    - "str": single-line input
    - "text": multi-line text area (great for keyword/blacklist lists)
    - "int": spinbox (`min_val`, `max_val`, `suffix`)
    - "float": double spinbox (`min_val`, `max_val`, `step`, `suffix`)
    - "select": dropdown (`options=[(label, value), ...]`)
    - "rect": screen/window rectangle with interactive 「框选区域」 picker button!
    """

    key: str
    label: str
    field_type: str = "str"
    default: Any = ""
    description: str = ""
    min_val: float = 0
    max_val: float = 9999
    step: float = 1
    suffix: str = ""
    options: list[tuple[str, Any]] = field(default_factory=list)


def _coerce_rect(rect: Any) -> Optional[RectRegion]:
    if rect is None:
        return None
    if isinstance(rect, RectRegion):
        return rect if rect.is_valid() else None
    if isinstance(rect, dict):
        r = RectRegion.from_dict(rect)
        return r if (r and r.is_valid()) else None
    if isinstance(rect, (tuple, list)) and len(rect) == 4:
        r = RectRegion(int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
        return r if r.is_valid() else None
    return None


class ModVisionToolkit:
    """Ready-to-use OpenCV / mss / WindowCapture / RapidOCR toolkit exposed to every Mod."""

    def __init__(self) -> None:
        self._ocr_lock = threading.Lock()
        self._ocr_engine: Any = None
        self._ocr_failed = False

    def list_eve_windows(self) -> list[dict[str, Any]]:
        """List currently open desktop/EVE client windows (`hwnd`, `title`, `width`, `height`, `minimized`)."""
        out: list[dict[str, Any]] = []
        for win in list_capture_windows():
            out.append({
                "hwnd": win.hwnd,
                "title": win.title,
                "width": win.width,
                "height": win.height,
                "minimized": win.minimized,
            })
        return out

    def capture_window(
        self, title_pattern: str = "EVE", rect: Any = None
    ) -> Optional[np.ndarray]:
        """Capture an EVE window (works even behind other windows) and optionally crop `rect`."""
        win = find_window_by_title(title_pattern)
        if win is None:
            return None
        r = _coerce_rect(rect)
        if r is None:
            full, _ = capture_window_bgr(win.hwnd)
            return full
        with WindowCaptureSession() as session:
            crops, _ = session.capture_regions(win.hwnd, [r])
            return crops[0]

    def capture_screen(self, rect: Any) -> Optional[np.ndarray]:
        """Capture a fixed screen region via `mss` and return BGR ndarray."""
        r = _coerce_rect(rect)
        if r is None:
            return None
        try:
            with mss.mss() as sct:
                raw = sct.grab({"left": r.left, "top": r.top, "width": r.width, "height": r.height})
                return cv2.cvtColor(np.asarray(raw, dtype=np.uint8), cv2.COLOR_BGRA2BGR)
        except Exception:
            return None

    def ocr_text(self, bgr: Optional[np.ndarray]) -> str:
        """Run lightweight single-threaded OCR on any BGR crop and return joined text lines."""
        if bgr is None or getattr(bgr, "size", 0) == 0:
            return ""
        with self._ocr_lock:
            if self._ocr_engine is None and not self._ocr_failed:
                try:
                    from rapidocr_onnxruntime import RapidOCR
                    self._ocr_engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
                except Exception:
                    self._ocr_failed = True
                    return ""
            engine = self._ocr_engine
        if engine is None:
            return ""
        try:
            res, _ = engine(bgr)
            if not res:
                return ""
            return "\n".join(str(item[1]).strip() for item in res if len(item) >= 2 and item[1])
        except Exception:
            return ""

    @staticmethod
    def color_ratio(
        bgr: Optional[np.ndarray],
        hsv_low: tuple[int, int, int],
        hsv_high: tuple[int, int, int],
    ) -> float:
        """Return fraction [0.0..1.0] of pixels inside the given OpenCV HSV range."""
        if bgr is None or getattr(bgr, "size", 0) == 0:
            return 0.0
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, np.array(hsv_low, dtype=np.uint8), np.array(hsv_high, dtype=np.uint8))
        return float(np.count_nonzero(mask)) / float(mask.size)

    @staticmethod
    def match_template(
        bgr: Optional[np.ndarray], template_bgr: Optional[np.ndarray]
    ) -> tuple[float, tuple[int, int]]:
        """Normalized cross-correlation template match; returns `(score 0..1, (x, y))`."""
        if (
            bgr is None
            or template_bgr is None
            or bgr.size == 0
            or template_bgr.size == 0
            or bgr.shape[0] < template_bgr.shape[0]
            or bgr.shape[1] < template_bgr.shape[1]
        ):
            return 0.0, (0, 0)
        res = cv2.matchTemplate(bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        return float(max_val), (int(max_loc[0]), int(max_loc[1]))


class ModContext:
    """Isolated runtime context passed to a Mod (`setup(ctx)` / `SentinelMod.on_load(ctx)`)."""

    def __init__(self, mod_id: str, manager: Any, mod_dir: Path) -> None:
        self.mod_id = mod_id
        self.mod_dir = mod_dir
        self._manager = manager
        self._cooldowns: dict[str, float] = {}

    @property
    def starmap(self) -> StarMap:
        return self._manager.controller.starmap

    @property
    def vision(self) -> ModVisionToolkit:
        return self._manager.vision

    @property
    def is_running(self) -> bool:
        return self._manager.controller.is_running

    @property
    def is_guard_mode(self) -> bool:
        return self._manager.controller.is_guard_mode

    def get_locations(self) -> list[CharacterLocation]:
        return self._manager.controller.alert_engine.get_locations()

    def get_settings(self) -> dict[str, Any]:
        return self._manager.get_mod_settings(self.mod_id)

    def save_settings(self, data: dict[str, Any]) -> None:
        self._manager.save_mod_settings(self.mod_id, data)

    def log(self, message: str) -> None:
        self._manager.append_mod_log(self.mod_id, message)

    def set_status(self, message: str) -> None:
        self._manager.controller.status_message.emit(f"[{self.mod_id}] {message}")

    def set_hud_line(self, key: str, text: str, color: str = "#38bdf8") -> None:
        """Pin or update a live status line inside the starmap's top-left HUD card."""
        self._manager.set_mod_hud_line(self.mod_id, key, text, color)

    def clear_hud_line(self, key: Optional[str] = None) -> None:
        self._manager.clear_mod_hud_line(self.mod_id, key)

    def on(self, event_name: str, callback: Optional[Callable[..., Any]] = None):
        """Subscribe to an event: 'chat', 'gamelog', 'vision', 'location', 'alert', 'start', 'stop'."""
        def _register(fn: Callable[..., Any]) -> Callable[..., Any]:
            self._manager.register_hook(self.mod_id, event_name, fn)
            return fn
        return _register(callback) if callback is not None else _register

    def add_timer(
        self,
        interval_ms: int,
        callback: Callable[[], None],
        only_when_running: bool = True,
    ) -> str:
        """Register a periodic background detector callback (auto-cleaned on Mod unload)."""
        return self._manager.register_timer(
            self.mod_id, interval_ms, callback, only_when_running=only_when_running
        )

    def remove_timer(self, timer_id: str) -> None:
        self._manager.unregister_timer(self.mod_id, timer_id)

    def speak(self, text: str, severity: AlertSeverity | str = AlertSeverity.HIGH) -> None:
        sev = _parse_severity(severity)
        self._manager.controller.audio.speak_text(text, sev)

    def play_sound(
        self, severity: AlertSeverity | str = AlertSeverity.HIGH, wav_path: str = ""
    ) -> None:
        sev = _parse_severity(severity)
        self._manager.controller.audio.play_sound_effect(sev, wav_path=wav_path)

    def emit_alert(
        self,
        title: str,
        message: str = "",
        severity: AlertSeverity | str = AlertSeverity.HIGH,
        system_name: Optional[str] = None,
        tts_text: str = "",
        cooldown_key: Optional[str] = None,
        cooldown_sec: float = 0.0,
        ships: Optional[list[str]] = None,
        reported_count: Optional[int] = None,
        is_clear: bool = False,
        channel_name: Optional[str] = None,
        speaker: Optional[str] = None,
    ) -> Optional[AlertEvent]:
        """Trigger a full Sentinel alert (starmap + timeline + sound/TTS + guard mobile push)."""
        if cooldown_key and cooldown_sec > 0:
            now = time.monotonic()
            last = self._cooldowns.get(cooldown_key, 0.0)
            if now - last < cooldown_sec:
                return None
            self._cooldowns[cooldown_key] = now

        sev = _parse_severity(severity)
        jumps: Optional[int] = None
        nearest_char: Optional[str] = None
        nearest_sys: Optional[str] = None
        resolved_sys = system_name
        if system_name:
            sys_obj = self.starmap.resolve_name(system_name)
            if sys_obj is not None:
                resolved_sys = sys_obj.name
                j, loc, _ = self.starmap.nearest_character_route(
                    sys_obj.system_id, self.get_locations()
                )
                jumps = j
                if loc is not None:
                    nearest_char = loc.character_name
                    nearest_sys = loc.system_name

        event = AlertEvent(
            severity=sev,
            source=AlertSource.MOD,
            title=title,
            message=message,
            system_name=resolved_sys,
            jumps=jumps,
            nearest_character=nearest_char,
            nearest_system=nearest_sys,
            channel_name=channel_name or f"Mod:{self.mod_id}",
            speaker=speaker,
            ships=list(ships or []),
            reported_count=reported_count,
            is_clear=is_clear,
            tts_text=tts_text,
        )
        self._manager.controller.emit_mod_alert(event)
        return event


def _parse_severity(severity: AlertSeverity | str) -> AlertSeverity:
    if isinstance(severity, AlertSeverity):
        return severity
    raw = str(severity or "high").strip().lower()
    mapping = {
        "info": AlertSeverity.INFO,
        "medium": AlertSeverity.MEDIUM,
        "med": AlertSeverity.MEDIUM,
        "high": AlertSeverity.HIGH,
        "critical": AlertSeverity.CRITICAL,
        "crit": AlertSeverity.CRITICAL,
    }
    return mapping.get(raw, AlertSeverity.HIGH)


class SentinelMod:
    """Optional OOP base class for EVE-Sentinel Mods (or use lightweight `setup(ctx)` function).

    Subclass this and override any hook you need. Leave unused hooks untouched!
    """

    SETTINGS_SCHEMA: list[SettingField] = []

    def on_load(self, ctx: ModContext) -> None:
        """Called once when the Mod is enabled/loaded."""

    def on_unload(self, ctx: ModContext) -> None:
        """Called when the Mod is disabled, reloaded, or the application exits."""

    def on_settings_changed(self, ctx: ModContext, settings: dict[str, Any]) -> None:
        """Called immediately when the user saves settings in the Mod Center."""

    def on_start(self, ctx: ModContext) -> None:
        """Called when Sentinel monitoring starts."""

    def on_stop(self, ctx: ModContext) -> None:
        """Called when Sentinel monitoring pauses/stops."""

    def on_chat_message(self, ctx: ModContext, msg: ChatMessage) -> None:
        """Called for incoming EVE Chatlogs messages (any watched or active channel)."""

    def on_gamelog(self, ctx: ModContext, entry: GamelogEntry) -> None:
        """Called for incoming EVE Gamelogs lines (combat / notify / bounty / mining)."""

    def on_vision_snapshot(
        self, ctx: ModContext, zone: LocalWatchZone, snapshot: LocalVisionSnapshot
    ) -> None:
        """Called after each Local Vision scan cycle."""

    def on_location_changed(self, ctx: ModContext, locations: list[CharacterLocation]) -> None:
        """Called whenever any tracked character jumps to a new solar system."""

    def on_alert(self, ctx: ModContext, event: AlertEvent) -> Optional[bool]:
        """Inspect, modify, or suppress (`return False`) an alert before dispatch."""
        return None

    def create_settings_widget(self, ctx: ModContext, parent: Any = None) -> Any:
        """Optional: return a custom QWidget embedded in the Mod Center instead of auto-form."""
        return None

    def create_tab_widget(self, ctx: ModContext, parent: Any = None) -> Any:
        """Optional: return a custom QWidget mounted as a top-level tab while Mod is enabled."""
        return None
