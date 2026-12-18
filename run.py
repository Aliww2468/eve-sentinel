"""Entrypoint script for EVE-Sentinel with crash logging."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
import traceback


def _resolve_crash_log_path() -> Path:
    try:
        from eve_sentinel.config import get_user_data_dir

        return get_user_data_dir() / "crash.log"
    except Exception:
        if getattr(sys, "frozen", False):
            import os

            appdata = os.environ.get("APPDATA")
            if appdata:
                return Path(appdata) / "EVE-Sentinel" / "crash.log"
        return Path(__file__).resolve().parent / "data" / "crash.log"


def _show_fatal_error(tb_text: str) -> None:
    log_path = _resolve_crash_log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"\n=== {datetime.now().isoformat()} ===\n{tb_text}\n")
    except Exception:
        pass
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0,
            f"EVE-Sentinel 启动失败，详情已写入:\n{log_path}\n\n{tb_text[-700:]}",
            "EVE-Sentinel 启动异常",
            0x10,
        )
    except Exception:
        print(tb_text, file=sys.stderr)


def _launch() -> int:
    try:
        from eve_sentinel.app import main

        return main()
    except Exception:
        _show_fatal_error(traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(_launch())
