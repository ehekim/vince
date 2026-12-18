# VINCE Firmware & Kablosuz HTTP Push OTA Rehberi

Bu klasör, robotun üzerindeki iki ESP32 kartının gömülü yazılımlarını ve şasi kapatıldıktan sonra kablosuz güncelleme sağlayan 1-tık **HTTP Push OTA** araçlarını içerir.

## Klasör Yapısı

- `esp32_robot_firmware/` — **ESP32-C3 SuperMini** (4× PWM DC motor, 1× 14-bit kafa servosu, UDP `4210`, 5 sn watchdog, HTTP Push OTA `:8080`)
- `esp32_cam_firmware/` — **ESP32-CAM (OV5640 / OV2640)** (`30.3 FPS` VGA MJPEG `:81/stream`, `/capture`, 5 sn `PWDN` serin uyku, UDP `4211` keşif, HTTP Push OTA `:80`)
- `ota/` — `vince_ota.py`, `ROBOT_OTA_YUKLE.bat`, `KAMERA_OTA_YUKLE.bat`

---

## 1. Wi-Fi Bilgilerini Ayarlama (Gizli Dosya)

Her iki firmware klasöründe `src/wifi_secrets.example.h` dosyasını aynı klasörde **`src/wifi_secrets.h`** olarak kopyalayıp kendi **2.4 GHz** Wi-Fi bilgilerinizi yazın:

```cpp
#pragma once
#define WIFI_DEFAULT_SSID "AG_ADINIZ"
#define WIFI_DEFAULT_PASS "AG_SIFRENIZ"
```

> `wifi_secrets.h` dosyası `.gitignore` içindedir; asla GitHub'a gönderilmez.

---

## 2. Pinout Özeti

### ESP32-C3 SuperMini (`esp32_robot_firmware`)
| Görev | Pin | Ayar |
|---|---|---|
| Sol Motor İleri / Geri | `GPIO 4` / `GPIO 5` | `1 kHz` 8-bit PWM, `INVERT_LEFT = true` |
| Sağ Motor İleri / Geri | `GPIO 6` / `GPIO 7` | `1 kHz` 8-bit PWM, `INVERT_RIGHT = true` |
| Kafa Servosu | `GPIO 10` | `50 Hz` 14-bit PWM, `45°–90°` kilit, `90°` açılış, 100 Hz rampa (`13 µs / 10 ms`) |

*(Klasik ESP32-DevKit kullanılacaksa `platformio.ini` içinde `-e esp32dev` ortamı hazırdır: motor pinleri `33, 25, 26, 27`, servo `13`.)*

### ESP32-CAM AI-Thinker (`esp32_cam_firmware`)
- Standart AI-Thinker OV5640 / OV2640 pin eşlemesi, `240 MHz` CPU, `20 MHz` XCLK, `hmirror = 1`, `PWDN = GPIO 32` (5 sn boşta donanımsal serin uyku).

---

## 3. İlk Yükleme (USB Kablo ile — Tek Seferlik)

Her iki projede de çift `1.9 MB` OTA slotu için `board_build.partitions = min_spiffs.csv` tanımlıdır.

```powershell
# ESP32-C3 SuperMini
pio run -d firmware/esp32_robot_firmware -e esp32c3 -t upload

# ESP32-CAM (IO0 -> GND modunda)
pio run -d firmware/esp32_cam_firmware -e esp32cam -t upload
```

---

## 4. Kablosuz HTTP Push OTA (Şasi Kapalıyken)

Windows Güvenlik Duvarına takılmadan, otomatik IP keşfi ve yeniden başlama doğrulamasıyla tek komutla kablosuz yükleme:

```powershell
# Robot (ESP32-C3) — ~5.8 sn
python firmware/ota/vince_ota.py --target robot

# Kamera (ESP32-CAM) — ~15.0 sn
python firmware/ota/vince_ota.py --target cam

# Opsiyonel: Derlemeyi atla veya sabit IP ver
python firmware/ota/vince_ota.py --target robot --skip-build --ip 192.168.1.50
```

Windows'ta doğrudan `firmware/ota/ROBOT_OTA_YUKLE.bat` veya `firmware/ota/KAMERA_OTA_YUKLE.bat` dosyalarına çift tıklayabilirsiniz.
