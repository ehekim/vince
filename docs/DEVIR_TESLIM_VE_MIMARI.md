# VINCE (Butter Robot) — Geliştirici Devir-Teslim ve Mimari Rehberi

Bu belge, projeyi devralacak bir mühendis veya öğrencinin tüm sistem mimarisini, donanım-yazılım sözleşmelerini, saha tecrübeleriyle kilitlenmiş kritik tasarım kararlarını ve bir sonraki geliştirme adımlarını tek seferde kavrayıp bayrağı doğrudan ileri taşıyabilmesi için hazırlanmıştır.

---

## 1. Mimari Felsefe: "Tek Beyin + İki Kablosuz Sinir Ucu"

Ağır çok-modlu yapay zekâ, ses işleme (VAD/STT) ve bilgisayarlı görü (YuNet/SFace/ArUco) tamamen **PC katmanında** tutulur; robot gövdesindeki iki bağımsız ESP32 kartı yalnızca düşük gecikmeli I/O görevi görür:

1. **PC Beyni (`vince/` — Python 3.13 + PyWebView):**
   - Gemini Live API WebSocket ses/görüntü/araç orkestrasyonu
   - OpenCV YuNet + SFace yerel yüz tanıma + ArUco takip
   - `embodiment.py` beden farkındalığı, mimik koreografisi ve otonom inisiyatif döngüsü
   - `SafetyFilter` yazılımsal güvenlik katmanı ve 30+ PC/robot aracı
2. **Hareket Sinir Ucu (`firmware/esp32_robot_firmware/` — ESP32-C3 SuperMini):**
   - Yalnızca motor PWM (`GPIO 4, 5, 6, 7`), kafa servosu (`GPIO 10`), UDP `4210`, 5 sn donanım watchdog'u ve HTTP Push OTA (`:8080`).
   - Kamera trafiği bu karta hiç uğramadığı için UDP gecikmesi `5.5–14 ms` bandında kalır.
3. **Göz Sinir Ucu (`firmware/esp32_cam_firmware/` — ESP32-CAM OV5640):**
   - Yalnızca `240 MHz` / `20 MHz XCLK` ile `30.3 FPS` VGA MJPEG (`:81/stream`), tek kare (`/capture`), 5 sn donanımsal `PWDN=HIGH` serin uyku, UDP `4211` keşif ve HTTP Push OTA (`:80`).

---

## 2. Python Kod Tabanı Haritası (`vince/`)

