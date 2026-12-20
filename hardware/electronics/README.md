# VINCE — Elektrik Devresi ve Donanım Bağlantı Şeması

VINCE robotunun tüm güç dağıtımı, motor sürücü bağlantıları ve kablosuz çift ESP32 mimarisi aşağıdaki güncel şemaya göre kuruludur.

![VINCE Robot Hardware & Wiring Diagram](wiring_diagram.png)

*(Yüksek çözünürlüklü vektör dosya: [wiring_diagram.svg](wiring_diagram.svg))*

---

## 1. Malzeme Listesi (BOM)

| Bileşen | Model / Özellik | Görevi |
|---|---|---|
| **Ana Hareket Kontrolcüsü** | `ESP32-C3 SuperMini` | UDP `4210` üzerinden 4 PWM motor + 14-bit kafa servosu + HTTP Push OTA (`:8080`) |
| **Kamera Düğümü** | `ESP32-CAM (AI-Thinker, OV5640 / OV2640)` | `30.3 FPS` VGA MJPEG (`:81/stream`), 5 sn `PWDN` serin uyku, HTTP Push OTA (`:80`) |
| **Motor Sürücü** | `MX1616` (Çift H-Köprü) | Sol ve sağ DC palet motorları için 4 kanal PWM sürüş |
| **Tahrik Motorları** | `2× DC Motor` (M1 Sol, M2 Sağ) | Diferansiyel paletli sürüş |
| **Kafa Servosu** | `SG90 Micro Servo` | Kafa eğimi (`45°–90°` mekanik kilit, `90°` dik açılış, 100 Hz yumuşak rampa) |
| **Pil** | `1× 18650 Li-ion` (`3.7V – 4.2V`) | Ana taşınabilir güç kaynağı |
| **Şarj & Koruma Modülü** | `TP4056` (Korumalı tip) | Li-ion şarj ve aşırı deşarj/kısa devre koruması |
| **Güç Anahtarı** | `SW` (Mekanik Anahtar) | `TP4056 OUT+` ile `MT3608 VIN+` arasında ana kesici |
| **Voltaj Yükseltici** | `MT3608` DC-DC Boost Converter | Pil gerilimini ortak **`+5.0V – 5.5V`** güç barasına yükseltir |

---

## 2. Pin-Pin Bağlantı Tablosu

### Güç Dağıtımı (`+5.0V – 5.5V` Ortak Bara & Ortak `GND`)

| Kaynak | Hedef | Renk / Hat |
|---|---|---|
| `18650 (+)` | `TP4056 B+` | Kırmızı (Pil +) |
| `18650 (−)` | `TP4056 B−` | Siyah (Pil −) |
| `TP4056 OUT+` | `Power Switch (SW)` → `MT3608 VIN+` | Kırmızı |
| `TP4056 OUT−` | `MT3608 VIN−`, `MT3608 VOUT−`, `ESP32-CAM GND`, `ESP32-C3 GND`, `MX1616 GND`, `SG90 GND` | Siyah (**Common GND Bus**) |
| `MT3608 VOUT+` | `ESP32-CAM 5V`, `ESP32-C3 5V`, `MX1616 VCC`, `SG90 VCC` | Kırmızı (**+5.0V – 5.5V Bus**) |

### Sinyal / PWM Hatları (`ESP32-C3 SuperMini` → Aktüatörler)

| ESP32-C3 Pini | Hedef Pin | İşlev | Yazılım Parametresi |
|---|---|---|---|
| `GPIO 4` | `MX1616 INA1` | Sol Motor İleri (M1) | `1 kHz` 8-bit PWM (`INVERT_LEFT = true`) |
| `GPIO 5` | `MX1616 INB1` | Sol Motor Geri (M1) | `1 kHz` 8-bit PWM (`INVERT_LEFT = true`) |
| `GPIO 6` | `MX1616 INA2` | Sağ Motor İleri (M2) | `1 kHz` 8-bit PWM (`INVERT_RIGHT = true`) |
| `GPIO 7` | `MX1616 INB2` | Sağ Motor Geri (M2) | `1 kHz` 8-bit PWM (`INVERT_RIGHT = true`) |
| `GPIO 10` | `SG90 Signal` | Kafa Eğim Servosu | `50 Hz` 14-bit PWM, `45°–90°`, `90°` açılış (`INVERT_SERVO = true`) |

> **Kablosuz Haberleşme:** `ESP32-C3 SuperMini` ve `ESP32-CAM` arasında **hiçbir UART / TX-RX kablosu yoktur**. İki kart da `2.4 GHz Wi-Fi` üzerinden doğrudan PC beyni (`Vince.exe`) ile konuşur.

---

## 3. Kritik Elektrik Güvenlik Uyarıları

1. **MT3608 Kalibrasyonu (Zorunlu):** `ESP32-C3` ve `ESP32-CAM`'i bağlamadan **önce** multimetre ile `MT3608 VOUT+` çıkışını trimpottan **`5.1V – 5.2V`** seviyesine ayarlayın (`5.5V` üstü kartlara zarar verebilir!).
2. **USB Yükleme Sırasında Güç Anahtarı:** ESP32-C3'e USB kablo ile ilk kod yüklemesi yaparken **`Power Switch (SW)` kesinlikle KAPALI** konumda olsun; pil + USB çift 5V çakışmasını ve servo akım çökmesini önler.
3. **Ortak Toprak (`Common GND`):** `TP4056 OUT−`, `MT3608`, `ESP32-C3`, `ESP32-CAM`, `MX1616` ve `SG90` mutlaka aynı ortak `GND` hattında birleşmelidir; aksi hâlde PWM sinyalleri kararsız çalışır.
4. **Kafa Servosu Kalibrasyonu:** Servo kolunu gövdeye vidalamadan önce robotu açın (yazılım açılışta otomatik **`90°` tam dik** konuma getirir), ardından kafayı tam karşıya bakacak şekilde monte edin.
