"""Application configuration persistence for EVE-Sentinel."""

from __future__ import annotations

import ctypes
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import sys
from typing import Any

from .models import LocalWatchZone


def _get_windows_documents_dir() -> Path | None:
    """Resolve the real Windows Documents folder (handles redirection & OneDrive)."""
    if sys.platform != "win32":
        return None
    try:
        import uuid

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        folder_id = uuid.UUID("{FDD39AD0-238F-46F9-AD04-8D5948010359}")
        guid = _GUID.from_buffer_copy(folder_id.bytes_le)
        out_path = ctypes.c_wchar_p()
        rc = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(guid), 0, None, ctypes.byref(out_path)
        )
        if rc == 0 and out_path.value:
            val = out_path.value
            ctypes.windll.ole32.CoTaskMemFree(out_path)
            return Path(val)
        if out_path.value:
            ctypes.windll.ole32.CoTaskMemFree(out_path)
    except Exception:
        pass
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            raw, _ = winreg.QueryValueEx(key, "Personal")
            if raw:
                return Path(os.path.expandvars(str(raw)))
    except Exception:
        pass
    return None


def _iter_eve_chatlog_candidates() -> list[Path]:
    """Collect candidate EVE Chatlogs directories in priority order."""
    raw_candidates: list[Path] = []
    docs = _get_windows_documents_dir()
    if docs is not None:
        raw_candidates.append(docs / "EVE" / "logs" / "Chatlogs")
    for env_key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        od = os.environ.get(env_key, "").strip()
        if od:
            base = Path(od)
            raw_candidates.append(base / "Documents" / "EVE" / "logs" / "Chatlogs")
            raw_candidates.append(base / "文档" / "EVE" / "logs" / "Chatlogs")
    home = Path.home()
    raw_candidates.append(home / "Documents" / "EVE" / "logs" / "Chatlogs")
    raw_candidates.append(home / "OneDrive" / "Documents" / "EVE" / "logs" / "Chatlogs")
    raw_candidates.append(Path("D:/Documents/EVE/logs/Chatlogs"))
    raw_candidates.append(Path("E:/Documents/EVE/logs/Chatlogs"))

    deduped: list[Path] = []
    seen: set[str] = set()
    for path in raw_candidates:
        key = os.path.normcase(os.path.normpath(str(path)))
        if key not in seen:
            seen.add(key)
            deduped.append(path)
    return deduped


def default_eve_chatlog_dir() -> str:
    """Detect the best Windows EVE Online Chatlogs directory."""
    candidates = _iter_eve_chatlog_candidates()
    first_existing: Path | None = None
    for path in candidates:
        try:
            if not (path.exists() and path.is_dir()):
                continue
            if first_existing is None:
                first_existing = path
            if any(path.glob("*.txt")):
                return str(path)
        except OSError:
            continue
    if first_existing is not None:
        return str(first_existing)
    if candidates:
        return str(candidates[0])
    return str(Path.home() / "Documents" / "EVE" / "logs" / "Chatlogs")


def normalize_eve_chatlog_dir(raw_path: str) -> tuple[str, bool]:
    """Drill into Chatlogs subdirectory when user picks EVE or EVE/logs parent dir."""
    raw = (raw_path or "").strip()
    if not raw:
        return raw, False
    p = Path(raw)
    try:
        if not (p.exists() and p.is_dir()):
            return raw, False
        if any(p.glob("*.txt")):
            return raw, False
        for rel in (Path("Chatlogs"), Path("logs") / "Chatlogs", Path("EVE") / "logs" / "Chatlogs"):
            sub = p / rel
            if sub.exists() and sub.is_dir():
                return str(sub), True
    except OSError:
        return raw, False
    return raw, False


