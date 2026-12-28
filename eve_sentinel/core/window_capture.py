"""Windows native window enumeration and background-safe PrintWindow capture."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import sys
from typing import Optional

import cv2
import numpy as np

from ..models import RectRegion

PW_RENDERFULLCONTENT = 0x00000002
DIB_RGB_COLORS = 0
BI_RGB = 0
SRCCOPY = 0x00CC0020


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    width: int
    height: int
    minimized: bool = False
    class_name: str = ""

    @property
    def is_eve_client(self) -> bool:
        return self.class_name.lower() in ("triuiscreen", "trinitywindow")

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


def _is_windows() -> bool:
    return sys.platform == "win32"


_OVERLAY_TITLE_HINTS = (
    "eve-o preview",
    "nvidia geforce overlay",
)


def _is_eve_title(title: str) -> bool:
    tl = title.lower()
    return tl.startswith("eve -") or tl == "eve" or "星战前夜" in title


def _filter_and_sort_capture_windows(
    raw: list[WindowInfo], exclude_self_title: str = "EVE-Sentinel"
) -> list[WindowInfo]:
    """Filter overlay/thumbnail duplicates (e.g. EVE-O Preview) and rank real EVE clients first."""
    excl = (exclude_self_title or "").lower()
    cleaned: list[WindowInfo] = []
    for info in raw:
        tl = info.title.lower()
        if not info.title:
            continue
        if excl and excl in tl:
            continue
        if any(hint in tl for hint in _OVERLAY_TITLE_HINTS):
            continue
        cleaned.append(info)

    real_eve_titles = {w.title.lower() for w in cleaned if w.is_eve_client}
    filtered = [
        w
        for w in cleaned
        if w.is_eve_client or w.title.lower() not in real_eve_titles
    ]

    filtered.sort(
        key=lambda w: (
            0 if w.is_eve_client else (1 if _is_eve_title(w.title) else 2),
            w.title.lower(),
            0 if not w.minimized else 1,
            -w.area,
        )
    )
    return filtered


def _select_best_window(
    windows: list[WindowInfo], title_pattern: str, fallback_char: str = ""
) -> Optional[WindowInfo]:
    """Pick the best matching window (real EVE client > non-minimized > largest area)."""
    if not windows:
        return None

    def _rank(w: WindowInfo) -> tuple[int, int, int]:
        return (0 if w.is_eve_client else 1, 0 if not w.minimized else 1, -w.area)

    pat = (title_pattern or "").strip().lower()
    if pat:
        exact = [w for w in windows if w.title.lower() == pat]
        if exact:
            return min(exact, key=_rank)
        partial = [w for w in windows if pat in w.title.lower()]
        if partial:
            return min(partial, key=_rank)

    char_clean = (fallback_char or "").strip().lower()
    if char_clean:
        eve_exact = f"eve - {char_clean}"
        exact = [w for w in windows if w.title.lower() == eve_exact]
        if exact:
            return min(exact, key=_rank)
        partial = [w for w in windows if char_clean in w.title.lower()]
        if partial:
            return min(partial, key=_rank)
    return None


def list_capture_windows(exclude_self_title: str = "EVE-Sentinel") -> list[WindowInfo]:
    """List visible top-level desktop windows with real EVE Online clients sorted first."""
    if not _is_windows():
        return []

    user32 = ctypes.windll.user32
    results: list[WindowInfo] = []
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        minimized = bool(user32.IsIconic(hwnd))
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w = max(0, rect.right - rect.left)
        h = max(0, rect.bottom - rect.top)
        if not minimized and (w < 80 or h < 80):
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        cls_name = cls_buf.value.strip()
        results.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                width=w,
                height=h,
                minimized=minimized,
                class_name=cls_name,
            )
        )
        return True

    user32.EnumWindows(enum_proc_t(_cb), 0)
    return _filter_and_sort_capture_windows(results, exclude_self_title=exclude_self_title)


def find_window_by_title(
    title_pattern: str, fallback_char: str = ""
) -> Optional[WindowInfo]:
    """Find a live window by exact or substring title match (prefers real EVE client)."""
    return _select_best_window(list_capture_windows(), title_pattern, fallback_char=fallback_char)


def extract_eve_character_from_title(title: str) -> str:
    """Extract pilot name from standard EVE window title like `EVE - MainPilot`."""
    raw = (title or "").strip()
    if raw.lower().startswith("eve - "):
        return raw[6:].strip()
    return ""


def get_window_title(hwnd: int) -> str:
    """Return current title of a live Win32 window, or empty string if invalid."""
    if not _is_windows() or not hwnd:
        return ""
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd):
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def window_matches_pattern(hwnd: int, title_pattern: str, fallback_char: str = "") -> bool:
    """Fast check whether a cached HWND is still alive and matches the configured title/character."""
    if not _is_windows() or not hwnd:
        return False
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
        return False
    title = get_window_title(hwnd).lower()
    if not title:
        return False
    if _is_eve_title(title):
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        cls_name = cls_buf.value.strip().lower()
        if cls_name not in ("triuiscreen", "trinitywindow") and not user32.IsIconic(hwnd):
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = max(0, rect.right - rect.left)
                h = max(0, rect.bottom - rect.top)
                if w < 400 or h < 300:
                    return False
    pat = (title_pattern or "").strip().lower()
    if pat:
        return pat in title
    ch = (fallback_char or "").strip().lower()
    if ch:
        return ch in title
    return False


class WindowCaptureSession:
    """Reusable GDI DIB buffer for low-CPU PrintWindow capture with direct ROI cropping.

    Avoids allocating/freeing a 15 MB DIBSection and copying full 2K/4K frames on every tick.
    """

    def __init__(self) -> None:
        self._mem_dc: int = 0
        self._bitmap: int = 0
        self._old_obj: int = 0
        self._bits_addr: int = 0
        self._buf_w: int = 0
        self._buf_h: int = 0
        self._bgra_view: Optional[np.ndarray] = None

    def close(self) -> None:
        if not self._mem_dc or not _is_windows():
            return
        gdi32 = ctypes.windll.gdi32
        if self._old_obj and self._mem_dc:
            gdi32.SelectObject(self._mem_dc, self._old_obj)
        if self._bitmap:
            gdi32.DeleteObject(self._bitmap)
        if self._mem_dc:
            gdi32.DeleteDC(self._mem_dc)
        self._mem_dc = 0
        self._bitmap = 0
        self._old_obj = 0
        self._bits_addr = 0
        self._buf_w = 0
        self._buf_h = 0
        self._bgra_view = None

    def _ensure_buffer(self, hwnd_dc: int, w: int, h: int) -> bool:
        if self._mem_dc and self._bitmap and self._buf_w == w and self._buf_h == h and self._bgra_view is not None:
            return True
        self.close()
        gdi32 = ctypes.windll.gdi32
        mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        if not mem_dc:
            return False
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(
            mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
        )
        if not bitmap or not bits.value:
            gdi32.DeleteDC(mem_dc)
            return False

        old_obj = gdi32.SelectObject(mem_dc, bitmap)
        raw = (ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)
        self._mem_dc = mem_dc
        self._bitmap = bitmap
        self._old_obj = old_obj
        self._bits_addr = int(bits.value)
        self._buf_w = w
        self._buf_h = h
        self._bgra_view = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 4))
        return True

    def capture_regions(
        self, hwnd: int, regions: list[Optional[RectRegion]]
    ) -> tuple[list[Optional[np.ndarray]], str]:
        """Capture `hwnd` once and copy ONLY the requested `regions` as BGR ndarrays."""
        empty: list[Optional[np.ndarray]] = [None] * len(regions)
        if not _is_windows():
            return empty, "当前系统不支持窗口捕捉"

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        if not hwnd or not user32.IsWindow(hwnd):
            return empty, "目标窗口已关闭或无效"
        if user32.IsIconic(hwnd):
            return empty, "目标窗口已最小化（可被遮挡，但不能最小化）"

        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return empty, "无法获取目标窗口尺寸"
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 8 or h < 8:
            return empty, f"目标窗口尺寸过小 ({w}×{h})"

        hwnd_dc = user32.GetWindowDC(hwnd)
        if not hwnd_dc:
            return empty, "无法获取窗口设备上下文"
        try:
            if not self._ensure_buffer(hwnd_dc, w, h) or self._bgra_view is None:
                return empty, "创建 DIB 位图缓冲失败"

            ok = bool(user32.PrintWindow(hwnd, self._mem_dc, PW_RENDERFULLCONTENT))
            if not ok:
                ok = bool(user32.PrintWindow(hwnd, self._mem_dc, 0))
            if not ok:
                ok = bool(gdi32.BitBlt(self._mem_dc, 0, 0, w, h, hwnd_dc, 0, 0, SRCCOPY))
            if not ok:
                return empty, "窗口抓图失败（请确认游戏非独占全屏模式）"

            bgra = self._bgra_view
            # Ultra-fast strided black-frame check (~0.002ms instead of scanning 11 MB!)
            step_y = max(1, h // 16)
            step_x = max(1, w // 16)
            if not np.any(bgra[::step_y, ::step_x, :3]):
                user32.PrintWindow(hwnd, self._mem_dc, 0)

            out: list[Optional[np.ndarray]] = []
            for reg in regions:
                if not reg or not reg.is_valid():
                    out.append(None)
                    continue
                x1 = max(0, min(w - 1, int(reg.left)))
                y1 = max(0, min(h - 1, int(reg.top)))
                x2 = max(x1 + 1, min(w, int(reg.left + reg.width)))
                y2 = max(y1 + 1, min(h, int(reg.top + reg.height)))
                if x2 - x1 < 4 or y2 - y1 < 4:
                    out.append(None)
                else:
                    # Convert the strided ROI directly to an owned BGR buffer.
                    out.append(cv2.cvtColor(bgra[y1:y2, x1:x2], cv2.COLOR_BGRA2BGR))
            return out, ""
        finally:
            user32.ReleaseDC(hwnd, hwnd_dc)

    def __enter__(self) -> "WindowCaptureSession":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def capture_window_bgr(hwnd: int) -> tuple[Optional[np.ndarray], str]:
    """Capture a full Win32 window into a BGR ndarray (used for one-shot window region picking)."""
    if not _is_windows():
        return None, "当前系统不支持窗口捕捉"
    user32 = ctypes.windll.user32
    if not hwnd or not user32.IsWindow(hwnd):
        return None, "目标窗口已关闭或无效"
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None, "无法获取目标窗口尺寸"
    w = max(0, rect.right - rect.left)
    h = max(0, rect.bottom - rect.top)
    with WindowCaptureSession() as sess:
        crops, err = sess.capture_regions(hwnd, [RectRegion(0, 0, w, h)])
        return crops[0], err


def crop_window_region(full_bgr: np.ndarray, region: RectRegion) -> Optional[np.ndarray]:
    """Safely crop a window-relative RectRegion from a captured window frame."""
    if full_bgr is None or full_bgr.size == 0 or not region or not region.is_valid():
        return None
    h, w = full_bgr.shape[:2]
    x1 = max(0, min(w - 1, int(region.left)))
    y1 = max(0, min(h - 1, int(region.top)))
    x2 = max(x1 + 1, min(w, int(region.left + region.width)))
    y2 = max(y1 + 1, min(h, int(region.top + region.height)))
    if x2 - x1 < 4 or y2 - y1 < 4:
        return None
    return full_bgr[y1:y2, x1:x2].copy()
