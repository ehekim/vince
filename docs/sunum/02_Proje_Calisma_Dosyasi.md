# 2. Proje Çalışma Dosyası — Butter Robot (Vince)

> **Proje Adı:** Butter Robot — Masaüstü Sosyal Yapay Zekâ Robotu (**Vince**)
> **Geliştirici Ekip:** Efe Soner Hekim, Adam Aouani, Yusuf Enes Erdoğan, İsmail Eren Çavuşoğlu
> **Kurum / Bölüm:** Kocaeli Üniversitesi • FOİMYO — Robotik ve Yapay Zeka 2. Sınıf

---

## 1. Fikrin Ortaya Çıkışı, Problem ve Amaç
- **Fikrin Kökeni:** Popüler kültürdeki masaüstü "Butter Robot" konseptinden ilham alınarak, yalnızca tek iş yapan pasif bir oyuncak yerine **masada gerçekten yaşayan, kullanıcıyı tanıyan ve bilgisayarla entegre çalışan** bir robot asistan geliştirme fikriyle doğdu.
- **Problem Tanımı:** Mevcut dijital asistanlar yalnızca ekrana veya sabit hoparlörlere hapsolmuştur; kullanıcıyı görsel olarak tanımaz, fiziksel ortamı algılamaz ve beden diliyle tepki vermez. Ticari sosyal robotlar ise kapalı kaynaklı ve yüksek maliyetlidir.
- **Amaç:** Çift ESP32 donanımı, 3D baskı PETG paletli şasi ve Python + Gemini Live API tabanlı açık mimarili bir beyinle; **düşük gecikmeli, kablosuz, güvenli, yüz tanıyan ve fiziksel mimikler yapabilen** bir masaüstü sosyal robot prototipi üretmek.

---

## 2. Sistem, Donanım ve Yazılım Mimarisi

### A) Üç Katmanlı Sistem Mimarisi
1. **Beyin Katmanı (Windows PC — Python 3.13):**
   - **Sesli Zekâ:** Gemini Live API (`gemini-3.1-flash-live-preview`), Silero VAD + uyku modu (0 kredi bekleme), Türkçe sesli yanıt ve kalıcı hafıza (`SQLite` + `hafiza.txt`).
   - **Yerel Görüntü İşleme:** OpenCV **YuNet** (yüz tespiti) + **SFace** (yerel ONNX kişi tanıma), **ArUco** (`DICT_4X4_50`) hedef hizalama & masa kenarı koruma, Gemini multimodal sahne/duygu analizi (`see_world`).
   - **Vücut Farkındalığı, Görsel Öğrenme & Otonom İnisiyatif (`embodiment.py`):** 12 fiziksel mimik koreografisi, **`look_at_me`** (`90°` göz teması + gövde hizalama), **`learn_visual`** (kalıcı görsel öğrenme), **`autonomous_loop`** (boşta otonom yüz hizalama & meraklı bakış), canlı `body_status` ve `SafetyFilter`.
   - **Masaüstü Arayüzü & PC Kontrolü:** PyWebView tabanlı monokrom arayüz (`Vince.exe`), Spotify/YouTube/e-posta/belge/quiz araçları, `WASD+E` manuel sürüş ve GitHub uzaktan güncelleyici.
2. **Hareket Sinir Ucu (ESP32-C3 SuperMini):**
   - **Motor Pinleri:** `GPIO 4` (Sol İleri), `GPIO 5` (Sol Geri), `GPIO 6` (Sağ İleri), `GPIO 7` (Sağ Geri) — `1 kHz`, 8-bit LEDC PWM, açılışta zorla `LOW`, 5 saniyelik donanım watchdog'u.
   - **Kafa Servosu:** `GPIO 10` — `50 Hz`, 14-bit donanımsal PWM, saat yönü kalibrasyonlu, **`45°–90°` mekanik kilit (`90°` doğrudan açılış & tam dik göz teması, `0°` yasak)**, **100 Hz mikro-darbe yumuşak hız rampası (`~117°/sn`)**, uykuda `H,OFF` ile sıfır vızıltı.
   - **İletişim & OTA:** Yalnızca `ehekim` 2.4 GHz Wi-Fi kilidi, UDP Port `4210` (`~7–14 ms`), `min_spiffs.csv` çift 1.9 MB OTA bölümü, güvenlik duvarına takılmayan **HTTP Push OTA (`:8080/update`)**.