_WRONG_DIR_PATH_HINTS = (
    "eve-online",
    "sharedcache",
    "appdata/local/ccp",
    "appdata\\local\\ccp",
    "appdata/local/eve",
    "appdata\\local\\eve",
    "appdata/roaming/eve online",
    "appdata\\roaming\\eve online",
    "program files",
)
_WRONG_DIR_ENTRIES = (
    "eve-online.exe",
    "evelauncher.exe",
    "exefile.exe",
    "sharedcache",
    "tq",
    ".log-audit.json",
)


def diagnose_eve_chatlog_dir(raw_path: str) -> tuple[str, str, int]:
    """Diagnose an EVE Chatlogs path -> (level, message, txt_count)."""
    raw = (raw_path or "").strip()
    p = Path(raw) if raw else Path("")
    if not raw or not (p.exists() and p.is_dir()):
        return (
            "missing",
            "✗ 目录不存在，请确认 EVE 已安装并点击「浏览更换目录」手动定位（通常在「文档\\EVE\\logs\\Chatlogs」）。",
            0,
        )
    try:
        txt_count = sum(1 for _ in p.glob("*.txt"))
    except OSError:
        txt_count = 0
    if txt_count > 0:
        return ("ok", f"✓ 目录有效，检测到 {txt_count} 份 EVE 聊天日志文件。", txt_count)

    low_path = raw.lower()
    is_wrong = any(hint in low_path for hint in _WRONG_DIR_PATH_HINTS)
    if not is_wrong:
        try:
            is_wrong = any((p / entry).exists() for entry in _WRONG_DIR_ENTRIES) or any(
                p.glob("eve-online-launcher-*.log")
            )
        except OSError:
            is_wrong = False
    if is_wrong:
        return (
            "wrong_dir",
            "⚠ 你选中的是 EVE 启动器程序或启动器调试日志目录（非游戏聊天日志）！启动器「工具 → 打开日志目录」打开的不是聊天日志，请重新选择「文档\\EVE\\logs\\Chatlogs」（若文档在 D 盘或 OneDrive 下，请去对应位置找 EVE\\logs\\Chatlogs）。",
            0,
        )
    return (
        "empty",
        "⚠ 目录存在，但暂未发现 .txt 日志文件。请先登录 EVE 并开启「记录聊天到文件」，然后点击「重新检测」。",
        0,
    )


VALID_UI_THEMES = (
    "obsidian_white",
    "obsidian_cyan",
    "obsidian_gold",
    "caldari_blue",
    "amarr_gold",
    "gallente_emerald",
    "minmatar_crimson",
    "triglavian_violet",
    "dawn_light",
)


def _normalize_theme_key(val: Any) -> str:
    s = str(val or "obsidian_white").strip().lower()
    if s in ("modern", "glass", "photon"):
        return "obsidian_white"
    return s if s in VALID_UI_THEMES else "obsidian_white"


@dataclass
class AudioConfig:
    enabled: bool = True
    sound_enabled: bool = True
    tts_enabled: bool = True
    tts_rate: int = 1
    tts_volume: int = 92
    speak_medium: bool = False
    custom_critical_wav: str = ""
    custom_high_wav: str = ""


@dataclass
class BarkConfig:
    enabled: bool = False
    server_url: str = "https://api.day.app"
    device_key: str = ""
    sound: str = "alarm"
    group: str = "EVE Sentinel"
    level_critical: str = "critical"
    level_high: str = "timeSensitive"
    volume: int = 10
    min_severity: str = "high"


@dataclass
class NtfyConfig:
    enabled: bool = False
    server_url: str = "https://ntfy.sh"
    topic: str = ""
    token: str = ""
    priority_critical: int = 5  # 5=max/urgent (ring+vibrate on Android)
    priority_high: int = 4      # 4=high
    min_severity: str = "high"


@dataclass
class DiscordConfig:
    enabled: bool = False
    webhook_url: str = ""
    mention: str = ""
    min_severity: str = "high"


@dataclass
class TelegramConfig:
    enabled: bool = False
    bot_token: str = ""
    chat_id: str = ""
    api_base: str = "https://api.telegram.org"
    min_severity: str = "high"


