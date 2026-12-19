"""Tests for the bundled bounty_tracker Mod."""

from __future__ import annotations

from datetime import date, datetime
import os
from pathlib import Path
import shutil
import sys

PROJ_MODS = Path(__file__).resolve().parent.parent / "mods" / "bounty_tracker"


def _store_cls():
    sys.path.insert(0, str(PROJ_MODS))
    try:
        sys.modules.pop("bt_store", None)
        import bt_store
        return bt_store
    finally:
        sys.path.remove(str(PROJ_MODS))


def test_parse_and_ess_split() -> None:
    bs = _store_cls()
    assert bs.parse_bounty_isk("12,500,000 ISK 赏金入账") == 12_500_000
    assert bs.parse_bounty_isk("400,000 星币添加到下一次赏金支付（支付额调整）") == 400_000
    assert bs.parse_bounty_isk("no money") == 0
    gross, ess = bs.split_ess(70.0, 0.30)
    assert round(gross, 6) == 100.0 and round(ess, 6) == 30.0
    assert bs.split_ess(50.0, 0.0) == (50.0, 0.0)


def test_store_multi_character_periods_and_persistence(tmp_path) -> None:
    bs = _store_cls()
    path = tmp_path / "d.json"
    st = bs.BountyStore(path)
    st.add("1", "A", 1_000_000, datetime(2026, 5, 6, 10))   # Wed
    st.add("2", "B", 2_000_000, datetime(2026, 5, 6, 11))
    st.add("1", "A", 500_000, datetime(2026, 5, 4, 9))      # Mon same week
    st.add("1", "A", 700_000, datetime(2026, 4, 1, 9))      # older
    today = date(2026, 5, 6)
    assert st.period_totals("day", today)["1"]["isk"] == 1_000_000
    assert st.period_totals("week", today)["1"]["isk"] == 1_500_000
    assert st.period_totals("all", today)["1"]["isk"] == 2_200_000
    assert {r["name"] for r in st.session_rows()} == {"A", "B"}
    st.save()
    again = bs.BountyStore(path)
    assert again.period_totals("all", today)["2"]["ticks"] == 1
    st.reset_session()
    assert st.session_rows() == []


def test_mod_end_to_end_overlay_and_tab(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.config import AppConfig
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.core.gamelog import GamelogEntry
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    mods_dir = tmp_path / "mods"
    mods_dir.mkdir()
    shutil.copytree(PROJ_MODS, mods_dir / "bounty_tracker")
    cfg = AppConfig(log_dir=str(tmp_path / "Chatlogs"), auto_start_monitoring=False)
    cfg.audio.enabled = False
    ctrl = SentinelController(
        config=cfg, config_path=tmp_path / "c.json",
        mods_dir=mods_dir, mod_configs_dir=tmp_path / "mc",
    )
    win = MainWindow(ctrl)
    try:
        base = win.tabs.count()
        ok, msg = ctrl.set_mod_enabled("bounty_tracker", True)
        assert ok is True, msg
        app.processEvents()
        assert win.tabs.count() == base + 1
        for cid, name in (("1", "Alpha"), ("2", "Beta")):
            ctrl.mod_manager.dispatch_gamelog(
                GamelogEntry(datetime.now(), "bounty", "7,000,000 ISK", "", name, cid, "")
            )
        inst = ctrl.mod_manager.get_mod("bounty_tracker").instance
        inst.overlay.refresh()
        assert "Alpha" in inst.overlay.lbl.text() and "Beta" in inst.overlay.lbl.text()
        assert "3.0M" in inst.overlay.lbl.text()  # ESS 30% of 14M gross... per char 3.0M
        inst.tab.refresh()
        assert inst.tab.table.rowCount() == 2
        ctrl.set_mod_enabled("bounty_tracker", False)
        app.processEvents()
        assert win.tabs.count() == base
    finally:
        win._really_quit = True
        win.close()
        ctrl.shutdown()
