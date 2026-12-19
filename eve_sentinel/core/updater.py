"""GitHub Releases auto-update checker, asset downloader, and installer launcher."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional
import zipfile

import httpx

from ..config import get_app_patch_dir, get_bundle_dir, get_user_data_dir
from ..notifiers.providers import _build_http_client

VERSION_NUM_RE = re.compile(r"\d+")


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    name: str
    body: str
    html_url: str
    published_at: str = ""
    installer_url: Optional[str] = None
    installer_name: str = ""
    installer_size: int = 0
    patch_url: Optional[str] = None
    patch_name: str = ""
    patch_size: int = 0


@dataclass(frozen=True)
class UpdateCheckResult:
    ok: bool
    has_update: bool
    current_version: str
    release: Optional[ReleaseInfo] = None
    message: str = ""


def normalize_version(version_str: str) -> str:
    s = (version_str or "").strip()
    if s.lower().startswith("v"):
        s = s[1:].strip()
    return s


def parse_version_tuple(version_str: str) -> tuple[int, ...]:
    """Parse semantic version string like `v1.2.3-beta` into comparable integer tuple `(1, 2, 3)`."""
    core = normalize_version(version_str).split("-", 1)[0].split("+", 1)[0]
    nums = [int(m) for m in VERSION_NUM_RE.findall(core)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    lv = list(parse_version_tuple(latest))
    cv = list(parse_version_tuple(current))
    n = max(len(lv), len(cv))
    lv.extend([0] * (n - len(lv)))
    cv.extend([0] * (n - len(cv)))
    return tuple(lv) > tuple(cv)


def _select_windows_asset(assets: list[dict]) -> tuple[Optional[str], str, int]:
    """Pick the best Windows installer asset from a GitHub Release (`Setup*.exe` > `*.exe` > `*.zip`)."""
    candidates: list[tuple[int, str, str, int]] = []
    for item in assets or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        size = int(item.get("size") or 0)
        if not name or not url:
            continue
        lower = name.lower()
        if lower.endswith(".exe") and ("setup" in lower or "install" in lower):
            prio = 0
        elif lower.endswith(".exe"):
            prio = 1
        elif lower.endswith(".zip") and "patch" in lower:
            continue
        elif lower.endswith(".zip") and ("win" in lower or "windows" in lower or "portable" in lower):
            prio = 2
        elif lower.endswith(".zip"):
            prio = 3
        else:
            continue
        candidates.append((prio, url, name, size))
    if not candidates:
        return None, "", 0
    candidates.sort(key=lambda x: x[0])
    _, url, name, size = candidates[0]
    return url, name, size


def _select_patch_asset(assets: list[dict]) -> tuple[Optional[str], str, int]:
    """Pick the incremental hot-patch archive (`*Patch*.zip`) from a GitHub Release."""
    for item in assets or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        size = int(item.get("size") or 0)
        lower = name.lower()
        if name and url and lower.endswith(".zip") and "patch" in lower:
            return url, name, size
    return None, "", 0


def _http_get_json_with_fallback(url: str, timeout: float = 12.0) -> httpx.Response:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "EVE-Sentinel-Updater/1.0",
    }
    client, using_proxy = _build_http_client(timeout=timeout, use_proxy=True)
    try:
        with client:
            return client.get(url, headers=headers)
    except (httpx.ProxyError, httpx.ConnectError):
        if not using_proxy:
            raise
        direct_client, _ = _build_http_client(timeout=timeout, use_proxy=False)
        with direct_client:
            return direct_client.get(url, headers=headers)


def check_latest_release(
    repo: str,
    current_version: str,
    timeout: float = 12.0,
) -> UpdateCheckResult:
    """Query GitHub Releases `/releases/latest` and compare against `current_version`."""
    clean_repo = (repo or "").strip().strip("/")
    if "/" not in clean_repo:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=normalize_version(current_version),
            message="更新仓库格式无效（应为 owner/repo）",
        )

    api_url = f"https://api.github.com/repos/{clean_repo}/releases/latest"
    try:
        resp = _http_get_json_with_fallback(api_url, timeout=timeout)
    except Exception as exc:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=normalize_version(current_version),
            message=f"检查更新失败（网络异常）：{exc}",
        )

    if resp.status_code == 404:
        return UpdateCheckResult(
            ok=True,
            has_update=False,
            current_version=normalize_version(current_version),
            message="当前仓库尚未发布 Release 版本（已是最新）",
        )
    if resp.status_code != 200:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=normalize_version(current_version),
            message=f"检查更新失败：GitHub API 返回 HTTP {resp.status_code}",
        )

    try:
        data = resp.json()
    except Exception as exc:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=normalize_version(current_version),
            message=f"解析更新信息失败：{exc}",
        )

    tag_name = str(data.get("tag_name") or "").strip()
    latest_ver = normalize_version(tag_name)
    if not latest_ver:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=normalize_version(current_version),
            message="Release 缺少有效的版本号标签",
        )

    assets = data.get("assets") or []
    inst_url, inst_name, inst_size = _select_windows_asset(assets)
    patch_url, patch_name, patch_size = _select_patch_asset(assets)
    release = ReleaseInfo(
        version=latest_ver,
        tag_name=tag_name,
        name=str(data.get("name") or tag_name),
        body=str(data.get("body") or "").strip(),
        html_url=str(data.get("html_url") or f"https://github.com/{clean_repo}/releases"),
        published_at=str(data.get("published_at") or ""),
        installer_url=inst_url,
        installer_name=inst_name,
        installer_size=inst_size,
        patch_url=patch_url,
        patch_name=patch_name,
        patch_size=patch_size,
    )
    newer = is_newer_version(latest_ver, current_version)
    msg = (
        f"发现新版本 v{latest_ver}（当前 v{normalize_version(current_version)}）"
        if newer
        else f"当前已是最新版本（v{normalize_version(current_version)}）"
    )
    return UpdateCheckResult(
        ok=True,
        has_update=newer,
        current_version=normalize_version(current_version),
        release=release,
        message=msg,
    )


CONTENT_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)


def _parse_total_from_headers(resp: httpx.Response, start_offset: int, is_partial: bool) -> int:
    cr = resp.headers.get("Content-Range") or ""
    m = CONTENT_RANGE_RE.search(cr)
    if m and m.group(3).isdigit():
        return int(m.group(3))
    cl = int(resp.headers.get("Content-Length") or 0)
    if cl > 0:
        return (start_offset + cl) if is_partial else cl
    return 0


def download_release_asset(
    url: str,
    filename: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 30.0,
    expected_size: int = 0,
    on_status: Optional[Callable[[str], None]] = None,
    max_retries: int = 8,
    retry_delay: float = 1.5,
) -> Path:
    """Download a release installer with automatic HTTP Range resume & retries on mid-stream drops."""
    safe_name = Path(filename or "EVE-Sentinel-Setup.exe").name
    out_dir = Path(tempfile.gettempdir()) / "EVE-Sentinel-Update"
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / safe_name
    part = out_dir / f"{safe_name}.part"

    # Drop corrupt oversized leftover .part if expected_size is known
    if part.exists() and expected_size > 0 and part.stat().st_size > expected_size:
        try:
            part.unlink()
        except OSError:
            pass

    known_total = max(0, int(expected_size))
    use_proxy = True
    last_error: Optional[Exception] = None

    for attempt in range(max(1, int(max_retries)) + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("用户取消下载")

        offset = part.stat().st_size if part.exists() else 0
        if known_total > 0 and offset == known_total:
            break

        headers = {"User-Agent": "EVE-Sentinel-Updater/1.0"}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"

        client, actually_proxied = _build_http_client(timeout=timeout, use_proxy=use_proxy)
        try:
            with client:
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code == 416:
                        # Either already complete or stale partial file -> restart cleanly
                        if known_total > 0 and offset >= known_total:
                            break
                        if part.exists():
                            part.unlink(missing_ok=True)
                        continue
                    resp.raise_for_status()

                    is_partial = resp.status_code == 206 and offset > 0
                    resp_total = _parse_total_from_headers(resp, offset, is_partial)
                    if resp_total > 0:
                        known_total = resp_total

                    mode = "ab" if is_partial else "wb"
                    downloaded = offset if is_partial else 0
                    if on_progress and downloaded > 0:
                        on_progress(downloaded, known_total)

                    with part.open(mode) as f:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            if cancel_event is not None and cancel_event.is_set():
                                raise RuntimeError("用户取消下载")
                            if not chunk:
                                continue
                            f.write(chunk)
                            downloaded += len(chunk)
                            if on_progress:
                                on_progress(downloaded, known_total)

            final_size = part.stat().st_size if part.exists() else 0
            if final_size <= 0:
                raise httpx.RemoteProtocolError("下载的安装包为空文件")
            if known_total > 0 and final_size < known_total:
                raise httpx.RemoteProtocolError(
                    f"连接提前结束（已收 {final_size} / {known_total} 字节）"
                )
            break
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("用户取消下载") from exc
            last_error = exc
            # On proxy/connect error, flip to direct connection for next retry
            if isinstance(exc, (httpx.ProxyError, httpx.ConnectError)) and actually_proxied:
                use_proxy = False
            if attempt >= max_retries:
                raise RuntimeError(f"断点续传重试 {max_retries} 次后仍失败：{exc}") from exc
            kept = part.stat().st_size if part.exists() else 0
            if on_status:
                kept_mb = kept / (1024 * 1024)
                on_status(
                    f"网络中断，已保留 {kept_mb:.1f} MB，正在第 {attempt + 1}/{max_retries} 次断点续传..."
                )
            if retry_delay > 0:
                wait_end = time.monotonic() + retry_delay
                while time.monotonic() < wait_end:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("用户取消下载") from exc
                    time.sleep(min(0.1, max(0.0, wait_end - time.monotonic())))
    else:
        if last_error is not None:
            raise last_error

    if dest.exists():
        try:
            dest.unlink()
        except OSError:
            pass
    part.replace(dest)
    return dest


def launch_installer_and_upgrade(installer_path: Path, silent: bool = True) -> None:
    """Launch downloaded Inno Setup installer to upgrade in place and restart EVE-Sentinel."""
    if not installer_path.exists():
        raise FileNotFoundError(f"找不到安装包：{installer_path}")

    if installer_path.suffix.lower() == ".exe":
        args = [str(installer_path), "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"]
        if silent:
            args.insert(1, "/SILENT")
        creationflags = 0
        if os.name == "nt":
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        subprocess.Popen(args, creationflags=creationflags, close_fds=True)
    else:
        # Non-exe archive (e.g. .zip): open folder so user can extract manually
        if os.name == "nt":
            os.startfile(str(installer_path.parent))  # type: ignore[attr-defined]



@dataclass(frozen=True)
class AnnouncementFeed:
    """Aggregated GitHub Releases changelog feed + optional pinned `ANNOUNCEMENTS.md`."""

    ok: bool
    repo: str
    releases: list[ReleaseInfo]
    pinned_markdown: str = ""
    fetched_at: str = ""
    from_cache: bool = False
    message: str = ""
    fingerprint: str = ""


def _parse_release_item(data: dict, clean_repo: str) -> Optional[ReleaseInfo]:
    if not isinstance(data, dict) or data.get("draft"):
        return None
    tag_name = str(data.get("tag_name") or "").strip()
    ver = normalize_version(tag_name)
    if not ver:
        return None
    assets = data.get("assets") or []
    inst_url, inst_name, inst_size = _select_windows_asset(assets)
    patch_url, patch_name, patch_size = _select_patch_asset(assets)
    return ReleaseInfo(
        version=ver,
        tag_name=tag_name,
        name=str(data.get("name") or tag_name).strip(),
        body=str(data.get("body") or "").strip(),
        html_url=str(data.get("html_url") or f"https://github.com/{clean_repo}/releases"),
        published_at=str(data.get("published_at") or ""),
        installer_url=inst_url,
        installer_name=inst_name,
        installer_size=inst_size,
        patch_url=patch_url,
        patch_name=patch_name,
        patch_size=patch_size,
    )


def _compute_feed_fingerprint(releases: list[ReleaseInfo], pinned_markdown: str) -> str:
    top_tag = releases[0].tag_name if releases else ""
    h = hashlib.sha1(f"{top_tag}|{pinned_markdown.strip()}".encode("utf-8")).hexdigest()[:12]
    return f"{top_tag}:{h}" if top_tag else f"notice:{h}"


def _read_local_fallback_announcements() -> str:
    for cand in (
        get_app_patch_dir() / "ANNOUNCEMENTS.md",
        get_bundle_dir() / "ANNOUNCEMENTS.md",
    ):
        if cand.exists():
            try:
                return cand.read_text(encoding="utf-8").strip()
            except OSError:
                continue
    return ""


def load_cached_announcement_feed(
    repo: str, cache_path: Optional[Path] = None
) -> Optional[AnnouncementFeed]:
    cpath = cache_path or (get_user_data_dir() / "announcements_cache.json")
    if not cpath.exists():
        return None
    try:
        raw = json.loads(cpath.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        rels = [
            ReleaseInfo(**item)
            for item in (raw.get("releases") or [])
            if isinstance(item, dict) and "version" in item
        ]
        pinned = str(raw.get("pinned_markdown") or "")
        fetched_at = str(raw.get("fetched_at") or "")
        fp = str(raw.get("fingerprint") or _compute_feed_fingerprint(rels, pinned))
        return AnnouncementFeed(
            ok=True,
            repo=str(raw.get("repo") or repo),
            releases=rels,
            pinned_markdown=pinned,
            fetched_at=fetched_at,
            from_cache=True,
            message=f"已加载本地缓存（上次同步：{fetched_at or '未知'}）",
            fingerprint=fp,
        )
    except Exception:
        return None


def save_cached_announcement_feed(
    feed: AnnouncementFeed, cache_path: Optional[Path] = None
) -> None:
    cpath = cache_path or (get_user_data_dir() / "announcements_cache.json")
    try:
        cpath.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "repo": feed.repo,
            "fetched_at": feed.fetched_at,
            "pinned_markdown": feed.pinned_markdown,
            "fingerprint": feed.fingerprint,
            "releases": [asdict(r) for r in feed.releases],
        }
        cpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _http_get_text_with_fallback(url: str, timeout: float = 8.0) -> Optional[str]:
    headers = {"User-Agent": "EVE-Sentinel-Updater/1.0"}
    client, using_proxy = _build_http_client(timeout=timeout, use_proxy=True)
    try:
        try:
            with client:
                resp = client.get(url, headers=headers)
        except (httpx.ProxyError, httpx.ConnectError):
            if not using_proxy:
                return None
            direct_client, _ = _build_http_client(timeout=timeout, use_proxy=False)
            with direct_client:
                resp = direct_client.get(url, headers=headers)
        if resp.status_code == 200:
            return resp.text.strip()
    except Exception:
        return None
    return None


def fetch_announcement_feed(
    repo: str,
    limit: int = 15,
    timeout: float = 10.0,
    cache_path: Optional[Path] = None,
) -> AnnouncementFeed:
    """Fetch GitHub Releases history + optional `ANNOUNCEMENTS.md`, with offline cache fallback."""
    clean_repo = (repo or "").strip().strip("/")
    if "/" not in clean_repo:
        return AnnouncementFeed(
            ok=False,
            repo=clean_repo,
            releases=[],
            pinned_markdown=_read_local_fallback_announcements(),
            message="仓库格式无效（应为 owner/repo）",
        )

    api_url = f"https://api.github.com/repos/{clean_repo}/releases?per_page={max(1, min(30, int(limit)))}"
    try:
        resp = _http_get_json_with_fallback(api_url, timeout=timeout)
        if resp.status_code != 200:
            raise RuntimeError(f"GitHub API 返回 HTTP {resp.status_code}")
        items = resp.json()
        if not isinstance(items, list):
            raise RuntimeError("GitHub Releases 响应格式异常")
        releases = [
            rel for raw in items if (rel := _parse_release_item(raw, clean_repo)) is not None
        ]
    except Exception as exc:
        cached = load_cached_announcement_feed(clean_repo, cache_path=cache_path)
        if cached is not None:
            return AnnouncementFeed(
                ok=False,
                repo=cached.repo,
                releases=cached.releases,
                pinned_markdown=cached.pinned_markdown or _read_local_fallback_announcements(),
                fetched_at=cached.fetched_at,
                from_cache=True,
                message=f"拉取 GitHub 失败（{exc}），已显示本地缓存",
                fingerprint=cached.fingerprint,
            )
        local_md = _read_local_fallback_announcements()
        return AnnouncementFeed(
            ok=False,
            repo=clean_repo,
            releases=[],
            pinned_markdown=local_md,
            message=f"拉取 GitHub 公告失败：{exc}",
            fingerprint=_compute_feed_fingerprint([], local_md) if local_md else "",
        )

    # Optional pinned bulletin from repository `ANNOUNCEMENTS.md` (main branch)
    raw_url = f"https://raw.githubusercontent.com/{clean_repo}/main/ANNOUNCEMENTS.md"
    pinned_md = _http_get_text_with_fallback(raw_url, timeout=min(timeout, 6.0))
    if not pinned_md:
        pinned_md = _read_local_fallback_announcements()

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fp = _compute_feed_fingerprint(releases, pinned_md)
    feed = AnnouncementFeed(
        ok=True,
        repo=clean_repo,
        releases=releases,
        pinned_markdown=pinned_md,
        fetched_at=now_str,
        from_cache=False,
        message=f"已从 GitHub 同步 {len(releases)} 个发布版本（{now_str}）",
        fingerprint=fp,
    )
    save_cached_announcement_feed(feed, cache_path=cache_path)
    return feed



@dataclass(frozen=True)
class PatchApplyResult:
    ok: bool
    version: str = ""
    needs_full_installer: bool = False
    message: str = ""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_patch_archive(
    project_root: Path, output_zip: Path, version: str, runtime_compat: str
) -> Path:
    """Build a ~200 KB incremental hot-patch archive containing Python app code, built-in Mods & notices."""
    root = Path(project_root)
    files: list[Path] = [
        p for p in sorted((root / "eve_sentinel").rglob("*.py")) if "__pycache__" not in p.parts
    ]
    for mod_dir_name in ("combat_guard", "bounty_tracker"):
        mod_root = root / "mods" / mod_dir_name
        if mod_root.is_dir():
            for mod_sub in sorted(mod_root.rglob("*")):
                if mod_sub.is_file() and "__pycache__" not in mod_sub.parts:
                    files.append(mod_sub)
    for extra in (root / "mods" / "keyword_watch.py", root / "ANNOUNCEMENTS.md"):
        if extra.is_file():
            files.append(extra)

    manifest_files: dict[str, str] = {}
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for src in files:
            rel = src.relative_to(root).as_posix()
            manifest_files[rel] = _sha256_file(src)
            zf.write(src, rel)
        meta = {
            "version": normalize_version(version),
            "runtime_compat": runtime_compat,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "files": manifest_files,
        }
        zf.writestr("patch_meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return output_zip


def apply_patch_archive(
    zip_path: Path,
    expected_runtime_compat: str,
    patch_dir: Optional[Path] = None,
) -> PatchApplyResult:
    """Verify SHA-256 & runtime compatibility, then atomically swap incremental patch into `app_patch`."""
    zp = Path(zip_path)
    if not zp.exists() or not zipfile.is_zipfile(zp):
        return PatchApplyResult(ok=False, message="补丁包文件无效或已损坏")

    target_dir = Path(patch_dir) if patch_dir is not None else get_app_patch_dir()
    staging = target_dir.with_name(target_dir.name + ".staging")
    old_dir = target_dir.with_name(target_dir.name + ".old")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(old_dir, ignore_errors=True)

    try:
        with zipfile.ZipFile(zp, "r") as zf:
            if "patch_meta.json" not in zf.namelist():
                return PatchApplyResult(ok=False, message="压缩包缺少 patch_meta.json（非增量补丁包）")
            meta = json.loads(zf.read("patch_meta.json").decode("utf-8"))
            ver = str(meta.get("version") or "").strip()
            compat = str(meta.get("runtime_compat") or "").strip()
            expected_files = meta.get("files") or {}
            if not ver or not isinstance(expected_files, dict) or not expected_files:
                return PatchApplyResult(ok=False, version=ver, message="patch_meta.json 清单无效")
            if expected_runtime_compat and compat != expected_runtime_compat:
                return PatchApplyResult(
                    ok=False,
                    version=ver,
                    needs_full_installer=True,
                    message=f"v{ver} 更新了底层运行库（{compat} ≠ {expected_runtime_compat}），需下载全量安装包",
                )

            staging.mkdir(parents=True, exist_ok=True)
            resolved_staging = staging.resolve()
            for info in zf.infolist():
                if info.filename.startswith("__MACOSX/"):
                    continue
                dest = (staging / info.filename).resolve()
                if not str(dest).startswith(str(resolved_staging)):
                    raise RuntimeError(f"检测到非法路径：{info.filename}")
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, dest.open("wb") as dst:
                        shutil.copyfileobj(src, dst)

        for rel, want_sha in expected_files.items():
            f = staging / rel
            if not f.is_file() or _sha256_file(f) != str(want_sha):
                raise RuntimeError(f"文件 SHA-256 校验失败：{rel}")

        target_dir.parent.mkdir(parents=True, exist_ok=True)
        if target_dir.exists():
            target_dir.replace(old_dir)
        staging.replace(target_dir)
        shutil.rmtree(old_dir, ignore_errors=True)
        return PatchApplyResult(ok=True, version=ver, message=f"增量补丁 v{ver} 校验并部署完成")
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        if not target_dir.exists() and old_dir.exists():
            try:
                old_dir.replace(target_dir)
            except OSError:
                pass
        return PatchApplyResult(ok=False, message=f"应用增量补丁失败：{exc}")


def relaunch_current_app() -> None:
    """Spawn a delayed new instance (`--relaunch-delay`) so the app cleanly restarts after exit."""
    creationflags = 0
    if os.name == "nt":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--relaunch-delay"]
    else:
        cmd = [sys.executable, str(get_bundle_dir() / "run.py"), "--relaunch-delay"]
    subprocess.Popen(cmd, creationflags=creationflags, close_fds=True)