@dataclass
class PushPlusConfig:
    enabled: bool = False
    token: str = ""
    topic: str = ""
    channel: str = "wechat"
    min_severity: str = "high"


@dataclass
class FeishuConfig:
    enabled: bool = False
    webhook_url: str = ""
    secret: str = ""
    min_severity: str = "high"


@dataclass
class DingTalkConfig:
    enabled: bool = False
    webhook_url: str = ""
    secret: str = ""
    min_severity: str = "high"


@dataclass
class WeComConfig:
    enabled: bool = False
    webhook_url: str = ""
    min_severity: str = "high"


@dataclass
class QQOneBotConfig:
    enabled: bool = False
    api_base: str = "http://127.0.0.1:3001"
    access_token: str = ""
    target_type: str = "private"  # "private" or "group"
    target_id: str = ""
    min_severity: str = "high"


@dataclass
class NotifiersConfig:
    bark: BarkConfig = field(default_factory=BarkConfig)
    ntfy: NtfyConfig = field(default_factory=NtfyConfig)
    discord: DiscordConfig = field(default_factory=DiscordConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    pushplus: PushPlusConfig = field(default_factory=PushPlusConfig)
    feishu: FeishuConfig = field(default_factory=FeishuConfig)
    dingtalk: DingTalkConfig = field(default_factory=DingTalkConfig)
    wecom: WeComConfig = field(default_factory=WeComConfig)
    qq_onebot: QQOneBotConfig = field(default_factory=QQOneBotConfig)


@dataclass
class AppConfig:
    log_dir: str = field(default_factory=default_eve_chatlog_dir)
    intel_channels: list[str] = field(default_factory=list)
    local_channel_prefixes: list[str] = field(
        default_factory=lambda: ["Local", "本地"]
    )
    alert_jumps_high: int = 3
    alert_jumps_medium: int = 6
    alert_without_location: bool = True
    alert_on_clear: bool = False
    alert_on_kill: bool = False
    minimize_to_tray: bool = False
    auto_start_monitoring: bool = True
    default_guard_mode: bool = False
    show_tray_toast: bool = True
    pause_reminder_enabled: bool = False
    pause_reminder_minutes: int = 5
    auto_check_updates: bool = True
    update_repo: str = "Aliww2468/eve-sentinel"
    skipped_update_version: str = ""
    last_read_announcement_id: str = ""
    onboarding_completed: bool = False
    default_map_mode: str = "smt"          # "smt" or "local"
    system_name_lang: str = "zh"           # "zh" (Chinese priority, default) or "en" (English)
    default_map_zoom: float = 1.85         # 1.0 .. 3.0
    default_map_jump_range: int = 5        # 1 .. 12
    threat_ttl_minutes: int = 5            # 1 .. 60
    default_region_id: int = 10000066      # Perrigen Falls fallback when no char located
    show_hud_status: bool = True
    show_hud_threats: bool = False
    ui_theme: str = "obsidian_white"         # color theme key in styles.THEME_PRESETS
    ui_font_family: str = "Microsoft YaHei UI"
    code_font_family: str = "Bahnschrift"
    ui_font_size: int = 13
    default_capture_mode: str = "desktop"  # "desktop" or "window" for newly added zones
    default_self_neutral_offset: int = 1
    default_confirm_frames: int = 2
    cooldown_seconds: int = 30
    dedup_hostile_once: bool = True
    gate_jump_grace_seconds: int = 4
    vision_interval_ms: int = 650
    ignored_keywords: list[str] = field(
        default_factory=lambda: ["status?", "any intel", "intel?"]
    )
    whitelist_speakers: list[str] = field(default_factory=list)
    local_zones: list[LocalWatchZone] = field(default_factory=list)
    enabled_mods: list[str] = field(default_factory=list)
    tab_order: list[str] = field(default_factory=list)
    compact_geometry: list[int] = field(default_factory=list)  # [x, y, w, h]
    compact_always_on_top: bool = True
    compact_border_min_severity: str = "high"  # "high" or "critical"
    compact_unfocused_opacity: float = 0.85    # 0.4 .. 1.0 when cursor leaves mini window
    gamelog_dir: str = ""  # empty = auto-derive sibling `Gamelogs` next to `log_dir`
    audio: AudioConfig = field(default_factory=AudioConfig)
    notifiers: NotifiersConfig = field(default_factory=NotifiersConfig)

    def resolve_gamelog_dir(self) -> Path:
        if self.gamelog_dir.strip():
            return Path(self.gamelog_dir.strip())
        chat = Path(self.log_dir)
        sibling = chat.parent / "Gamelogs"
        if sibling.exists() or chat.name.lower() == "chatlogs":
            return sibling
        return Path.home() / "Documents" / "EVE" / "logs" / "Gamelogs"

    def to_dict(self) -> dict[str, Any]:
        return {
            "log_dir": self.log_dir,
            "intel_channels": list(self.intel_channels),
            "local_channel_prefixes": list(self.local_channel_prefixes),
            "alert_jumps_high": self.alert_jumps_high,
            "alert_jumps_medium": self.alert_jumps_medium,
            "alert_without_location": self.alert_without_location,
            "alert_on_clear": self.alert_on_clear,
            "alert_on_kill": self.alert_on_kill,
            "minimize_to_tray": self.minimize_to_tray,
            "auto_start_monitoring": self.auto_start_monitoring,
            "default_guard_mode": self.default_guard_mode,
            "show_tray_toast": self.show_tray_toast,
            "pause_reminder_enabled": self.pause_reminder_enabled,
            "pause_reminder_minutes": self.pause_reminder_minutes,
            "auto_check_updates": self.auto_check_updates,
            "update_repo": self.update_repo,
            "skipped_update_version": self.skipped_update_version,
            "last_read_announcement_id": self.last_read_announcement_id,
            "onboarding_completed": self.onboarding_completed,
            "default_map_mode": self.default_map_mode,
            "system_name_lang": self.system_name_lang,
            "default_map_zoom": self.default_map_zoom,
            "default_map_jump_range": self.default_map_jump_range,
            "threat_ttl_minutes": self.threat_ttl_minutes,
            "default_region_id": self.default_region_id,
            "show_hud_status": self.show_hud_status,
            "show_hud_threats": self.show_hud_threats,
            "ui_theme": self.ui_theme,
            "ui_font_family": self.ui_font_family,
            "code_font_family": self.code_font_family,
            "ui_font_size": self.ui_font_size,
            "default_capture_mode": self.default_capture_mode,
            "default_self_neutral_offset": self.default_self_neutral_offset,
            "default_confirm_frames": self.default_confirm_frames,
            "cooldown_seconds": self.cooldown_seconds,
            "dedup_hostile_once": self.dedup_hostile_once,
            "gate_jump_grace_seconds": self.gate_jump_grace_seconds,
            "vision_interval_ms": self.vision_interval_ms,
            "ignored_keywords": list(self.ignored_keywords),
            "whitelist_speakers": list(self.whitelist_speakers),
            "local_zones": [z.to_dict() for z in self.local_zones],
            "enabled_mods": list(self.enabled_mods),
            "tab_order": list(self.tab_order),
            "compact_geometry": list(self.compact_geometry),
            "compact_always_on_top": self.compact_always_on_top,
            "compact_border_min_severity": self.compact_border_min_severity,
            "compact_unfocused_opacity": self.compact_unfocused_opacity,
            "gamelog_dir": self.gamelog_dir,
            "audio": asdict(self.audio),
            "notifiers": {
                "bark": asdict(self.notifiers.bark),
                "ntfy": asdict(self.notifiers.ntfy),
                "discord": asdict(self.notifiers.discord),
                "telegram": asdict(self.notifiers.telegram),
                "pushplus": asdict(self.notifiers.pushplus),
                "feishu": asdict(self.notifiers.feishu),
                "dingtalk": asdict(self.notifiers.dingtalk),
                "wecom": asdict(self.notifiers.wecom),
                "qq_onebot": asdict(self.notifiers.qq_onebot),
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        audio_raw = data.get("audio") or {}
        notifiers_raw = data.get("notifiers") or {}

        def _load_dc(dc_cls, raw: dict[str, Any]):
            valid = {k: v for k, v in (raw or {}).items() if k in dc_cls.__dataclass_fields__}
            return dc_cls(**valid)

        return cls(
            log_dir=str(data.get("log_dir") or default_eve_chatlog_dir()),
            intel_channels=list(data.get("intel_channels") or []),
            local_channel_prefixes=list(
                data.get("local_channel_prefixes") or ["Local", "本地"]
            ),
            alert_jumps_high=max(0, int(data.get("alert_jumps_high", 3))),
            alert_jumps_medium=max(0, int(data.get("alert_jumps_medium", 6))),
            alert_without_location=bool(data.get("alert_without_location", True)),
            alert_on_clear=bool(data.get("alert_on_clear", False)),
            alert_on_kill=bool(data.get("alert_on_kill", False)),
            minimize_to_tray=bool(data.get("minimize_to_tray", False)),
            auto_start_monitoring=bool(data.get("auto_start_monitoring", True)),
            default_guard_mode=bool(data.get("default_guard_mode", False)),
            show_tray_toast=bool(data.get("show_tray_toast", True)),
            pause_reminder_enabled=bool(data.get("pause_reminder_enabled", False)),
            pause_reminder_minutes=max(1, int(data.get("pause_reminder_minutes", 5))),
            auto_check_updates=bool(data.get("auto_check_updates", True)),
            update_repo=str(data.get("update_repo") or "Aliww2468/eve-sentinel").strip()
            or "Aliww2468/eve-sentinel",
            skipped_update_version=str(data.get("skipped_update_version") or "").strip(),
            last_read_announcement_id=str(data.get("last_read_announcement_id") or "").strip(),
            onboarding_completed=bool(data.get("onboarding_completed", False)),
            default_map_mode="local"
            if str(data.get("default_map_mode") or "").lower() == "local"
            else "smt",
            system_name_lang="en"
            if str(data.get("system_name_lang") or "zh").lower() == "en"
            else "zh",
            default_map_zoom=max(1.0, min(3.5, float(data.get("default_map_zoom", 1.85)))),
            default_map_jump_range=max(1, min(12, int(data.get("default_map_jump_range", 5)))),
            threat_ttl_minutes=max(1, min(60, int(data.get("threat_ttl_minutes", 5)))),
            default_region_id=int(data.get("default_region_id", 10000066)),
            show_hud_status=bool(data.get("show_hud_status", True)),
            show_hud_threats=bool(data.get("show_hud_threats", False)),
            ui_theme=_normalize_theme_key(data.get("ui_theme")),
            ui_font_family=str(data.get("ui_font_family") or "Microsoft YaHei UI"),
            code_font_family=str(data.get("code_font_family") or "Bahnschrift"),
            ui_font_size=max(11, min(18, int(data.get("ui_font_size", 13)))),
            default_capture_mode="window"
            if str(data.get("default_capture_mode") or "").lower() == "window"
            else "desktop",
            default_self_neutral_offset=max(0, min(5, int(data.get("default_self_neutral_offset", 1)))),
            default_confirm_frames=max(1, min(6, int(data.get("default_confirm_frames", 2)))),
            cooldown_seconds=max(0, int(data.get("cooldown_seconds", 30))),
            dedup_hostile_once=bool(data.get("dedup_hostile_once", True)),
            gate_jump_grace_seconds=max(0, int(data.get("gate_jump_grace_seconds", 4))),
            vision_interval_ms=max(200, int(data.get("vision_interval_ms", 650))),
            ignored_keywords=list(
                data.get("ignored_keywords") or ["status?", "any intel", "intel?"]
            ),
            whitelist_speakers=list(data.get("whitelist_speakers") or []),
            local_zones=[
                LocalWatchZone.from_dict(item)
                for item in (data.get("local_zones") or [])
                if isinstance(item, dict)
            ],
            enabled_mods=[str(m).strip() for m in (data.get("enabled_mods") or []) if str(m).strip()],
            tab_order=[str(t).strip() for t in (data.get("tab_order") or []) if str(t).strip()],
            compact_geometry=[
                int(v) for v in (data.get("compact_geometry") or [])[:4]
                if isinstance(v, (int, float))
            ]
            if len(data.get("compact_geometry") or []) == 4
            else [],
            compact_always_on_top=bool(data.get("compact_always_on_top", True)),
            compact_border_min_severity="critical"
            if str(data.get("compact_border_min_severity") or "high").lower() == "critical"
            else "high",
            compact_unfocused_opacity=max(
                0.4, min(1.0, float(data.get("compact_unfocused_opacity", 0.85)))
            ),
            gamelog_dir=str(data.get("gamelog_dir") or "").strip(),
            audio=_load_dc(AudioConfig, audio_raw),
            notifiers=NotifiersConfig(
                bark=_load_dc(BarkConfig, notifiers_raw.get("bark") or {}),
                ntfy=_load_dc(NtfyConfig, notifiers_raw.get("ntfy") or {}),
                discord=_load_dc(DiscordConfig, notifiers_raw.get("discord") or {}),
                telegram=_load_dc(TelegramConfig, notifiers_raw.get("telegram") or {}),
                pushplus=_load_dc(PushPlusConfig, notifiers_raw.get("pushplus") or {}),
                feishu=_load_dc(FeishuConfig, notifiers_raw.get("feishu") or {}),
                dingtalk=_load_dc(DingTalkConfig, notifiers_raw.get("dingtalk") or {}),
                wecom=_load_dc(WeComConfig, notifiers_raw.get("wecom") or {}),
                qq_onebot=_load_dc(QQOneBotConfig, notifiers_raw.get("qq_onebot") or {}),
            ),
        )


def get_bundle_dir() -> Path:
    """Return directory containing read-only bundled assets (`data/starmap.json`, etc.)."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cand = Path(meipass)
            if (cand / "data").exists():
                return cand
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_project_root() -> Path:
    return get_bundle_dir()


def get_user_data_dir() -> Path:
    """Return writable user data directory (`data/` in source mode, `%APPDATA%\\EVE-Sentinel` when installed)."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent / "data"

    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "portable.flag").exists():
        return exe_dir / "data"

    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "EVE-Sentinel"
    return Path.home() / ".eve-sentinel"


def get_config_path() -> Path:
    return get_user_data_dir() / "config.json"


def get_mods_dir() -> Path:
    """Return writable external Mods directory (`mods/` in source mode, `%APPDATA%\\EVE-Sentinel\\mods` in EXE)."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent / "mods"
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "portable.flag").exists():
        return exe_dir / "mods"
    return get_user_data_dir() / "mods"


def get_mod_configs_dir() -> Path:
    return get_user_data_dir() / "mod_configs"


def get_app_patch_dir() -> Path:
    """Return writable hot-patch overlay directory (`%APPDATA%\\EVE-Sentinel\\app_patch`)."""
    return get_user_data_dir() / "app_patch"


def load_config(path: Path | None = None) -> AppConfig:
    cfg_path = path or get_config_path()
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return AppConfig.from_dict(raw)
    except Exception:
        pass
    return AppConfig()


def save_config(config: AppConfig, path: Path | None = None) -> Path:
    cfg_path = path or get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return cfg_path
