"""Behavioral regressions for the performance-sensitive paths. No wall-clock thresholds."""

from datetime import datetime
import os
from types import SimpleNamespace

import numpy as np
import pytest

from eve_sentinel.core import local_vision as vision
from eve_sentinel.core.starmap import StarMap
from eve_sentinel.models import (
    AlertEvent, AlertSeverity, AlertSource, CharacterLocation, LocalWatchZone, RectRegion,
)


def test_brightness_histogram_matches_linear_percentiles():
    rng = np.random.default_rng(123)
    for shape in [(1, 1), (1, 2), (6, 10), (9, 31), (431, 153)]:
        values = rng.integers(0, 256, shape, dtype=np.uint8)
        actual = vision._brightness_percentiles(values, 0.35, 0.995)
        assert actual == pytest.approx(np.percentile(values, [35, 99.5]))


def test_capture_once_per_window_with_independent_results(monkeypatch):
    monitor = vision.LocalVisionMonitor(lambda: [], lambda *_: None)
    rects = [RectRegion(x, 0, 12, 10) for x in range(6)]
    zones = [
        LocalWatchZone(id=str(i), capture_mode="window", member_list_region=r)
        for i, r in enumerate(rects[:5])
    ]
    zones[1].capture_mode = "desktop"
    zones[3].header_count_region = rects[5]
    handles = {"0": 101, "2": 202, "3": 101, "4": None}
    monkeypatch.setattr(monitor, "_resolve_zone_hwnd", lambda zone: handles[zone.id])
    monkeypatch.setattr(monitor, "_grab_bgr", lambda sct, r: crop(r))
    calls = []

    def crop(r):
        return np.full((10, 12, 3), r.left, np.uint8) if r else None

    def capture(hwnd, regions):
        calls.append(hwnd)
        if hwnd == 202:
            raise OSError("window unavailable")
        return [crop(r) for r in regions], ""

    session = SimpleNamespace(capture_regions=capture)
    for _ in range(2):
        batch = list(monitor._capture_zones(zones, session))
        assert [z.id for z, _ in batch] == [z.id for z in zones]
        a, desktop, error, b, missing = [frames for _, frames in batch]
        assert a[0][0, 0, 0] == 0 and a[1] is None
        assert desktop[0][0, 0, 0] == 1
        assert error == (None, None, "window unavailable")
        assert b[0][0, 0, 0] == 3 and b[1][0, 0, 0] == 5
        assert "未找到" in missing[2]
    assert calls == [101, 202, 101, 202]


def test_monitor_keeps_confirm_frames_and_drops_inactive_zone(monkeypatch):
    snapshots = []
    released = []
    region = RectRegion(0, 0, 20, 20)
    zone = LocalWatchZone(capture_mode="window", member_list_region=region)
    polls = iter([[zone], [zone], []])

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def close(self):
            released.append(True)

        def capture_regions(self, hwnd, regions):
            return [np.zeros((20, 20, 3), dtype=np.uint8), None], ""

    def zones():
        result = next(polls, None)
        if result is None:
            monitor._stop_event.set()
            return []
        return result

    monitor = vision.LocalVisionMonitor(zones, lambda z, s: snapshots.append(s))
    monkeypatch.setattr(vision.mss, "MSS", FakeSession, raising=False)
    monkeypatch.setattr(vision, "WindowCaptureSession", FakeSession)
    monkeypatch.setattr(monitor, "_resolve_zone_hwnd", lambda z: 123)
    monkeypatch.setattr(monitor._stop_event, "wait", lambda delay: None)
    monitor._run_loop()
    assert len(snapshots) == 2 and all(not snap.error for snap in snapshots)
    assert not monitor._last_member_sig and not monitor._last_member_analysis
    assert released


