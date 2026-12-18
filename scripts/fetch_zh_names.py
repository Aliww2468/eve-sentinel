"""Fetch official CCP EVE Online Simplified Chinese (zh) region & solar system names.

Uses HTTP Range requests against CCP's official JSONL SDE zip to download ONLY
`mapRegions.jsonl` and `mapSolarSystems.jsonl` (~1-2 MB instead of the full 100 MB archive),
then merges `name_zh` and `region_zh` into `data/starmap.json` and `data/region_layouts.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
import struct
import urllib.request
import zlib

SDE_URL = "https://developers.eveonline.com/static-data/eve-online-static-data-latest-jsonl.zip"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
STARMAP_PATH = PROJECT_ROOT / "data" / "starmap.json"
LAYOUTS_PATH = PROJECT_ROOT / "data" / "region_layouts.json"


def _http_range(url: str, start: int, end: int) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "EVE-Sentinel/0.1 (SDE zh updater)",
            "Range": f"bytes={start}-{end}",
        },
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        return resp.read()


def _fetch_zip_entries_via_range(url: str, target_names: set[str]) -> dict[str, bytes]:
    req = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": "EVE-Sentinel/0.1 (SDE zh updater)"}
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        total_size = int(resp.headers["Content-Length"])

    # Read tail to locate End of Central Directory (EOCD)
    tail_len = min(total_size, 65536)
    tail = _http_range(url, total_size - tail_len, total_size - 1)
    eocd_pos = tail.rfind(b"PK\x05\x06")
    if eocd_pos < 0:
        raise RuntimeError("Could not locate ZIP EOCD record")
    _, _, _, _, _, cd_size, cd_offset, _ = struct.unpack_from("<4sHHHHIIH", tail, eocd_pos)
    print(f"[zh-sde] Zip size={total_size:,} bytes, central dir={cd_size:,} bytes @ {cd_offset:,}")

    cd_data = _http_range(url, cd_offset, cd_offset + cd_size - 1)
    pos = 0
    found: dict[str, tuple[int, int, int]] = {}  # name -> (comp_method, comp_size, local_header_offset)
    while pos + 46 <= len(cd_data):
        if cd_data[pos : pos + 4] != b"PK\x01\x02":
            break
        (
            _,
            _,
            _,
            _,
            comp_method,
            _,
            _,
            _,
            comp_size,
            _uncomp_size,
            name_len,
            extra_len,
            comment_len,
            _,
            _,
            _,
            local_offset,
        ) = struct.unpack_from("<4sHHHHHHIIIHHHHHII", cd_data, pos)
        name = cd_data[pos + 46 : pos + 46 + name_len].decode("utf-8", errors="replace")
        base = name.rsplit("/", 1)[-1]
        if base in target_names:
            found[base] = (comp_method, comp_size, local_offset)
        pos += 46 + name_len + extra_len + comment_len

    results: dict[str, bytes] = {}
    for base, (comp_method, comp_size, local_offset) in found.items():
        print(f"[zh-sde] Fetching {base} ({comp_size:,} compressed bytes) ...")
        # Fetch local header + compressed payload (+ 512 bytes slack for variable local header)
        chunk = _http_range(url, local_offset, local_offset + 30 + 512 + comp_size)
        if chunk[:4] != b"PK\x03\x04":
            raise RuntimeError(f"Bad local header for {base}")
        _, _, _, _, _, _, _, _, _, fname_len, fextra_len = struct.unpack_from("<4sHHHHHIIIHH", chunk, 0)
        data_start = 30 + fname_len + fextra_len
        payload = chunk[data_start : data_start + comp_size]
        if comp_method == 0:
            results[base] = payload
        elif comp_method == 8:
            results[base] = zlib.decompress(payload, -zlib.MAX_WBITS)
        else:
            raise RuntimeError(f"Unsupported ZIP compression method {comp_method} for {base}")
    return results


def _extract_zh_name(obj: dict) -> str:
    name = obj.get("name")
    if isinstance(name, dict):
        return str(name.get("zh") or "").strip()
    return ""


def update_local_data() -> None:
    blobs = _fetch_zip_entries_via_range(SDE_URL, {"mapRegions.jsonl", "mapSolarSystems.jsonl"})
    if "mapRegions.jsonl" not in blobs or "mapSolarSystems.jsonl" not in blobs:
        raise RuntimeError(f"Missing expected files in SDE zip, got: {list(blobs.keys())}")

    region_zh: dict[int, str] = {}
    for line in blobs["mapRegions.jsonl"].decode("utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        rid = int(obj.get("_key") or obj.get("regionID") or 0)
        zh = _extract_zh_name(obj)
        if rid and zh:
            region_zh[rid] = zh

    system_zh: dict[int, str] = {}
    for line in blobs["mapSolarSystems.jsonl"].decode("utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        sid = int(obj.get("_key") or obj.get("solarSystemID") or 0)
        zh = _extract_zh_name(obj)
        if sid and zh:
            system_zh[sid] = zh

    print(f"[zh-sde] Parsed {len(region_zh)} Chinese regions, {len(system_zh)} Chinese solar systems.")

    # Merge into data/starmap.json
    starmap_raw = json.loads(STARMAP_PATH.read_text(encoding="utf-8"))
    systems_dict = starmap_raw.get("systems") or {}
    updated_sys = 0
    diff_sys = 0
    updated_reg = 0
    for sid_str, info in systems_dict.items():
        sid = int(sid_str)
        rid = int(info.get("region_id", 0))
        if sid in system_zh:
            info["name_zh"] = system_zh[sid]
            updated_sys += 1
            if system_zh[sid].lower() != str(info.get("name", "")).lower():
                diff_sys += 1
        if rid in region_zh:
            info["region_zh"] = region_zh[rid]
            updated_reg += 1

    starmap_raw["regions_zh"] = {str(k): v for k, v in sorted(region_zh.items())}
    STARMAP_PATH.write_text(json.dumps(starmap_raw, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"[zh-sde] Updated {STARMAP_PATH.name}: {updated_sys} systems have name_zh "
        f"({diff_sys} distinct Chinese names), {updated_reg} systems have region_zh."
    )

    # Also annotate data/region_layouts.json with region_zh
    if LAYOUTS_PATH.exists():
        lraw = json.loads(LAYOUTS_PATH.read_text(encoding="utf-8"))
        lregs = lraw.get("regions") or {}
        l_upd = 0
        for rid_str, rinfo in lregs.items():
            rid = int(rid_str)
            if rid in region_zh:
                rinfo["region_zh"] = region_zh[rid]
                l_upd += 1
        LAYOUTS_PATH.write_text(json.dumps(lraw, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"[zh-sde] Updated {LAYOUTS_PATH.name}: {l_upd}/{len(lregs)} layouts have region_zh.")


if __name__ == "__main__":
    update_local_data()
