"""Download and build compact EVE Tranquility starmap JSON from Fuzzwork SDE CSVs."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = PROJECT_ROOT / "data" / "starmap.json"

FUZZWORK_CSV_BASE = "https://www.fuzzwork.co.uk/dump/latest/csv"
FILES = {
    "systems": f"{FUZZWORK_CSV_BASE}/mapSolarSystems.csv",
    "jumps": f"{FUZZWORK_CSV_BASE}/mapSolarSystemJumps.csv",
    "regions": f"{FUZZWORK_CSV_BASE}/mapRegions.csv",
    "translations": f"{FUZZWORK_CSV_BASE}/trnTranslations.csv",
}

# Common trade hubs & major systems Chinese aliases as baseline fallback
BUILTIN_ZH_ALIASES: dict[str, str] = {
    "Jita": "吉他",
    "Amarr": "艾玛",
    "Dodixie": "多迪谢",
    "Rens": "伦斯",
    "Hek": "赫克",
    "Perimeter": "周边",
    "New Caldari": "新加达里",
    "Sobaseki": "索巴色基",
    "Uedama": "植玉",
    "Sivala": "西瓦拉",
    "Ahbazon": "阿巴宗",
    "Tama": "塔玛",
    "Rancer": "兰瑟",
    "Old Man Star": "老人星",
    "Stacmon": "斯塔克蒙",
    "Niarja": "尼亚亚",
}


def download_csv_rows(client: httpx.Client, url: str) -> list[dict[str, str]]:
    print(f"[starmap] Downloading {url} ...")
    resp = client.get(url)
    resp.raise_for_status()
    reader = csv.DictReader(io.StringIO(resp.text.lstrip("\ufeff")))
    return list(reader)


def _pick(row: dict[str, str], *keys: str, default: str = "") -> str:
    for k in keys:
        if k in row and row[k] is not None:
            return row[k].strip()
    # Case-insensitive fallback
    lower_map = {k.lower(): v for k, v in row.items()}
    for k in keys:
        v = lower_map.get(k.lower())
        if v is not None:
            return v.strip()
    return default


def try_fetch_zh_names(client: httpx.Client, system_ids: set[int]) -> dict[int, str]:
    """Stream trnTranslations.csv to extract Simplified Chinese solar system names."""
    zh_map: dict[int, str] = {}
    url = FILES["translations"]
    try:
        print(f"[starmap] Streaming Chinese system names from {url} ...")
        with client.stream("GET", url, timeout=90) as resp:
            resp.raise_for_status()
            lines_iter = resp.iter_lines()
            header_line = next(lines_iter, "")
            if not header_line:
                return zh_map
            headers = next(csv.reader([header_line]))
            h_idx = {h.strip().lower(): i for i, h in enumerate(headers)}
            tc_i = h_idx.get("tcid")
            key_i = h_idx.get("keyid")
            lang_i = h_idx.get("languageid")
            text_i = h_idx.get("text")
            if None in (tc_i, key_i, lang_i, text_i):
                print(f"[starmap] Unexpected trnTranslations headers: {headers}")
                return zh_map

            for line in lines_iter:
                # Fast substring prefilter before CSV parsing
                if ",zh," not in line.lower() and ',"zh",' not in line.lower():
                    continue
                try:
                    cols = next(csv.reader([line]))
                    if len(cols) <= max(tc_i, key_i, lang_i, text_i):
                        continue
                    if cols[tc_i].strip() != "5":
                        continue
                    if cols[lang_i].strip().lower() not in ("zh", "zh-cn"):
                        continue
                    sid = int(cols[key_i].strip())
                    if sid in system_ids:
                        val = cols[text_i].strip()
                        if val:
                            zh_map[sid] = val
                except Exception:
                    continue
        print(f"[starmap] Loaded {len(zh_map)} Chinese solar system translations.")
    except Exception as exc:
        print(f"[starmap] Optional Chinese translations skipped: {exc}")
    return zh_map


def build_starmap(include_zh_download: bool = False, output_path: Path = OUTPUT_PATH) -> Path:
    headers = {"User-Agent": "EVE-Sentinel/0.1 (starmap builder)"}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=60) as client:
        regions_rows = download_csv_rows(client, FILES["regions"])
        region_names: dict[int, str] = {}
        for row in regions_rows:
            try:
                rid = int(_pick(row, "regionID", "region_id"))
                rname = _pick(row, "regionName", "region_name", "name")
                region_names[rid] = rname
            except ValueError:
                continue

        systems_rows = download_csv_rows(client, FILES["systems"])
        systems: dict[int, dict] = {}
        for row in systems_rows:
            try:
                sid = int(_pick(row, "solarSystemID", "solar_system_id"))
                rid = int(_pick(row, "regionID", "region_id", default="0"))
                sec = round(float(_pick(row, "security", "securityStatus", default="0")), 3)
                # Store scaled 2D map coordinates in light-years (x, -z matches EVE top-down view)
                scale = 1e15
                pos_x = round(float(_pick(row, "x", default="0")) / scale, 3)
                pos_z = round(float(_pick(row, "z", default="0")) / scale, 3)
                name = _pick(row, "solarSystemName", "solar_system_name", "name")
                if not name:
                    continue
            except ValueError:
                continue
            systems[sid] = {
                "name": name,
                "name_zh": BUILTIN_ZH_ALIASES.get(name, ""),
                "region_id": rid,
                "region": region_names.get(rid, ""),
                "security": sec,
                "x": pos_x,
                "z": pos_z,
                "neighbors": [],
            }

        if include_zh_download:
            zh_names = try_fetch_zh_names(client, set(systems.keys()))
            for sid, name_zh in zh_names.items():
                if sid in systems and name_zh and name_zh != systems[sid]["name"]:
                    systems[sid]["name_zh"] = name_zh

        jumps_rows = download_csv_rows(client, FILES["jumps"])
        edge_count = 0
        for row in jumps_rows:
            try:
                a = int(_pick(row, "fromSolarSystemID", "from_solar_system_id"))
                b = int(_pick(row, "toSolarSystemID", "to_solar_system_id"))
            except ValueError:
                continue
            if a in systems and b in systems:
                if b not in systems[a]["neighbors"]:
                    systems[a]["neighbors"].append(b)
                    edge_count += 1
                if a not in systems[b]["neighbors"]:
                    systems[b]["neighbors"].append(a)

    payload = {
        "source": "Fuzzwork EVE SDE CSV",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "system_count": len(systems),
        "directed_jump_count": edge_count,
        "systems": {str(sid): data for sid, data in systems.items()},
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    size_kb = output_path.stat().st_size / 1024
    print(
        f"[starmap] Wrote {len(systems)} systems ({edge_count} stargate links) "
        f"to {output_path} ({size_kb:.1f} KB)"
    )
    return output_path


if __name__ == "__main__":
    with_zh = "--with-zh" in sys.argv
    build_starmap(include_zh_download=with_zh)
