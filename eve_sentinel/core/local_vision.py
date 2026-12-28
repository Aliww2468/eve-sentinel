"""Desktop Local channel visual analyzer (standing color + neutral row + header count OCR)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
import re
import threading
import time
from typing import Callable, Iterator, Optional

import cv2
import mss
import numpy as np

# Keep OpenCV strictly single-threaded so small UI crops never wake up a 16-thread TBB/OpenMP pool.
try:
    cv2.setNumThreads(1)
except Exception:
    pass

from ..models import LocalVisionSnapshot, LocalWatchZone, RectRegion
from .window_capture import (
    WindowCaptureSession,
    find_window_by_title,
    window_matches_pattern,
)

COUNT_PAREN_RE = re.compile(r"[\(（]\s*(\d{1,4})\s*[\)）]")
COUNT_ANY_RE = re.compile(r"\b(\d{1,4})\b")


@dataclass
class DetectedRow:
    y1: int
    y2: int
    category: str  # "red", "orange", "neutral", "friendly"
    red_px: int = 0
    orange_px: int = 0
    friendly_px: int = 0
    text_px: int = 0
    confidence: float = 1.0


@dataclass
class MemberListAnalysis:
    red_rows: int = 0
    orange_rows: int = 0
    neutral_rows: int = 0
    friendly_rows: int = 0
    filtered_low_conf_rows: int = 0
    rows: list[DetectedRow] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return self.red_rows + self.orange_rows + self.neutral_rows + self.friendly_rows

    @property
    def threat_confidence(self) -> int:
        threats = [r.confidence for r in self.rows if r.category in ("red", "orange", "neutral")]
        return int(round(max(threats) * 100)) if threats else 0

    @property
    def avg_confidence(self) -> int:
        if not self.rows:
            return 0
        return int(round((sum(r.confidence for r in self.rows) / len(self.rows)) * 100))


def _filter_compact_badges(mask: np.ndarray, max_dim: int = 22) -> np.ndarray:
    """Keep only compact standing-badge blobs; reject diffuse nebula/glow patches."""
    if mask.size == 0 or not np.any(mask):
        return mask
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num_labels <= 1:
        return np.zeros_like(mask)
    keep = np.zeros(num_labels, dtype=np.uint8)
    for lbl in range(1, num_labels):
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if 8 <= area <= 420 and 3 <= bw <= max_dim and 3 <= bh <= max_dim:
            if area / float(bw * bh) >= 0.35:
                keep[lbl] = 255
    return keep[labels]


def _brightness_percentiles(v: np.ndarray, *quantiles: float) -> tuple[float, ...]:
    """Linear percentiles of 8-bit values without partitioning an image-sized copy."""
    cdf = cv2.calcHist([v], [0], None, [256], [0, 256]).cumsum(dtype=np.int64)
    values = []
    for q in quantiles:
        rank = (v.size - 1) * q
        lower = int(rank)
        lo = int(cdf.searchsorted(lower, side="right"))
        frac = rank - lower
        if not frac:
            values.append(float(lo))
        else:
            hi = int(cdf.searchsorted(lower + 1, side="right"))
            values.append(lo + (hi - lo) * frac)
    return tuple(values)


def _badge_width(w: int) -> int:
    return w if w <= 40 else max(28, min(42, int(w * 0.34)))


def analyze_member_list_image(
    bgr: np.ndarray,
    min_standing_pixels: int = 10,
    neutral_min_text_pixels: int = 18,
    expected_row_height: int = 18,
    exclude_top_rows: int = 0,
    min_confidence: int = 65,
) -> MemberListAnalysis:
    """Analyze a cropped EVE Local member list screenshot (BGR ndarray).

    Classifies each detected member row into:
    - red: hostile standing (-10 / -5)
    - orange: suspect / low standing / criminal
    - friendly: corp (green), alliance/blue (blue), fleet (purple)
    - neutral: visible pilot name text without friendly/hostile standing badge
    """
    if bgr is None or bgr.size == 0 or bgr.shape[0] < 6 or bgr.shape[1] < 10:
        return MemberListAnalysis()

    h, w = bgr.shape[:2]
    badge_w = _badge_width(w)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    # Only the icon column can contain standings. Include a small right margin
    # so the morphological open sees the same neighbors at the column boundary.
    icons = hsv[:, :badge_w + 2]

    # HSV ranges tuned for EVE Photon UI standing badges (OpenCV H: 0..179, S: 0..255, V: 0..255)
    red_mask = cv2.bitwise_or(
        cv2.inRange(icons, (0, 130, 95), (8, 255, 255)),
        cv2.inRange(icons, (168, 130, 95), (179, 255, 255)),
    )
    orange_mask = cv2.inRange(icons, (9, 135, 120), (24, 255, 255))
    friendly_mask = cv2.bitwise_or(
        cv2.bitwise_or(
            cv2.inRange(icons, (92, 85, 85), (128, 255, 255)),
            cv2.inRange(icons, (42, 80, 80), (86, 255, 255)),
        ),
        cv2.inRange(icons, (130, 75, 85), (162, 255, 255)),
    )

    # Bright low-saturation pixels represent sharp pilot names on dark EVE UI background.
    # Morphological top-hat suppresses diffuse space glow/nebula while keeping thin glyph strokes crisp.
    v_chan = cv2.extractChannel(hsv, 2)
    s_chan = cv2.extractChannel(hsv, 1)
    (bg_v,) = _brightness_percentiles(v_chan, 0.35)
    text_v_thresh = int(max(115, min(200, bg_v + 55)))
    tophat_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    text_tophat = cv2.morphologyEx(v_chan, cv2.MORPH_TOPHAT, tophat_kernel)
    text_mask = ((v_chan >= text_v_thresh) & (s_chan <= 68) & (text_tophat >= 32)).astype(np.uint8) * 255

    # Light morphological open removes isolated 1px starfield/anti-alias speckles while keeping standing badges intact
    badge_kernel = np.ones((2, 2), np.uint8)
    red_mask = cv2.morphologyEx(red_mask, cv2.MORPH_OPEN, badge_kernel)
    orange_mask = cv2.morphologyEx(orange_mask, cv2.MORPH_OPEN, badge_kernel)
    friendly_mask = cv2.morphologyEx(friendly_mask, cv2.MORPH_OPEN, badge_kernel)

    # EVE standing badges (+ / * / - / orange) ONLY appear in the left icon column.
    # Restrict standing color masks to that left column and reject diffuse nebula blobs.
    max_badge_dim = max(22, int(max(12, expected_row_height) * 1.25))
    badge_red = _filter_compact_badges(red_mask[:, :badge_w], max_dim=max_badge_dim)
    badge_orange = _filter_compact_badges(orange_mask[:, :badge_w], max_dim=max_badge_dim)
    badge_friendly = _filter_compact_badges(friendly_mask[:, :badge_w], max_dim=max_badge_dim)

    # Remove isolated single-pixel starfield/UI noise
    combined = text_mask.copy()
    combined[:, :badge_w] = cv2.bitwise_or(
        cv2.bitwise_or(badge_red, badge_orange),
        cv2.bitwise_or(badge_friendly, text_mask[:, :badge_w]),
    )

    row_energy = np.count_nonzero(combined, axis=1)
    min_line_px = max(3, int(w * 0.015))

    # Extract contiguous vertical bands corresponding to member rows (vectorized via numpy)
    active = (row_energy >= min_line_px).astype(np.int8)
    padded = np.empty(h + 2, dtype=np.int8)
    padded[0] = 0
    padded[1:-1] = active
    padded[-1] = 0
    diffs = np.diff(padded)
    starts = np.flatnonzero(diffs == 1)
    ends = np.flatnonzero(diffs == -1)
    raw_bands: list[tuple[int, int]] = [(int(s), int(e)) for s, e in zip(starts, ends)]

    # Merge bands separated by 1-2px gaps (e.g. accented characters / descenders)
    merged: list[tuple[int, int]] = []
    for y1, y2 in raw_bands:
        if merged and y1 - merged[-1][1] <= 2:
            merged[-1] = (merged[-1][0], y2)
        else:
            merged.append((y1, y2))

    # Split overly tall merged bands using expected_row_height
    row_h = max(12, expected_row_height)
    bands: list[tuple[int, int]] = []
    for y1, y2 in merged:
        band_h = y2 - y1
        if band_h < 6:
            continue
        if band_h > int(row_h * 1.5):
            n_splits = max(2, int(round(band_h / row_h)))
            step = band_h / n_splits
            for i in range(n_splits):
                sy1 = int(round(y1 + i * step))
                sy2 = int(round(y1 + (i + 1) * step))
                if sy2 - sy1 >= 6:
                    bands.append((sy1, sy2))
        else:
            bands.append((y1, y2))

    result = MemberListAnalysis()
    has_name_col = w > badge_w + 12
    min_name_px = max(8, min(14, neutral_min_text_pixels // 2))
    conf_thresh = max(0, min(100, int(min_confidence)))

    for idx, (y1, y2) in enumerate(bands):
        if idx < exclude_top_rows:
            continue
        b_red = badge_red[y1:y2]
        b_orange = badge_orange[y1:y2]
        b_friendly = badge_friendly[y1:y2]
        red_px = int(np.count_nonzero(b_red))
        orange_px = int(np.count_nonzero(b_orange))
        friendly_px = int(np.count_nonzero(b_friendly))
        text_px = int(np.count_nonzero(text_mask[y1:y2, :]))
        name_text_px = int(np.count_nonzero(text_mask[y1:y2, badge_w:])) if has_name_col else text_px

        # Compare dominant standing color inside the left badge column
        badge_mask = None
        badge_px = 0
        if friendly_px >= min_standing_pixels and friendly_px >= max(red_px, orange_px):
            cat, badge_mask, badge_px = "friendly", b_friendly, friendly_px
        elif red_px >= min_standing_pixels and red_px >= orange_px:
            cat, badge_mask, badge_px = "red", b_red, red_px
        elif orange_px >= min_standing_pixels:
            cat, badge_mask, badge_px = "orange", b_orange, orange_px
        elif text_px >= neutral_min_text_pixels:
            cat = "neutral"
        else:
            continue

        height_score = max(0.35, 1.0 - abs((y2 - y1) - row_h) / max(12.0, row_h * 1.3))
        if badge_mask is not None:
            badge_score = min(1.0, badge_px / max(12.0, min_standing_pixels * 2.2))
            mean_sat = float(np.mean(s_chan[y1:y2, :badge_w][badge_mask > 0]))
            sat_score = min(1.0, mean_sat / 200.0)
            name_score = min(1.0, name_text_px / max(12.0, neutral_min_text_pixels * 1.1))
            conf = 0.30 * badge_score + 0.25 * sat_score + 0.35 * name_score + 0.10 * height_score
            if has_name_col and name_text_px < min_name_px:
                conf *= 0.30
        else:
            text_score = min(1.0, text_px / max(18.0, neutral_min_text_pixels * 1.8))
            t_slice = text_mask[y1:y2, :]
            mean_sharp = float(np.mean(text_tophat[y1:y2, :][t_slice > 0])) if text_px > 0 else 0.0
            sharp_score = min(1.0, mean_sharp / 110.0)
            conf = 0.55 * text_score + 0.30 * sharp_score + 0.15 * height_score

        conf = max(0.0, min(1.0, conf))
        if int(round(conf * 100)) < conf_thresh:
            result.filtered_low_conf_rows += 1
            continue

        if cat == "friendly":
            result.friendly_rows += 1
        elif cat == "red":
            result.red_rows += 1
        elif cat == "orange":
            result.orange_rows += 1
        else:
            result.neutral_rows += 1

        result.rows.append(
            DetectedRow(
                y1=y1,
                y2=y2,
                category=cat,
                red_px=red_px,
                orange_px=orange_px,
                friendly_px=friendly_px,
                text_px=text_px,
                confidence=conf,
            )
        )

    return result


def annotate_member_list_preview(bgr: np.ndarray, analysis: MemberListAnalysis) -> np.ndarray:
    """Draw colored bounding boxes on a copy of the screenshot for GUI calibration preview."""
    out = bgr.copy()
    w = out.shape[1]
    colors = {
        "red": (40, 40, 255),       # Bright red
        "orange": (0, 165, 255),    # Orange
        "neutral": (0, 240, 255),   # Bright yellow for white/neutral alert
        "friendly": (110, 210, 80), # Soft green for blue/green/purple friendly
    }
    for row in analysis.rows:
        color = colors.get(row.category, (200, 200, 200))
        cv2.rectangle(out, (1, row.y1), (max(2, w - 2), max(row.y1 + 1, row.y2 - 1)), color, 1)
        if w >= 72 and (row.y2 - row.y1) >= 10:
            pct = f"{int(round(row.confidence * 100))}%"
            tx = max(4, w - 34)
            ty = min(out.shape[0] - 2, max(row.y1 + 10, row.y2 - 3))
            cv2.putText(out, pct, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.34, color, 1, cv2.LINE_AA)
    return out


def extract_header_text_mask(bgr: np.ndarray) -> np.ndarray:
    """Extract clean binary foreground text mask immune to EVE's semi-transparent space background."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    v_chan = cv2.extractChannel(hsv, 2)
    s_chan = cv2.extractChannel(hsv, 1)
    bg_v, fg_v = _brightness_percentiles(v_chan, 0.35, 0.995)
    span = fg_v - bg_v
    if span < 50.0:
        # No bright foreground text present; reject low-contrast background noise
        thresh = int(max(120, min(220, bg_v + 55.0)))
    else:
        # Alpha-blended edge pixels satisfy (v - bg_v) / (fg_v - bg_v) == alpha, so thresholding
        # at 0.55 of the dynamic span is mathematically invariant to background brightness shifts.
        thresh = int(max(105, min(220, round(bg_v + 0.55 * span))))
    return ((v_chan >= thresh) & (s_chan <= 78)).astype(np.uint8) * 255


