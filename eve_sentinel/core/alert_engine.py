"""Alert evaluation, jump grading, gate-jump grace period, and cooldown deduplication."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
import re
import threading
import time
from typing import Callable, Optional

from ..config import AppConfig
from ..models import (
    AlertEvent,
    AlertSeverity,
    AlertSource,
    CharacterLocation,
    LocalVisionSnapshot,
    LocalWatchZone,
)
from .chatlog import ChatMessage, parse_eve_timestamp_local, parse_intel_message
from .starmap import StarMap


@dataclass
class _CooldownRecord:
    last_time: float
    last_severity: AlertSeverity
    last_metric: int  # e.g., jumps (smaller = worse) or count (larger = worse)


_NAME_STRIP_RE = re.compile(r"[\s\[\]()（）]+")


def _normalize_hostile_name(name: str) -> str:
    return _NAME_STRIP_RE.sub("", (name or "").strip().lower())


def _find_matching_seen_name(
    norm: str, seen: dict[str, float], now: float, ttl_sec: float
) -> Optional[str]:
    if not norm:
        return None
    for k in [k for k, ts in seen.items() if (now - ts) >= ttl_sec]:
        seen.pop(k, None)
    if norm in seen:
        return norm
    if len(norm) >= 4:
        best_key: Optional[str] = None
        best_ratio = 0.0
        for k in seen:
            if len(k) < 4:
                continue
            ratio = SequenceMatcher(None, norm, k).ratio()
            if ratio >= 0.78 and ratio > best_ratio:
                best_ratio = ratio
                best_key = k
        return best_key
    return None


class AlertEngine:
    """Converts raw Chatlog Intel and Local vision snapshots into graded AlertEvents."""

    def __init__(
        self,
        config: AppConfig,
        starmap: StarMap,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.starmap = starmap
        self._clock = clock
        self._lock = threading.Lock()
        self._locations: dict[str, CharacterLocation] = {}
        self._gate_jump_until: dict[str, float] = {}  # character_name.lower() -> monotonic deadline
        self._global_gate_jump_until: float = 0.0
        self._cooldowns: dict[str, _CooldownRecord] = {}
        self._zone_confirm_streak: dict[str, int] = {}
        self._zone_clear_streak: dict[str, int] = {}
        self._zone_clean_since: dict[str, float] = {}
        self._zone_active_threat: dict[str, tuple[int, int, int]] = {}  # zone_id -> (red, orange, neutral)
        self._zone_seen_names: dict[str, dict[str, float]] = {}  # zone_id -> {norm_name: last_seen_mono}
        self._zone_char_map: dict[str, str] = {}  # zone_id -> character_name.lower()
        self._intel_active_threats: dict[str, tuple[float, AlertSeverity, int]] = {}  # sys -> (ts, sev, cnt)
        self._last_system_by_speaker: dict[tuple[str, str], tuple[float, int]] = {}

    def update_config(self, config: AppConfig) -> None:
        with self._lock:
            self.config = config

    def record_location(self, loc: CharacterLocation, is_initial: bool = False) -> None:
        with self._lock:
            prev = self._locations.get(loc.character_id)
            self._locations[loc.character_id] = loc
            if not is_initial and prev is not None and prev.system_name != loc.system_name:
                grace = max(0, self.config.gate_jump_grace_seconds)
                if grace > 0:
                    deadline = self._clock() + grace
                    self._gate_jump_until[loc.character_name.lower()] = deadline
                    self._global_gate_jump_until = max(self._global_gate_jump_until, deadline)
                cname_low = loc.character_name.lower()
                for zid, zchar in list(self._zone_char_map.items()):
                    if zchar == cname_low:
                        self._zone_active_threat.pop(zid, None)
                        self._zone_seen_names.pop(zid, None)
                        self._zone_clean_since.pop(zid, None)
                        self._zone_clear_streak.pop(zid, None)
                        self._zone_confirm_streak.pop(zid, None)
                        self._cooldowns.pop(f"local_vision:{zid}", None)

    def get_locations(self) -> list[CharacterLocation]:
        with self._lock:
            return list(self._locations.values())

    def is_in_gate_jump_grace(self, character_name: str = "") -> bool:
        now = self._clock()
        with self._lock:
            if character_name:
                deadline = self._gate_jump_until.get(character_name.lower(), 0.0)
                return now < deadline
            return now < self._global_gate_jump_until

    def evaluate_intel(self, msg: ChatMessage) -> Optional[AlertEvent]:
        with self._lock:
            cfg = self.config
            locations = list(self._locations.values())

        origin_ids: list[int] = []
        for loc in locations:
            sys_obj = self.starmap.resolve_name(loc.system_name)
            if sys_obj:
                origin_ids.append(sys_obj.system_id)

        nearby_ids = (
            self.starmap.systems_within_jumps(origin_ids, max_jumps=10)
            if origin_ids
            else None
        )

        parsed = parse_intel_message(
            msg=msg,
            starmap=self.starmap,
            nearby_system_ids=nearby_ids,
            ignored_keywords=cfg.ignored_keywords,
            whitelist_speakers=cfg.whitelist_speakers,
        )
        if parsed.is_ignored:
            return None

        # Find the closest mentioned system among all systems in this message
        best_system = parsed.systems[0] if parsed.systems else None
        best_jumps: Optional[int] = None
        best_loc: Optional[CharacterLocation] = None
        speaker_key = (msg.channel_name.lower(), msg.speaker.lower())
        event_ts = (
            parse_eve_timestamp_local(msg.timestamp_str) or datetime.now()
            if msg.is_backfill
            else datetime.now()
        )

        # Bare "clr" without repeating system name -> inherit that speaker's recent reported system
        if parsed.is_clear and best_system is None:
            with self._lock:
                rec = self._last_system_by_speaker.get(speaker_key)
            if rec is not None and (time.monotonic() - rec[0]) <= 300:
                best_system = self.starmap.get(rec[1])

        if best_system is not None and not parsed.is_clear:
            with self._lock:
                self._last_system_by_speaker[speaker_key] = (time.monotonic(), best_system.system_id)

        candidate_systems = parsed.systems if parsed.systems else ([best_system] if best_system else [])
        if candidate_systems and locations:
            for sys_obj in candidate_systems:
                j, loc = self.starmap.nearest_character_distance(sys_obj.system_id, locations)
                if j is not None and (best_jumps is None or j < best_jumps):
                    best_jumps = j
                    best_system = sys_obj
                    best_loc = loc

        system_label = (
            best_system.display_name(cfg.system_name_lang) if best_system else "未知星系"
        )

        # Handle clear / kill messages cleanly
        if parsed.is_clear:
            if best_system is not None:
                with self._lock:
                    self._intel_active_threats.pop(best_system.name.lower(), None)
                    self._cooldowns.pop(f"intel:{best_system.name.lower()}", None)
            severity = AlertSeverity.INFO
            title = f"[{msg.channel_name}] 星系清场: {system_label}"
            body = f"{msg.speaker}: {msg.text}"
            if best_jumps is not None:
                loc_sys_label = self.starmap.format_system_name(best_loc.system_name, cfg.system_name_lang)
                body = f"距离 {best_jumps} 跳（{best_loc.character_name} @ {loc_sys_label}）\n{body}"
            return AlertEvent(
                severity=severity,
                source=AlertSource.INTEL_LOG,
                title=title,
                message=body,
                timestamp=event_ts,
                system_name=best_system.name if best_system else None,
                jumps=best_jumps,
                nearest_character=best_loc.character_name if best_loc else None,
                nearest_system=best_loc.system_name if best_loc else None,
                channel_name=msg.channel_name,
                speaker=msg.speaker,
                raw_text=msg.text,
                is_clear=True,
                is_backfill=msg.is_backfill,
                tts_text=f"{system_label} 已清场" if (cfg.alert_on_clear and not msg.is_backfill) else "",
            )

        if parsed.is_kill:
            if not cfg.alert_on_kill:
                return AlertEvent(
                    severity=AlertSeverity.INFO,
                    source=AlertSource.INTEL_LOG,
                    title=f"[{msg.channel_name}] 击杀动态",
                    message=f"{msg.speaker}: {msg.text}",
                    timestamp=event_ts,
                    system_name=best_system.name if best_system else None,
                    jumps=best_jumps,
                    channel_name=msg.channel_name,
                    speaker=msg.speaker,
                    raw_text=msg.text,
                    is_kill=True,
                    is_backfill=msg.is_backfill,
                )

        # If no system was matched and not clear/kill, still record as INFO if it has hostile count
        if best_system is None:
            if parsed.reported_count is None and not parsed.has_gate_camp and not parsed.has_nv:
                return None

        # Determine severity based on jump distance
        if best_jumps is not None:
            if best_jumps == 0:
                severity = AlertSeverity.CRITICAL
            elif best_jumps <= cfg.alert_jumps_high:
                severity = AlertSeverity.HIGH
            elif best_jumps <= cfg.alert_jumps_medium:
                severity = AlertSeverity.MEDIUM
            else:
                severity = AlertSeverity.INFO
        else:
            if cfg.alert_without_location and best_system is not None:
                severity = AlertSeverity.HIGH
            else:
                severity = AlertSeverity.INFO

        # Cooldown / hostile-once deduplication check (skip for historical backfill)
        cooldown_key = f"intel:{(best_system.name if best_system else msg.channel_name).lower()}"
        sys_key = (best_system.name if best_system else msg.channel_name).lower()
        cur_cnt = int(parsed.reported_count or 1)
        metric = -(best_jumps if best_jumps is not None else 99)  # higher metric = closer/worse
        if not msg.is_backfill and severity.rank >= AlertSeverity.MEDIUM.rank:
            if cfg.dedup_hostile_once and cfg.cooldown_seconds > 0:
                if not self._allow_intel_once(sys_key, severity, cur_cnt, cfg.threat_ttl_minutes):
                    severity = AlertSeverity.INFO
            elif not self._allow_by_cooldown(cooldown_key, severity, metric, cfg.cooldown_seconds):
                # Downgrade suppressed alert to INFO so UI still shows log without re-ringing
                severity = AlertSeverity.INFO

        jump_str = f"{best_jumps}跳" if best_jumps is not None else "未知距离"
        tags: list[str] = []
        if parsed.reported_count:
            tags.append(f"{parsed.reported_count}人")
        if parsed.ships:
            tags.append("、".join(parsed.ships[:3]))
        if parsed.has_gate_camp:
            tags.append("堵门")
        if parsed.has_nv:
            tags.append("NV未目视")
        tag_str = f" [{' / '.join(tags)}]" if tags else ""

        title = f"[{msg.channel_name}] {jump_str} · {system_label}{tag_str}"
        lines = [f"报点内容：{msg.text}", f"发言人：{msg.speaker}"]
        if parsed.ships:
            lines.append(f"识别舰船：{'、'.join(parsed.ships)}")
        if best_loc is not None and best_jumps is not None:
            lines.append(
                f"最近角色：{best_loc.character_name}（当前 {best_loc.system_name}，距 {best_jumps} 跳）"
            )
        if best_system and best_system.region:
            lines.append(f"所在星域：{best_system.region}（安等 {best_system.security:.2f}）")

        ship_tts = f"，发现 {'、'.join(parsed.ships[:2])}" if parsed.ships else "，发现敌情"
        if best_jumps == 0:
            tts = f"紧急警告，当前星系 {system_label}{ship_tts}"
        elif best_jumps is not None:
            tts = f"联盟预警，距离 {best_jumps} 跳，{system_label}{ship_tts}"
        else:
            tts = f"联盟预警，{system_label}{ship_tts}"

        return AlertEvent(
            severity=severity,
            source=AlertSource.INTEL_LOG,
            title=title,
            message="\n".join(lines),
            timestamp=event_ts,
            system_name=best_system.name if best_system else None,
            jumps=best_jumps,
            nearest_character=best_loc.character_name if best_loc else None,
            nearest_system=best_loc.system_name if best_loc else None,
            channel_name=msg.channel_name,
            speaker=msg.speaker,
            raw_text=msg.text,
            is_backfill=msg.is_backfill,
            ships=list(parsed.ships or []),
            reported_count=parsed.reported_count,
            has_gate_camp=parsed.has_gate_camp,
            has_nv=parsed.has_nv,
            tts_text="" if msg.is_backfill else tts,
        )

    def evaluate_local_vision(
        self, zone: LocalWatchZone, snapshot: LocalVisionSnapshot
    ) -> Optional[AlertEvent]:
        """Evaluate one frame of desktop Local vision analysis."""
        if snapshot.error:
            return None

        if self.is_in_gate_jump_grace(zone.character_name):
            self._zone_confirm_streak[zone.id] = 0
            return None

        reasons: list[str] = []
        threat_score = 0
        effective_neutrals = max(0, snapshot.neutral_rows - max(0, zone.self_neutral_offset))

        if zone.detect_red and snapshot.red_rows > 0:
            reasons.append(f"红名 {snapshot.red_rows} 人")
            threat_score += snapshot.red_rows * 10
        if zone.detect_orange and snapshot.orange_rows > 0:
            reasons.append(f"橙名 {snapshot.orange_rows} 人")
            threat_score += snapshot.orange_rows * 6
        if zone.detect_neutral and effective_neutrals > 0:
            reasons.append(f"白名中立 {effective_neutrals} 人")
            threat_score += effective_neutrals * 5
        if zone.detect_count_increase and snapshot.count_increased and snapshot.header_count is not None:
            prev = snapshot.previous_header_count
            if prev is not None:
                reasons.append(f"本地人数上升 ({prev} → {snapshot.header_count})")
            else:
                reasons.append(f"本地人数变化 ({snapshot.header_count})")
            threat_score += max(1, snapshot.header_count)

        if not reasons:
            now = self._clock()
            self._zone_confirm_streak[zone.id] = 0
            clean_streak = self._zone_clear_streak.get(zone.id, 0) + 1
            self._zone_clear_streak[zone.id] = clean_streak
            with self._lock:
                cfg = self.config
                if cfg.dedup_hostile_once:
                    # 防止切界面/开星图/窗口短暂遮挡误重置已响应红名锁存
                    clean_since = self._zone_clean_since.setdefault(zone.id, now)
                    clean_reset_sec = max(15.0, float(cfg.cooldown_seconds))
                    if (now - clean_since) >= clean_reset_sec:
                        self._zone_active_threat.pop(zone.id, None)
                        self._cooldowns.pop(f"local_vision:{zone.id}", None)
                elif clean_streak >= max(2, zone.confirm_frames):
                    self._zone_active_threat.pop(zone.id, None)
                    self._cooldowns.pop(f"local_vision:{zone.id}", None)
            return None

        self._zone_clear_streak[zone.id] = 0
        self._zone_clean_since.pop(zone.id, None)
        # Consecutive-frame confirmation to filter single-frame UI flicker
        streak = self._zone_confirm_streak.get(zone.id, 0) + 1
        self._zone_confirm_streak[zone.id] = streak
        # Count increase is an edge trigger (only true on transition frame), so allow immediate trigger
        if not snapshot.count_increased and streak < zone.confirm_frames:
            return None

        with self._lock:
            cfg = self.config
            if zone.character_name:
                self._zone_char_map[zone.id] = zone.character_name.lower()
            char_sys = self._find_character_system_locked(zone.character_name)

        cooldown_key = f"local_vision:{zone.id}"
        severity = AlertSeverity.CRITICAL
        new_hostile_names: list[str] = []
        if cfg.dedup_hostile_once:
            now = self._clock()
            ttl_sec = max(60.0, float(cfg.threat_ttl_minutes) * 60.0)
            cur_threat = (
                snapshot.red_rows if zone.detect_red else 0,
                snapshot.orange_rows if zone.detect_orange else 0,
                effective_neutrals if zone.detect_neutral else 0,
            )
            raw_names = [str(n).strip() for n in (snapshot.hostile_names or []) if str(n).strip()]
            only_count_trigger = (
                cur_threat == (0, 0, 0)
                and bool(zone.detect_count_increase and snapshot.count_increased)
            )
            with self._lock:
                if raw_names:
                    seen_map = self._zone_seen_names.setdefault(zone.id, {})
                    for raw_n in raw_names:
                        norm_n = _normalize_hostile_name(raw_n)
                        if not norm_n:
                            continue
                        matched = _find_matching_seen_name(norm_n, seen_map, now, ttl_sec)
                        if matched is not None:
                            seen_map[matched] = now
                        else:
                            seen_map[norm_n] = now
                            new_hostile_names.append(raw_n)
                    if not new_hostile_names:
                        return None
                    prev_threat = self._zone_active_threat.get(zone.id)
                    if prev_threat is None:
                        self._zone_active_threat[zone.id] = cur_threat
                    else:
                        self._zone_active_threat[zone.id] = (
                            max(prev_threat[0], cur_threat[0]),
                            max(prev_threat[1], cur_threat[1]),
                            max(prev_threat[2], cur_threat[2]),
                        )
                else:
                    prev_threat = self._zone_active_threat.get(zone.id)
                    if prev_threat is None:
                        self._zone_active_threat[zone.id] = cur_threat
                    else:
                        escalated = (
                            cur_threat[0] > prev_threat[0]
                            or cur_threat[1] > prev_threat[1]
                            or cur_threat[2] > prev_threat[2]
                            or only_count_trigger
                        )
                        if not escalated:
                            return None
                        self._zone_active_threat[zone.id] = (
                            max(prev_threat[0], cur_threat[0]),
                            max(prev_threat[1], cur_threat[1]),
                            max(prev_threat[2], cur_threat[2]),
                        )
        elif not self._allow_by_cooldown(cooldown_key, severity, threat_score, cfg.cooldown_seconds):
            return None

        reason_str = "，".join(reasons)
        if new_hostile_names:
            reason_str += f"（{'、'.join(new_hostile_names[:3])}）"
        sys_prefix = f" @ {char_sys}" if char_sys else ""
        title = f"[本地视觉] {zone.name}{sys_prefix}：{reason_str}"
        details = [
            f"监控区：{zone.name}",
            f"触发原因：{reason_str}",
        ]
        if snapshot.header_count is not None:
            details.append(f"标题人数：{snapshot.header_count}")
        if snapshot.confidence > 0:
            details.append(f"识别可信度：{snapshot.confidence}%")
        if snapshot.total_detected_rows > 0:
            details.append(
                f"列表行统计：红 {snapshot.red_rows} / 橙 {snapshot.orange_rows} / "
                f"外来白名 {effective_neutrals}（原始无标 {snapshot.neutral_rows} - 自身抵消 {zone.self_neutral_offset}） / "
                f"友军 {snapshot.friendly_rows}"
            )
        if char_sys:
            details.append(f"当前星系：{char_sys}")

        tts = f"紧急警报，{zone.name}，{reason_str}"
        return AlertEvent(
            severity=severity,
            source=AlertSource.LOCAL_VISION,
            title=title,
            message="\n".join(details),
            system_name=char_sys,
            jumps=0 if char_sys else None,
            nearest_character=zone.character_name or None,
            nearest_system=char_sys,
            zone_name=zone.name,
            local_count=snapshot.header_count,
            previous_local_count=snapshot.previous_header_count,
            red_count=snapshot.red_rows,
            orange_count=snapshot.orange_rows,
            neutral_count=effective_neutrals,
            tts_text=tts,
        )

    def _find_character_system_locked(self, character_name: str) -> Optional[str]:
        if character_name:
            target = character_name.lower()
            for loc in self._locations.values():
                if loc.character_name.lower() == target:
                    return loc.system_name
        if len(self._locations) == 1:
            return next(iter(self._locations.values())).system_name
        return None

    def _allow_intel_once(
        self,
        sys_key: str,
        severity: AlertSeverity,
        reported_count: int,
        ttl_minutes: int,
    ) -> bool:
        now = time.monotonic()
        ttl_sec = max(60.0, float(ttl_minutes) * 60.0)
        with self._lock:
            rec = self._intel_active_threats.get(sys_key)
            if rec is None or (now - rec[0]) >= ttl_sec:
                self._intel_active_threats[sys_key] = (now, severity, reported_count)
                return True
            _last_ts, prev_sev, prev_cnt = rec
            if severity.rank > prev_sev.rank or reported_count > prev_cnt:
                self._intel_active_threats[sys_key] = (
                    now,
                    severity if severity.rank >= prev_sev.rank else prev_sev,
                    max(prev_cnt, reported_count),
                )
                return True
            self._intel_active_threats[sys_key] = (now, prev_sev, prev_cnt)
            return False

    def _allow_by_cooldown(
        self,
        key: str,
        severity: AlertSeverity,
        metric: int,
        cooldown_seconds: int,
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            rec = self._cooldowns.get(key)
            if rec is None:
                self._cooldowns[key] = _CooldownRecord(now, severity, metric)
                return True

            elapsed = now - rec.last_time
            if elapsed >= cooldown_seconds:
                self._cooldowns[key] = _CooldownRecord(now, severity, metric)
                return True

            # Breakthrough cooldown if situation clearly escalated
            if severity.rank > rec.last_severity.rank or metric > rec.last_metric:
                self._cooldowns[key] = _CooldownRecord(now, severity, metric)
                return True

            return False