def test_mod_window_crop_does_not_copy_full_frame(monkeypatch):
    from eve_sentinel.mods import sdk

    region = RectRegion(30, 20, 80, 50)
    frame = np.zeros((120, 200, 3), dtype=np.uint8)
    monkeypatch.setattr(sdk, "find_window_by_title", lambda _: SimpleNamespace(hwnd=42))
    calls = []

    def full_frame(hwnd):
        calls.append(hwnd)
        return frame, ""

    monkeypatch.setattr(sdk, "capture_window_bgr", full_frame)

    def capture(self, hwnd, requests):
        assert hwnd == 42 and requests == [region]
        return [frame[20:70, 30:110].copy()], ""

    monkeypatch.setattr(sdk.WindowCaptureSession, "capture_regions", capture)
    api = sdk.ModVisionToolkit()
    assert api.capture_window(rect=region).shape == (50, 80, 3)
    assert calls == []
    assert api.capture_window() is frame
    assert calls == [42]


@pytest.fixture
def map_view(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.ui import starmap_widget

    app = QApplication.instance() or QApplication([])
    clock = SimpleNamespace(now=1000.0)
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(starmap_widget, "time", clock)
    view = starmap_widget.TacticalStarmapWidget(StarMap.load())
    view.resize(1280, 768)
    view.set_locations([CharacterLocation("Pilot", "1", "TDP-T3", datetime.now())])
    view.show()
    app.processEvents()
    try:
        yield view, app, clock
    finally:
        view.close()


def report(system, severity=AlertSeverity.HIGH):
    return AlertEvent(severity, AlertSource.INTEL_LOG, "test", "test", system_name=system)


@pytest.mark.parametrize("mode", ["local", "smt"])
@pytest.mark.parametrize("severity", [AlertSeverity.HIGH, AlertSeverity.CRITICAL])
def test_partial_animation_matches_full_frame(map_view, mode, severity):
    from PySide6.QtGui import QRegion

    view, app, clock = map_view
    view.set_mode(mode)
    view.add_alert(report("OJT-J3", severity))
    app.processEvents()
    app.processEvents()
    before = view.grab()
    region = view._anim_region
    assert not region.isEmpty() and region != QRegion(view.rect())
    clock.now += 0.31
    view.render(before, region.boundingRect().topLeft(), region)
    assert before.toImage() == view.grab().toImage()


def test_off_map_threat_returns_to_view_then_expires(map_view):
    view, app, clock = map_view
    view.add_alert(report("Jita"))
    app.processEvents()
    assert view._anim_timer.interval() == 1000
    assert view.focus_system("Jita")
    app.processEvents()
    assert view._anim_timer.interval() == 33
    clock.now += 61
    view._on_anim_tick()
    assert view._anim_timer.interval() == 1000
    assert len(view.active_threats()) == 1
    view.hide()
    clock.now += view.threat_ttl_seconds
    view.show()
    app.processEvents()
    assert not view._threats and not view._anim_timer.isActive()


def test_report_reuses_distances_but_movement_updates_all_routes(map_view):
    view, app, clock = map_view
    distances = view._distances
    view.add_alert(report("OJT-J3"))
    app.processEvents()
    base = view._static_smt_cache
    view.add_alert(report("OJT-J3"))
    view.add_alert(report("Jita"))
    app.processEvents()
    assert view._distances is distances
    assert view._static_smt_cache is base
    assert view.active_threats()[0].jumps == 1
    view.set_locations([CharacterLocation("Pilot", "1", "OJT-J3", datetime.now())])
    assert view._distances is not distances
    assert view.active_threats()[0].jumps == 0


def test_layout_matches_across_block_boundary(map_view):
    view, _, _ = map_view
    sm = view._starmap
    ids = sorted(sm.systems_within_jumps([sm.resolve_name("Jita").system_id], 5))
    assert len(ids) > 64
    forward = view._compute_positions(ids)
    backward = view._compute_positions(ids[::-1])
    for sid in ids:
        point = forward[sid]
        assert 0 <= point.x() <= 1 and 0 <= point.y() <= 1
        assert point.x() == pytest.approx(backward[sid].x())
        assert point.y() == pytest.approx(backward[sid].y())