3. **Göz Sinir Ucu (ESP32-CAM — OV5640):**
   - **Görüntü:** `240 MHz` CPU, `20 MHz XCLK`, `VGA 640×480`, `30.3 FPS` MJPEG akış (`:81/stream`) + tek kare çekim (`/capture`), `hmirror=1` (normal yön).
   - **Termal Yönetim:** 5 saniye izlenmediğinde donanımsal `PWDN=HIGH` ile sensör gücünü kesen **otomatik serin uyku** (istekte ~0.3 sn'de uyanır).
   - **İletişim & OTA:** Yalnızca `ehekim` kilidi, UDP Port `4211` otomatik IP keşfi, `min_spiffs.csv` çift 1.9 MB OTA bölümü, **HTTP Push OTA (`/ota` & `/update`)** + kablosuz `/wifi` değişimi.
4. **Mekanik & Güç:**
   - SolidWorks'te tasarlanan (`butter_sasi.SLDPRT`, `Montaj1.SLDASM`) **3D baskı PETG paletli diferansiyel şasi** ve döner kafa mekanizması.
   - Taşınabilir pil güç sistemi *(kesin pil kimyası/kapasite mAh ve toplam BOM maliyeti: [varsayım/netleştirilecek])*.

---

## 3. Uçtan Uca İşleyiş Adımları
1. **Uyanış:** Kullanıcı *"Vince uyan"* dediğinde Silero VAD + wake-word motoru Gemini Live oturumunu açar; aynı anda ESP32-C3 fiziksel `greet`/`wake` mimiğiyle canlanır.
2. **Algılama:** Sesli komut alınır; görsel bağlam gerektiğinde `see_world` veya `face_vision` ESP32-CAM'den kare çeker, yerel YuNet+SFace ile kişiyi tanır ve duygu/ortam bilgisini modele aktarır.
3. **Karar & Güvenlik:** Gemini ajanı SQLite/hafıza bağlamıyla konuşma yanıtını, PC aracını ve fiziksel hareket/mimik çağrısını (`emote`, `move`, `tilt_head`) üretir. Tüm donanım komutları `SafetyFilter` sınırlarından geçer.
4. **Fiziksel Tepki:** Onaylanan komutlar ARP-güvenli önbellekli UDP üzerinden `~7–14 ms` içinde ESP32-C3'e ulaşır; robot konuşurken senkronize kafa ve palet mimikleri sergiler.
5. **Uyku:** Sessizlik veya *"uyu"* komutuyla Gemini oturumu kapanır (0 API maliyeti), ESP32-C3 `H,OFF` ile torku boşaltır, ESP32-CAM 5 sn içinde donanımsal serin uykuya geçer.

---

## 4. Karşılaşılan Kritik Zorluklar ve Mühendislik Çözümleri

| Zorluk | Kök Neden | Uygulanan Çözüm |
|---|---|---|
| **10 sn WASD Gecikmesi** | Tek UDP kaybında `vince-robot.local` Windows DNS'i 3.5 sn donuyor, istekler kuyrukta birikiyordu. | `send_fast_udp` (sıfır kuyruk) + IP önbelleği + `.local` DNS atlama → **7–14 ms**. |
| **Kablosuz OTA Firewall Engeli** | `ArduinoOTA` ters TCP bağlantısı Windows Firewall tarafından kesiliyordu; ESP32-CAM'de tek slot (`huge_app`) vardı. | İki kartta da `min_spiffs.csv` (2×1.9 MB) + giden **HTTP Push OTA** (`curl.exe` HTTP/1.1) → **5.8 sn (C3) / 15 sn (CAM)**. |
| **Kartların Farklı Wi-Fi'a Kaçması** | `WiFiMulti` öncelik yerine en yüksek RSSI'yi seçip başka hotspot'a bağlanıyordu. | Yalnızca `ehekim` kilidi + 24'lü blok ARP-güvenli UDP keşfi + kalıcı `device_ips.json`. |
| **Donanım & Servo Sorunları** | İlk ESP32-U yandı; servo ters dönüp şasiye çarpıyordu ve USB 5V'yi çökertiyordu. | ESP32-C3 SuperMini geçişi, `INVERT_SERVO=true`, `0°–90°` kilit, 400 ms boot beklemesi ve **100 Hz yumuşak rampa**. |
| **Kamera Isınması & FPS Düşüşü** | Sürekli açık OV5640 sensörü ısınıyor, USB köprüsü 9 FPS'te tıkanıyordu. | 240 MHz / 20 MHz XCLK doğrudan Wi-Fi MJPEG (**30.3 FPS**) + 5 sn `PWDN=HIGH` serin uyku. |

---

## 5. Doğrulanmış Test Bulguları
- **Kablosuz UDP Gecikmesi (ESP32-C3):** Canlı ölçülen ortalama **`5.5 – 14.1 ms`** (hedef `<50 ms`).
- **Kamera Akışı (ESP32-CAM OV5640):** **`30.3 FPS`** (`640×480`), tek kare `/capture` `~7.2 KB` JPEG, 5 sn boşta kalınca serin uyku.
- **Kablosuz HTTP Push OTA:** ESP32-C3 **`5.76 sn`** (`1.08 MB`), ESP32-CAM **`15.02 sn`** (`1.10 MB`) — her ikisi de yeni OTA slotundan canlı doğrulandı.
- **Otomatik Yazılım Testleri:** **`70 / 70`** birim testi (`pytest`) başarılı.

---

## 6. Pratik Fayda ve Sonraki Adımlar
- **Pratik Fayda:** Masa başında eller serbest kişisel asistan (belge okuma, sözlü quiz, e-posta, Spotify, pencere düzeni, odak takibi) + fiziksel etkileşimli sosyal robot + öğrenciler için açık, modüler ve kablosuz güncellenebilir robotik eğitim platformu.
- **Sonraki Adımlar (Gelecek Çalışmalar):**
  1. ToF mesafe sensörü ile donanımsal masadan düşme koruması ve engel kaçınma.
  2. Küçük yerel dil modeli (Edge AI) ile internetsiz tam çalışma desteği.
  3. Gövde üzerine OLED ifade ekranı ve otomatik şarj istasyonuna (docking) dönüş.
