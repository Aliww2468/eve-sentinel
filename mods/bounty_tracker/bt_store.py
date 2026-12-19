"""Bounty data model: per-character daily buckets, ESS split, session ISK/h, JSON persistence."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import threading
import time
from typing import Optional

ISK_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*(?:ISK|星币)", re.IGNORECASE)
TREND_MAX_POINTS = 120


def parse_bounty_isk(text: str) -> float:
    """Extract ISK amount from a bounty gamelog line (zh/en clients). Returns 0 if none."""
    m = ISK_RE.search(text or "")
    if not m:
        return 0.0
    try:
        return max(0.0, float(m.group(1).replace(",", "")))
    except ValueError:
        return 0.0


def split_ess(received: float, ess_ratio: float) -> tuple[float, float]:
    """Return (gross_total, ess_reserved) from received-in-hand and ESS ratio (0..0.95)."""
    r = max(0.0, min(0.95, float(ess_ratio)))
    gross = received / (1.0 - r) if r > 0 else received
    return gross, gross - received


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


class BountyStore:
    """Thread-safe persisted bounty ledger."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self.days: dict[str, dict[str, dict]] = {}  # day -> char -> {isk, ticks}
        self.names: dict[str, str] = {}  # char_id -> name
        self._sess: dict[str, dict] = {}  # char_id -> {start, isk, ticks}
        self.trend: list[tuple[float, float]] = []
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.days = dict(raw.get("days") or {})
            self.names = dict(raw.get("names") or {})
        except Exception:
            self.days, self.names = {}, {}

    def save(self) -> None:
        with self._lock:
            payload = {"days": self.days, "names": self.names}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def add(self, char_id: str, name: str, isk: float, when: Optional[datetime] = None) -> None:
        if isk <= 0:
            return
        when = when or datetime.now()
        cid = str(char_id)
        with self._lock:
            self.names[cid] = name or self.names.get(cid, cid)
            bucket = self.days.setdefault(when.strftime("%Y-%m-%d"), {}).setdefault(
                cid, {"isk": 0.0, "ticks": 0}
            )
            bucket["isk"] += isk
            bucket["ticks"] += 1
            s = self._sess.setdefault(cid, {"start": time.monotonic(), "isk": 0.0, "ticks": 0})
            s["isk"] += isk
            s["ticks"] += 1
            total = sum(v["isk"] for v in self._sess.values())
            self.trend.append((time.time(), total))
            if len(self.trend) > TREND_MAX_POINTS:
                self.trend = self.trend[-TREND_MAX_POINTS:]

    # ---- queries -------------------------------------------------------
    def period_totals(self, period: str, today: Optional[date] = None) -> dict[str, dict]:
        """period: 'day' | 'week' | 'all'. Returns char_id -> {isk, ticks}."""
        today = today or date.today()
        out: dict[str, dict] = {}
        with self._lock:
            for day_s, chars in self.days.items():
                try:
                    d = datetime.strptime(day_s, "%Y-%m-%d").date()
                except ValueError:
                    continue
                if period == "day" and d != today:
                    continue
                if period == "week" and week_start(d) != week_start(today):
                    continue
                for cid, v in chars.items():
                    t = out.setdefault(cid, {"isk": 0.0, "ticks": 0})
                    t["isk"] += v["isk"]
                    t["ticks"] += v["ticks"]
        return out

    def session_rows(self) -> list[dict]:
        """Per-character live session rows sorted by ISK desc, with ISK/h."""
        now = time.monotonic()
        rows: list[dict] = []
        with self._lock:
            for cid, s in self._sess.items():
                hours = max(1.0 / 60.0, (now - s["start"]) / 3600.0)
                rows.append({
                    "id": cid,
                    "name": self.names.get(cid, cid),
                    "isk": s["isk"],
                    "ticks": s["ticks"],
                    "rate": s["isk"] / hours,
                })
        rows.sort(key=lambda r: r["isk"], reverse=True)
        return rows

    def trend_points(self) -> list[tuple[float, float]]:
        with self._lock:
            return list(self.trend)

    def reset_session(self) -> None:
        with self._lock:
            self._sess.clear()
            self.trend.clear()

    def reset_all(self) -> None:
        with self._lock:
            self.days.clear()
            self._sess.clear()
            self.trend.clear()
        self.save()


def fmt_isk(v: float) -> str:
    if abs(v) >= 1e9:
        return f"{v / 1e9:.2f}B"
    if abs(v) >= 1e6:
        return f"{v / 1e6:.1f}M"
    if abs(v) >= 1e3:
        return f"{v / 1e3:.0f}K"
    return f"{v:.0f}"
