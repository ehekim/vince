# VINCE — Yapay Zekâ Destekli Masaüstü Sosyal Robot *(Butter Robot'a İthafen)*

> **Gören, duyan, kişiyi ve duyguyu tanıyan, 90° göz temasıyla konuşan, 12 fiziksel mimik yapan ve Windows bilgisayarını eller serbest yöneten çift ESP32 tabanlı açık kaynaklı masaüstü sosyal robot.**
>
> *Kocaeli Üniversitesi • FOİMYO — Robotik ve Yapay Zeka 2. Sınıf Projesi*

---

## Öne Çıkan Özellikler

- **Gerçek Zamanlı Sesli Yapay Zekâ (`Gemini Live API`):** Doğal İstanbul Türkçesiyle çift yönlü sesli sohbet, kalıcı SQLite + metin hafıza, uyku modunda **0 API kredisi** tüketen yerel VAD / wake-word motoru.
- **Beden Farkındalığı & Otonom İnisiyatif (`embodiment.py`):** Açılışta doğrudan **90° dik göz temasına** kalkar (`45°–90°` mekanik güvenlik kilidi, `0°` donanımsal yasak), `look_at_me` ile yüzü bulup paletleriyle döner, 12 fiziksel mimik (`happy`, `greet`, `yes`, `no`, `curious`, `surprised`, `sad`, `angry`, `thinking`, `dance`, `wake`, `rest`) sergiler ve boşta otonom gözlem yapar.
- **Yerel Yüz Tanıma & Canlı Göz (`ESP32-CAM OV5640`):** `30.3 FPS` VGA (`640×480`) kablosuz MJPEG akış, OpenCV **YuNet + SFace** yerel ONNX kişi tanıma, duygu/kişiye özel üslup uyarlama, `see_world` + `learn_visual` kalıcı görsel öğrenme, **ArUco** hedef hizalama & masa kenarı koruma ve 5 sn boşta **donanımsal serin uyku (`PWDN=HIGH`)**.
- **Düşük Gecikmeli Kablosuz Hareket (`ESP32-C3 SuperMini`):** UDP Port `4210` üzerinden **5.5–14 ms** tepki, 4 kanal PWM diferansiyel palet motoru, 100 Hz 14-bit yumuşak servo rampası (`~117°/sn`), 5 sn donanım watchdog'u ve uygulamada `WASD + E` canlı manuel sürüş.
- **Şasi Kapalıyken 1-Tık Kablosuz Güncelleme (HTTP Push OTA):** İki ESP32 kartında da çift `1.9 MB` OTA bölümü (`min_spiffs.csv`) ve Windows Güvenlik Duvarına takılmayan giden **HTTP Push OTA** (`5.8 sn` Robot / `15.0 sn` Kamera).
- **Tam Otonom PC Asistanı:** Spotify, YouTube, salt-okunur Gmail IMAP, PDF/DOCX okuma & sözlü quiz, ekran görüntüsü + fare/klavye otomasyonu, Çalışma Modu (2× alkış / parmak şıklatma), pencere dizme ve GitHub uzaktan uygulama güncelleyici.

---

## Doğrulanmış Canlı Test Bulguları

| Metrik | Ölçülen Değer | Not |
|---|---|---|
| **Kablosuz UDP Ping (ESP32-C3)** | `5.5 – 14.1 ms` | ARP-güvenli önbellekli UDP `4210` |
| **Kamera Akışı (ESP32-CAM OV5640)** | `30.3 FPS` (`640×480`) | `hmirror=1`, 5 sn boşta `PWDN` serin uyku |
| **Kablosuz HTTP Push OTA (Robot)** | `~5.8 sn` (`1.08 MB`) | `:8080/update` (`min_spiffs.csv`) |
| **Kablosuz HTTP Push OTA (Kamera)** | `~15.0 sn` (`1.10 MB`) | `:80/update` (`min_spiffs.csv`) |
| **Otomatik Birim Testleri (`pytest`)** | `70 / 70` Geçti | `tests/test_vince.py` |

---

## Sistem Mimarisi (3 Katmanlı Kablosuz Yapı)

```mermaid
flowchart LR
    subgraph PC["1. PC Beyin (Windows · Python 3.13 · Vince.exe)"]
        AI["Gemini Live API<br/>Ses + Araçlar + Hafıza"]
        CV["OpenCV YuNet/SFace<br/>Yüz Tanıma & ArUco"]
        EMB["Embodiment & SafetyFilter<br/>90° Göz Teması · 12 Mimik"]
        UI["PyWebView Arayüz<br/>WASD+E · Ayarlar · OTA"]
    end

    subgraph C3["2. Hareket Ucu (ESP32-C3 SuperMini)"]
        MOT["4× PWM DC Motor<br/>GPIO 4, 5, 6, 7"]
        SRV["Kafa Servosu (GPIO 10)<br/>45°–90° · 100 Hz Rampa"]
        OTA1["HTTP Push OTA :8080<br/>5 sn Watchdog"]
    end

    subgraph CAM["3. Göz Ucu (ESP32-CAM · OV5640)"]
        MJPEG["30.3 FPS MJPEG :81/stream<br/>Tek Kare :80/capture"]
        SLEEP["5 sn Serin Uyku<br/>PWDN=HIGH"]
        OTA2["HTTP Push OTA :80<br/>UDP 4211 IP Keşfi"]
    end

    EMB -- "UDP 4210 (5–14 ms)" --> C3
    CAM -- "HTTP MJPEG / JPEG" --> CV
    CV --> AI
    AI --> EMB
    UI -. "HTTP Push OTA" .-> OTA1
    UI -. "HTTP Push OTA" .-> OTA2
```

