# VINCE — 3D Baskı ve CAD Dosyaları (Mekanik Şasi)

Bu klasör, VINCE (Butter Robot) için SolidWorks'te tasarlanmış **özel alt paletli şasi** ve baskıya hazır `.STL` / `.3mf` dosyalarını içerir.

---

## Ana Üst Gövde Modeli (Thingiverse Referansı)

Robotun ikonik üst gövdesi, kafası ve kolları için ana model olarak aşağıdaki açık kaynaklı Thingiverse tasarımı kullanılmıştır:

- **Ana Model:** **[Pass the Butter Robot from Rick and Morty — Thingiverse #1878565](https://www.thingiverse.com/thing:1878565)** *(Tasarımcı: esdev / Andre Bella)*

> **Nasıl Birleştirilir?**
> Önce **[Thingiverse #1878565](https://www.thingiverse.com/thing:1878565)** üzerinden ana Butter Robot üst gövde, kafa ve kol parçalarını indirin/yazdırın. Bu klasördeki **özel alt şasi (`butter_sasi`)**, doğrudan o üst gövdenin **altına oturacak** ve tüm elektroniği (`18650 Li-ion`, `TP4056`, `MT3608`, `MX1616`, `2× DC Motor`, `ESP32-C3 SuperMini`) taşıyacak şekilde özel olarak çizilmiştir.

---

## Bu Klasördeki Özel Tasarım Dosyaları

| Dosya | Format | Açıklama |
|---|---|---|
| `butter_sasi.SLDPRT` | SolidWorks Parça | Thingiverse #1878565 gövdesinin altına monte edilen özel paletli alt şasi |
| `butter_sasi_kapak.SLDPRT` | SolidWorks Parça | Alt şasi üst/servis kapağı |
| `Montaj1.SLDASM` | SolidWorks Montaj | Tam şasi ve kapak montaj dosyası |
| `print_ready/butter_sasi.STL` | STL (3D Baskı) | Doğrudan dilimleyiciye (OrcaSlicer / Bambu Studio / Cura) atılabilir alt şasi |
| `print_ready/butter_sasi_kapak.STL` | STL (3D Baskı) | Baskıya hazır şasi kapağı |
| `print_ready/butter_sasi.3mf` | 3MF (3D Baskı) | Ölçek ve yönelimi hazır 3MF proje dosyası |

---

## Önerilen 3D Baskı Ayarları

- **Filament:** **PETG** *(motor/MT3608 ısısına ve mekanik darbelere karşı PLA'dan daha dayanıklıdır)*
- **Katman Yüksekliği:** `0.20 mm`
- **Doluluk (Infill):** `%20 – %25` (Gyroid veya Grid)
- **Duvar Sayısı:** `3` duvar (motor ve servo yuvalarında yüksek rijitlik için)
- **Kafa Mekanizması Notu:** SG90 kafa servosu takılmadan önce `90°` (tam dik) konumuna alınmalıdır; şasi mekanik sınırı `45°–90°` arasındadır (`0°` donanımsal ve yazılımsal olarak yasaktır).
