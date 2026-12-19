"""combat_guard regression tests against real zh-client gamelog lines."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import shutil

from eve_sentinel.config import AppConfig
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.core.gamelog import parse_gamelog_line

SRC = Path(__file__).resolve().parent.parent / "mods" / "combat_guard"
NPC_SCRAM = "[ 2026.12.10 05:33:00 ] (combat) 来自 加强型骨刺无人机* 试图跃迁扰频 幽灵级* [FIGL] [STHCS] [Chuck] -"
PLAYER_SCRAM = "[ 2026.12.10 05:33:00 ] (combat) 来自 Some Pilot 试图跃迁扰频 幽灵级* [FIGL] [STHCS] [Chuck] -"
JAM_NOTIFY = "[ 2026.12.10 04:37:18 ] (notify) 你正处于跃迁状态，跃迁干扰阻止你的感应器对被感染的空间站废墟*进行目标锁定。"
BOUNTY = (
    "[ 2026.12.18 19:41:47 ] (bounty) <font size=12><b><color=0xff00aa00>400,000 星币</b>"
    "<color=0x77ffffff>添加到下一次赏金支付（支付额调整）"
)


def test_combat_guard_real_zh_lines(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    _ = QApplication.instance() or QApplication([])
    mods = tmp_path / "mods"
    mods.mkdir()
    shutil.copytree(SRC, mods / "combat_guard")
    cfg = AppConfig(log_dir=str(tmp_path / "Chatlogs"), auto_start_monitoring=False)
    cfg.audio.enabled = False
    ctrl = SentinelController(
        config=cfg, config_path=tmp_path / "c.json", mods_dir=mods, mod_configs_dir=tmp_path / "mc"
    )
    try:
        ok, msg = ctrl.set_mod_enabled("combat_guard", True)
        assert ok, msg
        seen: list = []
        ctrl.alert_received.connect(seen.append)

        def feed(line: str) -> None:
            e = parse_gamelog_line(line, "Pilot", "1", "")
            assert e is not None
            ctrl.mod_manager.dispatch_gamelog(e)

        feed(NPC_SCRAM)
        feed(JAM_NOTIFY)
        assert seen == []  # NPC scram + "跃迁干扰阻止…锁定" notice must not alert
        feed(PLAYER_SCRAM)
        assert len(seen) == 1
        feed(BOUNTY)
        assert any("0.4M" in t for t, _ in ctrl.mod_manager.get_hud_lines())
    finally:
        ctrl.shutdown()