def compute_header_signature(bgr: np.ndarray) -> tuple[bytes, np.ndarray]:
    """Compute a background-invariant high-precision signature over the tight foreground glyph box."""
    mask = extract_header_text_mask(bgr)
    ys, xs = np.where(mask > 0)
    if len(xs) < 6:
        return b"\x00", mask
    y1, y2 = int(ys.min()), int(ys.max()) + 1
    x1, x2 = int(xs.min()), int(xs.max()) + 1
    crop = mask[y1:y2, x1:x2]
    # Resize the tight glyph box (not the empty background) to 48x16 so adjacent digits like 30 vs 38 never collide
    small = cv2.resize(crop, (48, 16), interpolation=cv2.INTER_AREA)
    # Include coarse width bucket to differentiate e.g. '1' vs '11' after aspect stretch
    w_bucket = min(255, (x2 - x1) // 4)
    sig = bytes((w_bucket,)) + np.packbits((small >= 96).astype(np.uint8)).tobytes()
    return sig, mask


class HeaderCountOCR:
    """Ultra-low-CPU single-threaded RapidOCR wrapper with binary-glyph LRU caching."""

    MAX_CACHE_ENTRIES = 64

    def __init__(self) -> None:
        self._rec_direct = None  # Direct single-thread TextRecognizer (skips Det+Cls init)
        self._rec_ocr = None
        self._init_error: Optional[str] = None
        self._lock = threading.Lock()
        self._cache: OrderedDict[bytes, tuple[Optional[int], str]] = OrderedDict()
        self._text_cache: OrderedDict[bytes, str] = OrderedDict()

    def _ensure_rec_engine(self) -> None:
        if self._rec_direct is not None or self._rec_ocr is not None or self._init_error is not None:
            return
        with self._lock:
            if self._rec_direct is not None or self._rec_ocr is not None or self._init_error is not None:
                return
            try:
                # Prefer direct TextRecognizer-only init (~55ms cold, 1 thread) so unused Det/Cls ONNX
                # sessions are never loaded unless the rare fallback path is triggered.
                from rapidocr_onnxruntime.main import (
                    DEFAULT_CFG_PATH,
                    TextRecognizer,
                    UpdateParameters,
                    read_yaml,
                    update_model_path,
                )

                cfg = read_yaml(DEFAULT_CFG_PATH)
                cfg = UpdateParameters()(
                    cfg,
                    intra_op_num_threads=1,
                    inter_op_num_threads=1,
                    use_det=False,
                    use_cls=False,
                )
                cfg = update_model_path(cfg)
                self._rec_direct = TextRecognizer(cfg["Rec"])
                return
            except Exception:
                pass
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._rec_ocr = RapidOCR(
                    intra_op_num_threads=1,
                    inter_op_num_threads=1,
                    use_det=False,
                    use_cls=False,
                )
            except Exception as exc:
                self._init_error = str(exc)

    def _build_tight_text_crop(self, mask: np.ndarray) -> Optional[np.ndarray]:
        """Crop main bright glyph band (ignoring stray bottom-edge pilot text) to black-on-white BGR."""
        h, w = mask.shape[:2]
        if int(np.count_nonzero(mask)) < 6:
            return None
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        cleaned = np.zeros_like(mask)
        for lbl in range(1, num_labels):
            x, y, cw, ch, area = stats[lbl]
            # Ignore 1-2px specks and tiny clipped fragments touching the very bottom border
            if area < 4 or ch < 4:
                continue
            if y >= h - 3 and ch <= 4:
                continue
            cleaned[labels == lbl] = 255
        ys, xs = np.where(cleaned > 0)
        if len(xs) == 0:
            ys, xs = np.where(mask > 0)
            cleaned = mask
        y1, y2 = max(0, int(ys.min()) - 2), min(h, int(ys.max()) + 3)
        x1, x2 = max(0, int(xs.min()) - 2), min(w, int(xs.max()) + 3)
        crop = cleaned[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        inv = cv2.bitwise_not(crop)
        padded = cv2.copyMakeBorder(inv, 6, 6, 8, 8, cv2.BORDER_CONSTANT, value=255)
        return cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)

    def _build_gray_text_crop(self, bgr: np.ndarray, mask: np.ndarray) -> Optional[np.ndarray]:
        """Fallback soft grayscale crop around foreground glyphs (black text on white) for rec-only."""
        h, w = mask.shape[:2]
        ys, xs = np.where(mask > 0)
        if len(xs) < 4:
            return None
        y1, y2 = max(0, int(ys.min()) - 3), min(h, int(ys.max()) + 4)
        x1, x2 = max(0, int(xs.min()) - 3), min(w, int(xs.max()) + 4)
        gray = cv2.cvtColor(bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
        if gray.size == 0:
            return None
        inv = cv2.bitwise_not(gray)
        padded = cv2.copyMakeBorder(inv, 6, 6, 8, 8, cv2.BORDER_CONSTANT, value=255)
        return cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)

    def _run_rec_only(self, img: np.ndarray) -> str:
        if self._rec_direct is not None:
            return self._run_direct_rec_text(img)
        if self._rec_ocr is not None:
            return self._run_ocr_text(self._rec_ocr, img)
        return ""

    def read_count(
        self,
        bgr: np.ndarray,
        precomputed: Optional[tuple[bytes, np.ndarray]] = None,
    ) -> tuple[Optional[int], str]:
        """Extract local pilot count from a cropped Local header bar image (<= 1 CPU thread)."""
        if bgr is None or bgr.size == 0:
            return None, ""
        sig, mask = precomputed if precomputed is not None else compute_header_signature(bgr)
        with self._lock:
            cached = self._cache.get(sig)
            if cached is not None:
                self._cache.move_to_end(sig)
                return cached

        tight_crop = self._build_tight_text_crop(mask)
        if tight_crop is None:
            return None, ""

        self._ensure_rec_engine()
        if self._rec_direct is None and self._rec_ocr is None:
            return None, f"OCR未就绪: {self._init_error or ''}"

        # Fast path (~19ms on 1 thread): recognition-only on tight binary glyph crop
        text = self._run_rec_only(tight_crop)
        count = extract_count_from_text(text)

        # Lightweight fallback (~19ms, still rec-only on 1 thread — never loads heavy DBNet Det model):
        # try inverted soft grayscale crop around foreground glyphs
        if count is None:
            gray_crop = self._build_gray_text_crop(bgr, mask)
            if gray_crop is not None:
                text2 = self._run_rec_only(gray_crop)
                count2 = extract_count_from_text(text2)
                if count2 is not None:
                    count, text = count2, text2

        if count is not None:
            with self._lock:
                self._cache[sig] = (count, text)
                while len(self._cache) > self.MAX_CACHE_ENTRIES:
                    self._cache.popitem(last=False)
        return count, text

    def read_line_text(self, bgr: np.ndarray) -> str:
        """Recognize a single pilot-name line using rec-only ONNX + binary glyph caching."""
        if bgr is None or getattr(bgr, "size", 0) == 0 or bgr.shape[0] < 6 or bgr.shape[1] < 10:
            return ""
        sig, mask = compute_header_signature(bgr)
        if sig == b"\x00":
            return ""
        with self._lock:
            cached = self._text_cache.get(sig)
            if cached is not None:
                self._text_cache.move_to_end(sig)
                return cached
        tight_crop = self._build_tight_text_crop(mask)
        if tight_crop is None:
            return ""
        self._ensure_rec_engine()
        if self._rec_direct is None and self._rec_ocr is None:
            return ""
        text = self._run_rec_only(tight_crop).strip()
        if not text:
            gray_crop = self._build_gray_text_crop(bgr, mask)
            if gray_crop is not None:
                text = self._run_rec_only(gray_crop).strip()
        if text:
            with self._lock:
                self._text_cache[sig] = text
                while len(self._text_cache) > 128:
                    self._text_cache.popitem(last=False)
        return text

    def _run_direct_rec_text(self, img: np.ndarray) -> str:
        try:
            res, _ = self._rec_direct([img])
        except Exception:
            return ""
        if not res:
            return ""
        parts = [str(item[0]) for item in res if item and isinstance(item[0], str)]
        return " ".join(parts).strip()

    def _run_ocr_text(self, engine, img: np.ndarray) -> str:
        try:
            res, _ = engine(img)
        except Exception:
            return ""
        if not res:
            return ""
        parts: list[str] = []
        for item in res:
            if not item:
                continue
            # rec-only returns [text, score]; det+rec returns [box, text, score]
            if isinstance(item[0], str):
                parts.append(item[0])
            elif len(item) >= 2 and isinstance(item[1], str):
                parts.append(item[1])
        return " ".join(parts).strip()


def extract_count_from_text(text: str) -> Optional[int]:
    """Parse integer pilot count from OCR output such as `本地 (12)`, `Local(3)`, or `人数18`."""
    if not text:
        return None
    # Normalize common OCR confusions inside numbers
    cleaned = text.replace("（", "(").replace("）", ")")
    m = COUNT_PAREN_RE.search(cleaned)
    if m:
        return int(m.group(1))
    m2 = COUNT_ANY_RE.search(cleaned)
    if m2:
        return int(m2.group(1))
    # Fallback when an icon or CJK glyph sits immediately adjacent to digits (e.g. `人数18` or `毒34`)
    nums = re.findall(r"\d{1,4}", cleaned)
    if nums:
        return int(nums[-1])
    return None


def capture_region(region: RectRegion) -> Optional[np.ndarray]:
    """Capture a screen rectangle into a BGR numpy array using mss."""
    if not region or not region.is_valid():
        return None
    monitor = {
        "left": int(region.left),
        "top": int(region.top),
        "width": int(region.width),
        "height": int(region.height),
    }
    mss_cls = getattr(mss, "MSS", mss.mss)
    with mss_cls() as sct:
        shot = sct.grab(monitor)
        bgra = np.asarray(shot, dtype=np.uint8)
        return cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)


