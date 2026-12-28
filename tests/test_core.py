"""Core unit tests for starmap, chatlog watcher, alert engine, and local vision."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import time

import cv2
import numpy as np

from eve_sentinel.config import AppConfig
from eve_sentinel.core.alert_engine import AlertEngine
from eve_sentinel.core.chatlog import (
    ChatMessage,
    ChatlogWatcher,
    extract_local_system_from_line,
    parse_chat_line,
    parse_intel_message,
)
from eve_sentinel.core.local_vision import (
    analyze_member_list_image,
    extract_count_from_text,
)
from eve_sentinel.core.starmap import StarMap
from eve_sentinel.models import (
    AlertSeverity,
    CharacterLocation,
    LocalVisionSnapshot,
    LocalWatchZone,
)


def test_starmap_jumps_and_extraction() -> None:
    sm = StarMap.load()
    assert sm.system_count > 8000

    tdp = sm.resolve_name("TDP-T3*")
    ojt = sm.resolve_name("OJT-J3*")
    jita = sm.resolve_name("吉他")
    assert tdp is not None and tdp.name == "TDP-T3"
    assert ojt is not None and ojt.name == "OJT-J3"
    assert jita is not None and jita.name == "Jita"
    assert sm.shortest_jumps(tdp.system_id, ojt.system_id) == 1

    # Systems at beginning or end, with trailing Chinese-client asterisk
    assert [s.name for s in sm.extract_systems("TAL1-3*  Qing Ying")] == ["TAL1-3"]
    assert [s.name for s in sm.extract_systems("Qing Ying  SR-10Z*")] == ["SR-10Z"]
    assert [s.name for s in sm.extract_systems("clr")] == []

    # Nearby prefix expansion (e.g. "TDP" -> "TDP-T3")
    nearby = sm.systems_within_jumps([ojt.system_id], max_jumps=2)
    expanded = sm.extract_systems("TDP +2 sabre", nearby_system_ids=nearby)
    assert [s.name for s in expanded] == ["TDP-T3"]


def test_chatlog_line_and_utf16_multibox_dedupe(tmp_path: Path) -> None:
    line = "\ufeff[ 2026.12.17 05:02:48 ] EVE系统 > 频道更换为本地：TDP-T3*\r\n"
    parsed = parse_chat_line(line)
    assert parsed is not None
    ts, speaker, text = parsed
    assert ts == "2026.12.17 05:02:48"
    assert speaker == "EVE系统"
    assert extract_local_system_from_line(speaker, text) == "TDP-T3"

    # English client local change
    assert (
        extract_local_system_from_line("EVE System", "Channel changed to Local : Jita")
        == "Jita"
    )

    # Create 2 multibox client files for Local + Intel in UTF-16-LE
    local_file = tmp_path / "本地_20261218_010000_1001.txt"
    header_local = (
        "        ---------------------------------------------------------------\r\n"
        "          Channel ID: local\r\n"
        "          Channel Name: 本地\r\n"
        "          Listener: PilotAlpha\r\n"
        "        ---------------------------------------------------------------\r\n"
        "\ufeff[ 2026.12.18 01:00:05 ] EVE系统 > 频道更换为本地：TDP-T3*\r\n"
    )
    local_file.write_bytes(b"\xff\xfe" + header_local.encode("utf-16-le"))

    intel_1 = tmp_path / "Alliance Intel_20261218_010000_1001.txt"
    intel_2 = tmp_path / "Alliance Intel_20261218_010000_1002.txt"
    header_intel = (
        "        ---------------------------------------------------------------\r\n"
        "          Channel Name: Alliance Intel\r\n"
        "          Listener: PilotAlpha\r\n"
        "        ---------------------------------------------------------------\r\n"
    )
    intel_1.write_bytes(b"\xff\xfe" + header_intel.encode("utf-16-le"))
    intel_2.write_bytes(b"\xff\xfe" + header_intel.encode("utf-16-le"))

    got_locs: list[CharacterLocation] = []
    got_msgs: list[ChatMessage] = []
    watcher = ChatlogWatcher(
        log_dir=tmp_path,
        intel_channels=["Alliance Intel"],
        local_prefixes=["Local", "本地"],
        on_intel_message=got_msgs.append,
        on_location_update=got_locs.append,
        poll_interval=0.1,
        rescan_interval=0.5,
    )
    watcher.start()
    try:
        time.sleep(0.35)
        assert any(loc.system_name == "TDP-T3" and loc.character_name == "PilotAlpha" for loc in got_locs)

        # Append identical intel line to BOTH multibox files -> must be deduplicated to 1
        new_line = "\ufeff[ 2026.12.18 01:05:00 ] ScoutOne > OJT-J3* +3 sabre\r\n".encode("utf-16-le")
        with intel_1.open("ab") as f1, intel_2.open("ab") as f2:
            f1.write(new_line)
            f2.write(new_line)

        time.sleep(0.35)
        assert len(got_msgs) == 1
        assert "OJT-J3*" in got_msgs[0].text
    finally:
        watcher.stop()


def test_intel_parsing_motd_clear_kill_and_alert_grading() -> None:
    sm = StarMap.load()
    cfg = AppConfig(alert_jumps_high=3, alert_jumps_medium=6, cooldown_seconds=30)
    engine = AlertEngine(cfg, sm)
    engine.record_location(
        CharacterLocation("MainPilot", "1001", "TDP-T3", datetime.now()),
        is_initial=True,
    )

    # MOTD must be ignored even if it contains system names
    motd_msg = ChatMessage(
        "TMD Intel", "MainPilot", "1001", "2026.12.18 01:00:00", "Reporter",
        "频道置顶信息：6-8QLA - daily clear", ""
    )
    assert parse_intel_message(motd_msg, sm).is_ignored is True
    assert engine.evaluate_intel(motd_msg) is None

    # 1 jump away -> HIGH
    m1 = ChatMessage(
        "TMD Intel", "MainPilot", "1001", "2026.12.18 01:01:00", "Scout",
        "OJT-J3* +2 sabre", ""
    )
    ev1 = engine.evaluate_intel(m1)
    assert ev1 is not None
    assert ev1.severity == AlertSeverity.HIGH
    assert ev1.jumps == 1
    assert ev1.system_name == "OJT-J3"

    # Same system within cooldown -> downgraded to INFO
    ev1_dup = engine.evaluate_intel(m1)
    assert ev1_dup is not None
    assert ev1_dup.severity == AlertSeverity.INFO

    # 0 jumps (same system) -> CRITICAL
    m0 = ChatMessage(
        "TMD Intel", "MainPilot", "1001", "2026.12.18 01:01:10", "Scout",
        "TDP-T3* spike 15+", ""
    )
    ev0 = engine.evaluate_intel(m0)
    assert ev0 is not None
    assert ev0.severity == AlertSeverity.CRITICAL
    assert ev0.jumps == 0

    # Clear message -> INFO with is_clear=True
    mc = ChatMessage(
        "TMD Intel", "MainPilot", "1001", "2026.12.18 01:02:00", "Scout",
        "OJT-J3* clr", ""
    )
    evc = engine.evaluate_intel(mc)
    assert evc is not None
    assert evc.is_clear is True
    assert evc.severity == AlertSeverity.INFO

    # Bare "clr" without repeating system name inherits same speaker's last reported system (TDP-T3)
    mc_bare = ChatMessage(
        "TMD Intel", "MainPilot", "1001", "2026.12.18 01:02:10", "Scout",
        "clr", ""
    )
    evc_bare = engine.evaluate_intel(mc_bare)
    assert evc_bare is not None
    assert evc_bare.is_clear is True
    assert evc_bare.system_name == "TDP-T3"


def test_alliance_flexible_order_and_ship_extraction() -> None:
    sm = StarMap.load()
    cfg = AppConfig(alert_jumps_high=3, alert_jumps_medium=6, cooldown_seconds=0)
    engine = AlertEngine(cfg, sm)
    engine.record_location(
        CharacterLocation("MainPilot", "1001", "OJT-J3", datetime.now()),
        is_initial=True,
    )

    cases = [
        # System first + quoted ship (even using Chinese closing quotes ”...“)
        ('TDP-T3*  Luck Mlex ”短剑级“', "TDP-T3", ["短剑级"], None),
        # System first + no ship
        ("TDP-T3*  Luck Mlex", "TDP-T3", [], None),
        # Pilot name first + system last (no ship)
        ("Luck Mlex  TDP-T3*", "TDP-T3", [], None),
        # Pilot name + ship + system last
        ("Luck Mlex  短剑级*  TDP-T3*", "TDP-T3", ["短剑级"], None),
        # Multiple pilots first + system last -> estimates 3 pilots
        ("Legolas99  Lei Bi  Qing Ying  TDP-T3*", "TDP-T3", [], 3),
        # Parenthesized ship + system
        ("TDP-T3*  Lillian Aberosa (狞獾级)", "TDP-T3", ["狞獾级"], None),
    ]
    for raw_text, exp_sys, exp_ships, exp_count in cases:
        msg = ChatMessage(
            "TMD Intel", "MainPilot", "1001", "2026.12.18 02:00:00", "Scout", raw_text, ""
        )
        parsed = parse_intel_message(msg, sm)
        assert not parsed.is_ignored, f"Should not ignore: {raw_text}"
        assert [s.name for s in parsed.systems] == [exp_sys], f"System mismatch for: {raw_text}"
        assert (parsed.ships or []) == exp_ships, f"Ship mismatch for: {raw_text}"
        if exp_count is not None:
            assert parsed.reported_count == exp_count

        ev = engine.evaluate_intel(msg)
        assert ev is not None
        assert ev.severity == AlertSeverity.HIGH
        assert ev.jumps == 1
        for sh in exp_ships:
            assert sh in ev.title
            assert sh in ev.tts_text


def test_local_vision_analysis_and_gate_grace() -> None:
    # Build synthetic dark EVE Local list: 1 blue, 1 green, 1 white neutral, 1 red, 1 orange
    img = np.full((120, 220, 3), (20, 18, 16), dtype=np.uint8)
    cv2.rectangle(img, (8, 11), (18, 21), (220, 120, 20), -1)
    cv2.putText(img, "AllyPilot", (26, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (215, 215, 215), 1)
    cv2.rectangle(img, (8, 33), (18, 43), (50, 195, 50), -1)
    cv2.putText(img, "CorpMate", (26, 43), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (215, 215, 215), 1)
    cv2.putText(img, "NeutralGuy", (26, 65), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 220, 220), 1)
    cv2.rectangle(img, (8, 77), (18, 87), (25, 25, 220), -1)
    cv2.putText(img, "RedHunter", (26, 87), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (215, 215, 215), 1)
    cv2.rectangle(img, (8, 99), (18, 109), (10, 130, 240), -1)
    cv2.putText(img, "OrangeGuy", (26, 109), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (215, 215, 215), 1)

    res = analyze_member_list_image(img)
    assert (res.red_rows, res.orange_rows, res.neutral_rows, res.friendly_rows) == (1, 1, 1, 2)

    # Regression: red dot/space-bleed on the RIGHT side of a blue-standing friendly row
    # must NOT misclassify the row as red!
    img_bleed = np.full((50, 120, 3), (20, 18, 16), dtype=np.uint8)
    cv2.rectangle(img_bleed, (4, 14), (16, 26), (220, 120, 20), -1)  # Blue friendly '+' on left
    cv2.putText(img_bleed, "CIME TEMP", (22, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (215, 215, 215), 1)
    cv2.circle(img_bleed, (108, 20), 5, (30, 30, 235), -1)  # Red dot bleeding through on far right
    res_bleed = analyze_member_list_image(img_bleed)
    assert (res_bleed.red_rows, res_bleed.orange_rows, res_bleed.friendly_rows) == (0, 0, 1)

    assert extract_count_from_text("本地 (12)") == 12
    assert extract_count_from_text("本地（5）") == 5
    assert extract_count_from_text("Local (108)") == 108

    # Test self_neutral_offset (default 1 = own character without standing icon),
    # consecutive confirmation frames & gate-jump grace period
    sm = StarMap.load()
    cfg = AppConfig(gate_jump_grace_seconds=5, cooldown_seconds=30)
    engine = AlertEngine(cfg, sm)
    # Default detection policy enables red standing only
    default_zone = LocalWatchZone(name="DefaultCheck")
    assert default_zone.detect_red is True
    assert default_zone.detect_orange is False
    assert default_zone.detect_neutral is False
    assert default_zone.detect_count_increase is False

    zone = LocalWatchZone(
        name="MainLocal", character_name="MainPilot", confirm_frames=2, self_neutral_offset=1, detect_neutral=True
    )

    # 1 unbadged row = self only -> must NOT trigger neutral alert
    snap_self_only = LocalVisionSnapshot(zone_id=zone.id, zone_name=zone.name, neutral_rows=1, friendly_rows=6)
    assert engine.evaluate_local_vision(zone, snap_self_only) is None
    assert engine.evaluate_local_vision(zone, snap_self_only) is None

    # 2 unbadged rows = self + 1 external neutral -> triggers on frame 2/2 with neutral_count=1
    snap = LocalVisionSnapshot(zone_id=zone.id, zone_name=zone.name, neutral_rows=2, friendly_rows=6)
    assert engine.evaluate_local_vision(zone, snap) is None  # frame 1/2
    ev = engine.evaluate_local_vision(zone, snap)            # frame 2/2 -> triggers!
    assert ev is not None
    assert ev.severity == AlertSeverity.CRITICAL
    assert ev.neutral_count == 1

    # Simulate gate jump -> suppressed during grace window
    engine.record_location(CharacterLocation("MainPilot", "1", "TDP-T3", datetime.now()), is_initial=True)
    engine.record_location(CharacterLocation("MainPilot", "1", "OJT-J3", datetime.now()), is_initial=False)
    snap2 = LocalVisionSnapshot(
        zone_id=zone.id, zone_name=zone.name, red_rows=2, header_count=5, previous_header_count=3, count_increased=True
    )
    assert engine.evaluate_local_vision(zone, snap2) is None


def test_header_signature_invariance_and_ocr_cache() -> None:
    from eve_sentinel.core.local_vision import HeaderCountOCR, compute_header_signature

    def make_hdr(text: str, bg: int) -> np.ndarray:
        img = np.full((34, 150, 3), bg, dtype=np.uint8)
        cv2.circle(img, (18, 17), 5, (190, 190, 190), -1)
        cv2.putText(img, text, (34, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (215, 215, 215), 2, cv2.LINE_AA)
        return img

    # Background brightness shift (simulating moving space behind semi-transparent UI) keeps signature stable
    sig_dark, _ = compute_header_signature(make_hdr("20", 18))
    sig_bright, _ = compute_header_signature(make_hdr("20", 52))
    assert sig_dark == sig_bright

    # Visually similar numbers must NOT collide
    sigs = {compute_header_signature(make_hdr(str(v), 24))[0] for v in (1, 11, 18, 19, 30, 38)}
    assert len(sigs) == 6

    # Adjacent CJK/icon digit extraction fallback
    assert extract_count_from_text("人数18") == 18
    assert extract_count_from_text("毒34") == 34

    # HeaderCountOCR caches by binary signature so background shift triggers 0 OCR inference
    ocr = HeaderCountOCR()
    c1, _ = ocr.read_count(make_hdr("24", 20))
    assert c1 == 24
    calls = {"n": 0}
    orig_run = ocr._run_rec_only

    def spy_run(img):
        calls["n"] += 1
        return orig_run(img)

    ocr._run_rec_only = spy_run  # type: ignore[method-assign]
    c2, _ = ocr.read_count(make_hdr("24", 48))
    assert c2 == 24
    assert calls["n"] == 0


def test_chatlog_watcher_dir_mtime_optimization_detects_new_files(tmp_path) -> None:
    received = []
    watcher = ChatlogWatcher(
        log_dir=tmp_path,
        intel_channels=["TMD Intel"],
        local_prefixes=["Local", "本地"],
        on_intel_message=received.append,
        on_location_update=lambda _loc: None,
        backfill_minutes=0,
    )
    watcher._scan_files(initial=True, seek_new_intel_to_end=True)
    # Steady scan with unchanged dir mtime is a no-op
    watcher._scan_files(initial=False, seek_new_intel_to_end=False)
    assert len(received) == 0

    # Creating a new intel file updates dir mtime -> immediately discovered and read
    f_intel = tmp_path / "TMD Intel_20261218_120000_1001.txt"
    header = (
        "---------------------------------------------------------------\n"
        "  Channel Name:      TMD Intel\n"
        "  Listener:          MainPilot\n"
        "---------------------------------------------------------------\n"
        "\ufeff[ 2026.12.18 12:00:05 ] Scout > TDP-T3* Sabre\n"
    )
    f_intel.write_text(header, encoding="utf-16")
    # Windows NTFS updates directory mtime on ~15.6ms ticks; bump mtime_ns if same tick
    st = tmp_path.stat()
    if st.st_mtime_ns <= watcher._last_dir_mtime_ns:
        os.utime(tmp_path, ns=(st.st_atime_ns, watcher._last_dir_mtime_ns + 1_000_000))
    watcher._scan_files(initial=False, seek_new_intel_to_end=False)
    watcher._poll_tracked_files()
    assert len(received) == 1
    assert "TDP-T3" in received[0].text


def test_frozen_user_data_dir_uses_appdata(tmp_path, monkeypatch) -> None:
    import sys
    from eve_sentinel.config import get_config_path, get_user_data_dir

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app" / "EVE-Sentinel.exe"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert get_user_data_dir() == tmp_path / "Roaming" / "EVE-Sentinel"
    assert get_config_path() == tmp_path / "Roaming" / "EVE-Sentinel" / "config.json"


def test_local_vision_confidence_filters_semitransparent_space_nebula_and_glow() -> None:
    z = LocalWatchZone(name="ConfTest")
    assert z.min_confidence == 65
    assert LocalWatchZone.from_dict(z.to_dict()).min_confidence == 65

    # Build a dark Local list with 2 real friendly pilots at top
    # and semi-transparent space nebula / isolated red light / bright white glow below.
    img = np.full((240, 220, 3), (20, 18, 16), dtype=np.uint8)
    cv2.rectangle(img, (8, 10), (18, 20), (50, 195, 50), -1)
    cv2.putText(img, "xianbei114514", (26, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 220, 220), 1)
    cv2.rectangle(img, (8, 32), (18, 42), (50, 195, 50), -1)
    cv2.putText(img, "xingkongshuangyu0", (26, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 220, 220), 1)

    # 1. Large diffuse red nebula bleeding across the left badge column
    nebula = np.zeros_like(img, dtype=np.uint8)
    cv2.ellipse(nebula, (60, 115), (90, 42), 0, 0, 360, (25, 30, 190), -1)
    # 2. Isolated compact red sun/station dot inside badge column (NO pilot name text on the right)
    cv2.rectangle(nebula, (9, 175), (19, 185), (20, 25, 225), -1)
    # 3. Large diffuse bright white glow (gate flash / nebula haze)
    cv2.ellipse(nebula, (125, 210), (65, 26), 0, 0, 360, (195, 195, 195), -1)
    nebula = cv2.GaussianBlur(nebula, (31, 31), 0)
    # Keep the isolated red dot crisp so it specifically exercises the "must have right-side name text" rule
    cv2.rectangle(nebula, (9, 175), (19, 185), (20, 25, 225), -1)
    img = cv2.add(img, nebula)

    res_clean = analyze_member_list_image(img, min_confidence=65)
    assert (res_clean.red_rows, res_clean.orange_rows, res_clean.neutral_rows, res_clean.friendly_rows) == (0, 0, 0, 2)
    assert res_clean.filtered_low_conf_rows >= 1

    # Adding a real hostile red pilot (compact red badge + crisp white pilot name) must still be detected with high confidence
    cv2.rectangle(img, (8, 56), (18, 66), (25, 25, 230), -1)
    cv2.putText(img, "RedScout", (26, 66), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 220, 220), 1)
    res_hostile = analyze_member_list_image(img, min_confidence=65)
    assert (res_hostile.red_rows, res_hostile.orange_rows, res_hostile.neutral_rows, res_hostile.friendly_rows) == (1, 0, 0, 2)
    assert res_hostile.threat_confidence >= 70


def test_window_capture_filters_eve_o_preview_thumbnails() -> None:
    from eve_sentinel.core.window_capture import (
        WindowInfo,
        _filter_and_sort_capture_windows,
        _select_best_window,
    )

    raw = [
        WindowInfo(hwnd=1, title="EVE - alww2468", width=267, height=150, class_name="Avalonia-abc"),
        WindowInfo(hwnd=2, title="EVE-O Preview overlay", width=267, height=150, class_name="Avalonia-def"),
        WindowInfo(hwnd=3, title="NVIDIA GeForce Overlay", width=1920, height=1080, class_name="CEF-OSC-WIDGET"),
        WindowInfo(hwnd=4, title="EVE - alww2468", width=2576, height=1408, class_name="trinityWindow"),
        WindowInfo(hwnd=5, title="EVE - alww2444", width=267, height=150, class_name="WindowsForms10.Window.8"),
        WindowInfo(hwnd=6, title="EVE - alww2444", width=1920, height=1080, class_name="triuiScreen"),
    ]
    filtered = _filter_and_sort_capture_windows(raw)
    assert [(w.title, w.width, w.height, w.class_name) for w in filtered] == [
        ("EVE - alww2444", 1920, 1080, "triuiScreen"),
        ("EVE - alww2468", 2576, 1408, "trinityWindow"),
    ]
    best = _select_best_window(raw, "EVE - alww2468")
    assert best is not None and best.hwnd == 4 and best.width == 2576



def test_dedup_hostile_once_local_vision_and_intel() -> None:
    sm = StarMap.load()
    clock_val = [100.0]
    cfg = AppConfig(
        alert_jumps_high=3,
        alert_jumps_medium=6,
        cooldown_seconds=20,
        threat_ttl_minutes=5,
        dedup_hostile_once=True,
    )
    engine = AlertEngine(cfg, sm, clock=lambda: clock_val[0])
    engine.record_location(
        CharacterLocation("MainPilot", "1001", "TDP-T3", datetime.now()),
        is_initial=True,
    )

    # 1. Name-based dedup: same red survives UI tab switches, short leaves, friendly joins, and OCR jitter
    zone = LocalWatchZone(
        name="MainLocal", character_name="MainPilot", confirm_frames=2,
        detect_red=True, detect_count_increase=True,
    )
    snap_rh = LocalVisionSnapshot(zone_id=zone.id, zone_name=zone.name, red_rows=1, hostile_names=["RedHunter"])
    assert engine.evaluate_local_vision(zone, snap_rh) is None
    ev1 = engine.evaluate_local_vision(zone, snap_rh)
    assert ev1 is not None and ev1.severity == AlertSeverity.CRITICAL and "RedHunter" in ev1.title

    # Switch UI away (10 clean frames) and switch back -> MUST NOT re-alert
    snap_clean = LocalVisionSnapshot(zone_id=zone.id, zone_name=zone.name, red_rows=0)
    for _ in range(10):
        clock_val[0] += 0.5
        assert engine.evaluate_local_vision(zone, snap_clean) is None
    clock_val[0] += 15.0  # Red left and re-entered 20s later within TTL
    assert engine.evaluate_local_vision(zone, snap_rh) is None
    assert engine.evaluate_local_vision(zone, snap_rh) is None

    # OCR single-char jitter ("RedHunte") and friendly count jump -> still suppressed
    snap_jitter = LocalVisionSnapshot(
        zone_id=zone.id, zone_name=zone.name, red_rows=1, count_increased=True,
        header_count=5, previous_header_count=4, hostile_names=["RedHunte"],
    )
    assert engine.evaluate_local_vision(zone, snap_jitter) is None

    # Brand-new hostile pilot enters -> alerts immediately with the new name!
    snap_new = LocalVisionSnapshot(
        zone_id=zone.id, zone_name=zone.name, red_rows=2, hostile_names=["RedHunter", "NewEnemy"]
    )
    ev_new = engine.evaluate_local_vision(zone, snap_new)
    assert ev_new is not None and "NewEnemy" in ev_new.title

    # Gate jump clears seen names and latch immediately
    engine.record_location(CharacterLocation("MainPilot", "1001", "OJT-J3", datetime.now()), is_initial=False)
    clock_val[0] += 10.0  # past gate grace
    assert engine.evaluate_local_vision(zone, snap_rh) is None
    assert engine.evaluate_local_vision(zone, snap_rh) is not None

    # 2. Count-only fallback (no OCR names): brief UI switch (< clean_reset_sec) keeps latch
    zone2 = LocalWatchZone(name="NoNameLocal", character_name="AltPilot", confirm_frames=2, detect_red=True)
    snap_1red = LocalVisionSnapshot(zone_id=zone2.id, zone_name=zone2.name, red_rows=1)
    assert engine.evaluate_local_vision(zone2, snap_1red) is None
    assert engine.evaluate_local_vision(zone2, snap_1red) is not None
    # Brief switch 5s (< 20s) -> does NOT reset
    clock_val[0] += 1.0
    assert engine.evaluate_local_vision(zone2, snap_clean) is None
    clock_val[0] += 5.0
    assert engine.evaluate_local_vision(zone2, snap_clean) is None
    assert engine.evaluate_local_vision(zone2, snap_1red) is None
    assert engine.evaluate_local_vision(zone2, snap_1red) is None
    # Escalates to 2 reds -> triggers immediately
    snap_2red = LocalVisionSnapshot(zone_id=zone2.id, zone_name=zone2.name, red_rows=2)
    assert engine.evaluate_local_vision(zone2, snap_2red) is not None
    # Truly clean for >= 20s resets latch -> re-entering 1 red triggers again
    clock_val[0] += 1.0
    assert engine.evaluate_local_vision(zone2, snap_clean) is None
    clock_val[0] += 25.0
    assert engine.evaluate_local_vision(zone2, snap_clean) is None
    assert engine.evaluate_local_vision(zone2, snap_1red) is None
    assert engine.evaluate_local_vision(zone2, snap_1red) is not None

    # Turn off dedup -> reverts to periodic cooldown behavior
    cfg_off = AppConfig(cooldown_seconds=0, dedup_hostile_once=False)
    engine.update_config(cfg_off)
    assert engine.evaluate_local_vision(zone2, snap_1red) is not None

    # 3. Intel channel: same system suppressed until escalated or cleared (clr)
    engine.update_config(cfg)
    m_1 = ChatMessage("TMD Intel", "MainPilot", "1001", "2026.12.28 01:00:00", "Scout", "TDP-T3* +1 sabre", "")
    assert engine.evaluate_intel(m_1).severity == AlertSeverity.HIGH
    assert engine.evaluate_intel(m_1).severity == AlertSeverity.INFO
    m_3 = ChatMessage("TMD Intel", "MainPilot", "1001", "2026.12.28 01:00:10", "Scout", "TDP-T3* +3 sabre", "")
    assert engine.evaluate_intel(m_3).severity == AlertSeverity.HIGH
    assert engine.evaluate_intel(m_3).severity == AlertSeverity.INFO
    m_clr = ChatMessage("TMD Intel", "MainPilot", "1001", "2026.12.28 01:00:20", "Scout", "TDP-T3* clr", "")
    assert engine.evaluate_intel(m_clr).is_clear is True
    assert engine.evaluate_intel(m_1).severity == AlertSeverity.HIGH
