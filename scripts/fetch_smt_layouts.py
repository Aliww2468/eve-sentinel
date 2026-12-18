"""Download and compile Slazanger/SMT 2D schematic region SVG layouts into data/region_layouts.json."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import urllib.request
import xml.etree.ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from eve_sentinel.core.starmap import StarMap  # noqa: E402

GITHUB_API_URL = "https://api.github.com/repos/Slazanger/SMT/contents/EVEData/data/SourceMaps/raw"
OUTPUT_PATH = PROJECT_ROOT / "data" / "region_layouts.json"
HEADERS = {"User-Agent": "EVE-Sentinel/0.1 (SMT layout compiler)"}


def _fetch_text(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _parse_svg_layout(filename: str, svg_text: str, starmap: StarMap) -> dict | None:
    root = ET.fromstring(svg_text)
    width = float(root.attrib.get("width", "1050") or "1050")
    height = float(root.attrib.get("height", "800") or "800")

    raw_nodes: list[tuple[int, float, float, str]] = []
    seen_ids: set[int] = set()
    for el in root.iter():
        if not el.tag.endswith("rect"):
            continue
        if el.attrib.get("Type") != "system":
            continue
        sid_raw = el.attrib.get("ID")
        if not sid_raw:
            continue
        try:
            sid = int(sid_raw)
            x = round(float(el.attrib.get("x", "0")), 2)
            y = round(float(el.attrib.get("y", "0")), 2)
        except ValueError:
            continue
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        raw_nodes.append((sid, x, y, el.attrib.get("Region", "").strip()))

    if not raw_nodes:
        return None

    # Determine canonical region_id from starmap majority vote
    region_votes: Counter[int] = Counter()
    for sid, _, _, _ in raw_nodes:
        s = starmap.get(sid)
        if s and s.region_id:
            region_votes[s.region_id] += 1
    if not region_votes:
        return None
    region_id = region_votes.most_common(1)[0][0]
    region_name = ""
    for sid, _, _, reg_attr in raw_nodes:
        s = starmap.get(sid)
        if s and s.region_id == region_id:
            region_name = s.region or reg_attr
            break
    if not region_name:
        region_name = filename.replace("_layout.svg", "").replace("_", " ")

    nodes = []
    for sid, x, y, _ in raw_nodes:
        s = starmap.get(sid)
        is_ext = (s is None) or (s.region_id != region_id)
        nodes.append({"id": sid, "x": x, "y": y, "ext": is_ext})

    return {
        "region_id": region_id,
        "region": region_name,
        "width": round(width, 2),
        "height": round(height, 2),
        "nodes": nodes,
    }


def build_region_layouts(output_path: Path = OUTPUT_PATH) -> Path:
    starmap = StarMap.load()
    listing = json.loads(_fetch_text(GITHUB_API_URL))
    svg_entries = [
        (item["name"], item["download_url"])
        for item in listing
        if isinstance(item, dict) and str(item.get("name", "")).endswith("_layout.svg")
    ]
    print(f"[smt-layout] Fetching {len(svg_entries)} region SVG layouts from Slazanger/SMT ...")

    regions: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(_fetch_text, url): name for name, url in svg_entries}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                svg_text = fut.result()
                parsed = _parse_svg_layout(name, svg_text, starmap)
                if parsed:
                    regions[str(parsed["region_id"])] = parsed
            except Exception as exc:
                print(f"[smt-layout] Skipped {name}: {exc}")

    payload = {
        "source": "Slazanger/SMT SourceMaps/raw (DOTLAN-style 2D schematic)",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "region_count": len(regions),
        "regions": dict(sorted(regions.items(), key=lambda kv: kv[1]["region"].lower())),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    size_kb = output_path.stat().st_size / 1024
    print(f"[smt-layout] Wrote {len(regions)} region layouts to {output_path} ({size_kb:.1f} KB)")
    return output_path


if __name__ == "__main__":
    build_region_layouts()