| Modül | Sorumluluk |
|---|---|
| `vince/__init__.py` | Paket sürümü (`__version__ = "2.0.0"` — GitHub güncelleyici burayı okur) |
| `vince/config.py` | `config.yaml` + `.env` yükleme, `ROOT_DIR` (frozen `.exe` uyumlu), loglama |
| `vince/persona.py` | Sistem istemi (`get_system_prompt`), `DEFAULT_KARAKTER`, `WORK_KARAKTER`, `_live_body_brief()` anlık beden özeti, `karakter.txt` / `hafiza.txt` |
| `vince/live_engine.py` | `GeminiLiveEngine`: Gemini Live çift yönlü ses/görüntü akışı, Uyku Modu (0 kredi), araç çağrı yönlendirme, sürekli ESP32-CAM kare besleme (`0.7 FPS`), `autonomous_loop` |
| `vince/audio/` | `capture.py` (16 kHz mikrofon + otomatik yeniden bağlanma), `speaker.py` (24 kHz çıkış + ses efektleri), `vad.py`, `stt.py` (Evren/Whisper/Gemini), `wakeword.py`, `gestures.py` (2× alkış & parmak şıklatma) |
| `vince/tools/embodiment.py` | **Beden farkındalığı merkezi:** `_clamp_servo()` (`45°–90°`), 12 fiziksel mimik (`play_emote`), `look_at_me` (90° + kamerayla yüz hizalama), `learn_visual`, `see_world`, `body_status`, `autonomous_tick`, uyanış/uyku refleksleri |
| `vince/tools/hardware.py` | `SafetyFilter`, `MockRobot`, `SerialRobot`, `WifiRobot`, `RobotController`, ARP-güvenli 24'lü blok UDP keşfi, `device_ips.json` IP önbelleği, sıfır kuyruklu `send_fast_udp` |
| `vince/tools/face_vision.py` | OpenCV **YuNet + SFace** yerel ONNX kişi tanıma, SQLite yüz/kişi/tavır veritabanı, duygu tespiti ve kişiye özel üslup önerisi |
| `vince/tools/vision.py` | **ArUco (`DICT_4X4_50`)** hedef hizalama (ID 1) & masa kenarı sınırı koruma (ID 2) |
| `vince/tools/usb_cam.py` | ESP32-CAM otomatik keşif (UDP `4211`) + HTTP `/capture` & `/stream` + yerel webcam yedekleme |
| `vince/tools/registry.py` | Tüm Gemini araç şemaları (`TOOLS_DEFINITIONS`) ve `execute_tool()` merkezi dağıtıcı |
| `vince/tools/pc.py`, `desktop_agent.py` | Uygulama aç/kapa, pencere dizme, ekran görüntüsü + fare/klavye otomasyonu, seçili metin okuma/değiştirme |
| `vince/tools/spotify.py`, `internet.py`, `documents.py`, `email_reader.py`, `productivity.py`, `routines.py`, `wellness.py` | Spotify OAuth, haber/web/finans/YouTube, PDF/DOCX/quiz, salt-okunur IMAP e-posta, SQLite görev/hatırlatıcı, rutin makroları ve odak/sağlık takibi |
| `vince/tools/updater.py` | `ehekim/vince` GitHub Releases / `main` dalı sürüm kontrolü ve kullanıcı verilerini koruyarak (`robocopy /XF .env config.yaml karakter.txt hafiza.txt /XD data`) otomatik güncelleme |
| `vince/ui/app.py`, `index.html`, `tray.py` | PyWebView masaüstü arayüzü, JS↔Python köprüsü, sistem tepsisi, mini widget, `WASD+E` canlı geliştirici kontrol paneli |

---

## 3. Donanım & Ağ Haberleşme Protokolleri

### A) ESP32-C3 SuperMini (`firmware/esp32_robot_firmware/`)

- **UDP Port:** `4210` (mDNS: `vince-robot.local`) | **USB Seri:** `115200` baud (Native USB CDC)
- **HTTP Push OTA & Yönetim Portu:** `8080`
  - `GET /` — Tarayıcı tabanlı manuel `.bin` yükleme & Wi-Fi ayar sayfası
  - `GET /status` — Kart durumu (`ip`, `rssi`, `uptime`, `servo_angle`, `ota_partition`)
  - `POST /update` — `multipart/form-data` (`firmware=@firmware.bin`) → Başarıda `OK,OTA_SUCCESS` döner ve 600 ms sonra yeni slottan yeniden başlar
  - `POST /wifi` — NVS içine kalıcı özel Wi-Fi kaydeder (`ssid`, `pass`)

**UDP / Seri Komut Sözleşmesi:**

| Komut | Yanıt | Açıklama |
|---|---|---|
| `PING\n` | `PONG,VINCE_ROBOT,<IP>,<PINS>` | Kart keşfi ve RTT gecikme ölçümü |
| `M,<L>,<R>,<MS>\n` | `OK,M:<L>,<R>,<MS>` | Sol/Sağ PWM `[-255..255]`, süre `[1..5000] ms` (süre dolunca donanım otomatik durur) |
| `H,<ANGLE>\n` | `OK,H:<CLAMPED>` | Kafa açısı (`45°–90°` donanımsal kilit; `0` gönderilse dahi `45` döner) |
| `H,OFF\n` | `OK,H:OFF` | Servo PWM çıkışını keser (uykuda sıfır vızıltı) |
| `SERVO_SPEED:<US>\n` | `OK,SERVO_SPEED:<US>` | 10 ms başına mikro-saniye adım hızı (`1..80`, varsayılan `13` ≈ `117°/sn`) |
| `S\n` | `OK,STOP` | Acil motor durdurma (tüm motor pinleri `0`) |
| `WIFI_SET:<SSID>\t<PASS>\n` | `OK,WIFI_SAVED` | NVS özel Wi-Fi kaydı + yeniden bağlanma |
| `WIFI_CLEAR\n` | `OK,WIFI_CLEARED` | NVS özel Wi-Fi siler, `wifi_secrets.h` varsayılanına döner |