_ZoneFrames = tuple[Optional[np.ndarray], Optional[np.ndarray], str]


def _has_region(zone: LocalWatchZone) -> bool:
    return any(r and r.is_valid() for r in (zone.member_list_region, zone.header_count_region))


class LocalVisionMonitor:
    """Background loop monitoring all configured desktop LocalWatchZones."""

    def __init__(
        self,
        get_zones: Callable[[], list[LocalWatchZone]],
        on_snapshot: Callable[[LocalWatchZone, LocalVisionSnapshot], None],
        interval_ms: int = 650,
    ) -> None:
        self._get_zones = get_zones
        self._on_snapshot = on_snapshot
        self._interval_sec = max(0.2, interval_ms / 1000.0)
        self._ocr = HeaderCountOCR()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_header_counts: dict[str, int] = {}
        self._last_header_hash: dict[str, bytes] = {}
        self._last_ocr_attempt: dict[str, float] = {}
        self._last_member_sig: dict[str, bytes] = {}
        self._last_member_analysis: dict[str, MemberListAnalysis] = {}
        self._last_member_full_mono: dict[str, float] = {}
        self._hwnd_cache: dict[str, int] = {}
        self._lock = threading.Lock()

    def set_interval_ms(self, interval_ms: int) -> None:
        self._interval_sec = max(0.2, interval_ms / 1000.0)

    def reset_zone_baseline(self, zone_id: str) -> None:
        with self._lock:
            self._last_header_counts.pop(zone_id, None)
            self._last_header_hash.pop(zone_id, None)
            self._last_ocr_attempt.pop(zone_id, None)
            self._last_member_sig.pop(zone_id, None)
            self._last_member_analysis.pop(zone_id, None)
            self._last_member_full_mono.pop(zone_id, None)
            self._hwnd_cache.pop(zone_id, None)

    def _resolve_zone_hwnd(self, zone: LocalWatchZone) -> Optional[int]:
        cached = self._hwnd_cache.get(zone.id)
        if cached and window_matches_pattern(cached, zone.window_title, fallback_char=zone.character_name):
            return cached
        win = find_window_by_title(zone.window_title, fallback_char=zone.character_name)
        if win is None:
            self._hwnd_cache.pop(zone.id, None)
            return None
        self._hwnd_cache[zone.id] = win.hwnd
        return win.hwnd

    def _capture_zones(
        self,
        zones: list[LocalWatchZone],
        win_session: WindowCaptureSession,
        sct: Optional[mss.mss] = None,
    ) -> Iterator[tuple[LocalWatchZone, _ZoneFrames]]:
        """Print each HWND once per poll. Deliver independent crops in configured order."""
        groups: dict[int, list[int]] = {}
        handles: dict[int, int] = {}
        pending: dict[int, _ZoneFrames] = {}
        for i, zone in enumerate(zones):
            if zone.capture_mode != "window":
                continue
            try:
                hwnd = self._resolve_zone_hwnd(zone)
                if hwnd is None:
                    target = zone.window_title or zone.character_name or "未指定窗口"
                    pending[i] = (None, None, f"未找到目标窗口「{target}」")
                else:
                    handles[i] = hwnd
                    groups.setdefault(hwnd, []).append(i)
            except Exception as exc:
                pending[i] = (None, None, str(exc))

        for i, zone in enumerate(zones):
            if zone.capture_mode != "window":
                try:
                    member, header = zone.member_list_region, zone.header_count_region
                    pending[i] = (
                        self._grab_bgr(sct, member) if member and member.is_valid() else None,
                        self._grab_bgr(sct, header) if header and header.is_valid() else None,
                        "",
                    )
                except Exception as exc:
                    pending[i] = (None, None, str(exc))
            elif i not in pending:
                hwnd = handles[i]
                indices = groups[hwnd]
                regions = []
                for j in indices:
                    regions.extend((zones[j].member_list_region, zones[j].header_count_region))
                try:
                    crops, err = win_session.capture_regions(hwnd, regions)
                except Exception as exc:
                    crops, err = [None] * len(regions), str(exc)
                for k, j in enumerate(indices):
                    if "关闭" in err or "无效" in err:
                        self._hwnd_cache.pop(zones[j].id, None)
                    pending[j] = (crops[2 * k], crops[2 * k + 1], err)
                del crops
            yield zone, pending.pop(i)

    def inspect_zone_once(
        self, zone: LocalWatchZone
    ) -> tuple[LocalVisionSnapshot, Optional[np.ndarray], Optional[np.ndarray]]:
        """Capture and inspect a single zone on demand (also returns annotated preview images)."""
        snap = LocalVisionSnapshot(zone_id=zone.id, zone_name=zone.name, timestamp=datetime.now())
        member_preview: Optional[np.ndarray] = None
        header_img: Optional[np.ndarray] = None

        try:
            if not _has_region(zone):
                return snap, None, None
            if zone.capture_mode == "window":
                # UI previews can target unsaved settings. Never replace a live monitor's HWND.
                win = find_window_by_title(zone.window_title, fallback_char=zone.character_name)
                if win is None:
                    target = zone.window_title or zone.character_name or "未指定窗口"
                    snap.error = f"未找到目标窗口「{target}」"
                    return snap, None, None
                with WindowCaptureSession() as session:
                    (member_bgr, header_img), err = session.capture_regions(
                        win.hwnd, [zone.member_list_region, zone.header_count_region]
                    )
                if err:
                    snap.error = err
                    return snap, None, None
            else:
                member_bgr = capture_region(zone.member_list_region) if zone.member_list_region else None
                header_img = capture_region(zone.header_count_region) if zone.header_count_region else None

            if member_bgr is not None:
                analysis = analyze_member_list_image(
                    member_bgr,
                    min_standing_pixels=zone.min_standing_pixels,
                    neutral_min_text_pixels=zone.neutral_min_text_pixels,
                    expected_row_height=zone.neutral_row_height,
                    exclude_top_rows=zone.neutral_exclude_top_rows,
                    min_confidence=zone.min_confidence,
                )
                snap.red_rows = analysis.red_rows
                snap.orange_rows = analysis.orange_rows
                snap.neutral_rows = analysis.neutral_rows
                snap.friendly_rows = analysis.friendly_rows
                snap.total_detected_rows = analysis.total_rows
                snap.confidence = analysis.threat_confidence or analysis.avg_confidence
                snap.filtered_low_conf_rows = analysis.filtered_low_conf_rows
                want_red = bool(zone.detect_red and analysis.red_rows > 0)
                want_orange = bool(zone.detect_orange and analysis.orange_rows > 0)
                if want_red or want_orange:
                    h_img, w_img = member_bgr.shape[:2]
                    badge_w = _badge_width(w_img)
                    if w_img > badge_w + 12:
                        names: list[str] = []
                        seen_l: set[str] = set()
                        for row in analysis.rows:
                            if row.category == "red" and not want_red:
                                continue
                            if row.category == "orange" and not want_orange:
                                continue
                            if row.category not in ("red", "orange"):
                                continue
                            ry1 = max(0, row.y1 - 2)
                            ry2 = min(h_img, row.y2 + 2)
                            name_crop = member_bgr[ry1:ry2, badge_w:]
                            txt = self._ocr.read_line_text(name_crop).strip()
                            if txt and txt.lower() not in seen_l:
                                seen_l.add(txt.lower())
                                names.append(txt)
                                if len(names) >= 8:
                                    break
                        snap.hostile_names = names
                member_preview = annotate_member_list_preview(member_bgr, analysis)

            if header_img is not None:
                count, raw_text = self._ocr.read_count(header_img)
                snap.header_count = count
                snap.header_raw_text = raw_text
        except Exception as exc:
            snap.error = str(exc)

        return snap, member_preview, header_img

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="EVE-LocalVisionMonitor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def _run_loop(self) -> None:
        mss_cls = getattr(mss, "MSS", mss.mss)
        previous_ids: set[str] = set()
        with mss_cls() as sct, WindowCaptureSession() as win_sess:
            while not self._stop_event.is_set():
                t0 = time.monotonic()
                zones = [z for z in self._get_zones() if z.enabled and _has_region(z)]
                active_ids = {z.id for z in zones}
                for removed in previous_ids - active_ids:
                    self.reset_zone_baseline(removed)
                previous_ids = active_ids
                captured_window = False
                for zone, frames in self._capture_zones(zones, win_sess, sct):
                    if self._stop_event.is_set():
                        break
                    if zone.capture_mode == "window" and not frames[2]:
                        captured_window = True
                    snap = self._process_zone(zone, frames)
                    del frames
                    try:
                        self._on_snapshot(zone, snap)
                    except Exception:
                        pass
                    if self._stop_event.is_set():
                        break
                if not captured_window:
                    win_sess.close()

                elapsed = time.monotonic() - t0
                wait_time = max(0.05, self._interval_sec - elapsed)
                self._stop_event.wait(wait_time)

    def _grab_bgr(self, sct: Optional[mss.mss], region: RectRegion) -> Optional[np.ndarray]:
        if sct is None:
            return capture_region(region)
        shot = sct.grab(
            {
                "left": int(region.left),
                "top": int(region.top),
                "width": int(region.width),
                "height": int(region.height),
            }
        )
        bgra = np.asarray(shot, dtype=np.uint8)
        return cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)

    def _process_zone(
        self,
        zone: LocalWatchZone,
        frames: _ZoneFrames,
    ) -> LocalVisionSnapshot:
        snap = LocalVisionSnapshot(zone_id=zone.id, zone_name=zone.name, timestamp=datetime.now())
        try:
            bgr, header_bgr, err = frames
            if err:
                snap.error = err
                return snap

            if bgr is not None:
                now_m = time.monotonic()
                # Fast quantized stride fingerprint (~0.03ms) skips full HSV+morphology when list is static
                m_sig = (bgr[::4, ::3] >> 4).tobytes()
                with self._lock:
                    prev_m_sig = self._last_member_sig.get(zone.id)
                    prev_analysis = self._last_member_analysis.get(zone.id)
                    last_full = self._last_member_full_mono.get(zone.id, 0.0)
                if prev_m_sig == m_sig and prev_analysis is not None and (now_m - last_full) < 3.0:
                    analysis = prev_analysis
                else:
                    analysis = analyze_member_list_image(
                        bgr,
                        min_standing_pixels=zone.min_standing_pixels,
                        neutral_min_text_pixels=zone.neutral_min_text_pixels,
                        expected_row_height=zone.neutral_row_height,
                        exclude_top_rows=zone.neutral_exclude_top_rows,
                        min_confidence=zone.min_confidence,
                    )
                    with self._lock:
                        self._last_member_sig[zone.id] = m_sig
                        self._last_member_analysis[zone.id] = analysis
                        self._last_member_full_mono[zone.id] = now_m
                snap.red_rows = analysis.red_rows
                snap.orange_rows = analysis.orange_rows
                snap.neutral_rows = analysis.neutral_rows
                snap.friendly_rows = analysis.friendly_rows
                snap.total_detected_rows = analysis.total_rows
                snap.confidence = analysis.threat_confidence or analysis.avg_confidence
                snap.filtered_low_conf_rows = analysis.filtered_low_conf_rows
                want_red = bool(zone.detect_red and analysis.red_rows > 0)
                want_orange = bool(zone.detect_orange and analysis.orange_rows > 0)
                if want_red or want_orange:
                    h_img, w_img = bgr.shape[:2]
                    badge_w = _badge_width(w_img)
                    if w_img > badge_w + 12:
                        names: list[str] = []
                        seen_l: set[str] = set()
                        for row in analysis.rows:
                            if row.category == "red" and not want_red:
                                continue
                            if row.category == "orange" and not want_orange:
                                continue
                            if row.category not in ("red", "orange"):
                                continue
                            ry1 = max(0, row.y1 - 2)
                            ry2 = min(h_img, row.y2 + 2)
                            name_crop = bgr[ry1:ry2, badge_w:]
                            txt = self._ocr.read_line_text(name_crop).strip()
                            if txt and txt.lower() not in seen_l:
                                seen_l.add(txt.lower())
                                names.append(txt)
                                if len(names) >= 8:
                                    break
                        snap.hostile_names = names

            if header_bgr is not None:
                # Background-invariant binary foreground signature (ignores moving stars behind transparent UI)
                sig, mask = compute_header_signature(header_bgr)

                with self._lock:
                    prev_sig = self._last_header_hash.get(zone.id)
                    prev_count = self._last_header_counts.get(zone.id)
                    last_attempt = self._last_ocr_attempt.get(zone.id, 0.0)

                now_mono = time.monotonic()
                if prev_sig == sig and prev_count is not None:
                    snap.header_count = prev_count
                    snap.previous_header_count = prev_count
                elif prev_sig == sig and (now_mono - last_attempt) < 1.5:
                    # Avoid hammering OCR on a blank/unreadable header every frame
                    snap.header_count = prev_count
                    snap.previous_header_count = prev_count
                else:
                    with self._lock:
                        self._last_ocr_attempt[zone.id] = now_mono
                    count, raw_text = self._ocr.read_count(header_bgr, precomputed=(sig, mask))
                    snap.header_raw_text = raw_text
                    if count is not None:
                        snap.header_count = count
                        snap.previous_header_count = prev_count
                        if prev_count is not None and count > prev_count:
                            snap.count_increased = True
                        with self._lock:
                            self._last_header_counts[zone.id] = count
                            self._last_header_hash[zone.id] = sig
                    else:
                        with self._lock:
                            self._last_header_hash[zone.id] = sig
                        snap.header_count = prev_count
                        snap.previous_header_count = prev_count
        except Exception as exc:
            snap.error = str(exc)

        return snap
