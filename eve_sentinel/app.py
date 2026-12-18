"""Application bootstrap for EVE-Sentinel."""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from .core.controller import SentinelController
from .ui.main_window import MainWindow, create_sentinel_icon
from .ui.styles import make_smooth_font


def _set_windows_app_id() -> None:
    """Detach Windows taskbar icon/grouping from python.exe so our custom icon displays."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "EVESentinel.TacticalAlert.Desktop.1"
        )
    except Exception:
        pass


def _acquire_app_mutex():
    """Register named Win32 mutex so Inno Setup CloseApplications/RestartApplications detects us."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        return ctypes.windll.kernel32.CreateMutexW(None, False, "EVESentinelSingleInstance")
    except Exception:
        return None


def main() -> int:
    _set_windows_app_id()
    _mutex_handle = _acquire_app_mutex()
    # Keep fractional Windows DPI scaling (125% / 150%) razor-sharp with smooth DirectWrite fonts
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("EVE-Sentinel")
    app.setFont(make_smooth_font("Microsoft YaHei UI", 13))
    app.setWindowIcon(create_sentinel_icon())
    app.setQuitOnLastWindowClosed(False)

    controller = SentinelController()
    window = MainWindow(controller)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