### B) ESP32-CAM (`firmware/esp32_cam_firmware/`)

- **UDP Keşif Portu:** `4211` (`VINCE_CAM_DISCOVER\n` → `VINCE_CAM,<IP>,<PORT>,<SENSOR>`)
- **HTTP Kontrol & OTA Portu:** `80` (mDNS: `vince-cam.local`)
  - `GET /status` — JSON durum (`sensor`, `awake`, `stream_active`, `rssi`, `ota_partition`)
  - `GET /capture` — Tek VGA JPEG kare (`~7–25 KB`), sensör uykudaysa otomatik uyandırır
  - `GET /ota` — Tarayıcıdan `.bin` yükleme sayfası
  - `POST /update` — Raw binary (`Content-Type: application/octet-stream`, `--data-binary @firmware.bin`) → `OK,OTA_SUCCESS`
  - `POST /wifi` — Kablosuz NVS Wi-Fi güncelleme
- **HTTP MJPEG Stream Portu:** `81`
  - `GET /stream` — `30.3 FPS` `640×480` `multipart/x-mixed-replace` canlı akış

---

## 4. "ASLA BOZMA" — Kritik Mühendislik Kararları (Saha Dersleri)

Bu kurallar gerçek donanım arızaları ve saha hataları sonucunda kesinleştirilmiştir; değiştirirken dikkatli olun:

1. **Servo Mekanik Kilidi (`45°–90°`, Açılış `90°`, `0°` Yasak):**
   - Şasi geometrisinde `0°` kafayı mekanik gövdeye çarptırır; `90°` ise kameranın kullanıcıyla tam göz teması kurduğu dik açıdır.
   - Hem ESP32-C3 (`SERVO_LIM_MIN = 45`, `SERVO_LIM_MAX = 90`, `cur_servo_angle = 90`) hem Python (`embodiment._clamp_servo`, `config.yaml`) iki katmanlı olarak kilitlidir.
   - `INVERT_LEFT = true`, `INVERT_RIGHT = true`, `INVERT_SERVO = true` fiziksel kablo/dişli yönlerine göre kalibredir (`W` = ileri, `S` = geri, `90°` = dik).
2. **100 Hz 14-Bit Yumuşak Servo Rampası (`13 µs / 10 ms`):**
   - Doğrudan hedef açıya sıçrama hem robotu sarsıyor hem de ani akım çekip 5V hattında brownout oluşturuyordu. Mevcut rampa ~`117°/sn` akıcı ve sarsıntısız hareket verir.
