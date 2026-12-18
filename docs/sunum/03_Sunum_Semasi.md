# 3. Sunum Şeması — Butter Robot (Vince) [9 Slayt]

> **Görsel Dil (Referans Şablon Bazlı):** Koyu Lacivert (`#23334B`) ve Sıcak Krem (`#EAE8DF`) zemin geçişleri, büyük ve ağır ALL-CAPS tipografi hiyerarşisi, ferah boşluk kullanımı, her slaytta tek ana fikir ve en fazla 3 kısa madde.

---

### Slayt 1 — Kapak *(Koyu Zemin `#2E3C56` · Hero Başlık)*
- **Başlık:** `VINCE`
- **Üst Alt Başlık:** `YAPAY ZEKÂ DESTEKLİ MASAÜSTÜ SOSYAL ROBOT`
- **İthaf Satırı:** `BUTTER ROBOT — ORİJİNAL KONSEPTE İTHAFEN`
- **Meta:** `17\12\2026` · Kocaeli Üniversitesi FOİMYO · Robotik ve Yapay Zeka 2. Sınıf · Efe Soner Hekim, Adam Aouani, Yusuf Enes Erdoğan, İsmail Eren Çavuşoğlu
- **Konuşmacı Notları:** Merhaba, ben Efe ve ekibimizle birlikte Kocaeli Üniversitesi Robotik ve Yapay Zeka 2. sınıf projemiz, orijinal Butter Robot konseptine ithafen geliştirdiğimiz masaüstü sosyal yapay zekâ robotumuz Vince'i sunuyoruz. Bugün fikrin nasıl doğduğunu, iki kablosuz ESP32 ve yapay zekâyı nasıl tek bir bedende birleştirdiğimizi ve karşılaştığımız gerçek mühendislik sorunlarını nasıl çözdüğümüzü paylaşacağız.

---

### Slayt 2 — Fikrin Doğuşu & Problem *(Açık Zemin `#EAE8DF` · Numaralı 01–03 Grid + Sağ Görsel Panel)*
- **Başlık:** `FİKRİN DOĞUŞU VE PROBLEM`
- **Ekrandaki Maddeler:**
  - `01` **Ekrana Hapsolmuş Asistanlar:** Mevcut sesli asistanlar kullanıcıyı görmez ve fiziksel tepki vermez.
  - `02` **Yüksek Maliyet & Kapalı Yapı:** Ticari sosyal robotlar pahalı ve geliştirilmeye kapalıdır.
  - `03` **Hedefimiz:** Masada yaşayan, gören, mimik yapan ve PC'yi yöneten açık bir robot üretmek.
- **Konuşmacı Notları:** Her şey "neden yapay zekâ asistanlarımız sadece ekranın içinde hapsolsun?" sorusuyla başladı. Butter Robot fikrini alıp şakadan gerçek bir mühendislik ürününe dönüştürdük: düşük maliyetli, tamamen kablosuz, hem insanı tanıyan hem de fiziksel tepki veren bir masa arkadaşı.

---

### Slayt 3 — Neden Butter Robot? *(Koyu Zemin `#23334B` · Merkez Vurgu Bloğu + Yan Destek Metinleri)*
- **Başlık:** `SADECE BİR EKRAN DEĞİL, CANLI BİR BEDEN`
- **Ekrandaki Maddeler:**
  - **Sol Sütun:** Bilgisayarını eller serbest yöneten, belge okuyan, quiz yapan ve hafızalı kişisel asistan.
  - **Merkez Vurgu:** `DUYAR · GÖRÜR · TANIR · TEPKİ VERİR`
  - **Sağ Sütun:** Paletli şasisi, döner kafası ve 12 fiziksel mimiğiyle duygularını bedeniyle gösteren sosyal robot.
