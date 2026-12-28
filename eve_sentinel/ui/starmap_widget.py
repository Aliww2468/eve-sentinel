"""Interactive tactical starmap: nearby gate graph, own position, live threats and HUD overlays."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import math
import time
from typing import Optional

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QRegion,
    QWheelEvent,
)
from PySide6.QtWidgets import QApplication, QMenu, QToolTip, QWidget

from ..core.starmap import SolarSystem, StarMap
from ..models import AlertEvent, AlertSeverity, AlertSource, CharacterLocation
from .styles import (
    DEFAULT_THEME_KEY,
    TONE_KEYS,
    ensure_contrast,
    get_theme_palette,
    make_smooth_font,
    normalize_theme_key,
)

# Official-style EVE security palette (rounded to 1 decimal)
SEC_COLORS: list[tuple[float, str]] = [
    (1.0, "#2c75e1"), (0.9, "#399aeb"), (0.8, "#4ecef8"), (0.7, "#60dba3"),
    (0.6, "#71e554"), (0.5, "#f3fd82"), (0.4, "#dc6d07"), (0.3, "#ce440f"),
    (0.2, "#bb1116"), (0.1, "#b10d23"),
]
NULLSEC_COLOR = "#8d3264"

SEVERITY_COLORS: dict[AlertSeverity, str] = {
    AlertSeverity.CRITICAL: "#ff3b4f",
    AlertSeverity.HIGH: "#ff8a1f",
    AlertSeverity.MEDIUM: "#facc15",
    AlertSeverity.INFO: "#94a3b8",
}
CLEAR_COLOR = "#4ade80"
SELF_COLOR = "#22d3ee"


def display_security(sec: float) -> float:
    """EVE shows 0.0 < sec < 0.05 as 0.1; otherwise round to 1 decimal."""
    if 0.0 < sec < 0.05:
        return 0.1
    return round(sec, 1)


def security_color(sec: float) -> QColor:
    shown = display_security(sec)
    if shown <= 0.0:
        return QColor(NULLSEC_COLOR)
    for threshold, color in SEC_COLORS:
        if shown >= threshold - 1e-6:
            return QColor(color)
    return QColor(SEC_COLORS[-1][1])


def format_age(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}秒前"
    if s < 3600:
        return f"{s // 60}分{s % 60:02d}秒前"
    return f"{s // 3600}小时前"


@dataclass
class ThreatMarker:
    """A live hostile report pinned on one solar system."""

    system_id: int
    system_name: str
    severity: AlertSeverity
    created_mono: float
    updated_mono: float
    title: str = ""
    jumps: Optional[int] = None
    ships: list[str] = field(default_factory=list)
    count: Optional[int] = None
    source: AlertSource = AlertSource.INTEL_LOG
    is_clear: bool = False
    gate_camp: bool = False
    nearest_character: Optional[str] = None
    route: list[int] = field(default_factory=list)
    timestamp: datetime = field(default_factory=datetime.now)

    def short_tags(self) -> str:
        tags: list[str] = []
        if self.is_clear:
            return "已清场"
        if self.source == AlertSource.LOCAL_VISION:
            tags.append("本地进敌")
        if self.count:
            tags.append(f"{self.count}人")
        if self.ships:
            tags.append("、".join(self.ships[:2]))
        if self.gate_camp:
            tags.append("堵门")
        return " ".join(tags) if tags else "发现敌情"


class TacticalStarmapWidget(QWidget):
    """Custom-painted local gate map with all key live info overlaid as HUD panels."""

    system_selected = Signal(str)  # system name
    region_changed = Signal(int)   # active region_id in SMT schematic mode
    alert_border_changed = Signal(bool)  # True when mini alert border is lit

    NODE_RADIUS = 7.0
    MIN_NODE_GAP = 0.095  # minimum normalized distance between nodes after relaxation
    SMT_FOCUS_ZOOM = 1.85  # comfortable uncrowded zoom when centering on own/target system

    def __init__(self, starmap: StarMap, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._starmap = starmap
        self.setMinimumSize(560, 360)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # Live data
        self._locations: list[CharacterLocation] = []
        self._threats: dict[int, ThreatMarker] = {}
        self._vision_lines: list[tuple[str, str]] = []
        self._mod_hud_lines: list[tuple[str, str]] = []
        self._running = True
        self._muted = False
        self._guard_mode = False
        self._intel_channels: list[str] = []
        self._notify_line: tuple[str, str] = ("📱 手机推送：尚无发送记录", "muted")
        self._last_critical_mono = 0.0
        self._last_slow_tick = 0.0
        self._anim_region = QRegion()
        self._compact_mode = False
        self._compact_border_min_severity = "high"
        self._alert_border_severity: Optional[AlertSeverity] = None
        self._alert_border_mono = 0.0
        self._alert_border_acknowledged = False
        self._offscreen_badge_rects: list[tuple[QRectF, int]] = []

        # View options
        self._mode = "smt" if self._starmap.list_layout_regions() else "local"
        self.jump_range = 5
        self.threat_ttl_seconds = 300
        self.focus_zoom = self.SMT_FOCUS_ZOOM
        self._default_region_id: Optional[int] = 10000066
        self._primary_character: str = ""  # "" = auto-follow most recently updated character
        self._last_primary_sys_id: Optional[int] = None
        self._manual_focus_id: Optional[int] = None
        self._manual_region_id: Optional[int] = None
        self._active_region_id: Optional[int] = None
        self._selected_id: Optional[int] = None
        self._hover_id: Optional[int] = None
        self._hud_status_expanded = True
        self._hud_threats_expanded = False
        self._hud_hidden_all = False
        self._hud_status_toggle_rect = QRectF()
        self._hud_threats_toggle_rect = QRectF()
        self._ui_theme = DEFAULT_THEME_KEY
        self._ui_font_family = "Microsoft YaHei UI"
        self._code_font_family = "Bahnschrift"
        self._ui_font_size = 13
        self._name_lang = "zh"  # "zh" (Chinese priority) or "en" (English)

        # Layout cache (normalized world coordinates, roughly in [0, 1])
        self._visible_ids: list[int] = []
        self._external_ids: set[int] = set()
        self._distance_origins: frozenset[int] = frozenset()
        self._distances: dict[int, int] = {}
        self._world_pos: dict[int, QPointF] = {}
        self._world_bounds = QRectF(0.0, 0.0, 1.0, 1.0)
        self._hud_reserved_top = 0.0
        self._edges: list[tuple[int, int]] = []
        self._layout_key: tuple = ()
        self._layout_gen: int = 0

        # View transform
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._pending_center_id: Optional[int] = None
        self._auto_centered_once = False
        self._drag_start: Optional[QPointF] = None
        self._pan_start = QPointF(0.0, 0.0)
        self._drag_moved = False
        self._bg_cache: Optional[QPixmap] = None
        self._bg_cache_key: tuple = ()
        self._local_points: dict[int, QPointF] = {}
        self._local_bounds: dict[int, QRect] = {}
        self._local_obstacles: list[QRectF] = []
        self._local_labels: dict[int, QRectF] = {}
        self._static_smt_cache: Optional[QPixmap] = None
        self._static_smt_cache_key: tuple = ()
        self._static_smt_occupied: list[QRectF] = []
        self._hud_status_cache: Optional[QPixmap] = None
        self._hud_status_cache_key: tuple = ()
        self._hud_status_cache_rect = QRectF()
        self._hud_status_cache_toggle = QRectF()
        self._legend_cache: Optional[QPixmap] = None
        self._legend_cache_key: tuple = ()

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._on_anim_tick)
        self._relayout(force=True)
        self._sync_anim_timer()

    # ------------------------------------------------------------------ data API
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def active_region_id(self) -> Optional[int]:
        return self._active_region_id

    def set_mode(self, mode: str) -> None:
        target = "smt" if (mode == "smt" and self._starmap.list_layout_regions()) else "local"
        if target == self._mode:
            return
        self._mode = target
        self._drop_render_caches()
        self._layout_key = ()
        self.reset_view(relayout=True)

    def set_region(self, region_id: int) -> None:
        if self._starmap.get_region_layout(region_id) is None:
            return
        self._manual_region_id = region_id
        self._manual_focus_id = None
        self.reset_view(relayout=True)

    def set_focus_zoom(self, zoom: float) -> None:
        self.focus_zoom = max(1.0, min(3.5, float(zoom)))

    def set_default_region_id(self, region_id: int) -> None:
        self._default_region_id = region_id
        if self._mode == "smt" and self._manual_region_id is None and not self.own_system_ids():
            self._relayout(force=True)

    def set_hud_defaults(self, show_status: bool, show_threats: bool) -> None:
        self._hud_status_expanded = bool(show_status)
        self._hud_threats_expanded = bool(show_threats)
        self.update()

    def set_hud_hidden_all(self, hidden: bool) -> None:
        self._hud_hidden_all = bool(hidden)
        if self._hud_hidden_all:
            self._hud_status_toggle_rect = QRectF()
            self._hud_threats_toggle_rect = QRectF()
        self.update()

    @property
    def compact_mode(self) -> bool:
        return self._compact_mode

    def set_compact_mode(self, enabled: bool) -> None:
        flag = bool(enabled)
        if flag == self._compact_mode:
            return
        self._compact_mode = flag
        if flag:
            self.setMinimumSize(280, 180)
            self._hud_status_toggle_rect = QRectF()
            self._hud_threats_toggle_rect = QRectF()
        else:
            self.setMinimumSize(560, 360)
        self._static_smt_cache = None
        self._local_labels.clear()
        self._sync_anim_timer()
        self.update()

    def set_compact_border_min_severity(self, level: str) -> None:
        self._compact_border_min_severity = (
            "critical" if str(level or "high").lower() == "critical" else "high"
        )
        self._sync_alert_border_from_threats()
        self.update()

    def _min_border_rank(self) -> int:
        return (
            AlertSeverity.CRITICAL.rank
            if self._compact_border_min_severity == "critical"
            else AlertSeverity.HIGH.rank
        )

    def has_active_alert_border(self) -> bool:
        return (
            self._alert_border_severity is not None
            and not self._alert_border_acknowledged
        )

    def acknowledge_alert_border(self) -> None:
        was_active = self.has_active_alert_border()
        self._alert_border_acknowledged = True
        self._alert_border_severity = None
        self._alert_border_mono = 0.0
        self._sync_anim_timer()
        self.update()
        if was_active:
            self.alert_border_changed.emit(False)

    def _update_alert_border(self, severity: AlertSeverity, now: float) -> None:
        if severity.rank < self._min_border_rank():
            return
        was_active = self.has_active_alert_border()
        if (
            self._alert_border_severity is None
            or self._alert_border_acknowledged
            or severity.rank >= self._alert_border_severity.rank
        ):
            self._alert_border_severity = severity
        self._alert_border_mono = now
        self._alert_border_acknowledged = False
        if not was_active:
            self.alert_border_changed.emit(True)

    def _sync_alert_border_from_threats(self) -> None:
        if self._alert_border_severity is None:
            return
        now = time.monotonic()
        min_rank = self._min_border_rank()
        best: Optional[AlertSeverity] = None
        for marker in self._threats.values():
            if not marker.is_clear and marker.severity.rank >= min_rank:
                if best is None or marker.severity.rank > best.rank:
                    best = marker.severity
        in_ttl = self._alert_border_mono > 0 and (now - self._alert_border_mono) < self.threat_ttl_seconds
        if best is not None:
            # Preserve a higher-severity system-less Local Vision border while within TTL
            if not (in_ttl and self._alert_border_severity.rank > best.rank):
                self._alert_border_severity = best
            return
        if in_ttl and not self._threats:
            return
        was_active = self.has_active_alert_border()
        self._alert_border_severity = None
        self._alert_border_mono = 0.0
        if was_active:
            self.alert_border_changed.emit(False)

    @property
    def name_lang(self) -> str:
        return self._name_lang

    def set_name_lang(self, lang: str) -> None:
        target = "en" if str(lang or "zh").lower() == "en" else "zh"
        if target == self._name_lang:
            return
        self._name_lang = target
        self._static_smt_cache = None
        self.update()

    def _sys_name(self, s: SolarSystem) -> str:
        return s.display_name(self._name_lang)

    def _sys_name_with_alt(self, s: SolarSystem) -> str:
        primary = s.display_name(self._name_lang)
        alt = s.name if self._name_lang == "zh" else s.name_zh
        if alt and alt.lower() != primary.lower():
            return f"{primary}（{alt}）"
        return primary

    def _region_name(self, s: SolarSystem) -> str:
        return s.display_region(self._name_lang)

    def _theme_palette(self) -> dict[str, object]:
        return get_theme_palette(self._ui_theme)

    def _make_hidpi_pixmap(self, width: int, height: int) -> QPixmap:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        pix = QPixmap(max(1, int(round(width * dpr))), max(1, int(round(height * dpr))))
        pix.setDevicePixelRatio(dpr)
        return pix

    def _card_font(self, text: str, pixel_size: float, bold: bool = False) -> QFont:
        if text.isascii():
            return self._code_font(pixel_size, bold=bold)
        return make_smooth_font(self._ui_font_family, int(round(pixel_size)), bold=bold)

    def set_visual_theme(
        self,
        theme: str = DEFAULT_THEME_KEY,
        ui_font: str = "Microsoft YaHei UI",
        code_font: str = "Bahnschrift",
        font_size: int = 13,
    ) -> None:
        self._ui_theme = normalize_theme_key(theme)
        self._ui_font_family = ui_font or "Microsoft YaHei UI"
        self._code_font_family = code_font or "Bahnschrift"
        self._ui_font_size = max(11, min(18, int(font_size)))
        self._drop_render_caches()
        self.update()

    def _drop_render_caches(self) -> None:
        """Keep map data but release device-sized buffers while the map is hidden."""
        self._bg_cache = None
        self._local_points.clear()
        self._local_bounds.clear()
        self._local_obstacles.clear()
        self._local_labels.clear()
        self._static_smt_cache = None
        self._static_smt_occupied = []
        self._hud_status_cache = None
        self._legend_cache = None

    def _ui_font(self, delta: float = 0.0, bold: bool = False) -> QFont:
        return make_smooth_font(self._ui_font_family, int(round(self._ui_font_size + delta)), bold=bold)

    def _code_font(self, pixel_size: float, bold: bool = False) -> QFont:
        return make_smooth_font(self._code_font_family, int(round(pixel_size)), bold=bold)
    def set_primary_character(self, character_name: str, center_now: bool = True) -> None:
        """Select which tracked character anchors the starmap (`""` = most recently moved)."""
        self._primary_character = (character_name or "").strip()
        if center_now:
            self.focus_self()
        else:
            self._relayout(force=True)

    def set_locations(self, locations: list[CharacterLocation]) -> None:
        self._locations = list(locations)
        self._recompute_threat_routes()
        self._relayout()
        primary_sid = self.primary_system_id()
        if primary_sid is not None and self._manual_focus_id is None and self._manual_region_id is None:
            if not self._auto_centered_once or primary_sid != self._last_primary_sys_id:
                self._auto_centered_once = True
                self._last_primary_sys_id = primary_sid
                self._center_on_system(
                    primary_sid, zoom=self.focus_zoom if self._mode == "smt" else 1.0
                )
        elif primary_sid is not None:
            self._last_primary_sys_id = primary_sid

    def set_running(self, running: bool) -> None:
        self._running = running
        self.update()

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self.update()

    def set_guard_mode(self, guard: bool) -> None:
        self._guard_mode = guard
        self.update()

    def set_intel_channels(self, channels: list[str]) -> None:
        self._intel_channels = [c for c in channels if c.strip()]
        self.update()

    def set_vision_lines(self, lines: list[tuple[str, str]]) -> None:
        """Lines of (text, hex_color) describing Local vision zone status."""
        new_lines = list(lines)
        if new_lines == self._vision_lines:
            return
        self._vision_lines = new_lines
        self.update()

    def set_mod_hud_lines(self, lines: list[tuple[str, str]]) -> None:
        """Lines of (text, hex_color) contributed by enabled Mods."""
        new_lines = list(lines)
        if new_lines == self._mod_hud_lines:
            return
        self._mod_hud_lines = new_lines
        self.update()

    def set_notify_line(self, text: str, color: str) -> None:
        val = (text, color)
        if val == self._notify_line:
            return
        self._notify_line = val
        self.update()

    def set_jump_range(self, jumps: int) -> None:
        self.jump_range = max(1, int(jumps))
        self._relayout(force=True)

    def set_threat_ttl(self, seconds: int) -> None:
        self.threat_ttl_seconds = max(30, int(seconds))
        self._prune_threats()
        self.update()

    def clear_threats(self) -> None:
        was_active = self.has_active_alert_border()
        self._threats.clear()
        self._last_critical_mono = 0.0
        self._alert_border_severity = None
        self._alert_border_mono = 0.0
        self._alert_border_acknowledged = False
        self._relayout(force=True)
        self._sync_anim_timer()
        if was_active:
            self.alert_border_changed.emit(False)

    def active_threats(self) -> list[ThreatMarker]:
        """Active (non-clear, non-expired) threats sorted by jumps then recency."""
        self._prune_threats()
        items = [t for t in self._threats.values() if not t.is_clear]
        items.sort(key=lambda t: (t.jumps if t.jumps is not None else 999, -t.updated_mono))
        return items

    def primary_system_id(self) -> Optional[int]:
        """Resolve the system_id of the selected primary character (or most recently updated)."""
        if not self._locations:
            return None
        if self._primary_character:
            target = self._primary_character.lower()
            for loc in self._locations:
                if loc.character_name.lower() == target:
                    s = self._starmap.resolve_name(loc.system_name)
                    if s is not None:
                        return s.system_id
        # Fallback / auto-follow: pick character with most recent gate update
        ordered = sorted(self._locations, key=lambda x: x.updated_at, reverse=True)
        for loc in ordered:
            s = self._starmap.resolve_name(loc.system_name)
            if s is not None:
                return s.system_id
        return None

    def own_system_ids(self) -> list[int]:
        ids: list[int] = []
        primary = self.primary_system_id()
        if primary is not None:
            ids.append(primary)
        for loc in self._locations:
            sys_obj = self._starmap.resolve_name(loc.system_name)
            if sys_obj and sys_obj.system_id not in ids:
                ids.append(sys_obj.system_id)
        return ids

    def _characters_at(self, sid: int) -> list[str]:
        names: list[str] = []
        for loc in self._locations:
            sys_obj = self._starmap.resolve_name(loc.system_name)
            if sys_obj is not None and sys_obj.system_id == sid:
                names.append(loc.character_name)
        return names

    def add_alert(self, event: AlertEvent) -> None:
        """Pin an alert onto the map (intel report, local vision hit, or clear)."""
        if not event.is_backfill and not event.is_clear and not (
            event.is_kill and event.severity == AlertSeverity.INFO
        ):
            now_border = time.monotonic()
            if event.severity == AlertSeverity.CRITICAL:
                self._last_critical_mono = now_border
            self._update_alert_border(event.severity, now_border)
        if not event.system_name:
            self._sync_anim_timer()
            self.update()
            return
        sys_obj = self._starmap.resolve_name(event.system_name)
        if sys_obj is None:
            return
        now = time.monotonic()
        event_mono = now
        if event.is_backfill:
            age_sec = max(0.0, (datetime.now() - event.timestamp).total_seconds())
            if age_sec > self.threat_ttl_seconds:
                return
            event_mono = now - age_sec
        sid = sys_obj.system_id

        if event.is_clear:
            marker = self._threats.get(sid)
            if marker is None:
                marker = ThreatMarker(sid, sys_obj.name, AlertSeverity.INFO, event_mono, event_mono)
                self._threats[sid] = marker
            marker.is_clear = True
            marker.updated_mono = event_mono
            marker.severity = AlertSeverity.INFO
            marker.title = event.title
            marker.timestamp = event.timestamp
            self._update_route(marker)
            self._sync_alert_border_from_threats()
            self._relayout()
            self._sync_anim_timer()
            return

        if event.is_kill and event.severity == AlertSeverity.INFO:
            return

        marker = self._threats.get(sid)
        if marker is None or marker.is_clear:
            marker = ThreatMarker(sid, sys_obj.name, event.severity, event_mono, event_mono)
            self._threats[sid] = marker
        else:
            # Keep the highest severity seen while the threat is still fresh
            if event.severity.rank > marker.severity.rank:
                marker.severity = event.severity
            marker.updated_mono = max(marker.updated_mono, event_mono)

        marker.title = event.title
        marker.source = event.source
        marker.timestamp = event.timestamp
        marker.gate_camp = marker.gate_camp or event.has_gate_camp
        if event.ships:
            merged = list(marker.ships)
            for sh in event.ships:
                if sh not in merged:
                    merged.append(sh)
            marker.ships = merged[:4]
        if event.reported_count:
            marker.count = event.reported_count
        if event.source == AlertSource.LOCAL_VISION:
            hostile = event.red_count + event.orange_count + event.neutral_count
            if hostile > 0:
                marker.count = hostile

        if event.severity == AlertSeverity.CRITICAL and not event.is_backfill:
            self._last_critical_mono = now

        self._update_route(marker)
        self._relayout()
        self._sync_anim_timer()

    def focus_system(self, name: str) -> bool:
        """Center the viewport directly on the given system."""
        sys_obj = self._starmap.resolve_name(name)
        if sys_obj is None:
            return False
        self._manual_focus_id = sys_obj.system_id
        self._selected_id = sys_obj.system_id
        if self._mode == "smt" and self._starmap.get_region_layout(sys_obj.region_id) is not None:
            self._manual_region_id = sys_obj.region_id
        self._relayout(force=True)
        self._center_on_system(
            sys_obj.system_id, zoom=self.focus_zoom if self._mode == "smt" else 1.0
        )
        return True

    def focus_self(self) -> None:
        """Return to own character's region and center the camera directly on own system."""
        self._manual_focus_id = None
        self._manual_region_id = None
        self._relayout(force=True)
        own = self.own_system_ids()
        if own:
            self._selected_id = own[0]
            if self._mode == "smt":
                if self._compact_mode:
                    span = max(200, min(self.width(), self.height()))
                    zoom = max(self.focus_zoom * 1.8, min(5.0, 1080.0 / span))
                else:
                    zoom = self.focus_zoom
            else:
                zoom = 1.0
            self._center_on_system(own[0], zoom=zoom)
        else:
            self.reset_view(relayout=False)

    def _center_on_system(self, sid: int, zoom: Optional[float] = None) -> None:
        if zoom is not None:
            self._zoom = max(0.4, min(6.0, zoom))
        self._pending_center_id = sid
        self._apply_center_on_system(sid)
        self.update()

    def _apply_center_on_system(self, sid: int) -> None:
        wp = self._world_pos.get(sid)
        if wp is None:
            self._pan = QPointF(0.0, 0.0)
            return
        sx, sy = self._scales()
        c = self._world_bounds.center()
        self._pan = QPointF(-(wp.x() - c.x()) * sx, -(wp.y() - c.y()) * sy)

    def reset_view(self, relayout: bool = False) -> None:
        self._pending_center_id = None
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        if relayout:
            self._relayout(force=True)
        else:
            self.update()

    def _recompute_threat_routes(self) -> None:
        for marker in self._threats.values():
            self._update_route(marker)

    def _update_route(self, marker: ThreatMarker) -> None:
        jumps, loc, route = self._starmap.nearest_character_route(
            marker.system_id, self._locations
        )
        marker.jumps = jumps
        marker.nearest_character = loc.character_name if loc else None
        marker.route = route if (jumps is not None and jumps <= 15) else []

    def _prune_threats(self) -> None:
        now = time.monotonic()
        ttl = self.threat_ttl_seconds
        expired = [
            sid
            for sid, t in self._threats.items()
            if now - t.updated_mono > (min(ttl, 90) if t.is_clear else ttl)
        ]
        if expired:
            for sid in expired:
                self._threats.pop(sid, None)
            self._relayout()
        self._sync_alert_border_from_threats()

    # ------------------------------------------------------------------ layout
    def _focus_ids(self) -> list[int]:
        if self._manual_focus_id is not None:
            return [self._manual_focus_id]
        own = self.own_system_ids()
        if own:
            return own
        if self._threats:
            latest = max(self._threats.values(), key=lambda t: t.updated_mono)
            return [latest.system_id]
        return []

    def _resolve_active_region_id(self) -> Optional[int]:
        if self._manual_region_id is not None:
            return self._manual_region_id
        for sid in self._focus_ids():
            s = self._starmap.get(sid)
            if s and self._starmap.get_region_layout(s.region_id) is not None:
                return s.region_id
        # Default fallback so SMT map is immediately visible even before EVE logs arrive
        candidates = ([self._default_region_id] if self._default_region_id else []) + [10000066, 10000002]
        for fallback_id in candidates:
            if self._starmap.get_region_layout(fallback_id) is not None:
                return fallback_id
        regs = self._starmap.list_layout_regions()
        return regs[0][0] if regs else None

    def _relayout(self, force: bool = False) -> None:
        own = frozenset(self.own_system_ids())
        if own != self._distance_origins:
            self._distance_origins = own
            self._distances = self._starmap.systems_with_distances(own, max_jumps=40) if own else {}
            self._layout_gen += 1
        if self._mode == "smt":
            self._relayout_smt(force=force)
        else:
            self._relayout_local(force=force)

    def _relayout_smt(self, force: bool = False) -> None:
        rid = self._resolve_active_region_id()
        layout = self._starmap.get_region_layout(rid) if rid is not None else None
        if layout is None:
            self._relayout_local(force=force)
            return

        if rid != self._active_region_id:
            self._active_region_id = rid
            self.region_changed.emit(rid)

        key = ("smt", rid)
        if not force and key == self._layout_key:
            self.update()
            return
        self._layout_key = key
        self._layout_gen += 1
        span = max(layout.width, layout.height, 1.0)
        self._visible_ids = [n.system_id for n in layout.nodes]
        self._external_ids = {n.system_id for n in layout.nodes if n.external}
        self._world_pos = {
            n.system_id: QPointF(n.x / span, n.y / span) for n in layout.nodes
        }
        xs = [pt.x() for pt in self._world_pos.values()]
        ys = [pt.y() for pt in self._world_pos.values()]
        self._world_bounds = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

        vis_set = set(self._visible_ids)
        edges: list[tuple[int, int]] = []
        for sid in self._visible_ids:
            sys_obj = self._starmap.get(sid)
            if not sys_obj:
                continue
            for nb in sys_obj.neighbors:
                if nb in vis_set and sid < nb:
                    if sid in self._external_ids and nb in self._external_ids:
                        continue
                    edges.append((sid, nb))
        self._edges = edges
        self.update()

    def _relayout_local(self, force: bool = False) -> None:
        focus = self._focus_ids()
        own = self.own_system_ids()
        self._external_ids = set()
        if not focus:
            self._visible_ids, self._world_pos, self._edges = [], {}, []
            self._layout_key = ()
            self.update()
            return

        visible = set(self._starmap.systems_with_distances(focus, max_jumps=self.jump_range))
        for sid in own:
            visible.add(sid)
        reach = self.jump_range + 4
        for marker in self._threats.values():
            if marker.system_id in visible:
                continue
            if marker.jumps is not None and marker.jumps <= reach and marker.route:
                visible.update(marker.route)

        key = ("local", tuple(sorted(visible)))
        if not force and key == self._layout_key:
            self.update()
            return
        self._layout_key = key
        self._visible_ids = list(key[1])
        self._world_pos = self._compute_positions(self._visible_ids)
        if self._world_pos:
            xs = [pt.x() for pt in self._world_pos.values()]
            ys = [pt.y() for pt in self._world_pos.values()]
            self._world_bounds = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        vis_set = set(self._visible_ids)
        edges: list[tuple[int, int]] = []
        for sid in self._visible_ids:
            sys_obj = self._starmap.get(sid)
            if not sys_obj:
                continue
            for nb in sys_obj.neighbors:
                if nb in vis_set and sid < nb:
                    edges.append((sid, nb))
        self._edges = edges
        self.update()

    def _compute_positions(self, ids: list[int]) -> dict[int, QPointF]:
        """Project EVE x/-z to normalized space and relax overlapping nodes."""
        import numpy as np

        if not ids:
            return {}
        pts = []
        for sid in ids:
            s = self._starmap.get(sid)
            pts.append((s.x, -s.z) if s else (0.0, 0.0))
        arr = np.array(pts, dtype=float)
        if len(ids) == 1:
            return {ids[0]: QPointF(0.5, 0.5)}

        mins = arr.min(axis=0)
        span = float(max((arr.max(axis=0) - mins).max(), 1e-6))
        arr = (arr - mins) / span
        arr += (1.0 - (arr.max(axis=0) - arr.min(axis=0))) / 2.0  # center the short axis
        origin = arr.copy()

        gap = (
            self.MIN_NODE_GAP
            if len(ids) <= 55
            else (self.MIN_NODE_GAP * 0.78 if len(ids) <= 110 else self.MIN_NODE_GAP * 0.58)
        )
        # Bound scratch space to 64 rows, even at 12 jumps with several pilots.
        # Accumulate a whole iteration before moving any node (simultaneous forces).
        push = np.empty_like(arr)
        for _ in range(95):
            x, y = arr.T
            max_overlap = 0.0
            for start in range(0, len(ids), 64):
                block = slice(start, start + 64)
                dist2 = (x[block, None] - x) ** 2 + (y[block, None] - y) ** 2
                # Self pairs and identical coordinates have no direction to push.
                i, j = np.nonzero((dist2 > 0) & (dist2 < gap * gap))
                if not i.size:
                    push[block] = 0
                    continue
                dist = np.sqrt(dist2[i, j])
                max_overlap = max(max_overlap, gap - dist.min())
                overlap = (gap - dist) * 0.5
                for axis, coords in enumerate((x, y)):
                    force = (coords[start + i] - coords[j]) / dist * overlap
                    push[block, axis] = np.bincount(i, weights=force, minlength=len(x[block]))
            if max_overlap < 1e-4:
                break
            arr += push
            arr += (origin - arr) * 0.02  # weak spring to keep geography
        mins = arr.min(axis=0)
        span = float(max((arr.max(axis=0) - mins).max(), 1e-6))
        arr = (arr - mins) / span
        arr += (1.0 - (arr.max(axis=0) - arr.min(axis=0))) / 2.0
        return {sid: QPointF(float(x), float(y)) for sid, (x, y) in zip(ids, arr)}

    # ------------------------------------------------------------------ transform
    def _map_rect(self) -> QRectF:
        if self._mode == "smt":
            return QRectF(self.rect()).adjusted(46, 54, -46, -38)
        top = max(70.0, self._hud_reserved_top + 16.0)
        return QRectF(self.rect()).adjusted(40, top, -150, -42)

    def _scales(self) -> tuple[float, float]:
        """Fit world bounds into the map rect (gentle horizontal stretch in SMT mode for wide screens)."""
        r = self._map_rect()
        bw = max(self._world_bounds.width(), 0.05)
        bh = max(self._world_bounds.height(), 0.05)
        sx, sy = r.width() / bw, r.height() / bh
        base = min(sx, sy)
        if self._mode == "smt":
            return min(sx, base * 1.48) * self._zoom, base * self._zoom
        return min(sx, base * 1.8) * self._zoom, min(sy, base * 1.8) * self._zoom

    def _smt_card_size(self) -> tuple[float, float]:
        sx, sy = self._scales()
        # Keep cards cleanly separated at both full-region (1.0x) and focused (1.85x) zoom
        ux = sx / 1050.0
        uy = sy / 1050.0
        if self._compact_mode:
            w = max(50.0, min(56.0, 40.0 * ux))
            h = max(17.0, min(19.0, 17.0 * uy))
            return w, h
        w = max(46.0, min(96.0, 48.0 * ux))
        h = max(16.0, min(28.0, 24.0 * uy))
        return w, h

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._pending_center_id is not None:
            self._apply_center_on_system(self._pending_center_id)

    def _to_screen(self, world: QPointF) -> QPointF:
        r = self._map_rect()
        sx, sy = self._scales()
        c = self._world_bounds.center()
        return QPointF(
            r.center().x() + (world.x() - c.x()) * sx + self._pan.x(),
            r.center().y() + (world.y() - c.y()) * sy + self._pan.y(),
        )

    def _screen_pos(self, sid: int) -> Optional[QPointF]:
        wp = self._world_pos.get(sid)
        return self._to_screen(wp) if wp is not None else None

    def _hit_test(self, pos: QPointF) -> Optional[int]:
        if self._mode == "smt":
            cw, ch = self._smt_card_size()
            hw, hh = cw / 2.0 + 2.0, ch / 2.0 + 2.0
            for sid in reversed(self._visible_ids):
                sp = self._screen_pos(sid)
                if sp is not None and abs(pos.x() - sp.x()) <= hw and abs(pos.y() - sp.y()) <= hh:
                    return sid
            return None
        best_id, best_d = None, 14.0
        for sid in self._visible_ids:
            sp = self._screen_pos(sid)
            if sp is None:
                continue
            d = math.hypot(sp.x() - pos.x(), sp.y() - pos.y())
            if d < best_d:
                best_id, best_d = sid, d
        return best_id

    # ------------------------------------------------------------------ interaction
    def wheelEvent(self, event: QWheelEvent) -> None:
        self._pending_center_id = None
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        new_zoom = max(0.4, min(6.0, self._zoom * factor))
        # Zoom around cursor position
        cursor = event.position()
        r = self._map_rect()
        ratio = new_zoom / self._zoom
        center = r.center()
        self._pan = QPointF(
            (self._pan.x() + center.x() - cursor.x()) * ratio - center.x() + cursor.x(),
            (self._pan.y() + center.y() - cursor.y()) * ratio - center.y() + cursor.y(),
        )
        self._zoom = new_zoom
        self.update()

    def _hud_toggle_hit(self, pos: QPointF) -> Optional[str]:
        if self._hud_hidden_all:
            return None
        if not self._hud_status_toggle_rect.isNull() and self._hud_status_toggle_rect.contains(pos):
            return "status"
        if not self._hud_threats_toggle_rect.isNull() and self._hud_threats_toggle_rect.contains(pos):
            return "threats"
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._compact_mode and self._offscreen_badge_rects:
                pos = event.position()
                for rect, sid in self._offscreen_badge_rects:
                    if rect.contains(pos):
                        s = self._starmap.get(sid)
                        if s is not None:
                            self.focus_system(s.name)
                        return
            hud_hit = self._hud_toggle_hit(event.position())
            if hud_hit == "status":
                self._hud_status_expanded = not self._hud_status_expanded
                self.update()
                return
            if hud_hit == "threats":
                self._hud_threats_expanded = not self._hud_threats_expanded
                self.update()
                return
            self._pending_center_id = None
            self._drag_start = event.position()
            self._pan_start = QPointF(self._pan)
            self._drag_moved = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._drag_start is not None and event.buttons() & Qt.MouseButton.LeftButton:
            delta = pos - self._drag_start
            if abs(delta.x()) + abs(delta.y()) > 3:
                self._drag_moved = True
            self._pan = self._pan_start + delta
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()
            return
        if self._hud_toggle_hit(pos) is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if self._hover_id is not None:
                self._hover_id = None
                QToolTip.hideText()
                self.update()
            return
        hovered = self._hit_test(pos)
        if hovered != self._hover_id:
            self._hover_id = hovered
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if hovered else Qt.CursorShape.ArrowCursor
            )
            if hovered is not None:
                QToolTip.showText(event.globalPosition().toPoint(), self._tooltip_for(hovered), self)
            else:
                QToolTip.hideText()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._drag_moved:
                hit = self._hit_test(event.position())
                self._selected_id = hit
                if hit is not None:
                    sys_obj = self._starmap.get(hit)
                    if sys_obj:
                        self.system_selected.emit(sys_obj.name)
                self.update()
            self._drag_start = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_test(event.position())
        if hit is not None:
            sys_obj = self._starmap.get(hit)
            if sys_obj:
                self.focus_system(sys_obj.name)
        else:
            self.reset_view()

    def contextMenuEvent(self, event) -> None:
        hit = self._hit_test(QPointF(event.pos()))
        menu = QMenu(self)
        if hit is not None:
            sys_obj = self._starmap.get(hit)
            name = self._sys_name(sys_obj) if sys_obj else str(hit)
            act_focus = menu.addAction(f"以 {name} 为中心")
            act_copy = menu.addAction(f"复制星系名 {name}")
            act_clear = menu.addAction("移除此星系威胁标记") if hit in self._threats else None
            menu.addSeparator()
        else:
            act_focus = act_copy = act_clear = None
        act_self = menu.addAction("回到我的位置")
        act_reset = menu.addAction("适应全图")
        menu.addSeparator()
        act_toggle_status = menu.addAction(
            "收起左上「本方态势」" if self._hud_status_expanded else "展开左上「本方态势」"
        )
        act_toggle_threats = menu.addAction(
            "收起右上「威胁雷达」" if self._hud_threats_expanded else "展开右上「威胁雷达」"
        )
        act_toggle_all = menu.addAction(
            "显示星图角落浮层" if self._hud_hidden_all else "彻底隐藏全部浮层"
        )
        chosen = menu.exec(event.globalPos())
        if chosen is None:
            return
        if chosen == act_focus and hit is not None:
            self.focus_system(self._starmap.get(hit).name)
        elif chosen == act_copy and hit is not None:
            sys_obj = self._starmap.get(hit)
            if sys_obj:
                QApplication.clipboard().setText(self._sys_name(sys_obj))
        elif act_clear is not None and chosen == act_clear:
            self._threats.pop(hit, None)
            self._relayout(force=True)
        elif chosen == act_self:
            self.focus_self()
        elif chosen == act_reset:
            self.reset_view()
        elif chosen == act_toggle_status:
            self._hud_hidden_all = False
            self._hud_status_expanded = not self._hud_status_expanded
            self.update()
        elif chosen == act_toggle_threats:
            self._hud_hidden_all = False
            self._hud_threats_expanded = not self._hud_threats_expanded
            self.update()
        elif chosen == act_toggle_all:
            self.set_hud_hidden_all(not self._hud_hidden_all)

    def _tooltip_for(self, sid: int) -> str:
        s = self._starmap.get(sid)
        if s is None:
            return ""
        pal = self._theme_palette()
        tip_bg = str(pal["card_bg"] if pal["is_light"] else pal["pane_bg"])
        name = self._sys_name_with_alt(s)
        lines = [f"<b>{name}</b>", f"{self._region_name(s)} · 安等 {display_security(s.security):.1f}"]
        d = self._distances.get(sid)
        if d is not None:
            lines.append("当前所在星系" if d == 0 else f"距你 {d} 跳")
        here = self._characters_at(sid)
        if here:
            lines.append(f"本方角色：{'、'.join(here)}")
        t = self._threats.get(sid)
        if t is not None:
            age = format_age(time.monotonic() - t.updated_mono)
            color = ensure_contrast(CLEAR_COLOR if t.is_clear else SEVERITY_COLORS[t.severity], tip_bg)
            lines.append(f"<span style='color:{color};'>{t.short_tags()} · {age}</span>")
            if t.title:
                lines.append(f"<span style='color:{pal['text_muted']};'>{t.title}</span>")
        if sid in self._external_ids and self._mode == "smt":
            lines.append(f"<span style='color:{pal['external']};'>跨星域星门（双击进入 {self._region_name(s)}）</span>")
        return "<div style='padding:2px 4px;'>" + "<br>".join(lines) + "</div>"

    def _animation_region(self, now: float) -> QRegion:
        """Bound pulsing nodes, visible route segments and the critical border."""
        viewport = self.rect()
        region = QRegion()
        if self._compact_mode and self.has_active_alert_border():
            pulse_secs = 15.0 if self._alert_border_severity == AlertSeverity.CRITICAL else 12.0
            if self._alert_border_mono > 0 and now - self._alert_border_mono < pulse_secs:
                region = QRegion(viewport).subtracted(QRegion(viewport.adjusted(14, 14, -14, -14)))
        elif self._last_critical_mono > 0 and now - self._last_critical_mono < 12.0:
            region = QRegion(viewport).subtracted(QRegion(viewport.adjusted(12, 12, -12, -12)))

        def halo(sid: int) -> QRegion:
            pt = self._screen_pos(sid)
            if pt is None:
                return QRegion()
            # Largest SMT card is 96x28. Include the halo and antialiased edge.
            rect = QRectF(pt.x() - 58, pt.y() - 32, 116, 64)
            return QRegion(rect.toAlignedRect().intersected(viewport))

        for marker in self._threats.values():
            if marker.is_clear:
                continue
            if now - marker.updated_mono < 60:
                region |= halo(marker.system_id)
            prev = None
            for sid in marker.route:
                pt = self._screen_pos(sid)
                if prev is not None and pt is not None:
                    bounds = QRectF(prev, pt).normalized().adjusted(-5, -5, 5, 5)
                    region |= QRegion(bounds.toAlignedRect().intersected(viewport))
                prev = pt
        if not region.isEmpty():
            for sid in self.own_system_ids():
                region |= halo(sid)
        return region

    def _sync_anim_timer(self) -> None:
        """Animate visible effects at 30 FPS. Check static markers once a second."""
        win = self.window()
        if not self.isVisible() or (win is not None and win.isMinimized()):
            if self._anim_timer.isActive():
                self._anim_timer.stop()
            return
        self._anim_region = self._animation_region(time.monotonic())
        if not self._anim_region.isEmpty():
            target_ms = 33
        elif self._threats or self.has_active_alert_border():
            target_ms = 1000  # Age labels and expiry of static or off-map markers.
        else:
            if self._anim_timer.isActive():
                self._anim_timer.stop()
            return

        if not self._anim_timer.isActive() or self._anim_timer.interval() != target_ms:
            self._anim_timer.start(target_ms)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._prune_threats()
        self._sync_anim_timer()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        self._drop_render_caches()

    def _on_anim_tick(self) -> None:
        now = time.monotonic()
        if self._anim_region.isEmpty() or now - self._last_slow_tick >= 1.0:
            self._last_slow_tick = now
            self._prune_threats()
            self._sync_anim_timer()
            self.update()
        else:
            self.update(self._anim_region)

    # ------------------------------------------------------------------ painting
    def paintEvent(self, event) -> None:
        now = time.monotonic()
        # A pan, zoom or region change may bring an off-screen threat back into view.
        # Keep age labels fixed between full paints so partial updates never split a glyph.
        full = event.region() == QRegion(self.rect())
        if self._threats and full:
            self._sync_anim_timer()
            self._last_slow_tick = now
        label_time = self._last_slow_tick or now
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pulse = 0.5 + 0.5 * math.sin(now * 5.0)

        if not self._visible_ids:
            self._paint_background(p)
            self._paint_empty_hint(p)
        elif self._mode == "smt":
            own_ids = set(self.own_system_ids())
            base_occupied = self._paint_smt_cached_base(p, own_ids)
            self._paint_routes(p, now)
            self._paint_smt_dynamic_nodes(p, label_time, pulse, own_ids, base_occupied)
        else:
            self._paint_background(p)
            self._paint_routes(p, now)
            self._paint_nodes(p, label_time, pulse, None if full else event.region())
        if self._hud_hidden_all or self._compact_mode:
            r_status = QRectF()
            r_threat = QRectF()
        else:
            r_status = self._paint_hud_status(p)
            r_threat = self._paint_hud_threats(p, label_time)
        if not self._compact_mode:
            self._paint_hud_selected(p, label_time)
            self._paint_legend(p)
        else:
            self._paint_compact_offscreen_threats(p, label_time)
        self._paint_critical_flash(p, now, pulse)
        if not self._running:
            self._paint_paused_watermark(p)
        p.end()

        # Keep the graph below the HUD cards when they overlap horizontally
        reserved = 0.0
        if r_status.right() + 20 > r_threat.left():
            reserved = max(r_status.bottom(), r_threat.bottom())
        else:
            reserved = min(r_status.bottom(), r_threat.bottom()) * 0.6
        if abs(reserved - self._hud_reserved_top) > 2:
            self._hud_reserved_top = reserved
            self.update()

    def _paint_paused_watermark(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        if w < 120 or h < 80:
            return
        p.save()
        p.fillRect(QRectF(0, 0, w, h), QColor(24, 8, 10, 48))
        p.translate(w / 2.0, h / 2.0)
        p.rotate(-14.0)

        main_px = max(18 if self._compact_mode else 26, min(58, w // (10 if self._compact_mode else 14)))
        main_font = make_smooth_font(self._ui_font_family, main_px, QFont.Weight.Bold)
        main_font.setItalic(True)
        p.setFont(main_font)
        t = self._theme_palette()
        is_light = bool(t["is_light"])
        main_col, sub_col = QColor(str(t["danger"])), QColor(str(t["warning"]))
        main_col.setAlpha(150 if is_light else 110)
        sub_col.setAlpha(235 if is_light else 165)
        p.setPen(main_col)
        p.drawText(
            QRectF(-w * 0.6, -main_px * 1.1, w * 1.2, main_px * 1.4),
            Qt.AlignmentFlag.AlignCenter,
            "监控已暂停",
        )

        sub_px = max(12, min(18, main_px // 3))
        sub_font = make_smooth_font(self._ui_font_family, sub_px, QFont.Weight.DemiBold)
        p.setFont(sub_font)
        p.setPen(sub_col)
        p.drawText(
            QRectF(-w * 0.6, main_px * 0.35, w * 1.2, sub_px * 2.0),
            Qt.AlignmentFlag.AlignCenter,
            "PAUSED · 预警已停止，请点击顶部「立即恢复监控」",
        )
        p.restore()

    def _paint_background(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        key = (
            w, h, self._pan.x(), self._pan.y(), self._zoom, self._hud_reserved_top,
            self._layout_key, self._ui_theme, dpr,
        )
        if self._bg_cache is None or self._bg_cache_key != key:
            pix = self._make_hidpi_pixmap(w, h)
            bp = QPainter(pix)
            self._draw_background(bp)
            if self._mode == "local":
                self._cache_local_geometry()
                self._paint_edges(bp, self._local_points)
            bp.end()
            self._bg_cache = pix
            self._bg_cache_key = key
        p.drawPixmap(0, 0, self._bg_cache)

    def _draw_background(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        t = self._theme_palette()
        r = QRectF(0, 0, w, h)
        grad = QRadialGradient(r.center(), max(w, h) * 0.75)
        grad.setColorAt(0.0, QColor(str(t["map_bg_inner"])))
        grad.setColorAt(1.0, QColor(str(t["map_bg_outer"])))
        p.fillRect(r, QBrush(grad))
        gr, gg, gb, ga = t["map_grid"]
        p.setPen(QPen(QColor(int(gr), int(gg), int(gb), int(ga)), 1))
        for x in range(int(self._pan.x()) % 48, w, 48):
            p.drawLine(x, 0, x, h)
        for y in range(int(self._pan.y()) % 48, h, 48):
            p.drawLine(0, y, w, y)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(str(t["border"])), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)

    def _paint_empty_hint(self, p: QPainter) -> None:
        t = self._theme_palette()
        p.setPen(QColor(str(t["text_muted"])))
        p.setFont(self._ui_font(delta=2.0, bold=False))
        p.drawText(
            QRectF(self.rect()),
            Qt.AlignmentFlag.AlignCenter,
            "等待定位角色所在星系……\n登录游戏 / 跳星门后自动从 Local 日志获取，\n"
            "或在上方搜索框输入星系名手动查看星图",
        )
        p.setFont(self.font())

    def _paint_edges(self, p: QPainter, points: Optional[dict[int, QPointF]] = None) -> None:
        t = self._theme_palette()
        edge_col = str(t["map_edge"])
        get_pos = points.get if points is not None else self._screen_pos
        for a, b in self._edges:
            pa, pb = get_pos(a), get_pos(b)
            if pa is None or pb is None:
                continue
            sa, sb = self._starmap.get(a), self._starmap.get(b)
            cross_region = sa is not None and sb is not None and sa.region_id != sb.region_id
            color = QColor("#8b5cf6") if cross_region else QColor(edge_col)
            color.setAlpha(155 if cross_region else 175)
            pen = QPen(color, 1.4)
            if cross_region:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(pa, pb)

    def _paint_routes(self, p: QPainter, now: float) -> None:
        dash_offset = (now * 12.0) % 16
        for marker in self.active_threats():
            if len(marker.route) < 2:
                continue
            color = QColor(SEVERITY_COLORS[marker.severity])
            color.setAlpha(210)
            pen = QPen(color, 3.0)
            pen.setStyle(Qt.PenStyle.DashLine)
            pen.setDashOffset(-dash_offset)
            p.setPen(pen)
            path = QPainterPath()
            started = False
            for sid in marker.route:
                sp = self._screen_pos(sid)
                if sp is None:
                    started = False
                    continue
                if not started:
                    path.moveTo(sp)
                    started = True
                else:
                    path.lineTo(sp)
            p.drawPath(path)

    def _paint_smt_cached_base(self, p: QPainter, own_ids: set[int]) -> list[QRectF]:
        """Cache static SMT background + edges + non-animated system cards into an offscreen QPixmap."""
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return []
        dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        dynamic_ids = (own_ids | self._threats.keys()).intersection(self._world_pos)
        key = (
            w,
            h,
            dpr,
            round(self._pan.x(), 1),
            round(self._pan.y(), 1),
            round(self._zoom, 4),
            self._ui_theme,
            self._ui_font_family,
            self._code_font_family,
            self._ui_font_size,
            self._name_lang,
            self._layout_gen,
            tuple(sorted(dynamic_ids)),
            self._selected_id,
            self._hover_id,
            round(self._hud_reserved_top, 1),
        )
        if self._static_smt_cache is None or self._static_smt_cache_key != key:
            # The static layer already includes the background. Avoid a second full-size pixmap.
            self._bg_cache = None
            pix = self._make_hidpi_pixmap(w, h)
            bp = QPainter(pix)
            self._draw_background(bp)
            bp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            self._paint_edges(bp)
            occupied = self._paint_smt_static_cards(bp, dynamic_ids)
            bp.end()
            self._static_smt_cache = pix
            self._static_smt_cache_key = key
            self._static_smt_occupied = occupied
        p.drawPixmap(0, 0, self._static_smt_cache)
        return list(self._static_smt_occupied)

    def _paint_smt_static_cards(self, p: QPainter, dynamic_ids: set[int]) -> list[QRectF]:
        cw, ch = self._smt_card_size()
        hw, hh = cw / 2.0, ch / 2.0
        t = self._theme_palette()
        is_light = bool(t["is_light"])
        card_r = 8.0
        code_px = max(10.0, min(14.0, ch * 0.54))
        name_font = self._code_font(code_px, bold=False)
        fm_name = QFontMetrics(name_font)
        occupied: list[QRectF] = []

        ext_bg = QColor("#f3e8ff") if is_light else QColor("#1f183b")
        ext_fg = QColor(str(t["external"]))
        card_bg = QColor(str(t["map_card_bg"]))
        card_border = str(t["map_card_border"])
        card_near = str(t["map_card_near"])
        card_fg = QColor(str(t["map_card_text"]))
        sel_ring = QColor("#0f172a") if is_light else QColor("#f8fafc")

        for sid in self._visible_ids:
            if sid in dynamic_ids:
                continue
            sp = self._screen_pos(sid)
            s = self._starmap.get(sid)
            if sp is None or s is None:
                continue
            is_ext = sid in self._external_ids
            selected = sid in (self._selected_id, self._hover_id)
            rect = QRectF(sp.x() - hw, sp.y() - hh, cw, ch)
            occupied.append(rect.adjusted(-2, -2, 2, 2))

            dist = self._distances.get(sid)
            if is_ext:
                p.setPen(QPen(QColor("#8b5cf6"), 1.3, Qt.PenStyle.DashLine))
                p.setBrush(ext_bg)
            else:
                near = dist is not None and dist <= 2
                p.setPen(QPen(QColor(card_near if near else card_border), 1.45 if near else 1.15))
                p.setBrush(card_bg)
            p.drawRoundedRect(rect, card_r, card_r)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(security_color(s.security))
            sec_bar = QRectF(rect.left() + 2.5, rect.top() + 3.0, 3.8, rect.height() - 6.0)
            p.drawRoundedRect(sec_bar, 2.0, 2.0)
            inner = rect.adjusted(9.0, 0.5, -3.0, -0.5)

            if selected:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(sel_ring, 1.6))
                p.drawRoundedRect(rect.adjusted(-1.5, -1.5, 1.5, 1.5), card_r + 1.5, card_r + 1.5)

            label = self._sys_name(s)
            card_font = self._card_font(label, code_px, bold=False)
            fm_card = fm_name if label.isascii() else QFontMetrics(card_font)
            p.setFont(card_font)
            if dist is not None and dist > 0 and cw >= 74:
                cand = f"{label} {dist}j"
                if fm_card.horizontalAdvance(cand) <= inner.width():
                    label = cand
            elided = fm_card.elidedText(label, Qt.TextElideMode.ElideRight, int(inner.width()))
            p.setPen(ext_fg if is_ext else card_fg)
            p.drawText(inner, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        return occupied

    def _paint_smt_dynamic_nodes(
        self,
        p: QPainter,
        now: float,
        pulse: float,
        own_ids: set[int],
        occupied: list[QRectF],
    ) -> None:
        """Render ONLY pulsing own-character and threat system cards on top of the cached static layer."""
        cw, ch = self._smt_card_size()
        hw, hh = cw / 2.0, ch / 2.0
        t = self._theme_palette()
        is_light = bool(t["is_light"])
        card_r = 8.0
        code_px = max(10.0, min(14.0, ch * 0.54))
        bold_font = self._code_font(code_px, bold=True)
        fm_bold = QFontMetrics(bold_font)
        sub_font = self._ui_font(delta=-2.0, bold=False)
        fm_sub = QFontMetrics(sub_font)
        dynamic_ids = own_ids | set(self._threats.keys())
        threat_nodes: list[tuple[QPointF, ThreatMarker]] = []

        self_accent = str(t.get("map_self_accent") or t["accent"])
        self_bg = QColor(str(t["map_self_bg"]))
        self_fg = QColor("#0f172a") if is_light else QColor("#ffffff")
        sel_ring = QColor("#0f172a") if is_light else QColor("#f8fafc")
        hud_r, hud_g, hud_b, _ = t["map_hud_bg"]
        tag_bg = QColor(255, 255, 255, 240) if is_light else QColor(hud_r, hud_g, hud_b, 240)

        for sid in self._visible_ids:
            if sid not in dynamic_ids:
                continue
            sp = self._screen_pos(sid)
            s = self._starmap.get(sid)
            if sp is None or s is None:
                continue
            is_own = sid in own_ids
            threat = self._threats.get(sid)
            selected = sid in (self._selected_id, self._hover_id)
            rect = QRectF(sp.x() - hw, sp.y() - hh, cw, ch)
            occupied.append(rect.adjusted(-2, -2, 2, 2))

            if threat is not None:
                halo = QColor(CLEAR_COLOR if threat.is_clear else SEVERITY_COLORS[threat.severity])
                fresh = (now - threat.updated_mono) < 60 and not threat.is_clear
                halo.setAlpha(int(42 + 72 * pulse) if fresh else 48)
                pad = 3.0 + (3.5 * pulse if fresh else 1.5)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawRoundedRect(rect.adjusted(-pad, -pad, pad, pad), card_r + 3, card_r + 3)
                threat_nodes.append((sp, threat))
            elif is_own:
                halo = QColor(self_accent)
                halo.setAlpha(int(18 + 26 * (1.0 - pulse)))
                pad = 2.5 + 2.0 * pulse
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawRoundedRect(rect.adjusted(-pad, -pad, pad, pad), card_r + 3, card_r + 3)

            dist = self._distances.get(sid)
            if threat is not None:
                c = QColor(CLEAR_COLOR if threat.is_clear else SEVERITY_COLORS[threat.severity])
                if is_light:
                    fill_c = QColor(
                        min(255, 220 + c.red() // 7),
                        min(255, 220 + c.green() // 7),
                        min(255, 220 + c.blue() // 7),
                        248,
                    )
                    text_c = QColor("#0f172a")
                else:
                    fill_c = QColor(c.red() // 3 + 16, c.green() // 3 + 12, c.blue() // 3 + 14, 245)
                    text_c = QColor("#ffffff")
                border_pen = QPen(c, 2.0)
            else:
                fill_c = self_bg
                text_c = self_fg
                border_pen = QPen(QColor(self_accent), 1.65)

            p.setPen(border_pen)
            p.setBrush(fill_c)
            p.drawRoundedRect(rect, card_r, card_r)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(security_color(s.security))
            sec_bar = QRectF(rect.left() + 2.5, rect.top() + 3.0, 3.8, rect.height() - 6.0)
            p.drawRoundedRect(sec_bar, 2.0, 2.0)
            inner = rect.adjusted(9.0, 0.5, -3.0, -0.5)

            if selected:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(sel_ring, 1.6))
                p.drawRoundedRect(rect.adjusted(-1.5, -1.5, 1.5, 1.5), card_r + 1.5, card_r + 1.5)

            label = self._sys_name(s)
            card_font = self._card_font(label, code_px, bold=True)
            fm_card = fm_bold if label.isascii() else QFontMetrics(card_font)
            p.setFont(card_font)
            if dist is not None and dist > 0 and cw >= 74:
                cand = f"{label} {dist}j"
                if fm_card.horizontalAdvance(cand) <= inner.width():
                    label = cand
            elided = fm_card.elidedText(label, Qt.TextElideMode.ElideRight, int(inner.width()))
            p.setPen(text_c)
            p.drawText(inner, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

            if is_own and not self._compact_mode:
                names = self._characters_at(sid)
                if names:
                    p.setFont(sub_font)
                    tag = f"◆ {names[0]}" if len(names) == 1 else f"◆ {len(names)}角色在线"
                    tw = fm_sub.horizontalAdvance(tag) + 12
                    th = fm_sub.height() + 3
                    tbox = QRectF(sp.x() - tw / 2, rect.bottom() + 3, tw, th)
                    p.setPen(QPen(QColor(self_accent), 1.0))
                    p.setBrush(tag_bg)
                    p.drawRoundedRect(tbox, 5.0, 5.0)
                    p.setPen(QColor(self_accent))
                    p.drawText(tbox, Qt.AlignmentFlag.AlignCenter, tag)
                    occupied.append(tbox)

        for sp, threat in threat_nodes:
            box = self._paint_threat_badge(p, sp, threat, hh, now, occupied)
            occupied.append(box.adjusted(-3, -2, 3, 2))
        p.setFont(self.font())

    def _paint_smt_nodes(self, p: QPainter, now: float, pulse: float) -> None:
        cw, ch = self._smt_card_size()
        hw, hh = cw / 2.0, ch / 2.0
        own_ids = set(self.own_system_ids())
        is_glass = self._ui_theme == "glass"
        is_modern = self._ui_theme == "modern"
        card_r = (ch / 2.0) if is_glass else (8.0 if is_modern else 5.0)

        code_px = max(10.0, min(14.0, ch * 0.54))
        name_font = self._code_font(code_px, bold=False)
        bold_font = self._code_font(code_px, bold=True)
        sub_font = self._ui_font(delta=-2.0, bold=False)

        occupied: list[QRectF] = []
        threat_nodes: list[tuple[QPointF, ThreatMarker]] = []

        for sid in self._visible_ids:
            sp = self._screen_pos(sid)
            s = self._starmap.get(sid)
            if sp is None or s is None:
                continue
            is_ext = sid in self._external_ids
            is_own = sid in own_ids
            threat = self._threats.get(sid)
            selected = sid in (self._selected_id, self._hover_id)
            rect = QRectF(sp.x() - hw, sp.y() - hh, cw, ch)
            occupied.append(rect.adjusted(-2, -2, 2, 2))

            if is_glass:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 105))
                p.drawRoundedRect(rect.translated(0, 2.5), card_r, card_r)

            # Pulsing outer halo for threats or own beacon
            if threat is not None:
                halo = QColor(CLEAR_COLOR if threat.is_clear else SEVERITY_COLORS[threat.severity])
                fresh = (now - threat.updated_mono) < 60 and not threat.is_clear
                halo.setAlpha(int(65 + 115 * pulse) if fresh else 70)
                pad = 4.0 + (4.5 * pulse if fresh else 2.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawRoundedRect(rect.adjusted(-pad, -pad, pad, pad), card_r + 3, card_r + 3)
                threat_nodes.append((sp, threat))
            elif is_own:
                halo = QColor(SELF_COLOR)
                halo.setAlpha(int(50 + 70 * (1.0 - pulse)))
                pad = 4.0 + 3.0 * pulse
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawRoundedRect(rect.adjusted(-pad, -pad, pad, pad), card_r + 3, card_r + 3)

            # Card fill & border (B: high-contrast flat rounded for modern; soft gradient capsule for glass)
            dist = self._distances.get(sid)
            if threat is not None:
                c = QColor(CLEAR_COLOR if threat.is_clear else SEVERITY_COLORS[threat.severity])
                top_c = QColor(c.red() // 3 + 16, c.green() // 3 + 12, c.blue() // 3 + 14, 245)
                bot_c = QColor(c.red() // 5 + 10, c.green() // 5 + 8, c.blue() // 5 + 10, 245)
                border_pen = QPen(c, 2.0)
            elif is_own:
                top_c = QColor(str(t["map_self_bg"]))
                bot_c = top_c.darker(120)
                border_pen = QPen(QColor(str(t.get("map_self_accent") or t["accent"])), 1.65)
            elif is_ext:
                top_c, bot_c = QColor("#1f183b"), QColor("#151129")
                border_pen = QPen(QColor("#8b5cf6"), 1.3, Qt.PenStyle.DashLine)
            else:
                top_c = QColor(str(t["map_card_bg"]))
                bot_c = top_c
                bcol = str(t["map_card_near"]) if (dist is not None and dist <= 2) else str(t["map_card_border"])
                border_pen = QPen(QColor(bcol), 1.4 if (dist is not None and dist <= 2) else 1.15)

            p.setPen(border_pen)
            if is_glass:
                grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
                grad.setColorAt(0.0, top_c)
                grad.setColorAt(1.0, bot_c)
                p.setBrush(QBrush(grad))
            else:
                p.setBrush(top_c)
            p.drawRoundedRect(rect, card_r, card_r)

            # Left security indicator (dot in glass capsule, rounded vertical pill in modern/photon)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(security_color(s.security))
            if is_glass:
                dot_r = max(3.0, min(4.2, ch * 0.16))
                p.drawEllipse(QPointF(rect.left() + 9.0, rect.center().y()), dot_r, dot_r)
                inner = rect.adjusted(16.0, 0.5, -5.0, -0.5)
            else:
                sec_bar = QRectF(rect.left() + 2.5, rect.top() + 3.0, 3.8, rect.height() - 6.0)
                p.drawRoundedRect(sec_bar, 2.0, 2.0)
                inner = rect.adjusted(9.0, 0.5, -3.0, -0.5)

            if selected:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor("#f8fafc"), 1.6))
                p.drawRoundedRect(rect.adjusted(-1.5, -1.5, 1.5, 1.5), card_r + 1.5, card_r + 1.5)

            # Card text: crisp Bahnschrift system code (+ jump tag when card has plenty of width)
            p.setFont(bold_font if (is_own or threat is not None) else name_font)
            fm = QFontMetrics(p.font())
            label = s.name
            if dist is not None and dist > 0 and cw >= 74:
                cand = f"{s.name} {dist}j"
                if fm.horizontalAdvance(cand) <= inner.width():
                    label = cand
            elided = fm.elidedText(label, Qt.TextElideMode.ElideRight, int(inner.width()))
            p.setPen(
                QColor("#ffffff")
                if (is_own or threat is not None)
                else (QColor("#c4b5fd") if is_ext else QColor("#e2e8f0"))
            )
            p.drawText(inner, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

            # Compact character badge tucked below own card without covering neighbor cards
            if is_own and not self._compact_mode:
                names = self._characters_at(sid)
                if names:
                    p.setFont(sub_font)
                    fm_s = QFontMetrics(sub_font)
                    tag = f"◆ {names[0]}" if len(names) == 1 else f"◆ {len(names)}角色在线"
                    tw = fm_s.horizontalAdvance(tag) + 12
                    th = fm_s.height() + 3
                    tbox = QRectF(sp.x() - tw / 2, rect.bottom() + 3, tw, th)
                    tr = th / 2.0 if is_glass else 5.0
                    p.setPen(QPen(QColor(SELF_COLOR), 1.0))
                    p.setBrush(QColor(8, 22, 34, 240))
                    p.drawRoundedRect(tbox, tr, tr)
                    p.setPen(QColor(SELF_COLOR))
                    p.drawText(tbox, Qt.AlignmentFlag.AlignCenter, tag)
                    occupied.append(tbox)

        # Draw floating threat callout badges above/around cards
        for sp, threat in threat_nodes:
            box = self._paint_threat_badge(p, sp, threat, hh, now, occupied)
            occupied.append(box.adjusted(-3, -2, 3, 2))
        p.setFont(self.font())

    def _cache_local_geometry(self) -> None:
        """Project once per view transform, alongside the static gate edges."""
        self._local_points = {sid: self._to_screen(pt) for sid, pt in self._world_pos.items()}
        self._local_bounds = {}
        self._local_obstacles = []
        self._local_labels.clear()
        half = self.NODE_RADIUS * max(0.8, min(1.6, math.sqrt(self._zoom))) + 2
        for sid, pt in self._local_points.items():
            # Clip against the largest animation halo, but place labels against the node.
            self._local_bounds[sid] = QRectF(pt.x() - 32, pt.y() - 32, 64, 64).toAlignedRect()
            self._local_obstacles.append(QRectF(pt.x() - half, pt.y() - half, half * 2, half * 2))

    def _paint_nodes(
        self, p: QPainter, now: float, pulse: float, dirty: Optional[QRegion] = None
    ) -> None:
        base_r = self.NODE_RADIUS * (0.78 if self._compact_mode else 1.0)
        radius = base_r * max(0.8, min(1.6, math.sqrt(self._zoom)))
        own_ids = set(self.own_system_ids())
        show_all_labels = len(self._visible_ids) <= 90 or self._zoom >= 1.6
        font_delta = -2.5 if self._compact_mode else -1.5
        base_font = self._ui_font(delta=font_delta, bold=False)
        bold_font = self._ui_font(delta=font_delta, bold=True)
        t = self._theme_palette()
        is_light = bool(t["is_light"])
        self_accent = str(t["accent"]) if is_light else SELF_COLOR
        sel_ring = QColor("#0f172a") if is_light else QColor("#f8fafc")
        node_rim = QColor("#ffffff") if is_light else QColor("#0b1017")
        label_queue: list[tuple[int, int, QPointF, SolarSystem, bool]] = []

        if not self._local_labels:
            dirty = None
        if dirty is None:
            self._local_labels.clear()
        for sid, sp in self._local_points.items():
            if dirty is not None and not dirty.intersects(self._local_bounds[sid]):
                # A label can extend into the repaint even if its node is outside.
                if sid not in self._local_labels:
                    continue
                if not dirty.intersects(self._local_labels[sid].adjusted(-4, -4, 4, 4).toAlignedRect()):
                    continue
            s = self._starmap.get(sid)
            if s is None:
                continue
            threat = self._threats.get(sid)
            is_own = sid in own_ids

            # Threat halo (pulsing) or clear glow
            if threat is not None:
                if threat.is_clear:
                    halo = QColor(CLEAR_COLOR)
                    halo.setAlpha(70)
                    halo_r = radius + 7
                else:
                    halo = QColor(SEVERITY_COLORS[threat.severity])
                    age = now - threat.updated_mono
                    fresh = age < 60
                    halo.setAlpha(int(70 + 120 * pulse) if fresh else 80)
                    halo_r = radius + 6 + (10 * pulse if fresh else 4)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(sp, halo_r, halo_r)

            # Own-location double ring
            if is_own:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(self_accent), 2.4))
                p.drawEllipse(sp, radius + 5, radius + 5)
                ring = QColor(self_accent)
                ring.setAlpha(int(60 + 80 * (1 - pulse)))
                p.setPen(QPen(ring, 1.4))
                p.drawEllipse(sp, radius + 10 + 3 * pulse, radius + 10 + 3 * pulse)

            # Core node coloured by security
            p.setPen(QPen(node_rim, 1.5))
            p.setBrush(security_color(s.security))
            p.drawEllipse(sp, radius, radius)

            if sid == self._selected_id or sid == self._hover_id:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(sel_ring, 1.6, Qt.PenStyle.DotLine))
                p.drawEllipse(sp, radius + 3.5, radius + 3.5)

            important = is_own or threat is not None or sid in (self._selected_id, self._hover_id)
            if sid in (self._selected_id, self._hover_id) or is_own:
                prio = 0
            elif threat is not None:
                prio = 1
            elif self._distances.get(sid, 99) <= 2:
                prio = 2
            else:
                prio = 3
            if show_all_labels or important:
                label_queue.append((prio, sid, sp, s, is_own))

        occupied = self._local_obstacles.copy()
        # Pass 2: threat callout badges first (highest visual priority)
        for sid in self._visible_ids:
            threat = self._threats.get(sid)
            sp = self._local_points.get(sid)
            if threat is not None and sp is not None:
                box = self._paint_threat_badge(p, sp, threat, radius, now, occupied)
                occupied.append(box.adjusted(-3, -2, 3, 2))

        # Pass 3: node text labels sorted by tactical priority with collision avoidance
        label_queue.sort(key=lambda item: (item[0], self._distances.get(item[1], 99)))
        for prio, sid, sp, s, is_own in label_queue:
            important = prio <= 1
            if dirty is not None and sid not in self._local_labels:
                continue
            box = self._paint_node_label(
                p, sp, s, radius, is_own, bold_font if important else base_font, occupied, important,
                self._local_labels.get(sid),
            )
            if box is not None:
                self._local_labels[sid] = box
                occupied.append(box.adjusted(-2, -1, 2, 1))

    def _paint_node_label(
        self,
        p: QPainter,
        sp: QPointF,
        s: SolarSystem,
        radius: float,
        is_own: bool,
        font: QFont,
        occupied: list[QRectF],
        force_draw: bool,
        chosen_rect: Optional[QRectF] = None,
    ) -> Optional[QRectF]:
        p.setFont(font)
        dist = self._distances.get(s.system_id)
        sec_txt = "" if self._compact_mode else f"{display_security(s.security):.1f}"
        label = self._sys_name(s) + (
            f" {dist}j" if (dist is not None and dist > 0 and self._compact_mode)
            else (f"  {dist}j" if (dist is not None and dist > 0) else "")
        )
        fm = QFontMetrics(font)
        names = [] if self._compact_mode else (self._characters_at(s.system_id) if is_own else [])
        tag = ("◆ " + "、".join(names[:3]) + (" 等" if len(names) > 3 else "")) if names else ""
        line1_w = fm.horizontalAdvance(label) + ((5 + fm.horizontalAdvance(sec_txt)) if sec_txt else 0)
        total_w = max(line1_w, fm.horizontalAdvance(tag) if tag else 0)
        total_h = fm.height() * (2 if tag else 1)

        candidates = [
            QPointF(sp.x() + radius + 5, sp.y() - fm.height() / 2),
            QPointF(sp.x() - radius - 5 - total_w, sp.y() - fm.height() / 2),
            QPointF(sp.x() - total_w / 2, sp.y() + radius + 3),
            QPointF(sp.x() - total_w / 2, sp.y() - radius - 3 - total_h),
        ]
        if chosen_rect is None:
            for pt in candidates:
                cand = QRectF(pt.x(), pt.y(), total_w, total_h)
                if not any(cand.intersects(r) for r in occupied):
                    chosen_rect = cand
                    break
        if chosen_rect is None:
            if not force_draw:
                p.setFont(self.font())
                return None
            chosen_rect = QRectF(candidates[0].x(), candidates[0].y(), total_w, total_h)

        t = self._theme_palette()
        is_light = bool(t["is_light"])
        self_accent = str(t["accent"]) if is_light else SELF_COLOR
        tx = chosen_rect.left()
        ty = chosen_rect.top() + fm.ascent()
        p.setPen(QColor(255, 255, 255, 225) if is_light else QColor(5, 8, 13, 225))
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            p.drawText(QPointF(tx + dx, ty + dy), label)
        p.setPen(QColor(self_accent) if is_own else QColor(str(t["map_card_text"])))
        p.drawText(QPointF(tx, ty), label)
        if sec_txt:
            p.setPen(security_color(s.security))
            p.drawText(QPointF(tx + fm.horizontalAdvance(label) + 5, ty), sec_txt)
        if tag:
            p.setPen(QColor(self_accent))
            p.drawText(QPointF(tx, ty + fm.height()), tag)
        p.setFont(self.font())
        return chosen_rect

    def _paint_threat_badge(
        self,
        p: QPainter,
        sp: QPointF,
        t: ThreatMarker,
        radius: float,
        now: float,
        occupied: list[QRectF],
    ) -> QRectF:
        font = self._ui_font(delta=-1.5, bold=True)
        p.setFont(font)
        fm = QFontMetrics(font)
        jump_txt = "" if t.jumps is None else ("同星系 · " if t.jumps == 0 else f"{t.jumps}跳 · ")
        text = f"{jump_txt}{t.short_tags()} · {format_age(now - t.updated_mono)}"
        w = fm.horizontalAdvance(text) + 14
        h = fm.height() + 6
        base_box = QRectF(sp.x() - w / 2, sp.y() - radius - 14 - h, w, h)
        below_dy = radius * 2 + 28 + h
        candidates = [
            (0.0, 0.0),
            (0.0, below_dy),
            (0.0, -(h + 8)),
            (-w * 0.45, 0.0),
            (w * 0.45, 0.0),
            (-w * 0.45, below_dy),
            (w * 0.45, below_dy),
        ]
        box = base_box
        for dx, dy in candidates:
            cand = base_box.translated(dx, dy)
            if not any(cand.intersects(r) for r in occupied):
                box = cand
                break
        pal = self._theme_palette()
        is_light = bool(pal["is_light"])
        color = QColor(CLEAR_COLOR if t.is_clear else SEVERITY_COLORS[t.severity])
        bg = QColor(color)
        bg.setAlpha(38 if is_light else 45)
        badge_r = 7.0
        p.setPen(QPen(color, 1.2))
        p.setBrush(QColor(255, 255, 255, 240) if is_light else QColor(8, 12, 20, 235))
        p.drawRoundedRect(box, badge_r, badge_r)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(box.adjusted(1, 1, -1, -1), max(2.0, badge_r - 1), max(2.0, badge_r - 1))
        p.setPen(QPen(color, 1.2))
        stem_x = max(box.left() + 8.0, min(box.right() - 8.0, sp.x()))
        stem_y = box.bottom() if box.bottom() < sp.y() else box.top()
        target_y = (sp.y() - radius - 3) if box.bottom() < sp.y() else (sp.y() + radius + 3)
        p.drawLine(QPointF(stem_x, stem_y), QPointF(sp.x(), target_y))
        p.setPen(QColor("#0f172a") if is_light else QColor("#f8fafc"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.setFont(self.font())
        return box

    def _adapt_hud_color(self, color: str) -> str:
        """Resolve a tone name or raw hex (mods, threat severity) to a readable HUD text color."""
        t = self._theme_palette()
        if color in TONE_KEYS:
            color = str(t[TONE_KEYS[color]])
        r, g, b, _ = t["map_hud_bg"]  # type: ignore[misc]
        return ensure_contrast(color, QColor(r, g, b).name())

    def _draw_panel(
        self,
        p: QPainter,
        anchor: QPointF,
        title: str,
        lines: list[tuple[str, str]],
        align_right: bool = False,
        max_width: int = 420,
        title_color: Optional[str] = None,
    ) -> QRectF:
        """Draw a translucent HUD card; returns its rect."""
        t = self._theme_palette()
        resolved_title = self._adapt_hud_color(title_color or str(t["accent_soft"]))
        body_font = self._ui_font(delta=0.0, bold=False)
        title_font = self._ui_font(delta=0.0, bold=True)
        fm_b, fm_t = QFontMetrics(body_font), QFontMetrics(title_font)
        pad = 11
        elided = [(fm_b.elidedText(txt, Qt.TextElideMode.ElideRight, max_width), c) for txt, c in lines]
        width = max([fm_t.horizontalAdvance(title)] + [fm_b.horizontalAdvance(txt) for txt, _ in elided])
        width = min(width, max_width) + pad * 2
        height = pad * 2 + fm_t.height() + 5 + len(elided) * (fm_b.height() + 3)
        x = anchor.x() - width if align_right else anchor.x()
        rect = QRectF(x, anchor.y(), width, height)
        hud_r = 10.0

        br, bg_c, bb, ba = t["map_hud_bg"]
        er, eg, eb, ea = t["map_hud_border"]
        p.setPen(QPen(QColor(int(er), int(eg), int(eb), int(ea)), 1.1))
        p.setBrush(QColor(int(br), int(bg_c), int(bb), int(ba)))
        p.drawRoundedRect(rect, hud_r, hud_r)
        p.setPen(QPen(QColor(resolved_title), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(rect.left() + 12, rect.top() + 1.5), QPointF(rect.left() + 52, rect.top() + 1.5))

        y = rect.top() + pad + fm_t.ascent()
        p.setFont(title_font)
        p.setPen(QColor(resolved_title))
        p.drawText(QPointF(rect.left() + pad, y), title)
        y += fm_t.descent() + 4
        p.setFont(body_font)
        for text, color in elided:
            y += fm_b.ascent() + 1
            p.setPen(QColor(self._adapt_hud_color(color)))
            p.drawText(QPointF(rect.left() + pad, y), text)
            y += fm_b.descent() + 1
        return rect

    def _draw_collapsed_pill(
        self,
        p: QPainter,
        anchor: QPointF,
        text: str,
        accent_color: str,
        align_right: bool = False,
    ) -> QRectF:
        t = self._theme_palette()
        font = self._ui_font(delta=-0.5, bold=True)
        p.setFont(font)
        fm = QFontMetrics(font)
        w = fm.horizontalAdvance(text) + 22
        h = fm.height() + 10
        x = anchor.x() - w if align_right else anchor.x()
        rect = QRectF(x, anchor.y(), w, h)
        pill_r = 9.0
        c = QColor(self._adapt_hud_color(accent_color))
        border = QColor(c)
        border.setAlpha(155)
        br, bg_c, bb, ba = t["map_hud_bg"]
        p.setPen(QPen(border, 1.2))
        p.setBrush(QColor(int(br), int(bg_c), int(bb), int(ba)))
        p.drawRoundedRect(rect, pill_r, pill_r)
        p.setPen(c)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        p.setFont(self.font())
        return rect

    def _paint_hud_status(self, p: QPainter) -> QRectF:
        dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        loc_key = tuple(
            (loc.character_name, loc.system_name)
            for loc in sorted(self._locations, key=lambda x: x.character_name.lower())[:6]
        )
        key = (
            dpr,
            self._ui_theme,
            self._ui_font_family,
            self._ui_font_size,
            self._name_lang,
            self._hud_status_expanded,
            self._running,
            self._guard_mode,
            self._muted,
            tuple(self._intel_channels[:4]),
            len(self._intel_channels),
            tuple(self._vision_lines[:4]),
            tuple(self._mod_hud_lines[:5]),
            self._notify_line,
            self._manual_focus_id,
            loc_key,
            len(self._locations),
        )
        if self._hud_status_cache is not None and self._hud_status_cache_key == key:
            p.drawPixmap(0, 0, self._hud_status_cache)
            self._hud_status_toggle_rect = self._hud_status_cache_toggle
            return self._hud_status_cache_rect

        # Render into a compact transparent HiDPI QPixmap so 30 FPS threat animations blit crisply
        est_w = min(max(self.width(), 500), 480)
        est_h = min(max(self.height(), 400), 440)
        pix = self._make_hidpi_pixmap(est_w, est_h)
        pix.fill(Qt.GlobalColor.transparent)
        bp = QPainter(pix)
        bp.setRenderHint(QPainter.RenderHint.Antialiasing)
        bp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        rect = self._paint_hud_status_direct(bp)
        bp.end()
        self._hud_status_cache = pix
        self._hud_status_cache_key = key
        self._hud_status_cache_rect = rect
        self._hud_status_cache_toggle = QRectF(self._hud_status_toggle_rect)
        p.drawPixmap(0, 0, pix)
        return rect

    def _paint_hud_status_direct(self, p: QPainter) -> QRectF:
        t = self._theme_palette()
        accent_soft = str(t["accent_soft"])
        if not self._hud_status_expanded:
            n_loc = len(self._locations)
            guard_tag = "驻守中" if self._guard_mode else "在席"
            pill = f"▶ 本方态势 · {guard_tag}" + (f" · {n_loc}角色" if n_loc else "")
            color = "warning" if self._guard_mode else accent_soft
            rect = self._draw_collapsed_pill(p, QPointF(12, 12), pill, color, align_right=False)
            self._hud_status_toggle_rect = rect
            return rect

        lines: list[tuple[str, str]] = []
        if self._running:
            tags = ["● 监控运行中"]
            tags.append("● 离席驻守(推手机)" if self._guard_mode else "○ 在席电脑前(不推手机)")
            if self._muted:
                tags.append("电脑已静音")
            lines.append(("  ·  ".join(tags), "warning" if self._guard_mode else "success"))
        else:
            lines.append(("○ 监控已暂停", "warning"))

        pal = self._theme_palette()
        self_col = str(pal.get("map_self_accent") or pal["accent"])
        soft_col = str(pal["accent_soft"])
        if self._locations:
            for loc in sorted(self._locations, key=lambda x: x.character_name.lower())[:5]:
                s = self._starmap.resolve_name(loc.system_name)
                if s:
                    lines.append((
                        f"◆ {loc.character_name} @ {self._sys_name(s)} ({display_security(s.security):.1f}) · {self._region_name(s)}",
                        self_col,
                    ))
                else:
                    lines.append((f"◆ {loc.character_name} @ {loc.system_name}", self_col))
            if len(self._locations) > 5:
                lines.append((f"… 另有 {len(self._locations) - 5} 个角色", "muted"))
        else:
            lines.append(("◇ 尚未定位角色（等待 Local 日志）", "muted"))

        if self._intel_channels:
            ch_txt = "、".join(self._intel_channels[:3])
            if len(self._intel_channels) > 3:
                ch_txt += f" 等{len(self._intel_channels)}个"
            lines.append((f"📡 联盟频道：{ch_txt}", soft_col))
        else:
            lines.append(("📡 联盟频道：未勾选（前往日志规则页勾选）", "warning"))

        if self._vision_lines:
            lines.extend(self._vision_lines[:4])
        else:
            lines.append(("◉ 本地视觉：未启用监控区", "muted"))
        lines.append(self._notify_line)
        if self._mod_hud_lines:
            lines.extend(self._mod_hud_lines[:5])
        if self._manual_focus_id is not None:
            fs = self._starmap.get(self._manual_focus_id)
            if fs:
                lines.append((f"◎ 手动视角：{self._sys_name(fs)}（右键/按钮可回到我的位置）", "external"))
        rect = self._draw_panel(p, QPointF(12, 12), "▼ 本方态势（点击收起）", lines, max_width=440)
        self._hud_status_toggle_rect = QRectF(rect.left(), rect.top(), rect.width(), 32.0)
        return rect

    def _paint_hud_threats(self, p: QPainter, now: float) -> QRectF:
        threats = self.active_threats()
        if not self._hud_threats_expanded:
            if threats:
                color = SEVERITY_COLORS[threats[0].severity]
                pill = f"◀ 威胁雷达 ({len(threats)})"
            else:
                color = "success"
                pill = "◀ 威胁雷达 (0)"
            rect = self._draw_collapsed_pill(
                p, QPointF(self.width() - 12, 12), pill, color, align_right=True
            )
            self._hud_threats_toggle_rect = rect
            return rect

        lines: list[tuple[str, str]] = []
        title_color = "success"
        if not threats:
            lines.append((f"✓ 视野内暂无威胁（威胁标记保留 {self.threat_ttl_seconds // 60} 分钟）", "success"))
        else:
            top = threats[0]
            title_color = SEVERITY_COLORS[top.severity]
            for t in threats[:6]:
                if t.jumps is None:
                    dist = "距离未知"
                elif t.jumps == 0:
                    dist = "同星系!"
                else:
                    dist = f"{t.jumps}跳"
                off_map = "" if t.system_id in self._world_pos else " (视野外)"
                t_sys = self._starmap.get(t.system_id)
                t_name = self._sys_name(t_sys) if t_sys else t.system_name
                lines.append((
                    f"[{t.severity.label_zh}] {dist} · {t_name}{off_map} · "
                    f"{t.short_tags()} · {format_age(now - t.updated_mono)}",
                    SEVERITY_COLORS[t.severity],
                ))
            if len(threats) > 6:
                lines.append((f"… 另有 {len(threats) - 6} 处威胁", "muted"))
        cleared = [t for t in self._threats.values() if t.is_clear]
        if cleared:
            names = "、".join(
                (self._sys_name(s_obj) if (s_obj := self._starmap.get(t.system_id)) else t.system_name)
                for t in cleared[:4]
            )
            lines.append((f"已清场：{names}", CLEAR_COLOR))
        title = f"▼ 威胁雷达 · {len(threats)} 处活跃（点击收起）" if threats else "▼ 威胁雷达（点击收起）"
        rect = self._draw_panel(
            p, QPointF(self.width() - 12, 12), title, lines,
            align_right=True, max_width=400, title_color=title_color,
        )
        self._hud_threats_toggle_rect = QRectF(rect.left(), rect.top(), rect.width(), 32.0)
        return rect

    def _paint_hud_selected(self, p: QPainter, now: float) -> None:
        target_id = self._hover_id if self._hover_id is not None else self._selected_id
        if target_id is None:
            return
        s = self._starmap.get(target_id)
        if s is None:
            return
        name_txt = self._sys_name_with_alt(s)
        lines: list[tuple[str, str]] = [
            (f"星域：{self._region_name(s)}  ·  安等 {display_security(s.security):.1f}", "text")
        ]
        pal = self._theme_palette()
        self_col = str(pal.get("map_self_accent") or pal["accent"])
        soft_col = str(pal["accent_soft"])
        jumps, loc, route = self._starmap.nearest_character_route(target_id, self._locations)
        if jumps is not None and loc is not None:
            if jumps == 0:
                lines.append((f"位置：{loc.character_name} 当前所在星系", self_col))
            else:
                route_names = [
                    (self._sys_name(rs) if (rs := self._starmap.get(rid)) else str(rid))
                    for rid in route[:6]
                ]
                suffix = f" … → {self._sys_name(s)}" if len(route) > 6 else ""
                lines.append((
                    f"距 {loc.character_name} {jumps} 跳：{' → '.join(route_names)}{suffix}",
                    soft_col,
                ))
        nbs = [self._sys_name(ns) for n in s.neighbors if (ns := self._starmap.get(n))]
        if nbs:
            lines.append((f"相邻星门：{'、'.join(nbs[:6])}", "muted"))
        t = self._threats.get(target_id)
        if t is not None:
            c = CLEAR_COLOR if t.is_clear else SEVERITY_COLORS[t.severity]
            lines.append((f"态势：{t.short_tags()} · {format_age(now - t.updated_mono)}", c))
            if t.title:
                lines.append((t.title, "text"))

        panel_h_est = 44 + len(lines) * 20
        self._draw_panel(
            p,
            QPointF(12, max(180.0, self.height() - 36.0 - panel_h_est)),
            f"星系详情 · {name_txt}",
            lines,
            max_width=440,
            title_color=str(self._theme_palette()["accent"]),
        )

    def _paint_legend(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        strip_h = 28
        dpr = round(max(1.0, float(self.devicePixelRatioF())), 2)
        key = (
            w,
            dpr,
            self._ui_theme,
            self._mode,
            self._active_region_id,
            self.jump_range,
            self._name_lang,
            self._ui_font_family,
            self._ui_font_size,
        )
        if self._legend_cache is None or self._legend_cache_key != key:
            pix = self._make_hidpi_pixmap(w, strip_h)
            pix.fill(Qt.GlobalColor.transparent)
            bp = QPainter(pix)
            bp.setRenderHint(QPainter.RenderHint.Antialiasing)
            bp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            self._paint_legend_direct(bp, w, strip_h)
            bp.end()
            self._legend_cache = pix
            self._legend_cache_key = key
        p.drawPixmap(0, h - strip_h, self._legend_cache)

    def _paint_legend_direct(self, p: QPainter, width: int, strip_h: int) -> None:
        t = self._theme_palette()
        is_light = bool(t["is_light"])
        font = self._ui_font(delta=-2.0, bold=False)
        p.setFont(font)
        fm = QFontMetrics(font)
        x, y = 14.0, strip_h - 10.0
        self_dot = str(t["accent"]) if is_light else SELF_COLOR
        items = [
            (self_dot, "你的位置"), (SEVERITY_COLORS[AlertSeverity.CRITICAL], "紧急"),
            (SEVERITY_COLORS[AlertSeverity.HIGH], "高危"), (SEVERITY_COLORS[AlertSeverity.MEDIUM], "关注"),
            (CLEAR_COLOR, "清场"), ("#2c75e1", "高安"), ("#dc6d07", "低安"), (NULLSEC_COLOR, "00"),
        ]
        lbl_col = QColor(str(t["text_muted"]))
        for color, label in items:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(x + 4, y - fm.ascent() / 2 + 1), 4, 4)
            p.setPen(lbl_col)
            p.drawText(QPointF(x + 12, y), label)
            x += 12 + fm.horizontalAdvance(label) + 12
        if self._mode == "smt":
            rl = self._starmap.get_region_layout(self._active_region_id) if self._active_region_id else None
            rname = rl.display_name(self._name_lang) if rl else ""
            hint = f"规整星域图 · {rname} · 滚轮缩放 · 拖动平移 · 双击跨区星系跳转 · 右键菜单"
        else:
            hint = f"周边星门图 · 视野 {self.jump_range} 跳 · 滚轮缩放 · 拖动平移 · 双击居中 · 右键菜单"
        p.setPen(lbl_col)
        p.drawText(QPointF(width - 14 - fm.horizontalAdvance(hint), y), hint)
        p.setFont(self.font())

    def _paint_compact_offscreen_threats(self, p: QPainter, _now: float) -> None:
        """Draw directional edge pills for active threats outside the compact viewport."""
        self._offscreen_badge_rects = []
        w, h = float(self.width()), float(self.height())
        if w < 160 or h < 120:
            return
        threats = [t for t in self.active_threats() if t.severity.rank >= AlertSeverity.MEDIUM.rank]
        if not threats:
            return
        view_inner = QRectF(8.0, 8.0, w - 16.0, h - 16.0)
        cx, cy = w / 2.0, h / 2.0
        font = self._ui_font(delta=-2.5, bold=True)
        fm = QFontMetrics(font)
        p.setFont(font)
        t_pal = self._theme_palette()
        is_light = bool(t_pal["is_light"])
        arrows = ("→", "↘", "↓", "↙", "←", "↖", "↑", "↗")
        placed: list[QRectF] = []
        external_idx = 0

        for m in threats[:6]:
            if len(placed) >= 4:
                break
            sp = self._screen_pos(m.system_id)
            if sp is not None and view_inner.contains(sp):
                continue
            s = self._starmap.get(m.system_id)
            name = self._sys_name(s) if s is not None else m.system_name
            j_txt = f" {m.jumps}j" if m.jumps is not None else ""
            if sp is not None:
                dx, dy = sp.x() - cx, sp.y() - cy
                ang = math.atan2(dy, dx)
                arrow = arrows[int(round(ang / (math.pi / 4.0))) % 8]
                txt = f"{arrow} {name}{j_txt}"
                bw = min(w * 0.48, fm.horizontalAdvance(txt) + 14.0)
                bh = fm.height() + 6.0
                pad_x = bw / 2.0 + 10.0
                pad_y = bh / 2.0 + 10.0
                lim_x = max(1.0, w / 2.0 - pad_x)
                lim_y = max(1.0, h / 2.0 - pad_y)
                scale = min(
                    lim_x / abs(dx) if abs(dx) > 1e-3 else 1e9,
                    lim_y / abs(dy) if abs(dy) > 1e-3 else 1e9,
                )
                px = max(pad_x, min(w - pad_x, cx + dx * scale))
                py = max(pad_y, min(h - pad_y, cy + dy * scale))
                box = QRectF(px - bw / 2.0, py - bh / 2.0, bw, bh)
            else:
                txt = f"◎ {name}{j_txt}"
                bw = min(w * 0.48, fm.horizontalAdvance(txt) + 14.0)
                bh = fm.height() + 6.0
                box = QRectF(w - bw - 10.0, 10.0 + external_idx * (bh + 4.0), bw, bh)
                external_idx += 1

            # Nudge vertically if overlapping an already placed edge badge
            for _ in range(4):
                if not any(box.intersects(r) for r in placed):
                    break
                step = bh + 4.0
                if box.bottom() + step <= h - 10.0:
                    box.translate(0.0, step)
                elif box.top() - step >= 10.0:
                    box.translate(0.0, -step)
            placed.append(box)
            self._offscreen_badge_rects.append((box, m.system_id))

            col = QColor(SEVERITY_COLORS[m.severity])
            bg = (
                QColor(255, 255, 255, 238)
                if is_light
                else QColor(col.red() // 4 + 14, col.green() // 4 + 10, col.blue() // 4 + 12, 238)
            )
            fg = QColor("#0f172a") if is_light else QColor("#ffffff")
            p.setPen(QPen(col, 1.6))
            p.setBrush(bg)
            p.drawRoundedRect(box, bh / 2.0, bh / 2.0)
            p.setPen(fg)
            elided = fm.elidedText(txt, Qt.TextElideMode.ElideRight, int(bw - 10.0))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, elided)
        p.setFont(self.font())

    def _paint_critical_flash(self, p: QPainter, now: float, pulse: float) -> None:
        if self._compact_mode:
            if self.has_active_alert_border():
                sev = self._alert_border_severity
                is_crit = sev == AlertSeverity.CRITICAL
                pulse_secs = 15.0 if is_crit else 12.0
                elapsed = max(0.0, now - self._alert_border_mono)
                color = QColor(SEVERITY_COLORS[sev])
                p.setBrush(Qt.BrushStyle.NoBrush)
                if elapsed < pulse_secs:
                    fade = max(0.35, 1.0 - (elapsed / pulse_secs) * 0.55)
                    outer_a = int(fade * (145 + 110 * pulse))
                    inner_a = int(fade * (45 + 85 * pulse))
                    inner = QColor(color)
                    inner.setAlpha(max(0, min(255, inner_a)))
                    p.setPen(QPen(inner, 10))
                    p.drawRoundedRect(QRectF(self.rect()).adjusted(5.0, 5.0, -5.0, -5.0), 6, 6)
                    color.setAlpha(max(0, min(255, outer_a)))
                    p.setPen(QPen(color, 5 if is_crit else 4))
                    p.drawRoundedRect(QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5), 6, 6)
                else:
                    color.setAlpha(215 if is_crit else 175)
                    p.setPen(QPen(color, 4 if is_crit else 3))
                    p.drawRoundedRect(QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0), 6, 6)
                return
            if not self._running:
                color = QColor(SEVERITY_COLORS[AlertSeverity.CRITICAL])
                color.setAlpha(125)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(color, 3, Qt.PenStyle.DashLine))
                p.drawRoundedRect(QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0), 6, 6)
            return

        elapsed = now - self._last_critical_mono
        if self._last_critical_mono <= 0 or elapsed > 12:
            return
        alpha = int((1 - elapsed / 12) * (90 + 140 * pulse))
        color = QColor(SEVERITY_COLORS[AlertSeverity.CRITICAL])
        color.setAlpha(max(0, min(255, alpha)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color, 5))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5), 6, 6)
