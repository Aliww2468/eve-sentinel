"""Official Mod: multi-character bounty tracker with floating overlay, ESS split and history tab."""

from __future__ import annotations

import json
import sys

from eve_sentinel.mods import ModContext, SentinelMod, SettingField

for _n in ("bt_store", "bt_ui"):  # ensure hot-reload picks up edited helper modules
    sys.modules.pop(_n, None)

from bt_store import BountyStore, parse_bounty_isk  # noqa: E402
from bt_ui import BountyOverlay, BountyTab  # noqa: E402


class BountyTrackerMod(SentinelMod):
    SETTINGS_SCHEMA = [
        SettingField("show_overlay", "显示悬浮窗", "bool", True),
        SettingField(
            "ess_ratio", "ESS 比例（日志赏金为到手部分）", "float", 30.0,
            min_val=0, max_val=90, step=1, suffix=" %",
            description="总赏金 = 到手 ÷ (1 − 比例)；ESS 暂存 = 总赏金 − 到手",
        ),
        SettingField("overlay_opacity", "悬浮窗不透明度", "float", 0.82, min_val=0.2, max_val=1.0, step=0.05),
        SettingField("click_through", "悬浮窗鼠标穿透（开启后无法拖动）", "bool", False),
    ]

    def __init__(self) -> None:
        self.store: BountyStore | None = None
        self.overlay: BountyOverlay | None = None
        self.tab: BountyTab | None = None
        self._pos_file = None

    # ---- helpers -------------------------------------------------------
    def _load_pos(self):
        try:
            d = json.loads(self._pos_file.read_text(encoding="utf-8"))
            return int(d["x"]), int(d["y"])
        except Exception:
            return None

    def _save_pos(self, x: int, y: int) -> None:
        try:
            self._pos_file.write_text(json.dumps({"x": x, "y": y}), encoding="utf-8")
        except OSError:
            pass

    def _apply_overlay(self, ctx: ModContext) -> None:
        want = bool(ctx.get_settings().get("show_overlay", True))
        if want and self.overlay is None:
            self.overlay = BountyOverlay(self.store, ctx.get_settings, self._save_pos)
            pos = self._load_pos()
            self.overlay.move(*(pos or (60, 60)))
            self.overlay.show()
        elif not want and self.overlay is not None:
            self.overlay.shutdown()
            self.overlay = None
        elif self.overlay is not None:
            self.overlay.refresh()

    # ---- lifecycle -----------------------------------------------------
    def on_load(self, ctx: ModContext) -> None:
        cfg_dir = ctx._manager.configs_dir
        self._pos_file = cfg_dir / "bounty_tracker_pos.json"
        self.store = BountyStore(cfg_dir / "bounty_tracker_data.json")
        ctx.add_timer(10000, self.store.save, only_when_running=False)
        self._apply_overlay(ctx)
        ctx.log("赏金统计已就绪：统计所有已登录角色，数据持久化保存")

    def on_unload(self, ctx: ModContext) -> None:
        if self.store is not None:
            self.store.save()
        if self.overlay is not None:
            self.overlay.shutdown()
            self.overlay = None
        if self.tab is not None:
            self.tab.shutdown()
            self.tab = None

    def on_settings_changed(self, ctx: ModContext, settings: dict) -> None:
        self._apply_overlay(ctx)
        if self.tab is not None:
            self.tab.refresh()

    def on_gamelog(self, ctx: ModContext, entry) -> None:
        if self.store is None or entry.category != "bounty":
            return
        isk = parse_bounty_isk(entry.clean_text)
        if isk > 0:
            self.store.add(entry.character_id, entry.character_name, isk, entry.timestamp)

    def create_tab_widget(self, ctx: ModContext, parent=None):
        self.tab = BountyTab(self.store, ctx.get_settings, parent)
        return self.tab
