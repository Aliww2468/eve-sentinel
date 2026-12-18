"""EVE Online Gamelogs (combat / notify / bounty / mining) incremental tail watcher."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import threading
import time
from typing import Callable, Optional

GAMELOG_FILENAME_RE = re.compile(r"^(\d{8})_(\d{6})_(\d+)\.txt$", re.IGNORECASE)
GAMELOG_LINE_RE = re.compile(
    r"^\[\s*(\d{4}\.\d{2}\.\d{2}\s+\d{2}:\d{2}:\d{2})\s*\]\s*\(([^)]+)\)\s*(.*)$"
)
LISTENER_RE = re.compile(r"^(?:Listener|收听者)\s*[:：]\s*(.+)$", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class GamelogEntry:
    """One parsed line from an EVE Gamelogs file."""

    timestamp: datetime
    category: str          # normalized lowercase: "combat", "notify", "bounty", "mining", "none", ...
    clean_text: str        # HTML tags stripped for easy regex/keyword matching
    raw_text: str          # original line payload including <color=...> tags
    character_name: str
    character_id: str
    file_path: str


def strip_eve_markup(text: str) -> str:
    return HTML_TAG_RE.sub("", text or "").strip()


def parse_gamelog_line(
    line: str, character_name: str, character_id: str, file_path: str
) -> Optional[GamelogEntry]:
    cleaned_line = line.lstrip("\ufeff").strip()
    m = GAMELOG_LINE_RE.match(cleaned_line)
    if not m:
        return None
    ts_str, raw_cat, raw_body = m.groups()
    try:
        dt = datetime.strptime(ts_str, "%Y.%m.%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        ).astimezone().replace(tzinfo=None)
    except ValueError:
        dt = datetime.now()
    cat = raw_cat.strip().lower()
    return GamelogEntry(
        timestamp=dt,
        category=cat,
        clean_text=strip_eve_markup(raw_body),
        raw_text=raw_body.strip(),
        character_name=character_name,
        character_id=character_id,
        file_path=file_path,
    )


def _read_listener_name(path: Path) -> str:
    try:
        with path.open("rb") as f:
            head = f.read(1024).decode("utf-8", errors="ignore")
        for line in head.splitlines()[:12]:
            m = LISTENER_RE.match(line.lstrip("\ufeff").strip())
            if m:
                return m.group(1).strip()
    except OSError:
        pass
    return ""


class GamelogWatcher:
    """Low-CPU incremental tailer for EVE Online `Gamelogs/*.txt` files."""

    def __init__(
        self,
        log_dir: Path,
        on_entry: Callable[[GamelogEntry], None],
        poll_interval: float = 0.45,
        rescan_interval: float = 4.0,
    ) -> None:
        self._log_dir = Path(log_dir)
        self._on_entry = on_entry
        self._poll_interval = max(0.15, float(poll_interval))
        self._rescan_interval = max(1.0, float(rescan_interval))

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._tracked: dict[str, tuple[Path, int, str]] = {}  # char_id -> (path, offset, char_name)
        self._last_dir_mtime_ns = -1
        self._last_rescan = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._discover_latest(initial=True)
        self._thread = threading.Thread(target=self._loop, name="EVE-GamelogWatcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def _discover_latest(self, initial: bool = False) -> None:
        if not self._log_dir.exists():
            return
        try:
            dir_mtime_ns = os.stat(self._log_dir).st_mtime_ns
        except OSError:
            return
        if not initial and dir_mtime_ns == self._last_dir_mtime_ns:
            return
        self._last_dir_mtime_ns = dir_mtime_ns

        latest_by_char: dict[str, tuple[float, Path]] = {}
        try:
            with os.scandir(self._log_dir) as it:
                for ent in it:
                    if not ent.is_file():
                        continue
                    m = GAMELOG_FILENAME_RE.match(ent.name)
                    if not m:
                        continue
                    cid = m.group(3)
                    try:
                        mtime = ent.stat().st_mtime
                    except OSError:
                        continue
                    prev = latest_by_char.get(cid)
                    if prev is None or mtime > prev[0]:
                        latest_by_char[cid] = (mtime, Path(ent.path))
        except OSError:
            return

        now = time.time()
        for cid, (mtime, fpath) in latest_by_char.items():
            # Skip stale files older than 24 hours on initial scan
            if initial and (now - mtime) > 86400:
                continue
            cur = self._tracked.get(cid)
            if cur is not None and cur[0] == fpath:
                continue
            char_name = _read_listener_name(fpath) or cid
            try:
                start_offset = fpath.stat().st_size if initial else 0
            except OSError:
                start_offset = 0
            self._tracked[cid] = (fpath, start_offset, char_name)

    def _poll_once(self) -> None:
        for cid, (fpath, offset, char_name) in list(self._tracked.items()):
            try:
                size = fpath.stat().st_size
            except OSError:
                continue
            if size <= offset:
                if size < offset:
                    self._tracked[cid] = (fpath, size, char_name)
                continue
            try:
                with fpath.open("rb") as f:
                    f.seek(offset)
                    chunk = f.read(size - offset)
            except OSError:
                continue
            if not chunk:
                continue
            self._tracked[cid] = (fpath, offset + len(chunk), char_name)
            text = chunk.decode("utf-8", errors="ignore")
            for raw_line in text.splitlines():
                entry = parse_gamelog_line(raw_line, char_name, cid, str(fpath))
                if entry is not None:
                    self._on_entry(entry)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - self._last_rescan >= self._rescan_interval:
                self._last_rescan = now
                self._discover_latest(initial=False)
            self._poll_once()
            self._stop_event.wait(self._poll_interval)
