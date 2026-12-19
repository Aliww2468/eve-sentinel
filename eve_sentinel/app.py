"""Application bootstrap for EVE-Sentinel with single-instance wake-up and clean exit."""

from __future__ import annotations

import os
import sys
import time
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from .core.controller import SentinelController
from .ui.main_window import MainWindow, create_sentinel_icon
from .ui.styles import install_wheel_guard, make_smooth_font

INSTANCE_SERVER_NAME = "EVE_Sentinel_SingleInstance_v1"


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


def _release_app_mutex(handle) -> None:
    if handle and os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def _try_wake_existing_instance(
    server_name: str = INSTANCE_SERVER_NAME, force: bool = False
) -> bool:
    """If another EVE-Sentinel instance is already running, ask it to show its window."""
    if not force and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    sock = QLocalSocket()
    sock.connectToServer(server_name)
    if not sock.waitForConnected(250):
        return False
    try:
        sock.write(b"SHOW\n")
        sock.flush()
        sock.waitForBytesWritten(300)
    finally:
        sock.disconnectFromServer()
    return True


def _start_instance_server(
    on_wake: Callable[[], None],
    server_name: str = INSTANCE_SERVER_NAME,
    force: bool = False,
) -> Optional[QLocalServer]:
    """Listen on a local named pipe so subsequent launches bring this window to the front."""
    if not force and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return None
    QLocalServer.removeServer(server_name)
    server = QLocalServer()

    def _handle_conn() -> None:
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is None:
                continue
            conn.waitForReadyRead(200)
            try:
                conn.readAll()
            except Exception:
                pass
            conn.close()
            conn.deleteLater()
            on_wake()

    server.newConnection.connect(_handle_conn)
    if not server.listen(server_name):
        return None
    return server


def main() -> int:
    if "--relaunch-delay" in sys.argv:
        time.sleep(0.85)
    _set_windows_app_id()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("EVE-Sentinel")
    install_wheel_guard(app)

    if _try_wake_existing_instance():
        return 0

    mutex_handle = _acquire_app_mutex()
    app.setFont(make_smooth_font("Microsoft YaHei UI", 13))
    app.setWindowIcon(create_sentinel_icon())
    app.setQuitOnLastWindowClosed(False)

    controller = SentinelController()
    window = MainWindow(controller)
    server = _start_instance_server(window.bring_to_front)
    window.show()
    code = 0
    try:
        code = app.exec()
    finally:
        if server is not None:
            server.close()
            QLocalServer.removeServer(INSTANCE_SERVER_NAME)
        controller.shutdown()
        _release_app_mutex(mutex_handle)
    if "pytest" not in sys.modules and (
        getattr(sys, "frozen", False) or os.environ.get("QT_QPA_PLATFORM") != "offscreen"
    ):
        os._exit(code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