- **Konuşmacı Notları:** Vince'i sıradan bir sesli asistandan ayıran şey beden farkındalığı. Sadece konuşmuyor; uyandığında kafasını kaldırıp selam veriyor, şaşırdığında hafifçe geri çekiliyor, tanıdığı birini görünce üslubunu değiştiriyor ve aynı anda bilgisayardaki tüm işlerinizi hallediyor.

---

### Slayt 4 — Sistem Mimarisi *(Açık Zemin `#EAE8DF` · Sol Mimari Diyagram + Sağ 3 Madde)*
- **Başlık:** `ÜÇ KATMANLI SİSTEM MİMARİSİ`
- **Ekrandaki Maddeler:**
  - **PC Beyni (Python):** Gemini Live API, yerel OpenCV yüz tanıma ve güvenlik filtresi.
  - **Göz (ESP32-CAM):** OV5640 sensörlü 30 FPS kablosuz MJPEG akış ve serin uyku.
  - **Gövde (ESP32-C3):** UDP 4210 ile düşük gecikmeli palet motorları ve 45°–90° (90° dik) kafa servosu.
- **Konuşmacı Notları:** Ağır yapay zekâ ve görüntü işlemeyi bilgisayar katmanında tutup robotun üzerindeki yükü iki bağımsız ESP32'ye böldük. Böylece robot hafif, kablosuz ve yüksek tepkili kalıyor; iki kart da tek bir 2.4 GHz Wi-Fi ağı üzerinden milisaniyeler içinde haberleşiyor.

---

### Slayt 5 — Donanım ve Mekanik *(Koyu Zemin `#23334B` · Sol Büyük Başlık + Sağ 01–04 Kartlar)*
- **Başlık:** `DONANIM VE MEKANİK YAPI`
- **Ekrandaki Maddeler:**
  - `01` **ESP32-C3 SuperMini:** GPIO 4–7 PWM motorlar, GPIO 10 servo, 5 sn watchdog.
  - `02` **ESP32-CAM (OV5640):** 240 MHz, 640×480 30 FPS, 5 sn donanımsal serin uyku.
  - `03` **Mekanik & Hareket:** SolidWorks tasarımı 3D PETG paletli şasi ve 90° dik açılan (`45°–90°` kilitli) kafa.
  - *(Not: Kesin pil kapasitesi ve toplam maliyet sunum öncesi netleştirilecek [varsayım/netleştirilecek].)*
- **Konuşmacı Notları:** Gövdemizi SolidWorks'te tasarlayıp PETG filamentle 3D yazıcıdan ürettik. Kafa servomuzu şasiye çarpmaması için yazılımda ve donanımda 45–90 derece arasına kilitledik; açılır açılmaz 90° göz temasına kalkıp 100 Hz mikro-darbe rampasıyla sarsıntısız dönmesini sağladık.

---

### Slayt 6 — Yazılım ve Yapay Zekâ *(Açık Zemin `#EAE8DF` · Sol 3 Madde + Sağ Modül Haritası)*
- **Başlık:** `YAZILIM VE YAPAY ZEKÂ ZEKÂSI`
- **Ekrandaki Maddeler:**
  - **Sesli & Hafızalı Zekâ:** Gemini Live API + Silero VAD uyku modu (0 kredi) + SQLite bellek.
  - **Yerel Görüntü & Göz:** YuNet/SFace kişi tanıma, ArUco masa koruma ve `see_world` sahne algısı.
  - **Öz-Farkındalık & İnisiyatif:** `embodiment.py` ile 90° göz teması (`look_at_me`), 12 fiziksel mimik, görsel öğrenme (`learn_visual`) ve otonom hareket.
- **Konuşmacı Notları:** Yazılım tarafında her modülü tek merkezde senkronize ettik. Uyku modunda yerel Silero VAD dinlediği için sıfır API kredisi harcar. Uyandığında ise kendi gözüyle (`see_world`) masadakileri görür, tanıdığı kişiye özel tavır takınır ve konuşurken `emote` motoruyla gerçek fiziksel mimikler yapar.

