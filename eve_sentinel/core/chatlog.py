"""EVE Online Chatlog discovery, UTF-16-LE tail watcher, and Intel/Local parser."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import threading
import time
from typing import Callable, Optional

from ..models import CharacterLocation
from .starmap import SolarSystem, StarMap

FILENAME_RE = re.compile(r"^(.+)_(\d{8})_(\d{6})_(\d+)\.txt$", re.IGNORECASE)
CHAT_LINE_RE = re.compile(
    r"^\[\s*(\d{4}\.\d{2}\.\d{2}\s+\d{2}:\d{2}:\d{2})\s*\]\s*(.+?)\s*>\s*(.*)$"
)
LOCAL_CHANGE_RE = re.compile(
    r"^(?:频道更换为本地|频道更改为本地|Channel changed to Local)\s*[:：]\s*(.+)$",
    re.IGNORECASE,
)
MOTD_PREFIXES = ("频道置顶信息：", "频道置顶信息:", "Channel MOTD:")
SYSTEM_SPEAKERS = {"EVE System", "EVE系统", "EVE 系统"}

CLEAR_WORD_RE = re.compile(
    r"(?:^|[\s,.;:!?\-\(（\[])(clr|clear|cleared|clean|safe)(?:$|[\s,.;:!?\-\)）\]])|(?:已清|清场|安全了|已走)",
    re.IGNORECASE,
)
KILL_PREFIX_RE = re.compile(r"^(?:击杀|击毁|Kill)\s*[:：]", re.IGNORECASE)
HOSTILE_COUNT_RE = re.compile(
    r"(?:^|\s)(?:\+(\d{1,3})|(\d{1,3})\+|(\d{1,3})\s*(?:reds?|neuts?|hostiles?|reds?/neuts?|红名?|白名?|敌对?))(?:\s|$)",
    re.IGNORECASE,
)

# Chinese EVE ship class suffixes (e.g. 短剑级*, 长尾鲛级舰队型*, 狞獾级, 暴风级海军型)
ZH_SHIP_RE = re.compile(
    r"[\u4e00-\u9fffA-Za-z0-9\-]{1,14}级(?:舰队型|海军型|帝国型|共和国型|国家型|联合矿业型|游击型|改型)?\*?"
)
QUOTED_OR_PAREN_SHIP_RE = re.compile(
    r"[\"“”「」『』\(（]\s*([^\"“”「」『』\(\)（）\r\n]{2,20})\s*[\"“”「」『』\)）]"
)
EN_PVP_SHIPS = {
    "sabre", "flycatcher", "eris", "heretic", "onyx", "broadsword", "devoter", "phobos",
    "stiletto", "malediction", "ares", "crow", "claw", "crusader", "taranis", "raptor",
    "hecate", "jackdaw", "confessor", "svipul", "kikimora", "draugur", "vedmak", "drekavac", "leshak",
    "loki", "tengu", "legion", "proteus", "orthrus", "garmur", "barghest", "cynabal", "dramiel", "machariel",
    "vagabond", "muninn", "cerberus", "ishtar", "zealot", "sacrilege", "deimos", "eagle", "ikh",
    "caracal", "omen", "stabber", "vexor", "gila", "astero", "stratios", "pacifier", "enforcer", "marshal",
    "arazu", "lachesis", "rapier", "huginn", "pilgrim", "curse", "falcon", "rook",
    "hound", "manticore", "nemesis", "purifier", "redeemer", "sin", "panther", "widow",
    "cyno", "dictor", "hictor", "bomber", "cector", "ceptor", "blops", "titan", "super", "dread", "carrier",
}


def extract_ships_and_pilots(
    text: str, matched_system_names: set[str]
) -> tuple[list[str], int]:
    """Extract ship names and estimate linked pilot count from EVE drag-link intel lines.

    EVE inserts double spaces (`  `) between dragged chat links such as:
    - `TDP-T3*  Luck Mlex  "短剑级"`
    - `M-SG47*  Qing Ying  短剑级*`
    - `2-YO2K*  Legolas99  Lei Bi  Qing Ying`
    """
    ships: list[str] = []
    seen_ships: set[str] = set()

    def _add_ship(raw: str) -> None:
        cleaned = raw.strip().rstrip("*").strip()
        if not cleaned:
            return
        key = cleaned.lower()
        if key not in seen_ships:
            seen_ships.add(key)
            ships.append(cleaned)

    # 1. Explicit Chinese ship names ending with 级 / 级舰队型 etc.
    for m in ZH_SHIP_RE.finditer(text):
        _add_ship(m.group(0))

    # 2. Quoted or parenthesized tokens (e.g. `TDP-T3*  Luck Mlex ”短剑级“` or `(狞獾级)`)
    for m in QUOTED_OR_PAREN_SHIP_RE.finditer(text):
        cand = m.group(1).strip().rstrip("*").strip()
        if not cand or cand.lower() in matched_system_names:
            continue
        if cand.lower() in ("nv", "clr", "clear", "daily"):
            continue
        _add_ship(cand)

    # 3. Common English PvP ship keywords
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,18}", text):
        if tok.lower() in EN_PVP_SHIPS and tok.lower() not in matched_system_names:
            _add_ship(tok)

    # Estimate pilot count from EVE double-space separated segments (when >= 2 segments)
    segments = [seg.strip() for seg in re.split(r"\s{2,}", text.strip()) if seg.strip()]
    pilot_segments = 0
    if len(segments) >= 2:
        for seg in segments:
            seg_clean = seg.strip(" \"“”'()（）").rstrip("*").strip()
            if not seg_clean:
                continue
            seg_lower = seg_clean.lower()
            if seg_lower in matched_system_names:
                continue
            if seg_lower in seen_ships:
                continue
            if ZH_SHIP_RE.fullmatch(seg_clean):
                continue
            if seg_lower in ("nv", "clr", "clear", "gate camp", "camp", "daily", "-"):
                continue
            if re.fullmatch(r"[\+\-]?\d+\+?", seg_clean):
                continue
            pilot_segments += 1

    return ships, pilot_segments


@dataclass
class ChatMessage:
    channel_name: str
    listener: str
    character_id: str
    timestamp_str: str
    speaker: str
    text: str
    file_path: str
    is_backfill: bool = False

    @property
    def channel(self) -> str:
        return self.channel_name


def parse_eve_timestamp_local(ts_str: str) -> Optional[datetime]:
    """Convert EVE UTC chatlog timestamp (`YYYY.MM.DD HH:MM:SS`) to naive local datetime."""
    try:
        dt_utc = datetime.strptime(ts_str.strip(), "%Y.%m.%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt_utc.astimezone().replace(tzinfo=None)
    except ValueError:
        return None


@dataclass
class ParsedIntel:
    message: ChatMessage
    systems: list[SolarSystem]
    is_clear: bool = False
    is_kill: bool = False
    is_ignored: bool = False
    has_nv: bool = False
    has_gate_camp: bool = False
    reported_count: Optional[int] = None
    ships: list[str] | None = None
    estimated_pilots: int = 0


def detect_file_encoding(path: Path) -> str:
    try:
        with path.open("rb") as f:
            head = f.read(4)
    except OSError:
        return "utf-16-le"
    if head.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if head.startswith(b"\xfe\xff"):
        return "utf-16-be"
    return "utf-8-sig"


def parse_chatlog_header(path: Path) -> dict[str, str]:
    """Read the metadata block at the top of an EVE chatlog file."""
    encoding = detect_file_encoding(path)
    meta: dict[str, str] = {}
    try:
        with path.open("rb") as f:
            raw = f.read(4096)
        if encoding.startswith("utf-16") and len(raw) % 2 == 1:
            raw = raw[:-1]
        text = raw.decode(encoding, errors="replace")
    except OSError:
        return meta

    for raw_line in text.splitlines()[:25]:
        line = raw_line.lstrip("\ufeff").strip()
        if ":" not in line:
            continue
        if line.startswith("["):
            break
        key, _, val = line.partition(":")
        key_clean = key.strip()
        if key_clean in ("Channel ID", "Channel Name", "Listener", "Session started"):
            meta[key_clean] = val.strip()
    return meta


def parse_chat_line(line: str) -> Optional[tuple[str, str, str]]:
    """Parse a single EVE chatlog message line into (timestamp_str, speaker, text)."""
    cleaned = line.lstrip("\ufeff \t").rstrip("\r\n")
    if not cleaned.startswith("["):
        return None
    m = CHAT_LINE_RE.match(cleaned)
    if not m:
        return None
    return m.group(1).strip(), m.group(2).strip(), m.group(3).strip()


def extract_local_system_from_line(speaker: str, text: str) -> Optional[str]:
    """Extract solar system name if the line is an EVE Local channel change notice."""
    if speaker not in SYSTEM_SPEAKERS:
        return None
    m = LOCAL_CHANGE_RE.match(text.strip())
    if not m:
        return None
    return StarMap.clean_system_name(m.group(1))


def parse_intel_message(
    msg: ChatMessage,
    starmap: StarMap,
    nearby_system_ids: Optional[set[int]] = None,
    ignored_keywords: Optional[list[str]] = None,
    whitelist_speakers: Optional[list[str]] = None,
) -> ParsedIntel:
    """Analyze an Intel channel chat line into structured threat metadata."""
    text = msg.text.strip()
    text_lower = text.lower()

    if not text or msg.speaker in SYSTEM_SPEAKERS:
        return ParsedIntel(message=msg, systems=[], is_ignored=True)
    if any(text.startswith(prefix) for prefix in MOTD_PREFIXES):
        return ParsedIntel(message=msg, systems=[], is_ignored=True)

    if whitelist_speakers:
        speaker_lower = msg.speaker.lower()
        if any(speaker_lower == w.strip().lower() for w in whitelist_speakers if w.strip()):
            return ParsedIntel(message=msg, systems=[], is_ignored=True)

    if ignored_keywords:
        for kw in ignored_keywords:
            kw_clean = kw.strip().lower()
            if kw_clean and kw_clean in text_lower:
                return ParsedIntel(message=msg, systems=[], is_ignored=True)

    is_kill = bool(KILL_PREFIX_RE.match(text))
    is_clear = bool(CLEAR_WORD_RE.search(text)) and not is_kill
    systems = starmap.extract_systems(text, nearby_system_ids=nearby_system_ids)

    # Ignore short pure questions like "1DQ1-A?" or "TDP-T3 status?" when not explicitly reporting hostiles
    if text.endswith("?") or text.endswith("？"):
        if not HOSTILE_COUNT_RE.search(text) and "red" not in text_lower and "红" not in text:
            return ParsedIntel(message=msg, systems=systems, is_ignored=True)

    reported_count: Optional[int] = None
    count_match = HOSTILE_COUNT_RE.search(text)
    if count_match:
        for grp in count_match.groups():
            if grp:
                reported_count = int(grp)
                break

    has_nv = bool(re.search(r"(?:^|\s)nv(?:\s|$)", text_lower))
    has_gate_camp = ("gate camp" in text_lower) or ("camp" in text_lower) or ("堵门" in text)

    matched_names = {s.name.lower() for s in systems}
    matched_names.update(s.name_zh.lower() for s in systems if s.name_zh)
    ships, pilot_count = extract_ships_and_pilots(text, matched_names)
    if reported_count is None and pilot_count >= 2:
        reported_count = pilot_count

    return ParsedIntel(
        message=msg,
        systems=systems,
        is_clear=is_clear,
        is_kill=is_kill,
        is_ignored=False,
        has_nv=has_nv,
        has_gate_camp=has_gate_camp,
        reported_count=reported_count,
        ships=ships,
        estimated_pilots=pilot_count,
    )


def discover_channels(
    log_dir: Path,
    local_prefixes: tuple[str, ...] = ("Local", "本地"),
    max_files: int = 600,
) -> list[str]:
    """Discover non-Local EVE chat channel names ordered by most recent activity."""
    if not log_dir.exists() or not log_dir.is_dir():
        return []

    local_lower = {p.lower() for p in local_prefixes}
    files: list[tuple[float, Path]] = []
    try:
        for entry in log_dir.iterdir():
            if entry.is_file() and entry.suffix.lower() == ".txt":
                try:
                    files.append((entry.stat().st_mtime, entry))
                except OSError:
                    continue
    except OSError:
        return []

    files.sort(key=lambda item: item[0], reverse=True)
    channels: list[str] = []
    seen: set[str] = set()
    for _, path in files[:max_files]:
        m = FILENAME_RE.match(path.name)
        if not m:
            continue
        ch_name = m.group(1).strip()
        ch_key = ch_name.lower()
        if ch_key in local_lower or ch_key in seen:
            continue
        seen.add(ch_key)
        channels.append(ch_name)
    return channels


@dataclass
class _TrackedFile:
    path: Path
    channel_name: str
    character_id: str
    listener: str
    is_local: bool
    encoding: str
    offset: int
    remainder: str = ""


class ChatlogWatcher:
    """Background polling watcher for EVE Chatlogs (Local tracking + Intel monitoring)."""

    def __init__(
        self,
        log_dir: Path,
        intel_channels: list[str],
        local_prefixes: list[str],
        on_intel_message: Callable[[ChatMessage], None],
        on_location_update: Callable[[CharacterLocation], None],
        on_status: Optional[Callable[[str], None]] = None,
        poll_interval: float = 0.5,
        rescan_interval: float = 3.0,
        backfill_minutes: int = 30,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.intel_channels = {c.strip().lower() for c in intel_channels if c.strip()}
        self.local_prefixes = {p.strip().lower() for p in local_prefixes if p.strip()}
        self.on_intel_message = on_intel_message
        self.on_location_update = on_location_update
        self.on_status = on_status
        self.poll_interval = poll_interval
        self.rescan_interval = rescan_interval
        self.backfill_minutes = max(0, int(backfill_minutes))

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._tracked: dict[Path, _TrackedFile] = {}
        self._locations: dict[str, CharacterLocation] = {}
        self._seen_intel_keys: set[tuple[str, str, str, str]] = set()
        self._seen_intel_order: deque[tuple[str, str, str, str]] = deque()
        self._max_dedupe = 600
        self._lock = threading.Lock()
        self._initialized = False
        self._last_dir_mtime_ns: int = -1
        self._last_full_scan_mono: float = 0.0

    def get_locations(self) -> list[CharacterLocation]:
        with self._lock:
            return list(self._locations.values())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="EVE-ChatlogWatcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def update_channels(self, intel_channels: list[str]) -> None:
        with self._lock:
            self.intel_channels = {c.strip().lower() for c in intel_channels if c.strip()}
        # Force next scan to pick up newly selected channels
        self._last_dir_mtime_ns = -1
        self._scan_files(initial=False, seek_new_intel_to_end=True, force=True)

    def _run_loop(self) -> None:
        self._scan_files(initial=True, seek_new_intel_to_end=True)
        self._initialized = True
        last_scan = time.monotonic()

        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - last_scan >= self.rescan_interval:
                self._scan_files(initial=False, seek_new_intel_to_end=False)
                last_scan = now

            self._poll_tracked_files()
            self._stop_event.wait(self.poll_interval)

    def _scan_files(
        self, initial: bool, seek_new_intel_to_end: bool, force: bool = False
    ) -> None:
        try:
            dir_stat = self.log_dir.stat()
        except OSError:
            if initial and self.on_status:
                self.on_status(f"日志目录不存在：{self.log_dir}")
            return

        now_mono = time.monotonic()
        # Skip expensive full directory scan if directory mtime hasn't changed (no new/deleted files)
        if (
            not initial
            and not force
            and dir_stat.st_mtime_ns == self._last_dir_mtime_ns
            and (now_mono - self._last_full_scan_mono) < 45.0
        ):
            return
        self._last_dir_mtime_ns = dir_stat.st_mtime_ns
        self._last_full_scan_mono = now_mono

        cutoff = time.time() - timedelta(hours=36).total_seconds()
        latest_per_key: dict[tuple[str, str], tuple[float, Path, str, str, bool]] = {}

        with self._lock:
            intel_set = set(self.intel_channels)
            local_set = set(self.local_prefixes)

        try:
            with os.scandir(self.log_dir) as it:
                for entry in it:
                    name = entry.name
                    if not name.lower().endswith(".txt"):
                        continue
                    m = FILENAME_RE.match(name)
                    if not m:
                        continue
                    ch_name = m.group(1).strip()
                    ch_key = ch_name.lower()
                    is_local = ch_key in local_set
                    is_intel = ch_key in intel_set
                    if not is_local and not is_intel:
                        continue
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    mtime = st.st_mtime
                    if mtime < cutoff:
                        continue

                    char_id = m.group(4)
                    slot = (ch_key, char_id)
                    prev = latest_per_key.get(slot)
                    if prev is None or mtime > prev[0]:
                        latest_per_key[slot] = (mtime, Path(entry.path), ch_name, char_id, is_local)
        except OSError:
            return

        active_paths = {info[1] for info in latest_per_key.values()}

        # Remove superseded files
        for old_path in list(self._tracked.keys()):
            if old_path not in active_paths:
                self._tracked.pop(old_path, None)

        # Register newly discovered active files (process Local logs BEFORE Intel logs
        # so character locations are known before backfilling/evaluating Intel messages)
        ordered_entries = sorted(
            latest_per_key.values(),
            key=lambda item: (0 if item[4] else 1, item[0]),
        )
        for _, path, ch_name, char_id, is_local in ordered_entries:
            if path in self._tracked:
                continue
            encoding = detect_file_encoding(path)
            meta = parse_chatlog_header(path)
            listener = meta.get("Listener") or f"Char-{char_id}"
            actual_channel = meta.get("Channel Name") or ch_name

            try:
                file_size = path.stat().st_size
            except OSError:
                file_size = 0

            if is_local:
                # For Local logs, read existing content first so we know current solar system right away
                tf = _TrackedFile(
                    path=path,
                    channel_name=actual_channel,
                    character_id=char_id,
                    listener=listener,
                    is_local=True,
                    encoding=encoding,
                    offset=0,
                )
                self._tracked[path] = tf
                self._read_incremental(tf, emit_updates=True, bootstrap=initial)
            else:
                # For Intel logs: backfill recent messages silently on startup / channel toggle,
                # then continue tailing from EOF; brand-new session logs start live from 0.
                should_backfill = initial or seek_new_intel_to_end
                start_offset = file_size if should_backfill else 0
                if encoding.startswith("utf-16") and start_offset % 2 == 1:
                    start_offset -= 1
                tf = _TrackedFile(
                    path=path,
                    channel_name=actual_channel,
                    character_id=char_id,
                    listener=listener,
                    is_local=False,
                    encoding=encoding,
                    offset=start_offset,
                )
                self._tracked[path] = tf
                if should_backfill and self.backfill_minutes > 0 and file_size > 0:
                    self._backfill_recent_intel(tf, max_bytes=start_offset)

    def _backfill_recent_intel(self, tf: _TrackedFile, max_bytes: int) -> None:
        """Silently replay Intel lines from the last `backfill_minutes` so UI shows live context."""
        read_len = min(max_bytes, 65536)
        start_pos = max(0, max_bytes - read_len)
        if tf.encoding.startswith("utf-16") and start_pos % 2 == 1:
            start_pos += 1
        try:
            with tf.path.open("rb") as f:
                f.seek(start_pos)
                raw = f.read(max_bytes - start_pos)
        except OSError:
            return
        if tf.encoding.startswith("utf-16") and len(raw) % 2 == 1:
            raw = raw[:-1]
        if not raw:
            return
        text_chunk = raw.decode(tf.encoding, errors="replace")
        cutoff = datetime.now() - timedelta(minutes=self.backfill_minutes)
        for line in text_chunk.splitlines():
            parsed = parse_chat_line(line)
            if not parsed:
                continue
            ts_str, speaker, text = parsed
            dt_local = parse_eve_timestamp_local(ts_str)
            if dt_local is None or dt_local < cutoff:
                continue
            msg = ChatMessage(
                channel_name=tf.channel_name,
                listener=tf.listener,
                character_id=tf.character_id,
                timestamp_str=ts_str,
                speaker=speaker,
                text=text,
                file_path=str(tf.path),
                is_backfill=True,
            )
            if self._dedupe_intel(msg):
                try:
                    self.on_intel_message(msg)
                except Exception:
                    pass

    def _poll_tracked_files(self) -> None:
        for tf in list(self._tracked.values()):
            self._read_incremental(tf, emit_updates=True, bootstrap=False)

    def _read_incremental(
        self, tf: _TrackedFile, emit_updates: bool, bootstrap: bool
    ) -> None:
        try:
            size = tf.path.stat().st_size
        except OSError:
            return

        if size < tf.offset:
            tf.offset = 0
            tf.remainder = ""

        if size == tf.offset:
            return

        to_read = size - tf.offset
        if tf.encoding.startswith("utf-16"):
            # Ensure even byte count to avoid splitting a UTF-16 code unit mid-write
            to_read = to_read & ~1
            if to_read <= 0:
                return

        try:
            with tf.path.open("rb") as f:
                f.seek(tf.offset)
                raw = f.read(to_read)
        except OSError:
            return

        if not raw:
            return

        tf.offset += len(raw)
        chunk = raw.decode(tf.encoding, errors="replace")
        combined = tf.remainder + chunk
        lines = combined.splitlines(keepends=True)

        if lines and not (lines[-1].endswith("\n") or lines[-1].endswith("\r")):
            tf.remainder = lines.pop()
        else:
            tf.remainder = ""

        latest_system_in_batch: Optional[str] = None
        for line in lines:
            parsed = parse_chat_line(line)
            if not parsed:
                continue
            ts_str, speaker, text = parsed

            if tf.is_local:
                sys_name = extract_local_system_from_line(speaker, text)
                if sys_name:
                    latest_system_in_batch = sys_name
            else:
                if not emit_updates:
                    continue
                msg = ChatMessage(
                    channel_name=tf.channel_name,
                    listener=tf.listener,
                    character_id=tf.character_id,
                    timestamp_str=ts_str,
                    speaker=speaker,
                    text=text,
                    file_path=str(tf.path),
                )
                if self._dedupe_intel(msg):
                    try:
                        self.on_intel_message(msg)
                    except Exception:
                        pass

        if tf.is_local and latest_system_in_batch:
            loc = CharacterLocation(
                character_name=tf.listener,
                character_id=tf.character_id,
                system_name=latest_system_in_batch,
                updated_at=datetime.now(),
                log_file=str(tf.path),
            )
            changed = False
            with self._lock:
                prev = self._locations.get(tf.character_id)
                if prev is None or prev.system_name != loc.system_name:
                    changed = True
                self._locations[tf.character_id] = loc

            if emit_updates and (changed or bootstrap):
                try:
                    self.on_location_update(loc)
                except Exception:
                    pass

    def _dedupe_intel(self, msg: ChatMessage) -> bool:
        """Deduplicate identical Intel messages logged simultaneously by multi-boxed clients."""
        norm_text = re.sub(r"\s+", " ", msg.text.strip())
        key = (msg.channel_name.lower(), msg.timestamp_str, msg.speaker.lower(), norm_text)
        if key in self._seen_intel_keys:
            return False
        self._seen_intel_keys.add(key)
        self._seen_intel_order.append(key)
        while len(self._seen_intel_order) > self._max_dedupe:
            old = self._seen_intel_order.popleft()
            self._seen_intel_keys.discard(old)
        return True
