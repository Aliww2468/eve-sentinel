"""Tests for ~200KB incremental hot-patch build, SHA-256 verification, loader, and UpdateDialog."""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import sys
import zipfile

from eve_sentinel import RUNTIME_COMPAT
import eve_sentinel.core.updater as upd


def test_build_and_apply_incremental_patch_with_safety_checks(tmp_path) -> None:
    proj_root = Path(__file__).resolve().parent.parent
    patch_zip = tmp_path / "EVE-Sentinel-Patch-v1.2.0.zip"
    upd.build_patch_archive(proj_root, patch_zip, version="1.2.0", runtime_compat=RUNTIME_COMPAT)

    # Incremental patch archive must stay lightweight (< 1 MB vs ~103 MB full installer)
    assert patch_zip.exists()
    assert 50_000 < patch_zip.stat().st_size < 1_000_000

    # 1. Valid patch applies cleanly into target app_patch dir
    patch_dir = tmp_path / "app_patch"
    res = upd.apply_patch_archive(patch_zip, expected_runtime_compat=RUNTIME_COMPAT, patch_dir=patch_dir)
    assert res.ok is True
    assert res.version == "1.2.0"
    assert (patch_dir / "patch_meta.json").is_file()
    assert (patch_dir / "eve_sentinel" / "__init__.py").is_file()
    assert (patch_dir / "ANNOUNCEMENTS.md").is_file()

    # 2. Incompatible runtime_compat cleanly requests full installer fallback
    res_compat = upd.apply_patch_archive(patch_zip, expected_runtime_compat="py312-qt7-v2", patch_dir=patch_dir)
    assert res_compat.ok is False
    assert res_compat.needs_full_installer is True

    # 3. Tampered file SHA-256 is rejected without breaking existing app_patch
    tampered_zip = tmp_path / "tampered.zip"
    with zipfile.ZipFile(patch_zip, "r") as zin, zipfile.ZipFile(tampered_zip, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "ANNOUNCEMENTS.md":
                data = data + b"\n# tampered"
            zout.writestr(info, data)
    res_bad_sha = upd.apply_patch_archive(tampered_zip, expected_runtime_compat=RUNTIME_COMPAT, patch_dir=patch_dir)
    assert res_bad_sha.ok is False
    assert "SHA-256" in res_bad_sha.message
    assert (patch_dir / "eve_sentinel" / "__init__.py").is_file()  # intact rollback

    # 4. Zip Slip path traversal is blocked
    evil_zip = tmp_path / "evil_patch.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr(
            "patch_meta.json",
            json.dumps({"version": "1.2.0", "runtime_compat": RUNTIME_COMPAT, "files": {"../x.py": "0" * 64}}),
        )
        zf.writestr("../x.py", "print(1)")
    res_evil = upd.apply_patch_archive(evil_zip, expected_runtime_compat=RUNTIME_COMPAT, patch_dir=tmp_path / "p2")
    assert res_evil.ok is False


def test_patch_finder_activation_stale_cleanup_and_update_dialog_patch_mode(monkeypatch, tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import run as app_launcher
    from eve_sentinel.ui.update_dialog import UpdateDialog

    # Build an isolated synthetic patch for `eve_sentinel._patch_probe_mod`
    pdir = tmp_path / "app_patch"
    pkg = pdir / "eve_sentinel"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "_patch_probe_mod.py").write_text("VALUE = 'from_hotpatch_v120'\n", encoding="utf-8")
    (pdir / "patch_meta.json").write_text(
        json.dumps({"version": "1.2.0", "runtime_compat": RUNTIME_COMPAT}),
        encoding="utf-8",
    )

    # Stale patch (version <= bundled_version) gets cleaned automatically
    stale_dir = tmp_path / "stale_patch"
    stale_dir.mkdir()
    (stale_dir / "patch_meta.json").write_text(
        json.dumps({"version": "1.1.0", "runtime_compat": RUNTIME_COMPAT}),
        encoding="utf-8",
    )
    assert app_launcher._activate_app_patch(
        patch_dir=stale_dir, bundled_version="1.1.0", bundled_compat=RUNTIME_COMPAT, force=True
    ) is None
    assert not stale_dir.exists()

    # Valid newer patch inserts `_AppPatchFinder` before Frozen/PathFinders
    saved_meta_path = list(sys.meta_path)
    try:
        activated = app_launcher._activate_app_patch(
            patch_dir=pdir, bundled_version="1.1.0", bundled_compat=RUNTIME_COMPAT, force=True
        )
        assert activated == pdir
        spec = sys.meta_path[0].find_spec("eve_sentinel._patch_probe_mod")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.VALUE == "from_hotpatch_v120"
    finally:
        sys.meta_path[:] = saved_meta_path

    # check_latest_release parses both Setup.exe & Patch.zip assets, UpdateDialog selects patch mode
    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "tag_name": "v1.2.0",
                "name": "EVE-Sentinel v1.2.0",
                "body": "Incremental patch test",
                "html_url": "https://github.com/owner/repo/releases/tag/v1.2.0",
                "published_at": "2026-12-19T01:20:00Z",
                "assets": [
                    {
                        "name": "EVE-Sentinel-Patch-v1.2.0.zip",
                        "browser_download_url": "https://example.invalid/patch.zip",
                        "size": 200_000,
                    },
                    {
                        "name": "EVE-Sentinel-Setup-v1.2.0.exe",
                        "browser_download_url": "https://example.invalid/setup.exe",
                        "size": 108_000_000,
                    },
                ],
            }

    monkeypatch.setattr(upd, "_http_get_json_with_fallback", lambda url, timeout=12.0: _FakeResp())
    chk = upd.check_latest_release("owner/repo", "1.1.0")
    assert chk.ok is True and chk.has_update is True
    assert chk.release is not None
    assert chk.release.patch_name == "EVE-Sentinel-Patch-v1.2.0.zip"
    assert chk.release.installer_name == "EVE-Sentinel-Setup-v1.2.0.exe"

    _ = QApplication.instance() or QApplication([])
    dlg = UpdateDialog(current_version="1.1.0", release=chk.release)
    try:
        assert dlg.chk_use_patch.isChecked() is True
        assert "增量" in dlg.btn_update.text()
        dlg.chk_use_patch.setChecked(False)
        assert dlg.btn_update.text() == "立即下载并更新"
    finally:
        dlg.close()