---

### Slayt 7 — Nasıl Çalışır & Ölçülen Değerler *(Koyu Zemin `#23334B` · Çift Çerçeveli Karşılaştırma Kartları)*
- **Başlık:** `NASIL ÇALIŞIR VE CANLI TEST BULGULARI`
- **Sol Kart (Etkileşim Akışı):** `1. Ses/Göz Alımı → 2. Yerel Yüz Tanıma → 3. Gemini Karar → 4. SafetyFilter → 5. Motor + Servo + Ses`
- **Sağ Kart (Doğrulanmış Ölçümler):**
  - **Kablosuz UDP Ping:** `5.5 – 14 ms`
  - **Kamera & HTTP OTA:** `30.3 FPS` · `5.8 sn` (Robot) / `15 sn` (Kamera)
  - **Yazılım Güvencesi:** `70 / 70` otomatik birim testi geçti
- **Konuşmacı Notları:** Bir komut geldiğinde beş adımlık döngü milisaniyeler içinde tamamlanır. Tüm sayılarımız simülasyon değil, gerçek kartlar üzerinde canlı ölçülmüş değerlerdir: ortalama 10 milisaniye civarı kablosuz kontrol, 30 FPS görüntü, şasi kapalıyken bile 6 saniyede kablosuz yazılım güncelleme ve 70'te 70 geçen birim testi.

---

### Slayt 8 — Karşılaşılan Zorluklar & Çözümler *(Koyu Zemin `#23334B` · Sol Görsel Kriz/Çözüm Şeridi + Sağ Başlık & 3 Madde)*
- **Başlık:** `KARŞILAŞILAN ZORLUKLAR VE ÇÖZÜMLER`
- **Ekrandaki Maddeler:**
  - **10 sn Gecikme → 7 ms:** `.local` DNS donması ve ARP taşması; sıfır kuyruk UDP + 24'lü blok keşifle çözüldü.
  - **Firewall OTA Engeli:** Ters TCP engeli ve tek slot sınırı; `min_spiffs.csv` + giden HTTP Push OTA ile aşıldı.
  - **Donanım & Ağ Kararlılığı:** Yanan ESP32-U yerine C3 SuperMini, `ehekim` ağ kilidi ve 100 Hz servo rampası kuruldu.
- **Konuşmacı Notları:** En çok öğrendiğimiz kısım sahadaki gerçek sorunlar oldu. İlk sürümde W tuşuna basınca 10 saniye gecikme yaşıyorduk, Windows Güvenlik Duvarı kablosuz OTA'yı kesiyordu ve kartlar başka hotspot'a kaçıyordu. Hepsini kök nedenine inip çözdük; artık şasi tamamen kapalıyken bile iki karta kablosuz kod atabiliyoruz.

---

### Slayt 9 — Pratik Fayda ve Gelecek Vizyonu *(Açık Zemin `#EAE8DF` · Sol Yol Haritası Paneli + Sağ Kapanış)*
- **Başlık:** `PRATİK FAYDA VE SONRAKİ ADIMLAR`
- **Ekrandaki Maddeler:**
  - **Günlük Masa Asistanı:** Eller serbest PC kontrolü, çalışma/odak modu, belge okuma ve sözlü quiz.
  - **Açık Eğitim Platformu:** Kablosuz OTA ve modüler yapısıyla robotik–YZ derslerinde geliştirilebilir.
  - **Sonraki Adımlar:** ToF düşme sensörü, çevrimdışı Edge AI, OLED ifade ekranı ve otomatik şarj.
- **Konuşmacı Notları:** Vince bugün masada çalışan, üretkenliği artıran ve insanla fiziksel bağ kuran bir asistan; yarın ise ToF sensörleri, çevrimdışı yapay zekâ ve OLED gözlerle tamamen otonom bir platforma dönüşmeye hazır. Dinlediğiniz için teşekkür ederiz!
