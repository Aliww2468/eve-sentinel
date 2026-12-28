"""Main application controller wiring chatlog, local vision, alert engine, audio, and notifiers."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from ..config import AppConfig, AudioConfig, NotifiersConfig, load_config, save_config
from ..models import (
    AlertEvent,
    AlertSeverity,
    AlertSource,
    CharacterLocation,
    LocalVisionSnapshot,
    LocalWatchZone,
)
from ..notifiers.dispatcher import NotificationDispatcher
from ..notifiers.providers import NotifyResult
from .alert_engine import AlertEngine
from .audio import AudioManager
from .chatlog import ChatMessage, ChatlogWatcher, discover_channels
from .gamelog import GamelogEntry, GamelogWatcher
from .local_vision import LocalVisionMonitor
from .starmap import StarMap
from ..mods.manager import ModManager


class SentinelController(QObject):
    """Thread-safe orchestrator emitting Qt signals to the GUI."""

    alert_received = Signal(object)     # AlertEvent
    locations_updated = Signal(list)    # list[CharacterLocation]
    vision_snapshot = Signal(object)    # LocalVisionSnapshot
    notify_result = Signal(object)      # NotifyResult
    status_message = Signal(str)
    running_changed = Signal(bool)
    guard_mode_changed = Signal(bool)
    mods_changed = Signal()
    mod_hud_changed = Signal()
    mod_log_appended = Signal(str, str)  # mod_id, log_line

    def __init__(
        self,
        config: Optional[AppConfig] = None,
        config_path: Optional[Path] = None,
        mods_dir: Optional[Path] = None,
        mod_configs_dir: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self._config_path = config_path
        self.config = config or load_config(path=config_path)
        self.starmap = StarMap.load()
        self.alert_engine = AlertEngine(self.config, self.starmap)
        self.audio = AudioManager(self.config.audio)
        self.dispatcher = NotificationDispatcher(
            self.config.notifiers, on_result=self._on_notify_result
        )
        self._chat_watcher: Optional[ChatlogWatcher] = None
        self._gamelog_watcher: Optional[GamelogWatcher] = None
        self._vision_monitor: Optional[LocalVisionMonitor] = None
        self._running = False
        self._guard_mode = False
        self._initial_location_boot = True
        self._last_ui_vision_state: dict[str, tuple] = {}
        self._last_ui_vision_emit: dict[str, float] = {}

        self.mod_manager = ModManager(
            controller=self,
            mods_dir=mods_dir,
            configs_dir=mod_configs_dir,
            on_mods_changed=self._on_mods_changed,
            on_hud_changed=self.mod_hud_changed.emit,
            on_log_appended=self.mod_log_appended.emit,
        )
        self.audio.start()
        self.mod_manager.load_enabled_mods(self.config.enabled_mods)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_guard_mode(self) -> bool:
        return self._guard_mode

    def discover_available_channels(self, log_dir: Optional[str] = None) -> list[str]:
        target_dir = Path(log_dir or self.config.log_dir)
        return discover_channels(
            target_dir,
            local_prefixes=tuple(self.config.local_channel_prefixes),
        )

    def start_monitoring(self) -> None:
        if self._running:
            return
        self._initial_location_boot = True

        self._chat_watcher = ChatlogWatcher(
            log_dir=Path(self.config.log_dir),
            intel_channels=self.config.intel_channels,
            local_prefixes=self.config.local_channel_prefixes,
            on_intel_message=self._on_intel_message,
            on_location_update=self._on_location_update,
            on_status=lambda msg: self.status_message.emit(msg),
        )
        self._vision_monitor = LocalVisionMonitor(
            get_zones=lambda: list(self.config.local_zones),
            on_snapshot=self._on_vision_snapshot,
            interval_ms=self.config.vision_interval_ms,
        )

        self._chat_watcher.start()
        self._vision_monitor.start()
        self._running = True
        self._sync_gamelog_watcher()
        self.mod_manager.dispatch_start()
        self.running_changed.emit(True)
        self.status_message.emit(
            f"监控已启动 · 已加载 {self.starmap.system_count} 个星系 · "
            f"监听 {len(self.config.intel_channels)} 个联盟频道 / "
            f"{sum(1 for z in self.config.local_zones if z.enabled)} 个本地视觉区"
        )

    def stop_monitoring(self) -> None:
        if not self._running:
            return
        if self._chat_watcher:
            self._chat_watcher.stop()
            self._chat_watcher = None
        if self._vision_monitor:
            self._vision_monitor.stop()
            self._vision_monitor = None
        if self._gamelog_watcher:
            self._gamelog_watcher.stop()
            self._gamelog_watcher = None
        self._running = False
        self.mod_manager.dispatch_stop()
        self.running_changed.emit(False)
        self.status_message.emit("监控已暂停")

    def _sync_gamelog_watcher(self) -> None:
        """Start GamelogWatcher only when running AND at least one enabled Mod subscribes."""
        want = self._running and self.mod_manager.has_gamelog_subscribers()
        if want and self._gamelog_watcher is None:
            self._gamelog_watcher = GamelogWatcher(
                log_dir=self.config.resolve_gamelog_dir(),
                on_entry=self.mod_manager.dispatch_gamelog,
            )
            self._gamelog_watcher.start()
        elif not want and self._gamelog_watcher is not None:
            self._gamelog_watcher.stop()
            self._gamelog_watcher = None

    def _on_mods_changed(self) -> None:
        self._sync_gamelog_watcher()
        self.mods_changed.emit()

    def set_mod_enabled(self, mod_id: str, enabled: bool) -> tuple[bool, str]:
        if enabled:
            ok, msg = self.mod_manager.enable_mod(mod_id)
        else:
            self.mod_manager.disable_mod(mod_id)
            ok, msg = True, "已禁用"
        self.config.enabled_mods = self.mod_manager.enabled_mod_ids()
        save_config(self.config, path=self._config_path)
        return ok, msg

    def emit_mod_alert(self, event: AlertEvent) -> None:
        self._emit_alert(event, allow_mod_intercept=False)

    def apply_config(self, new_config: AppConfig, save: bool = True) -> None:
        log_dir_changed = new_config.log_dir != self.config.log_dir
        channels_changed = new_config.intel_channels != self.config.intel_channels
        if save:
            # Write first: a failed write must not leave a half-applied configuration behind
            save_config(new_config, path=self._config_path)
        self.config = new_config

        self.alert_engine.update_config(self.config)
        self.audio.update_config(self.config.audio)
        self.dispatcher.update_config(self.config.notifiers)

        if self._vision_monitor:
            self._vision_monitor.set_interval_ms(self.config.vision_interval_ms)

        if self._running:
            if log_dir_changed:
                self.stop_monitoring()
                self.start_monitoring()
            elif channels_changed and self._chat_watcher:
                self._chat_watcher.update_channels(self.config.intel_channels)

        self.status_message.emit("配置已保存并生效")

    def set_muted(self, muted: bool) -> None:
        self.audio.set_muted(muted)
        self.status_message.emit("已开启电脑静音模式" if muted else "已恢复电脑声音与语音播报")

    def set_guard_mode(self, enabled: bool) -> None:
        state = bool(enabled)
        if self._guard_mode == state:
            return
        self._guard_mode = state
        self.guard_mode_changed.emit(state)
        self.status_message.emit(
            "已开启【驻守模式】：离席值守中，告警将自动推送到手机"
            if state
            else "已关闭【驻守模式】：当前在电脑前，仅电脑端告警，不推送手机"
        )

    def inspect_zone_preview(self, zone: LocalWatchZone):
        monitor = self._vision_monitor or LocalVisionMonitor(
            get_zones=lambda: [],
            on_snapshot=lambda z, s: None,
        )
        return monitor.inspect_zone_once(zone)

    def test_audio(self, *, config: Optional[AudioConfig] = None) -> None:
        # Keyword-only: buttons connect `clicked(bool)` directly to this method
        self.audio.test_audio(AlertSeverity.HIGH, config=config)

    def trigger_simulated_alert(self, critical: bool = False) -> None:
        locs = self.alert_engine.get_locations()
        anchor_loc = locs[0] if locs else None
        anchor_sys = self.starmap.resolve_name(anchor_loc.system_name) if anchor_loc else None

        if critical:
            target_sys = anchor_sys.name if anchor_sys else "TDP-T3"
            event = AlertEvent(
                severity=AlertSeverity.CRITICAL,
                source=AlertSource.LOCAL_VISION,
                title=f"[模拟测试] 主号本地 @ {target_sys}：白名中立 1 人，本地人数上升 (1 → 2)",
                message="这是一条模拟本地视觉紧急告警，用于验证星图高亮、警报音、语音播报和手机强提醒。",
                system_name=target_sys,
                jumps=0,
                nearest_character=anchor_loc.character_name if anchor_loc else None,
                nearest_system=target_sys,
                zone_name="主号本地",
                local_count=2,
                previous_local_count=1,
                neutral_count=1,
                tts_text=f"紧急警报，模拟测试，{target_sys} 本地发现白名中立，人数升至 2",
            )
        else:
            sim_sys_name = "6-8QLA"
            sim_jumps = 2
            if anchor_sys is not None:
                dists = self.starmap.systems_with_distances([anchor_sys.system_id], max_jumps=2)
                two_hop = [sid for sid, d in dists.items() if d == 2]
                one_hop = [sid for sid, d in dists.items() if d == 1]
                pick_id = (two_hop[0] if two_hop else (one_hop[0] if one_hop else None))
                if pick_id is not None:
                    picked = self.starmap.get(pick_id)
                    if picked is not None:
                        sim_sys_name = picked.name
                        sim_jumps = dists[pick_id]

            near_txt = (
                f"{anchor_loc.character_name}（当前 {anchor_loc.system_name}，距 {sim_jumps} 跳）"
                if anchor_loc
                else "模拟测试"
            )
            event = AlertEvent(
                severity=AlertSeverity.HIGH,
                source=AlertSource.INTEL_LOG,
                title=f"[模拟测试] {sim_jumps}跳 · {sim_sys_name} [3人 / 短剑级]",
                message=f"报点内容：{sim_sys_name}* +3 短剑级*\n发言人：IntelBot\n最近角色：{near_txt}",
                system_name=sim_sys_name,
                jumps=sim_jumps,
                nearest_character=anchor_loc.character_name if anchor_loc else None,
                nearest_system=anchor_loc.system_name if anchor_loc else None,
                channel_name="模拟联盟频道",
                speaker="IntelBot",
                raw_text=f"{sim_sys_name}* +3 短剑级*",
                ships=["短剑级"],
                reported_count=3,
                tts_text=f"联盟预警，距离 {sim_jumps} 跳，{sim_sys_name}，发现 短剑级",
            )
        self._emit_alert(event)

    def test_notifier(
        self,
        provider_key: str,
        cfg_override: Optional[NotifiersConfig] = None,
        callback: Optional[Callable[[NotifyResult], None]] = None,
    ) -> None:
        self.dispatcher.send_test(
            provider_key,
            cfg_override=cfg_override,
            callback=callback,
        )

    def shutdown(self) -> None:
        self.stop_monitoring()
        self.mod_manager.shutdown()
        self.audio.stop()
        self.dispatcher.shutdown()

    def _on_location_update(self, loc: CharacterLocation) -> None:
        self.alert_engine.record_location(loc, is_initial=self._initial_location_boot)
        # After the first few locations arrive during bootstrap, subsequent ones trigger gate grace
        self._initial_location_boot = False
        locs = self.alert_engine.get_locations()
        self.locations_updated.emit(locs)
        self.mod_manager.dispatch_location(locs)

    def _on_intel_message(self, msg: ChatMessage) -> None:
        self.mod_manager.dispatch_chat(msg)
        event = self.alert_engine.evaluate_intel(msg)
        if event is not None:
            self._emit_alert(event)

    def _on_vision_snapshot(self, zone: LocalWatchZone, snap: LocalVisionSnapshot) -> None:
        state_key = (
            snap.red_rows,
            snap.orange_rows,
            snap.neutral_rows,
            snap.friendly_rows,
            snap.header_count,
            snap.error,
        )
        now = time.monotonic()
        if (
            self._last_ui_vision_state.get(snap.zone_id) != state_key
            or (now - self._last_ui_vision_emit.get(snap.zone_id, 0.0)) >= 5.0
        ):
            self._last_ui_vision_state[snap.zone_id] = state_key
            self._last_ui_vision_emit[snap.zone_id] = now
            self.vision_snapshot.emit(snap)
        self.mod_manager.dispatch_vision(zone, snap)
        event = self.alert_engine.evaluate_local_vision(zone, snap)
        if event is not None:
            self._emit_alert(event)

    def _emit_alert(self, event: AlertEvent, allow_mod_intercept: bool = True) -> None:
        if allow_mod_intercept and event.source != AlertSource.MOD:
            if not self.mod_manager.dispatch_alert(event):
                return
        self.alert_received.emit(event)
        if event.is_backfill:
            return
        self.audio.handle_alert(event)
        if not self._guard_mode:
            return
        if event.severity.rank >= AlertSeverity.MEDIUM.rank or (
            event.is_clear and self.config.alert_on_clear
        ):
            self.dispatcher.dispatch(event)

    def _on_notify_result(self, result: NotifyResult) -> None:
        self.notify_result.emit(result)
