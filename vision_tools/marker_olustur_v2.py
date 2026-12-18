"""VINCE — Tüm ArUco Etiketlerini (Hedef ID:1 + 4 Masa Kenarı ID:2..5) Üretir."""
from __future__ import annotations

from pathlib import Path
import cv2

OUT_DIR = Path(__file__).resolve().parent / "markers"
OUT_DIR.mkdir(parents=True, exist_ok=True)

aruco_dict = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)


def create_marker(marker_id: int, filename: str, label: str) -> None:
    marker = cv2.aruco.generateImageMarker(aruco_dict, marker_id, 320)
    bordered = cv2.copyMakeBorder(marker, 80, 100, 80, 80, cv2.BORDER_CONSTANT, value=255)
    cv2.putText(
        bordered,
        label,
        (90, bordered.shape[0] - 32),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.75,
        0,
        2,
    )
    out_path = OUT_DIR / filename
    cv2.imwrite(str(out_path), bordered)
    print(f"Olusturuldu: {out_path}")


if __name__ == "__main__":
    create_marker(1, "hedef_id1.png", "HEDEF - ID 1")
    for border_id in (2, 3, 4, 5):
        create_marker(border_id, f"sinir_id{border_id}.png", f"MASA SINIRI - ID {border_id}")
    print("Tum 5 ArUco etiketi hazir!")
