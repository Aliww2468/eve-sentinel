"""EVE Online starmap topology, system name matching, and BFS jump calculator."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Iterable, Optional

from ..config import get_project_root
from ..models import CharacterLocation

# Common short English words that must not be falsely matched as system names
# unless explicitly formatted (e.g. exact case or asterisk).
AMBIGUOUS_WORDS = {
    "a", "an", "am", "as", "at", "be", "by", "do", "go", "he", "hi", "if",
    "in", "is", "it", "me", "my", "no", "nv", "of", "ok", "on", "or", "so",
    "to", "up", "us", "we", "clr", "clear", "red", "reds", "neut", "neuts",
    "gate", "camp", "spike", "dock", "safe", "local", "intel", "status",
    "ping", "warp", "jump", "pod", "kill", "fleet", "daily",
}

# Match candidate system tokens including hyphens, alphanumerics, and optional EVE Chinese-client trailing '*'
TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-']{1,24}\*?")


@dataclass(frozen=True)
class SolarSystem:
    system_id: int
    name: str
    name_zh: str
    region_id: int
    region: str
    security: float
    neighbors: tuple[int, ...]
    x: float = 0.0
    z: float = 0.0
    region_zh: str = ""

    def display_name(self, lang: str = "zh") -> str:
        if lang == "zh" and self.name_zh:
            return self.name_zh
        return self.name

    def display_region(self, lang: str = "zh") -> str:
        if lang == "zh" and self.region_zh:
            return self.region_zh
        return self.region


@dataclass(frozen=True)
class RegionLayoutNode:
    system_id: int
    x: float
    y: float
    external: bool = False


@dataclass(frozen=True)
class RegionLayout:
    region_id: int
    region: str
    width: float
    height: float
    nodes: tuple[RegionLayoutNode, ...]
    region_zh: str = ""

    def display_name(self, lang: str = "zh") -> str:
        if lang == "zh" and self.region_zh:
            return self.region_zh
        return self.region


class StarMap:
    """In-memory EVE universe graph with fast name resolution and BFS jump calculation."""

    def __init__(
        self,
        systems: dict[int, SolarSystem],
        region_layouts: Optional[dict[int, RegionLayout]] = None,
    ) -> None:
        self._systems = systems
        self._region_layouts: dict[int, RegionLayout] = dict(region_layouts or {})
        self._name_to_id: dict[str, int] = {}
        self._zh_names: list[tuple[str, int]] = []
        self._multiword_names: list[tuple[str, int]] = []
        self._region_systems: dict[int, list[int]] = {}
        self._jump_cache: dict[tuple[int, int], Optional[int]] = {}

        for sid, sys_obj in systems.items():
            key_en = sys_obj.name.lower()
            self._name_to_id[key_en] = sid
            if " " in sys_obj.name:
                self._multiword_names.append((key_en, sid))
            if sys_obj.name_zh:
                zh = sys_obj.name_zh.strip()
                if zh:
                    self._name_to_id[zh.lower()] = sid
                    if len(zh) >= 2 and zh.lower() != key_en:
                        self._zh_names.append((zh, sid))
            self._region_systems.setdefault(sys_obj.region_id, []).append(sid)

        # Longest first so multi-word or longer Chinese names match before substrings
        self._multiword_names.sort(key=lambda item: len(item[0]), reverse=True)
        self._zh_names.sort(key=lambda item: len(item[0]), reverse=True)

    @property
    def system_count(self) -> int:
        return len(self._systems)

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "StarMap":
        starmap_path = path or (get_project_root() / "data" / "starmap.json")
        if not starmap_path.exists():
            return cls({})
        raw = json.loads(starmap_path.read_text(encoding="utf-8"))
        regions_zh_raw = raw.get("regions_zh") or {}
        systems: dict[int, SolarSystem] = {}
        for sid_str, info in (raw.get("systems") or {}).items():
            sid = int(sid_str)
            rid = int(info.get("region_id", 0))
            systems[sid] = SolarSystem(
                system_id=sid,
                name=str(info["name"]),
                name_zh=str(info.get("name_zh") or ""),
                region_id=rid,
                region=str(info.get("region") or ""),
                region_zh=str(info.get("region_zh") or regions_zh_raw.get(str(rid)) or ""),
                security=float(info.get("security", 0.0)),
                neighbors=tuple(int(n) for n in (info.get("neighbors") or [])),
                x=float(info.get("x", 0.0)),
                z=float(info.get("z", 0.0)),
            )
        layouts: dict[int, RegionLayout] = {}
        layout_path = starmap_path.parent / "region_layouts.json"
        if layout_path.exists():
            try:
                lraw = json.loads(layout_path.read_text(encoding="utf-8"))
                for rid_str, info in (lraw.get("regions") or {}).items():
                    rid = int(rid_str)
                    nodes = tuple(
                        RegionLayoutNode(
                            system_id=int(n["id"]),
                            x=float(n["x"]),
                            y=float(n["y"]),
                            external=bool(n.get("ext", False)),
                        )
                        for n in (info.get("nodes") or [])
                    )
                    if nodes:
                        layouts[rid] = RegionLayout(
                            region_id=rid,
                            region=str(info.get("region") or ""),
                            region_zh=str(info.get("region_zh") or regions_zh_raw.get(str(rid)) or ""),
                            width=float(info.get("width", 1050.0)),
                            height=float(info.get("height", 800.0)),
                            nodes=nodes,
                        )
            except Exception:
                pass
        return cls(systems, region_layouts=layouts)

    @staticmethod
    def clean_system_name(raw_name: str) -> str:
        """Strip EVE Chinese-client trailing asterisk and surrounding punctuation."""
        cleaned = raw_name.strip().lstrip("\ufeff")
        cleaned = cleaned.strip(" \t\r\n.,;:!?()[]{}<>\"'，。；：！？（）【】")
        cleaned = cleaned.rstrip("*").strip()
        return cleaned

    def get(self, system_id: int) -> Optional[SolarSystem]:
        return self._systems.get(system_id)

    def get_region_systems(self, region_id: int) -> list[SolarSystem]:
        ids = self._region_systems.get(region_id, [])
        return [self._systems[sid] for sid in ids if sid in self._systems]

    def list_regions(self, lang: str = "zh") -> list[tuple[int, str]]:
        seen: dict[int, str] = {}
        for sys_obj in self._systems.values():
            if sys_obj.region_id and sys_obj.region and sys_obj.neighbors:
                seen[sys_obj.region_id] = sys_obj.display_region(lang)
        return sorted(seen.items(), key=lambda item: item[1].lower())

    def get_region_layout(self, region_id: int) -> Optional[RegionLayout]:
        return self._region_layouts.get(region_id)

    def list_layout_regions(self, lang: str = "zh") -> list[tuple[int, str]]:
        return sorted(
            ((rl.region_id, rl.display_name(lang)) for rl in self._region_layouts.values()),
            key=lambda item: item[1].lower(),
        )

    def format_system_name(self, name_or_id: str | int | None, lang: str = "zh") -> str:
        if name_or_id is None:
            return ""
        if isinstance(name_or_id, int):
            sys_obj = self._systems.get(name_or_id)
            return sys_obj.display_name(lang) if sys_obj else str(name_or_id)
        sys_obj = self.resolve_name(str(name_or_id))
        return sys_obj.display_name(lang) if sys_obj else str(name_or_id)

    def format_region_name(self, region_id: int, lang: str = "zh") -> str:
        rl = self._region_layouts.get(region_id)
        if rl is not None:
            return rl.display_name(lang)
        for sid in self._region_systems.get(region_id, ()):
            s = self._systems.get(sid)
            if s is not None:
                return s.display_region(lang)
        return str(region_id)

    def systems_with_distances(
        self, origin_ids: Iterable[int], max_jumps: int = 8
    ) -> dict[int, int]:
        """Return mapping {system_id: min_jumps} for all systems within `max_jumps`."""
        distances: dict[int, int] = {}
        queue: deque[tuple[int, int]] = deque()
        for oid in origin_ids:
            if oid in self._systems and oid not in distances:
                distances[oid] = 0
                queue.append((oid, 0))
        while queue:
            curr, dist = queue.popleft()
            if dist >= max_jumps:
                continue
            nxt_dist = dist + 1
            for nxt in self._systems[curr].neighbors:
                if nxt not in distances:
                    distances[nxt] = nxt_dist
                    queue.append((nxt, nxt_dist))
        return distances

    def resolve_name(self, name: str) -> Optional[SolarSystem]:
        cleaned = self.clean_system_name(name)
        if not cleaned:
            return None
        sid = self._name_to_id.get(cleaned.lower())
        return self._systems.get(sid) if sid is not None else None

    def shortest_jumps(self, src_id: int, dst_id: int) -> Optional[int]:
        """Return exact stargate jumps between two systems, or None if unreachable."""
        if src_id == dst_id:
            return 0
        if src_id not in self._systems or dst_id not in self._systems:
            return None

        cache_key = (src_id, dst_id) if src_id < dst_id else (dst_id, src_id)
        if cache_key in self._jump_cache:
            return self._jump_cache[cache_key]

        visited = {src_id}
        queue: deque[tuple[int, int]] = deque([(src_id, 0)])
        while queue:
            curr, dist = queue.popleft()
            next_dist = dist + 1
            for nxt in self._systems[curr].neighbors:
                if nxt == dst_id:
                    self._jump_cache[cache_key] = next_dist
                    return next_dist
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, next_dist))

        self._jump_cache[cache_key] = None
        return None

    def shortest_path(self, src_id: int, dst_id: int) -> list[int]:
        """Return shortest stargate route [src_id, ..., dst_id], or [] if unreachable."""
        if src_id not in self._systems or dst_id not in self._systems:
            return []
        if src_id == dst_id:
            return [src_id]

        prev_map: dict[int, int] = {src_id: -1}
        queue: deque[int] = deque([src_id])
        while queue:
            curr = queue.popleft()
            for nxt in self._systems[curr].neighbors:
                if nxt not in prev_map:
                    prev_map[nxt] = curr
                    if nxt == dst_id:
                        path: list[int] = []
                        node = dst_id
                        while node != -1:
                            path.append(node)
                            node = prev_map[node]
                        path.reverse()
                        return path
                    queue.append(nxt)
        return []

    def search_systems(self, query: str, limit: int = 15) -> list[SolarSystem]:
        """Search solar systems by English or Chinese prefix/substring."""
        q = self.clean_system_name(query).lower()
        if not q:
            return []

        exact: list[SolarSystem] = []
        prefix: list[SolarSystem] = []
        contains: list[SolarSystem] = []

        for sys_obj in self._systems.values():
            en = sys_obj.name.lower()
            zh = sys_obj.name_zh.lower() if sys_obj.name_zh else ""
            if en == q or (zh and zh == q):
                exact.append(sys_obj)
            elif en.startswith(q) or (zh and zh.startswith(q)):
                prefix.append(sys_obj)
            elif q in en or (zh and q in zh):
                contains.append(sys_obj)

        prefix.sort(key=lambda s: (len(s.name), s.name.lower()))
        contains.sort(key=lambda s: (len(s.name), s.name.lower()))
        return (exact + prefix + contains)[:limit]

    def all_completion_labels(self, lang: str = "zh") -> list[str]:
        """Return display strings for QCompleter system search (matches both Chinese & English)."""
        labels: list[str] = []
        for sys_obj in sorted(self._systems.values(), key=lambda s: s.display_name(lang).lower()):
            primary = sys_obj.display_name(lang)
            alt = sys_obj.name if lang == "zh" else sys_obj.name_zh
            reg = sys_obj.display_region(lang)
            has_alt = bool(alt and alt.lower() != primary.lower())
            if has_alt and reg:
                labels.append(f"{primary} ({alt}) · {reg}")
            elif has_alt:
                labels.append(f"{primary} ({alt})")
            elif reg:
                labels.append(f"{primary} · {reg}")
            else:
                labels.append(primary)
        return labels

    def nearest_character_route(
        self,
        target_system_id: int,
        locations: Iterable[CharacterLocation],
    ) -> tuple[Optional[int], Optional[CharacterLocation], list[int]]:
        """Return (jumps, nearest_character_location, shortest_path_ids) to target system."""
        best_jumps: Optional[int] = None
        best_loc: Optional[CharacterLocation] = None
        best_origin_id: Optional[int] = None
        for loc in locations:
            origin = self.resolve_name(loc.system_name)
            if not origin:
                continue
            jumps = self.shortest_jumps(origin.system_id, target_system_id)
            if jumps is None:
                continue
            if best_jumps is None or jumps < best_jumps:
                best_jumps = jumps
                best_loc = loc
                best_origin_id = origin.system_id

        if best_origin_id is None:
            return None, None, []
        return best_jumps, best_loc, self.shortest_path(best_origin_id, target_system_id)

    def systems_within_jumps(self, origin_ids: Iterable[int], max_jumps: int = 10) -> set[int]:
        """Collect all solar systems within `max_jumps` of any origin system."""
        result: set[int] = set()
        queue: deque[tuple[int, int]] = deque()
        for oid in origin_ids:
            if oid in self._systems and oid not in result:
                result.add(oid)
                queue.append((oid, 0))
        while queue:
            curr, dist = queue.popleft()
            if dist >= max_jumps:
                continue
            for nxt in self._systems[curr].neighbors:
                if nxt not in result:
                    result.add(nxt)
                    queue.append((nxt, dist + 1))
        return result

    def nearest_character_distance(
        self,
        target_system_id: int,
        locations: Iterable[CharacterLocation],
    ) -> tuple[Optional[int], Optional[CharacterLocation]]:
        """Compute minimum jump distance from target system to any tracked character."""
        best_jumps: Optional[int] = None
        best_loc: Optional[CharacterLocation] = None
        for loc in locations:
            origin = self.resolve_name(loc.system_name)
            if not origin:
                continue
            jumps = self.shortest_jumps(origin.system_id, target_system_id)
            if jumps is None:
                continue
            if best_jumps is None or jumps < best_jumps:
                best_jumps = jumps
                best_loc = loc
        return best_jumps, best_loc

    def extract_systems(
        self,
        text: str,
        nearby_system_ids: Optional[set[int]] = None,
    ) -> list[SolarSystem]:
        """Extract EVE solar systems mentioned in an intel chat message.

        Handles:
        - Exact single-token names including nullsec codes (`TAL1-3*`, `6-8QLA`, `2-YO2K*`)
        - Multi-word English names (`Old Man Star`, `New Caldari`)
        - Chinese translated system names (`吉他`, `艾玛`)
        - Unique nearby prefix abbreviations (`1DQ` -> `1DQ1-A`) when nearby context exists
        """
        if not text or not self._systems:
            return []

        found_ids: list[int] = []
        seen: set[int] = set()

        def _add(sid: int) -> None:
            if sid not in seen:
                seen.add(sid)
                found_ids.append(sid)

        text_lower = text.lower()

        # 1. Exact single-word / nullsec token matching
        raw_tokens: list[tuple[str, bool]] = []
        for match in TOKEN_RE.finditer(text):
            raw_tok = match.group(0)
            has_star = raw_tok.endswith("*")
            tok = raw_tok.rstrip("*")
            if not tok:
                continue
            tok_lower = tok.lower()
            raw_tokens.append((tok, has_star))

            if tok_lower in AMBIGUOUS_WORDS and not has_star:
                continue

            sid = self._name_to_id.get(tok_lower)
            if sid is not None:
                # Extra guard for very short 2-3 char non-hyphen English tokens without '*'
                sys_obj = self._systems[sid]
                if (
                    len(tok) <= 3
                    and "-" not in tok
                    and not any(c.isdigit() for c in tok)
                    and not has_star
                    and tok != sys_obj.name
                ):
                    continue
                _add(sid)

        # 2. Multi-word English system names (only scan if spaces present)
        if " " in text_lower:
            for name_lower, sid in self._multiword_names:
                if name_lower in text_lower:
                    pattern = r"(?<![A-Za-z0-9\-])" + re.escape(name_lower) + r"\*?(?![A-Za-z0-9\-])"
                    if re.search(pattern, text_lower):
                        _add(sid)

        # 3. Chinese system names (skip if pure ASCII)
        if not text.isascii():
            for zh_name, sid in self._zh_names:
                if zh_name in text:
                    _add(sid)

        # 4. Unique prefix match in nearby systems (e.g. "1DQ" -> "1DQ1-A", "TDP" -> "TDP-T3")
        if not found_ids and nearby_system_ids:
            nearby_objs = [self._systems[sid] for sid in nearby_system_ids if sid in self._systems]
            for tok, _ in raw_tokens:
                if len(tok) < 3 or len(tok) > 6:
                    continue
                if tok.lower() in AMBIGUOUS_WORDS:
                    continue
                prefix = tok.upper()
                has_code_char = any(c.isdigit() for c in tok) or ("-" in tok)
                if has_code_char:
                    matches = [
                        s.system_id for s in nearby_objs if s.name.upper().startswith(prefix)
                    ]
                else:
                    # Pure-alpha abbreviations only match hyphenated nullsec prefixes like TDP -> TDP-T3
                    matches = [
                        s.system_id
                        for s in nearby_objs
                        if s.name.upper().startswith(prefix + "-")
                    ]
                if len(matches) == 1:
                    _add(matches[0])

        return [self._systems[sid] for sid in found_ids]