3. **Çift OTA Bölümü (`min_spiffs.csv`) & HTTP Push OTA (`curl.exe`):**
   - Varsayılan `huge_app.csv` tek uygulama slotu bıraktığı için OTA çalışmaz; **her iki `platformio.ini` dosyasında `board_build.partitions = min_spiffs.csv` zorunludur.**
   - Klasik `ArduinoOTA` ters TCP bağlantısı açtığı için Windows Güvenlik Duvarı tarafından engellenir. Bunun yerine giden **HTTP Push OTA** ve `curl.exe --http1.1 --no-keepalive -H "Expect:"` kullanılır (`httpx` keep-alive bağlantısı ESP32 `WebServer`'ı tıkayabildiği için `curl.exe` tercih edilmiştir).
4. **ARP-Güvenli Keşif & Sıfır Kuyruklu `send_fast_udp`:**
   - Windows üzerinde 254 IP'ye tek seferde UDP göndermek ARP tablosunu taşırır; `.local` mDNS çözümlemesi tek paket kaybında 3.5 sn donarak `WASD` sürüşünde 10 sn lag biriktiriyordu.
   - Çözüm: Önce `device_ips.json` önbelleği → Broadcast + `arp -a` → 24'lü bloklar halinde tempolu UDP keşif; sürüş sırasında `.local` DNS tamamen atlanır.
5. **ESP32-CAM 5 sn Donanımsal Serin Uyku (`PWDN=HIGH`):**
   - OV5640 sensörü sürekli aktif kalırsa ısınır ve FPS düşer. 5 sn boyunca `/stream` veya `/capture` isteği gelmediğinde `PWDN` pini donanımsal olarak sensörü kapatır; yeni istekte `~0.3 sn`'de uyanır.
6. **Tek Öncelikli Wi-Fi (WiFiMulti Kullanmama):**
   - `WiFiMulti` öncelik sırası yerine en yüksek RSSI'yi seçip robotu bilgisayarın bağlı olmadığı başka bir ağa kaçırıyordu. Özel `connect_priority_wifi()` sırasıyla yalnızca NVS özel ağına veya `wifi_secrets.h` ağına bağlanır.

---

## 5. Geliştirme İş Akışı

### Testleri Çalıştırma
Her değişiklikten sonra 70 birim testinin tamamını doğrulayın:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

### Yeni Bir Yapay Zekâ Aracı (Tool) Ekleme
1. Aracın mantığını `vince/tools/` altında ilgili modüle yazın (fiziksel hareket içeriyorsa mutlaka `SafetyFilter` üzerinden geçirin).
2. `vince/tools/registry.py` içinde `TOOLS_DEFINITIONS` listesine Gemini şemasını ve `execute_tool()` içine yönlendirmeyi ekleyin.
3. Gerekirse `vince/persona.py` içindeki sistem istemine kısa kullanım kuralını ekleyin.
4. `tests/test_vince.py` içine birim testi ekleyip `pytest` çalıştırın.

### Yeni Sürüm Yayınlama (Otomatik Güncelleyici ile Uyumlu)
1. `vince/__init__.py` içindeki `__version__` değerini artırın (ör. `"2.1.0"`).
2. `.\build_exe.ps1` ile `dist\Vince\` paketini üretin ve zip'leyin (ör. `Vince-v2.1.0-win64.zip`).
3. GitHub'da `v2.1.0` etiketiyle Release açıp `.zip` dosyasını ekleyin.
4. Mevcut kullanıcıların `Vince.exe` uygulaması `vince/tools/updater.py` üzerinden yeni sürümü otomatik algılayıp kullanıcı verilerini (`.env`, `config.yaml`, `karakter.txt`, `hafiza.txt`, `data/`) koruyarak kendini günceller.

---

## 6. Sıradaki Geliştirme Yol Haritası (Bayrağı Devralacaklara)

1. **ToF Mesafe Sensörü (VL53L0X / VL53L1X):** ESP32-C3 I2C hattına bağlayarak kamera/ArUco'dan bağımsız donanımsal masa kenarı (uçurum) ve engel koruması eklemek.
2. **Çevrimdışı Edge AI Modu:** İnternet kesildiğinde yerel küçük dil modeli (Ollama / llama.cpp) + yerel Whisper + Piper TTS yedek hattına otomatik geçiş.
3. **OLED İfade Ekranı (SSD1306 / SH1106):** `embodiment.py` mimik durumlarını (`happy`, `curious`, `sleep`, `thinking`) gövde üzerindeki küçük göz ekranıyla senkronize etmek.
4. **Otomatik Şarj İstasyonu (Docking):** Pil gerilimi ADC okuması (`GPIO 0/1/2/3` gerilim bölücü) + ArUco hedef hizalama ile düşük pilde istasyona otonom yanaşma.
5. **Çoklu Platform Desteği:** `vince/tools/pc.py` ve `vince/ui/tray.py` için Linux/macOS uyarlamaları.
