"""Entrypoint script for EVE-Sentinel with crash logging."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
import traceback


def _show_fatal_error(tb_text: str) -> None:
    log_path = Path(__file__).resolve().parent / "data" / "crash.log"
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