---

## Depo Yapısı

```text
vince/
├── README.md                          # Genel bakış ve hızlı başlangıç (bu dosya)
├── config.yaml                        # Merkezi yapılandırma (45°–90° sınır, Wi-Fi, kamera, ses)
├── .env.example                       # API anahtarları şablonu (.env gitignore'dadır)
├── run_app.py                         # Masaüstü uygulaması giriş noktası
├── build_exe.ps1                      # Tek komutla Windows Vince.exe derleyici (PyInstaller)
├── vince/                             # Python PC Beyni, ses/görüntü/robot araçları ve arayüz
├── tests/                             # 70 adet otomatik birim testi (pytest)
├── firmware/
│   ├── README.md                      # Pinout, derleme ve OTA özeti
│   ├── esp32_robot_firmware/          # ESP32-C3 SuperMini motor + servo + HTTP OTA kodu
│   ├── esp32_cam_firmware/            # ESP32-CAM OV5640 30 FPS + serin uyku + HTTP OTA kodu
│   └── ota/                           # 1-tık kablosuz HTTP Push OTA scriptleri (.py & .bat)
├── vision_tools/                      # Bağımsız ArUco hedef hizalama & işaretçi üreticiler
├── hardware/
│   └── cad/                           # SolidWorks (.SLDPRT/.SLDASM) & 3D baskı (.STL/.3mf) dosyaları
└── docs/
    ├── KULLANIM_KILAVUZU.md           # Sıfırdan kurulum, günlük kullanım ve sorun giderme kılavuzu
    ├── DEVIR_TESLIM_VE_MIMARI.md      # Geliştiriciler için derin mimari & bayrak devir-teslim rehberi
    └── sunum/                         # Proje sunumu (PPTX/PDF), konuşmacı notları ve A3 FOİMYO posteri
```

---

## Donanım Pin Bağlantı Özeti (ESP32-C3 SuperMini)

| Bileşen | GPIO Pini | Teknik Detay |
|---|---|---|
| Sol Motor İleri / Geri | `GPIO 4` / `GPIO 5` | `1 kHz` 8-bit LEDC PWM, `INVERT_LEFT = true` |
| Sağ Motor İleri / Geri | `GPIO 6` / `GPIO 7` | `1 kHz` 8-bit LEDC PWM, `INVERT_RIGHT = true` |
| Kafa Servosu | `GPIO 10` | `50 Hz` 14-bit PWM, `45°–90°` kilit, `90°` açılış, 100 Hz rampa |
| Kamera Modülü | `ESP32-CAM (AI-Thinker)` | OV5640 / OV2640, `240 MHz` CPU, `PWDN = GPIO 32` |

---

## 5 Dakikada Hızlı Başlangıç

### 1) PC Uygulamasını Kur ve Çalıştır

```powershell
git clone https://github.com/ehekim/vince.git
cd vince
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# .env içine GEMINI_API_KEY değerini yaz (https://aistudio.google.com/apikey)
python run_app.py
```

Bağımsız `Vince.exe` derlemek için:

```powershell
.\build_exe.ps1
```

Testleri çalıştırmak için:

```powershell
pytest
```

### 2) ESP32 Kartlarını Kur (İlk Kurulum & Kablosuz OTA)

1. `firmware/esp32_robot_firmware/src/wifi_secrets.example.h` ve `firmware/esp32_cam_firmware/src/wifi_secrets.example.h` dosyalarını aynı klasörde **`wifi_secrets.h`** olarak kopyalayıp kendi **2.4 GHz** Wi-Fi bilgilerinizi girin.
2. İlk kez USB kablo ile PlatformIO üzerinden yükleyin:
   ```powershell
   pio run -d firmware/esp32_robot_firmware -e esp32c3 -t upload
   pio run -d firmware/esp32_cam_firmware   -e esp32cam -t upload
   ```
3. Şasi kapandıktan sonraki **tüm güncellemeleri** kablosuz 1-tık HTTP Push OTA ile yapın:
   ```powershell
   python firmware/ota/vince_ota.py --target robot
   python firmware/ota/vince_ota.py --target cam
   ```

---

## Detaylı Kılavuzlar

- **Son Kullanıcı & Kurulum Kılavuzu:** [docs/KULLANIM_KILAVUZU.md](docs/KULLANIM_KILAVUZU.md)
- **Geliştirici Devir-Teslim & Mimari Rehberi:** [docs/DEVIR_TESLIM_VE_MIMARI.md](docs/DEVIR_TESLIM_VE_MIMARI.md)
- **Firmware & Kablosuz OTA Rehberi:** [firmware/README.md](firmware/README.md)
- **Proje Sunumu & A3 Sergi Posteri:** [docs/sunum/](docs/sunum/)

---

## Geliştirici Ekip

**Kocaeli Üniversitesi • FOİMYO — Robotik ve Yapay Zeka 2. Sınıf**

- **Efe Soner Hekim**
- **Adam Aouani**
- **Yusuf Enes Erdoğan**
- **İsmail Eren Çavuşoğlu**
