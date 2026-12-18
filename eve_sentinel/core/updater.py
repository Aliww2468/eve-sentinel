"""GitHub Releases auto-update checker, asset downloader, and installer launcher."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from typing import Callable, Optional

import httpx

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

    inst_url, inst_name, inst_size = _select_windows_asset(data.get("assets") or [])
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


def download_release_asset(
    url: str,
    filename: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 30.0,
) -> Path:
    """Download a release installer into `%TEMP%\\EVE-Sentinel-Update` with progress & cancel support."""
    safe_name = Path(filename or "EVE-Sentinel-Setup.exe").name
    out_dir = Path(tempfile.gettempdir()) / "EVE-Sentinel-Update"
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / safe_name
    part = out_dir / f"{safe_name}.part"

    def _stream_with_client(client: httpx.Client) -> None:
        headers = {"User-Agent": "EVE-Sentinel-Updater/1.0"}
        with client.stream("GET", url, headers=headers) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            with part.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("用户取消下载")
                    if not chunk:
                        continue
                    f.write(chunk)
                    downloaded += len(chunk)
                    if on_progress:
                        on_progress(downloaded, total)
            if downloaded <= 0:
                raise RuntimeError("下载的安装包为空文件")

    client, using_proxy = _build_http_client(timeout=timeout, use_proxy=True)
    try:
        try:
            with client:
                _stream_with_client(client)
        except (httpx.ProxyError, httpx.ConnectError):
            if not using_proxy:
                raise
            direct_client, _ = _build_http_client(timeout=timeout, use_proxy=False)
            with direct_client:
                _stream_with_client(direct_client)
        if dest.exists():
            try:
                dest.unlink()
            except OSError:
                pass
        part.replace(dest)
        return dest
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise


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
