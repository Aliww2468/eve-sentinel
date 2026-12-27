"""Core domain models for EVE-Sentinel."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Optional
import uuid


class AlertSeverity(str, Enum):
    """Alert severity levels ordered from lowest to highest."""

    INFO = "info"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {
            AlertSeverity.INFO: 0,
            AlertSeverity.MEDIUM: 1,
            AlertSeverity.HIGH: 2,
            AlertSeverity.CRITICAL: 3,
        }[self]

    @property
    def label_zh(self) -> str:
        return {
            AlertSeverity.INFO: "信息",
            AlertSeverity.MEDIUM: "关注",
            AlertSeverity.HIGH: "高危",
            AlertSeverity.CRITICAL: "紧急",
        }[self]

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, AlertSeverity):
            return NotImplemented
        return self.rank >= other.rank


class AlertSource(str, Enum):
    INTEL_LOG = "intel_log"
    LOCAL_VISION = "local_vision"
    MOD = "mod"
    SYSTEM = "system"


@dataclass
class AlertEvent:
    severity: AlertSeverity
    source: AlertSource
    title: str
    message: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    timestamp: datetime = field(default_factory=datetime.now)
    system_name: Optional[str] = None
    jumps: Optional[int] = None
    nearest_character: Optional[str] = None
    nearest_system: Optional[str] = None
    channel_name: Optional[str] = None
    speaker: Optional[str] = None
    raw_text: str = ""
    is_clear: bool = False
    is_kill: bool = False
    is_backfill: bool = False
    ships: list[str] = field(default_factory=list)
    reported_count: Optional[int] = None
    has_gate_camp: bool = False
    has_nv: bool = False
    zone_name: Optional[str] = None
    local_count: Optional[int] = None
    previous_local_count: Optional[int] = None
    red_count: int = 0
    orange_count: int = 0
    neutral_count: int = 0
    tts_text: str = ""

    def format_short_time(self) -> str:
        return self.timestamp.strftime("%H:%M:%S")


@dataclass
class CharacterLocation:
    character_name: str
    character_id: str
    system_name: str
    updated_at: datetime
    log_file: str = ""


@dataclass
class RectRegion:
    left: int
    top: int
    width: int
    height: int

    def is_valid(self) -> bool:
        return self.width >= 8 and self.height >= 8

    def to_dict(self) -> dict[str, int]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> Optional["RectRegion"]:
        if not data:
            return None
        return cls(
            left=int(data.get("left", 0)),
            top=int(data.get("top", 0)),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
        )


@dataclass
class LocalWatchZone:
    """Configuration for a single EVE client's Local window watch zone."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = "主号本地"
    enabled: bool = True
    character_name: str = ""
    capture_mode: str = "desktop"  # "desktop" (mss screen coords) or "window" (PrintWindow relative coords)
    window_title: str = ""
    member_list_region: Optional[RectRegion] = None
    header_count_region: Optional[RectRegion] = None
    detect_red: bool = True
    detect_orange: bool = False
    detect_neutral: bool = False
    detect_count_increase: bool = False
    min_standing_pixels: int = 10
    neutral_min_text_pixels: int = 18
    neutral_row_height: int = 18
    neutral_exclude_top_rows: int = 0
    self_neutral_offset: int = 1
    confirm_frames: int = 2
    min_confidence: int = 65

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "character_name": self.character_name,
            "capture_mode": self.capture_mode,
            "window_title": self.window_title,
            "member_list_region": self.member_list_region.to_dict()
            if self.member_list_region
            else None,
            "header_count_region": self.header_count_region.to_dict()
            if self.header_count_region
            else None,
            "detect_red": self.detect_red,
            "detect_orange": self.detect_orange,
            "detect_neutral": self.detect_neutral,
            "detect_count_increase": self.detect_count_increase,
            "min_standing_pixels": self.min_standing_pixels,
            "neutral_min_text_pixels": self.neutral_min_text_pixels,
            "neutral_row_height": self.neutral_row_height,
            "neutral_exclude_top_rows": self.neutral_exclude_top_rows,
            "self_neutral_offset": self.self_neutral_offset,
            "confirm_frames": self.confirm_frames,
            "min_confidence": self.min_confidence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LocalWatchZone":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            name=str(data.get("name") or "未命名监控区"),
            enabled=bool(data.get("enabled", True)),
            character_name=str(data.get("character_name") or ""),
            capture_mode="window" if str(data.get("capture_mode") or "").lower() == "window" else "desktop",
            window_title=str(data.get("window_title") or ""),
            member_list_region=RectRegion.from_dict(data.get("member_list_region")),
            header_count_region=RectRegion.from_dict(data.get("header_count_region")),
            detect_red=bool(data.get("detect_red", True)),
            detect_orange=bool(data.get("detect_orange", False)),
            detect_neutral=bool(data.get("detect_neutral", False)),
            detect_count_increase=bool(data.get("detect_count_increase", False)),
            min_standing_pixels=int(data.get("min_standing_pixels", 10)),
            neutral_min_text_pixels=int(data.get("neutral_min_text_pixels", 18)),
            neutral_row_height=int(data.get("neutral_row_height", 18)),
            neutral_exclude_top_rows=int(data.get("neutral_exclude_top_rows", 0)),
            self_neutral_offset=max(0, int(data.get("self_neutral_offset", 1))),
            confirm_frames=max(1, int(data.get("confirm_frames", 2))),
            min_confidence=max(30, min(95, int(data.get("min_confidence", 65)))),
        )


@dataclass
class LocalVisionSnapshot:
    """Result of analyzing one capture frame for a LocalWatchZone."""

    zone_id: str
    zone_name: str
    timestamp: datetime = field(default_factory=datetime.now)
    red_rows: int = 0
    orange_rows: int = 0
    neutral_rows: int = 0
    friendly_rows: int = 0
    total_detected_rows: int = 0
    header_count: Optional[int] = None
    header_raw_text: str = ""
    count_increased: bool = False
    previous_header_count: Optional[int] = None
    confidence: int = 0
    filtered_low_conf_rows: int = 0
    hostile_names: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def has_hostile_standing(self) -> bool:
        return self.red_rows > 0 or self.orange_rows > 0 or self.neutral_rows > 0
