"""Entrypoint script for EVE-Sentinel with crash logging & frozen hot-patch loader."""

from __future__ import annotations

from datetime import datetime
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import traceback
from typing import Optional

_VER_NUM_RE = re.compile(r"\d+")


def _resolve_user_data_dir() -> Path:
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent / "data"
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "portable.flag").exists():
        return exe_dir / "data"
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "EVE-Sentinel"
    return Path.home() / ".eve-sentinel"


def _resolve_crash_log_path() -> Path:
    return _resolve_user_data_dir() / "crash.log"


def _parse_ver(ver: str) -> tuple[int, ...]:
    core = str(ver or "").strip().lstrip("vV").split("-", 1)[0].split("+", 1)[0]
    nums = [int(x) for x in _VER_NUM_RE.findall(core)]
    return tuple(nums) if nums else (0,)


def _load_bundled_meta() -> tuple[str, str]:
    cands: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(Path(meipass) / "bundled_meta.json")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        cands.append(exe_dir / "_internal" / "bundled_meta.json")
        cands.append(exe_dir / "bundled_meta.json")
    for p in cands:
        if p.exists():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                return str(raw.get("bundled_version") or ""), str(raw.get("runtime_compat") or "")
            except Exception:
                pass
    return "", ""


class _AppPatchFinder(importlib.abc.MetaPathFinder):
    """Intercept `eve_sentinel` imports before PyInstaller's frozen finder when a patch is active."""

    def __init__(self, patch_root: Path) -> None:
        self._patch_root = Path(patch_root)

    def find_spec(self, fullname: str, path=None, target=None):
        if fullname != "eve_sentinel" and not fullname.startswith("eve_sentinel."):
            return None
        parts = fullname.split(".")
        pkg_dir = self._patch_root.joinpath(*parts)
        init_py = pkg_dir / "__init__.py"
        if init_py.is_file():
            return importlib.util.spec_from_file_location(
                fullname,
                str(init_py),
                submodule_search_locations=[str(pkg_dir)],
            )
        mod_py = self._patch_root.joinpath(*parts[:-1], f"{parts[-1]}.py")
        if mod_py.is_file():
            return importlib.util.spec_from_file_location(fullname, str(mod_py))
        return None


def _activate_app_patch(
    patch_dir: Optional[Path] = None,
    bundled_version: Optional[str] = None,
    bundled_compat: Optional[str] = None,
    force: bool = False,
) -> Optional[Path]:
    """Activate verified `%APPDATA%\\EVE-Sentinel\\app_patch` before `eve_sentinel` is imported."""
    if not force and not getattr(sys, "frozen", False) and os.environ.get("EVE_SENTINEL_ENABLE_PATCH") != "1":
        return None

    pdir = Path(patch_dir) if patch_dir is not None else (_resolve_user_data_dir() / "app_patch")
    meta_file = pdir / "patch_meta.json"
    if not meta_file.is_file():
        return None

    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        patch_ver = str(meta.get("version") or "").strip()
        patch_compat = str(meta.get("runtime_compat") or "").strip()
    except Exception:
        return None

    b_ver, b_compat = _load_bundled_meta()
    if bundled_version is not None:
        b_ver = bundled_version
    if bundled_compat is not None:
        b_compat = bundled_compat

    # If user installed a newer full EXE whose version >= patch version, discard stale overlay
    if b_ver and patch_ver and _parse_ver(patch_ver) <= _parse_ver(b_ver):
        shutil.rmtree(pdir, ignore_errors=True)
        return None

    if b_compat and patch_compat != b_compat:
        return None

    # Remove stale finder for the same root if re-invoked in tests
    sys.meta_path[:] = [
        f for f in sys.meta_path if not (isinstance(f, _AppPatchFinder) and f._patch_root == pdir)
    ]
    sys.meta_path.insert(0, _AppPatchFinder(pdir))
    return pdir


def _quarantine_broken_patch(patch_dir: Path) -> None:
    try:
        broken = patch_dir.with_name(patch_dir.name + ".broken")
        if broken.exists():
            shutil.rmtree(broken, ignore_errors=True)
        if patch_dir.exists():
            patch_dir.replace(broken)
    except OSError:
        shutil.rmtree(patch_dir, ignore_errors=True)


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
    active_patch = _activate_app_patch()
    try:
        from eve_sentinel.app import main

        return main()
    except Exception:
        if active_patch is not None:
            _quarantine_broken_patch(active_patch)
        _show_fatal_error(traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(_launch())
