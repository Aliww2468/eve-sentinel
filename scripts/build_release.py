"""One-command release builder for EVE-Sentinel (PyInstaller + Inno Setup + optional GitHub Release)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from eve_sentinel import RUNTIME_COMPAT, __version__
from eve_sentinel.core.updater import apply_patch_archive, build_patch_archive


def find_iscc() -> Path:
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    which = shutil.which("ISCC") or shutil.which("iscc")
    if which:
        candidates.insert(0, Path(which))
    for cand in candidates:
        if cand and cand.exists():
            return cand
    raise FileNotFoundError(
        "未找到 Inno Setup 6 (ISCC.exe)。请先安装：winget install JRSoftware.InnoSetup"
    )


def run_step(cmd: list[str], cwd: Path = PROJECT_ROOT) -> None:
    print(f"[build] Running: {' '.join(cmd)}")
    res = subprocess.run(cmd, cwd=str(cwd))
    if res.returncode != 0:
        raise RuntimeError(f"命令执行失败（退出码 {res.returncode}）：{' '.join(cmd)}")


def smoke_verify_exe(exe_path: Path) -> None:
    import tempfile
    import time

    tmp_appdata = Path(tempfile.mkdtemp(prefix="eve_sentinel_smoke_"))
    env = os.environ.copy()
    env["APPDATA"] = str(tmp_appdata)
    env["QT_QPA_PLATFORM"] = "offscreen"
    print(f"[build] Smoke-testing {exe_path.name} in isolated AppData...")
    proc = subprocess.Popen([str(exe_path)], env=env)
    try:
        time.sleep(3.5)
        crash_log = tmp_appdata / "EVE-Sentinel" / "crash.log"
        if crash_log.exists():
            tb = crash_log.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"编译后的 EXE 启动崩溃！crash.log:\n{tb}")
        if proc.poll() is not None:
            raise RuntimeError(f"编译后的 EXE 启动后意外退出（exit={proc.returncode}）")
        sounds_dir = tmp_appdata / "EVE-Sentinel" / "sounds"
        if not (sounds_dir / "critical.wav").exists():
            raise RuntimeError("编译后的 EXE 未能在 AppData 初始化声音资源")
        mods_dir = tmp_appdata / "EVE-Sentinel" / "mods"
        if not (mods_dir / "combat_guard" / "mod.json").exists() or not (mods_dir / "keyword_watch.py").exists():
            raise RuntimeError("编译后的 EXE 未能在 AppData 自动同步内置示例 Mod")
        print("[build] EXE smoke test PASSED (base bundle ok).")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    # Verify frozen EXE hot-patch finder (`_AppPatchFinder`) loads a 99.9.9 patch cleanly
    patch_zip = tmp_appdata / "test_hotpatch.zip"
    patch_dir = tmp_appdata / "EVE-Sentinel" / "app_patch"
    try:
        build_patch_archive(PROJECT_ROOT, patch_zip, version="99.9.9", runtime_compat=RUNTIME_COMPAT)
        res = apply_patch_archive(patch_zip, expected_runtime_compat=RUNTIME_COMPAT, patch_dir=patch_dir)
        if not res.ok:
            raise RuntimeError(f"增量补丁应用自检失败：{res.message}")
        proc2 = subprocess.Popen([str(exe_path)], env=env)
        try:
            time.sleep(3.0)
            crash_log = tmp_appdata / "EVE-Sentinel" / "crash.log"
            if crash_log.exists():
                raise RuntimeError(f"编译后的 EXE 加载增量补丁崩溃！crash.log:\n{crash_log.read_text(encoding='utf-8', errors='replace')}")
            if proc2.poll() is not None:
                raise RuntimeError(f"编译后的 EXE 加载增量补丁后意外退出（exit={proc2.returncode}）")
            print("[build] EXE hot-patch smoke test PASSED (no crash.log, AppPatch loaded cleanly).")
        finally:
            if proc2.poll() is None:
                proc2.terminate()
                try:
                    proc2.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc2.kill()
    finally:
        shutil.rmtree(tmp_appdata, ignore_errors=True)


def build_all(version: str = __version__, clean: bool = True) -> Path:
    py = sys.executable
    if clean:
        for folder in (PROJECT_ROOT / "build", PROJECT_ROOT / "dist"):
            if folder.exists():
                shutil.rmtree(folder)

    # 1. Regenerate multi-resolution .ico icon & bundled runtime metadata
    run_step([py, str(PROJECT_ROOT / "scripts" / "generate_icon.py")])
    meta_file = PROJECT_ROOT / "build" / "bundled_meta.json"
    meta_file.parent.mkdir(parents=True, exist_ok=True)
    meta_file.write_text(
        json.dumps(
            {"bundled_version": version, "runtime_compat": RUNTIME_COMPAT},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 2. Build PyInstaller --onedir bundle
    spec = PROJECT_ROOT / "packaging" / "eve_sentinel.spec"
    run_step([py, "-m", "PyInstaller", "--noconfirm", str(spec)])

    exe_path = PROJECT_ROOT / "dist" / "EVE-Sentinel" / "EVE-Sentinel.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"PyInstaller 未生成主程序：{exe_path}")
    print(f"[build] App bundle ready: {exe_path}")

    # 2b. Smoke-test compiled EXE in isolated temp APPDATA (ensures zero missing imports/DLLs)
    smoke_verify_exe(exe_path)

    # 3. Compile Inno Setup single-file installer
    iscc = find_iscc()
    iss = PROJECT_ROOT / "packaging" / "installer.iss"
    run_step([str(iscc), f"/DMyAppVersion={version}", str(iss)])

    installer = PROJECT_ROOT / "release" / f"EVE-Sentinel-Setup-v{version}.exe"
    if not installer.exists():
        raise FileNotFoundError(f"Inno Setup 未生成安装包：{installer}")

    # 4. Build lightweight ~200 KB incremental hot-patch archive
    patch_zip = PROJECT_ROOT / "release" / f"EVE-Sentinel-Patch-v{version}.zip"
    build_patch_archive(
        project_root=PROJECT_ROOT,
        output_zip=patch_zip,
        version=version,
        runtime_compat=RUNTIME_COMPAT,
    )
    patch_kb = patch_zip.stat().st_size / 1024
    mb = installer.stat().st_size / (1024 * 1024)
    print(f"[build] SUCCESS! Installer created: {installer} ({mb:.1f} MB)")
    print(f"[build] SUCCESS! Incremental patch created: {patch_zip} ({patch_kb:.1f} KB)")
    return installer, patch_zip


def publish_github_release(
    installer: Path, version: str, notes: str = "", patch_zip: Path | None = None
) -> None:
    if not installer or not installer.exists():
        raise FileNotFoundError(f"发布终止：缺少全量安装包：{installer}")
    if patch_zip is None or not patch_zip.exists():
        raise FileNotFoundError(f"发布终止：缺少增量热补丁包：{patch_zip}")
    tag = f"v{version}"
    patch_note = f"- 增量热补丁 `{patch_zip.name}`（仅 {patch_zip.stat().st_size / 1024:.0f} KB）\n"
    note_text = notes.strip() or (
        f"## EVE-Sentinel v{version}\n\n"
        f"- 65 星域 SMT 中文战术星图（支持中/英一键切换 & 30 FPS 流畅动画）\n"
        f"- 桌面 / 按窗口双模式 Local 视觉监控 & 离席驻守推送开关\n"
        f"- 9 大手机/IM 推送渠道（含 iOS Bark & 安卓 ntfy）\n"
        f"- 支持增量极速热补丁（~200 KB）与全量安装包自动更新\n"
        f"{patch_note}\n"
        f"### 安装说明\n"
        f"新用户下载 `{installer.name}` 运行即可；已有新版客户端的同学可直接点击内建更新自动走增量补丁！"
    )
    assets = [str(installer), str(patch_zip)]
    run_step(
        [
            "gh",
            "release",
            "create",
            tag,
            *assets,
            "--title",
            f"EVE-Sentinel {tag}",
            "--notes",
            note_text,
        ]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Build EVE-Sentinel Windows installer & incremental patch")
    parser.add_argument("--version", default=__version__, help="Override release version")
    parser.add_argument("--no-clean", action="store_true", help="Keep previous build/dist folders")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Also publish the built installer & patch to GitHub Releases via gh CLI",
    )
    parser.add_argument("--notes", default="", help="Custom release notes when --publish is set")
    args = parser.parse_args()

    installer, patch_zip = build_all(version=args.version, clean=not args.no_clean)
    if args.publish:
        publish_github_release(installer, version=args.version, notes=args.notes, patch_zip=patch_zip)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
