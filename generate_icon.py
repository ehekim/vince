"""Vince için yüklenen ASCII Butter Robot görselinden vince.ico üretir."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
ICON_SOURCE = ROOT / "vince" / "ui" / "icon_source.jpg"
ICON_OUT = ROOT / "vince" / "ui" / "vince.ico"


def main() -> None:
    if not ICON_SOURCE.exists():
        raise FileNotFoundError(f"İkon kaynak görseli bulunamadı: {ICON_SOURCE}")

    with Image.open(ICON_SOURCE) as raw:
        img = raw.convert("RGBA")

    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    img = img.crop((left, top, left + side, top + side))
    img = img.resize((256, 256), Image.Resampling.LANCZOS)

    # 256x256 üzerinde 44px yuvarlatılmış köşe maskesi (4x supersampling ile pürüzsüz kenar)
    mask_hi = Image.new("L", (1024, 1024), 0)
    ImageDraw.Draw(mask_hi).rounded_rectangle((0, 0, 1023, 1023), radius=44 * 4, fill=255)
    mask = mask_hi.resize((256, 256), Image.Resampling.LANCZOS)
    img.putalpha(mask)

    ICON_OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(
        ICON_OUT,
        format="ICO",
        sizes=[(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"ICO oluşturuldu: {ICON_OUT} ({ICON_OUT.stat().st_size} byte)")


if __name__ == "__main__":
    main()
