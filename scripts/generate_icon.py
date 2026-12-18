"""Generate multi-resolution Windows ICO file (`assets/sentinel.ico`) from EVE-Sentinel's icon."""

from __future__ import annotations

import io
import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtWidgets import QApplication

from eve_sentinel.ui.main_window import create_sentinel_icon


def build_ico(out_path: Path | None = None) -> Path:
    target = out_path or (PROJECT_ROOT / "assets" / "sentinel.ico")
    target.parent.mkdir(parents=True, exist_ok=True)

    _app = QApplication.instance() or QApplication([])
    icon = create_sentinel_icon()
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images: list[Image.Image] = []
    for sz in sizes:
        pix = icon.pixmap(sz, sz)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pix.save(buf, "PNG")
        buf.close()
        img = Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")
        images.append(img)

    # Pillow writes all specified resolutions into one crisp multi-size ICO
    images[-1].save(
        target,
        format="ICO",
        sizes=[(sz, sz) for sz in sizes],
        append_images=images[:-1],
    )
    print(f"[icon] Generated {target} ({target.stat().st_size:,} bytes, sizes={sizes})")
    return target


if __name__ == "__main__":
    build_ico()
