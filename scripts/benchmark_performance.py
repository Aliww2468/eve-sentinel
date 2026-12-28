"""Run from the repository root with python -m scripts.benchmark_performance.

Uses bundled map data, synthetic pixels and Qt offscreen. Never starts watchers,
loads user settings, reads a live window or sends a notification.
"""

from datetime import datetime
import os
from statistics import median
from time import perf_counter, process_time
import tracemalloc
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PySide6.QtWidgets import QApplication

from eve_sentinel.core.local_vision import analyze_member_list_image
from eve_sentinel.core.starmap import StarMap
from eve_sentinel.models import AlertEvent, AlertSeverity, AlertSource, CharacterLocation
from eve_sentinel.ui.starmap_widget import TacticalStarmapWidget


class MeasuredMap(TacticalStarmapWidget):
    painted_pixels = 0
    paints = 0

    def paintEvent(self, event):
        self.paints += 1
        self.painted_pixels += sum(r.width() * r.height() for r in event.region())
        super().paintEvent(event)


def measure(label, run, count=1):
    samples = []
    for _ in range(3):
        start = perf_counter()
        for _ in range(count):
            run()
        samples.append((perf_counter() - start) * 1000 / count)
    print(f"{label}: {median(samples):.3f} ms")


def report_peak(label, run):
    tracemalloc.start()
    try:
        run()
        _, peak = tracemalloc.get_traced_memory()
        print(f"{label} traced peak: {peak / 1024**2:.2f} MiB")
    finally:
        tracemalloc.stop()


def report_pixmaps(view):
    # Pixel storage only. Excludes Qt's window backing store and driver allocations.
    pixels = sum(
        pix.width() * pix.height() * pix.depth() // 8
        for pix in (view._static_smt_cache, view._bg_cache, view._hud_status_cache, view._legend_cache)
        if pix is not None
    )
    print(f"Map pixmaps ({'shown' if view.isVisible() else 'hidden'}): {pixels / 1024**2:.2f} MiB")


def alert(name):
    return AlertEvent(
        severity=AlertSeverity.HIGH, source=AlertSource.INTEL_LOG,
        title="test", message="test", system_name=name,
    )


def benchmark(app):
    sm = StarMap.load()
    view = MeasuredMap(sm)
    view.resize(1920, 1080)
    view._anim_timer.blockSignals(True)
    now = 1000.0
    clock = SimpleNamespace(monotonic=lambda: now)
    print(f"Qt device scale: {view.devicePixelRatioF():g}")

    pixels = np.random.default_rng(42).integers(0, 65, (431, 153, 3), dtype=np.uint8)
    for y in range(5, 420, 18):
        pixels[y:y + 10, 6:16] = (0, 0, 255)
        pixels[y:y + 10, 48:125:2] = 240
    assert analyze_member_list_image(pixels).red_rows == 24
    measure("Local 153x431", lambda: analyze_member_list_image(pixels), 100)
    report_peak("Local", lambda: analyze_member_list_image(pixels))

    ids = sorted(sm.systems_within_jumps([sm.resolve_name("Jita").system_id], 12))
    measure(f"Layout ({len(ids)} systems)", lambda: view._compute_positions(ids))
    report_peak("Layout", lambda: view._compute_positions(ids))
    view.set_locations([CharacterLocation("test", "1", "TDP-T3", datetime.now())])
    origin = sm.resolve_name("TDP-T3").system_id
    events = [alert(sm.get(sid).name) for sid in list(sm.systems_with_distances([origin], 5))[:30]]

    def burst():
        view.clear_threats()
        for event in events:
            view.add_alert(event)

    measure("30 reports (no painting)", burst)
    view.clear_threats()
    view.show()
    view.add_alert(alert("Jita"))
    app.processEvents()
    print(f"Off-map threat timer: {view._anim_timer.interval()} ms")

    def frame():
        nonlocal now
        now += 1 / 30
        view._on_anim_tick()
        app.processEvents()

    # Drive exactly 30 ticks per simulated second, including the full age-label refresh.
    with patch("eve_sentinel.ui.starmap_widget.time", clock):
        for mode in ("smt", "local"):
            view.clear_threats()
            view.set_mode(mode)
            view.add_alert(alert("OJT-J3"))
            view.show()
            for _ in range(3):
                frame()
            view.paints = view.painted_pixels = 0
            cpu_start = process_time()
            measure(f"{mode} route (offscreen frame)", frame, 60)
            cpu_seconds = process_time() - cpu_start
            print(f"{view.paints} paints, {cpu_seconds:.3f} CPU seconds")
            fraction = view.painted_pixels / (view.paints * view.width() * view.height())
            print(f"Mean widget area repainted: {fraction:.1%}")
            report_pixmaps(view)
            view.hide()
            report_pixmaps(view)
    view.close()


if __name__ == "__main__":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    benchmark(QApplication([]))
