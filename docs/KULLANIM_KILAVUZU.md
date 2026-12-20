# VINCE (Butter Robot) — Kapsamlı Kurulum ve Kullanım Kılavuzu

Bu kılavuz, VINCE masaüstü sosyal robotunu sıfırdan kurmak, donanım yazılımlarını yüklemek, günlük hayatta kullanmak ve olası sorunları anında çözmek için adım adım hazırlanmıştır.

---

## 1. Gereksinimler

### Yazılım
- **İşletim Sistemi:** Windows 10 / 11 (64-bit) — *masaüstü otomasyon, sistem tepsisi ve `build_exe.ps1` Windows hedeflidir.*
- **Python:** 3.11 – 3.13
- **PlatformIO CLI:** (`pip install platformio` veya VS Code PlatformIO eklentisi — yalnızca ESP32 firmware derlemek/yüklemek için)
- **Google Gemini API Anahtarı:** [Google AI Studio](https://aistudio.google.com/apikey) üzerinden ücretsiz alınabilir.

### Donanım & Ağ
- **ESP32-C3 SuperMini** (hareket ve kafa servosu kontrolcüsü)
- **ESP32-CAM (AI-Thinker, OV5640 veya OV2640)** (kamera gözü)
- **2× DC Motor + `MX1616` Çift H-Köprü Motor Sürücü + 1× `SG90` Micro Servo**
- **Güç Sistemi:** `18650 Li-ion Pil (3.7V–4.2V)` + `TP4056` Şarj/Koruma + Güç Anahtarı (`SW`) + `MT3608` Boost (`5.0V–5.5V`) — tam şema için [`hardware/electronics/README.md`](../hardware/electronics/README.md)
- **3D Baskı Gövde & Şasi:** Ana üst gövde **[Thingiverse #1878565](https://www.thingiverse.com/thing:1878565)** + altına özel çizilmiş PETG paletli alt şasi [`hardware/cad/`](../hardware/cad/README.md)
- **2.4 GHz Wi-Fi Ağı veya Telefon Hotspot'u:** ESP32 kartları yalnızca **2.4 GHz** bandını destekler. Bilgisayar ve her iki ESP32 aynı 2.4 GHz ağında olmalıdır.

---

## 2. PC Uygulaması Kurulumu

### Adım 1: Depoyu İndir ve Sanal Ortamı Kur

```powershell
git clone https://github.com/ehekim/vince.git
cd vince
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

### Adım 2: API Anahtarlarını Tanımla (`.env`)

`.env.example` dosyasını `.env` olarak kopyalayın ve doldurun *(alternatif olarak uygulamayı açıp **AYARLAR → 01 ANAHTARLAR** sekmesinden de girebilirsiniz)*:

```env
# [ZORUNLU]
GEMINI_API_KEY=your_gemini_api_key_here

# [OPSİYONEL] Uyku modunda hızlı Türkçe ses tanıma
EVREN_API_KEY=

# [OPSİYONEL] Spotify Premium doğrudan kontrol (Redirect URI: http://127.0.0.1:8888/callback)
SPOTIFY_CLIENT_ID=

# [OPSİYONEL] Salt-okunur Gmail IMAP (Google 2FA + 16 haneli Uygulama Şifresi)
EMAIL_ADDRESS=
EMAIL_APP_PASSWORD=
```

### Adım 3: `config.yaml` Ayarlarını Gözden Geçir

Varsayılan `config.yaml` gerçek robot donanımı için hazırdır:
- `robot.mode`:
  - `wifi` — ESP32-C3 ile kablosuz UDP `4210` (önerilen, otomatik IP keşifli)
  - `serial` — Doğrudan USB kablo ile (`COM` portu üzerinden `115200` baud)
  - `mock` — Donanım olmadan yalnızca PC asistanı / simülasyon testi
- `safety.servo_angle_min: 45` ve `safety.servo_angle_max: 90` — **0° mekanik çarpma riski nedeniyle yasaktır; 90° tam dik göz temasıdır.**
- `camera.enabled: true`, `camera.fps: 0.7`, `camera.stream_url: http://vince-cam.local:81/stream` — Canlı kamera akışı.

### Adım 4: Uygulamayı Çalıştır veya `.exe` Paketle

Geliştirme modunda doğrudan çalıştırmak için:

```powershell
python run_app.py
```

Masaüstüne bağımsız `Vince.exe` kurmak için (otomatik ikon + kısayol + ayar koruma):

```powershell
.\build_exe.ps1
```

---

## 3. ESP32 Donanım Kurulumu ve Kablosuz OTA

### A) İlk Kez USB Kablo ile Yükleme

1. Her iki firmware klasöründeki şablonu kopyalayıp kendi **2.4 GHz** Wi-Fi bilgilerinizi girin:
   - `firmware/esp32_robot_firmware/src/wifi_secrets.example.h` → `wifi_secrets.h`
   - `firmware/esp32_cam_firmware/src/wifi_secrets.example.h` → `wifi_secrets.h`
2. **ESP32-C3 SuperMini'yi USB ile bağlayın** *(önemli: USB üzerinden kod atarken servo güç çekip 5V hattını çökertebileceğinden pil anahtarı kapalı olsun veya servo beslemesini ayırın)*:
   ```powershell
   pio run -d firmware/esp32_robot_firmware -e esp32c3 -t upload
   ```
3. **ESP32-CAM'i USB-TTL dönüştürücü ile bağlayın** (`IO0 → GND` kısa devre ile yükleme modu, yükleme bitince `IO0` ayırıp Reset):
   ```powershell
   pio run -d firmware/esp32_cam_firmware -e esp32cam -t upload
   ```

> **Not:** Her iki kart da `board_build.partitions = min_spiffs.csv` (çift `1.9 MB` OTA bölümü) ile derlenir. Bu sayede şasi yapıştırıldıktan sonra ömür boyu kablosuz güncellenebilirler.

### B) Şasi Kapalıyken 1-Tık Kablosuz Güncelleme (HTTP Push OTA)

İki kart da bilgisayarınızla aynı 2.4 GHz Wi-Fi ağındayken:

- **Robot (ESP32-C3) güncelle:** `firmware/ota/ROBOT_OTA_YUKLE.bat` dosyasına çift tıklayın veya:
  ```powershell
  python firmware/ota/vince_ota.py --target robot
  ```
- **Kamera (ESP32-CAM) güncelle:** `firmware/ota/KAMERA_OTA_YUKLE.bat` dosyasına çift tıklayın veya:
  ```powershell
  python firmware/ota/vince_ota.py --target cam
  ```

Script otomatik olarak derler → UDP ile kartın IP'sini bulur → `curl.exe` ile HTTP Push OTA gönderir → yeniden başlatıp yeni OTA slotundan ping & durum doğrulaması yapar.

### C) Kablosuz Wi-Fi Değiştirme (Şasiyi Açmadan)

Yeni bir Wi-Fi ağına geçmek için kart mevcut ağdayken tarayıcıdan veya `curl` ile NVS kaydını güncelleyebilirsiniz:
- **ESP32-C3:** `http://<ROBOT_IP>:8080/` web arayüzü veya `POST http://<ROBOT_IP>:8080/wifi` (`ssid=...&pass=...`)
- **ESP32-CAM:** `POST http://<CAM_IP>/wifi` (`ssid=...&pass=...`)
- **Seri Port (115200 baud):** `WIFI_SET:<SSID>\t<SIFRE>` (sıfırlamak için `WIFI_CLEAR`)

---

## 4. Günlük Kullanım ve Sesli Komutlar

### Uyanış & Uyku (0 Kredi Tasarrufu)
- Uygulama açıldığında **Uyku Modu** aktiftir; yerel ses algılama (VAD) çalışır ve uyandırılana kadar **sıfır Gemini kredisi** harcar.
- **Uyandırma:** *"Vince"*, *"Vince uyan"* veya arayüzdeki kısayol (`Ctrl+Shift+V`).
- **Uyutma:** *"Vince uyu"*, *"uyku modu"*, *"görüşürüz"* veya 90 saniye sessizlik. Uykuya geçince kafa torku (`H,OFF`) serbest kalır, kamera 5 sn içinde donanımsal serin uykuya (`PWDN=HIGH`) geçer.

### Fiziksel Beden, Göz Teması & Görsel Öğrenme
| Örnek Sesli Komut | Çalışan Araç | Ne Yapar? |
|---|---|---|
| *"Gözlerimin içine bak" / "Bana dön"* | `look_at_me` | Kafayı `90°` diker, kamerayla yüzü bulur ve paletle tam size döner |
| *"Önünde ne görüyorsun?"* | `see_world` | ESP32-CAM'den taze kare çekip ortamı ve nesneleri analiz eder |
| *"Bu elimdeki kupa benim favori kupam, bunu öğren"* | `learn_visual` | Görüntü açıklamasıyla birlikte kalıcı görsel hafızaya kaydeder |
| *"Kendinin farkında mısın, durumun ne?"* | `body_status` | ESP32-C3 bağlantı/ping, kafa açısı (`90°`) ve kamera durumunu raporlar |
| *"Bize bir şov yap / dans et"* | `emote('dance')` | Ritmik palet + `90°–60°` kafa dans koreografisi oynatır |
| *"Biraz ileri gel / geri çekil / etrafı tara"* | `move` | `forward`, `back`, `left`, `right`, `approach`, `retreat`, `patrol`, `stop` |

### Yüz Tanıma & Kişiye Özel Tavır
1. Uygulamada **KAMERA** sekmesinden **Yüz Tanımayı Başlat**'a basın (veya *"Vince yüz tanımayı aç"* deyin).
2. İlk kez çalıştırıldığında OpenCV **YuNet + SFace** ONNX modelleri `data/models/` içine otomatik indirilir.
3. Kişi kaydetmek için: *"Beni Efe olarak kaydet"* veya arayüzden kişi ekleyin.
4. Kişiye özel tavır ayarlamak için: *"Ahmet'e karşı daha resmi konuş"*.

### Çalışma Modu & El Hareketleri
- Uyku modunda **2 kez hızlı alkış** → **Çalışma Modu** açılır (profesyonel, "efendim" hitaplı odak modu).
- Çalışma modunda **parmak şıklatma** → `config.yaml`'daki `snap_apps` uygulamalarını sırayla açar ve 3. şıklatmada pencereleri otomatik hizalar.
- Sesli geçiş: *"Çalışma moduna geç"* / *"Normal moda dön"*.

### PC Asistanı Araçları
- **Müzik & Video:** *"Spotify'dan Daft Punk aç"*, *"Spotify sesini %40 yap"*, *"YouTube'da lo-fi aç"*
- **Belgeler & Sözlü Quiz:** *"Masaüstündeki ders_notu.pdf dosyasını özetle"*, *"Bu nottan bana sözlü quiz yap"*
- **E-posta (Salt-Okunur):** *"Okunmamış maillerimi oku"*, *"Hocadan gelen mailin PDF ekini özetle"*
- **Rutinler:** *"Günaydın"*, *"Odak modu"*, *"İyi geceler"*
- **Hatırlatıcı & Hafıza:** *"20 dakika sonra mola hatırlat"*, *"Doğum günümün 15 Mayıs olduğunu unutma"*

### Manuel Sürüş (`WASD + E`)
1. Uygulamada **AYARLAR → 04 GELİŞTİRİCİ SEÇENEKLERİ** sekmesini açın.
2. Klavyeden **`W / A / S / D`** ile sıfır gecikmeli (`send_fast_udp`) canlı palet sürüşü yapın.
3. **`E`** tuşu ile kafayı kademeli hareket ettirin (`45°–90°` güvenli aralık içinde), **`Space`** ile acil durdurun.

---

## 5. Kişiselleştirme Dosyaları

Uygulama kök klasöründe otomatik oluşturulan iki düz metin dosyası vardır (`.gitignore` içindedir):
- **`karakter.txt`:** Vince'in kişiliğini, mizah dozunu ve konuşma stilini istediğiniz gibi düzenleyebilirsiniz.
- **`hafiza.txt`:** Vince'in her uyanışta okuduğu kalıcı kişisel notlar listesi.

---

## 6. Sorun Giderme (Troubleshooting)

| Sorun | Olası Neden | Kesin Çözüm |
|---|---|---|
| **ESP32 kartı Wi-Fi'ye bağlanmıyor** | Modem/hotspot 5 GHz bandında veya `wifi_secrets.h` yanlış | Hotspot'u **2.4 GHz** yapın; seri monitörde (`115200`) `[WIFI]` çıktısını kontrol edin |
| **Robot IP'si değişti, bağlanmıyor** | DHCP yeni IP verdi | Uygulama UDP `4210`/`4211` ile otomatik tarar; Ayarlar → Robot → **Yeniden Tara** butonuna basın |
| **WASD sürüşünde gecikme var** | Ağ kalitesi düşük veya `mode: serial` seçili | `config.yaml` içinde `robot.mode: wifi` olduğundan ve bilgisayarla robotun aynı 2.4 GHz ağda olduğundan emin olun |
| **ESP32-CAM ısınıyor veya siyah ekran** | Güç yetersiz (5V < 500 mA) veya kamera uykuda | En az `5V / 1A` stabil besleme kullanın; `/capture` veya `/stream` isteği atıldığında sensör `~0.3 sn` içinde uyanır |
| **Kablosuz OTA başarısız oluyor** | Kartta eski `huge_app` (tek slot) bölümü yüklü | İlk kez USB ile `min_spiffs.csv` (`platformio.ini`) kullanarak yükleyin; sonraki tüm OTA'lar kablosuz çalışır |
| **Kendi sesini duyup araya giriyor** | Hoparlör kullanırken `barge_in: true` açık | Hoparlörde `barge_in: false` tutun; yalnızca kulaklık kullanırken `true` yapın |
| **Servo açılışta vızıldıyor / titriyor** | USB'den besleme akımı yetersiz veya pil zayıf | Servo harici 5V / pil hattından beslenmelidir; uykuda `H,OFF` PWM'i kapatır |
