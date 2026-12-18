# 1. Sunum Hazırlanma Kağıdı — Butter Robot (Vince)

> **Proje:** Butter Robot — Masaüstü Sosyal Yapay Zekâ Robotu (**Vince**)
> **Ekip:** Efe Soner Hekim, Adam Aouani, Yusuf Enes Erdoğan, İsmail Eren Çavuşoğlu
> **Program / Sınıf:** Kocaeli Üniversitesi • FOİMYO — Robotik ve Yapay Zeka 2. Sınıf

---

## 1. Sunumun Amacı
- **Ana Mesaj:** Yalnızca ekranda yaşayan klasik dijital asistanları fiziksel bir robot bedenine taşıyarak **gören, duyan, kişiyi tanıyan, mimik yapan ve düşük gecikmeyle tepki veren** erişilebilir bir masaüstü sosyal robot (Butter Robot / Vince) ürettiğimizi kanıtlamak.
- **İkincil Hedef:** Projenin sadece bir "konsept" olmadığını; gerçek çift ESP32 donanımı, 5.5–14 ms kablosuz UDP kontrolü, 30 FPS kamera akışı, güvenlik duvarına takılmayan HTTP OTA ve 70/70 birim testiyle **canlı çalışan bir mühendislik sistemi** olduğunu göstermek.

## 2. Hedef Kitle ve Üslup
- **Hedef Kitle:** Öğretim görevlileri / jüri üyeleri ve sergi ziyaretçileri *(tam jüri ağırlığı: [varsayım/netleştirilecek — akademik değerlendirme mi, genel sergi ziyareti mi])*.
- **Anlatım Tonu:** Özgüvenli, akıcı, sade ve teknik açıdan tutarlı. Slayttaki kısa maddeleri birebir okumak yerine arkasındaki mühendislik mantığını ve yaşanan gerçek sorunları anlat.

## 3. Tahmini Süre ve Zaman Dağılımı
- **Toplam Hedef Süre:** **5–6 dakika** anlatım + **1–2 dakika** canlı demo / soru-cevap *(kesin süre sınırı: [varsayım/netleştirilecek])*.
  - `Slayt 1–2` (Açılış, Fikrin Doğuşu & Problem): **45 sn**
  - `Slayt 3–4` (Çözüm Vizyonu & Sistem Mimarisi): **60 sn**
  - `Slayt 5–6` (Donanım & Yapay Zekâ / Yazılım): **90 sn**
  - `Slayt 7` (Nasıl Çalışır & Canlı Ölçülen Değerler): **45 sn**
  - `Slayt 8` (Karşılaşılan Zorluklar & Mühendislik Çözümleri): **60 sn**
  - `Slayt 9` (Pratik Fayda, Gelecek & Canlı Demo Geçişi): **45 sn**

## 4. Anlatım Akışı (Hikâye Omurgası)
1. **Kanca (Problem):** Bugün sesli asistanlar sadece bir hoparlör ya da ekran; karşısında kimin oturduğunu görmüyor, fiziksel tepki vermiyor.
2. **Fikir:** "Rick and Morty'deki Butter Robot" esprisinden yola çıkıp gerçekten masada yaşayan, yardımcı olan ve karakteri olan **Vince**'i inşa ettik.
3. **Mimari:** "Tek beyin + iki kablosuz sinir ucu" (PC'de Gemini + OpenCV; kafada ESP32-CAM göz; gövdede ESP32-C3 palet ve 0°–90° servo).
4. **Mühendislik Kanıtı:** Gerçek sayılar (`~7–11 ms` UDP, `30 FPS`, `5.8 sn` HTTP OTA, `70/70` test) ve karşılaştığımız gerçek saha krizleri (10 sn ping, Firewall OTA engeli, WiFiMulti kaçağı).
5. **Final:** Pratik fayda + gelecek yol haritası + **canlı robot demosu**.

## 5. Dikkat Edilmesi Gereken Kritik Noktalar
- **Teknik Tutarlılık:** Servo açısını konuşurken mutlaka **`45°–90°` mekanik kilit (`90°` tam dik göz teması / açılış açısı, `0°` donanımsal yasak)** ve **100 Hz yumuşak rampa** detayını doğru ver; "180 derece dönüyor" deme.
- **Güvenlik Vurgusu:** Masadan düşme / kontrolsüz sürüş sorusu gelirse **5 saniyelik donanım watchdog'u**, **SafetyFilter** ve **ArUco sınır koruma katmanı**ndan bahset.
- **Dürüstlük:** Henüz yapılmamış özellikleri (ToF düşme sensörü, OLED gözler, tamamen çevrimdışı Edge AI) "yaptık" diye değil, net biçimde **Gelecek Çalışmalar** olarak sun.
- **Ağ Hazırlığı (Çok Kritik):** Sunumdan 5 dk önce **`ehekim` hotspot'u** açık olsun; laptop ve iki ESP32 kartının (`192.168.64.74` ve `192.168.64.108`) bağlı olduğunu doğrula.

## 6. 2 Dakikalık Hızlı Prova & Canlı Demo Kontrol Listesi
- [ ] `ehekim` hotspot açık, pil anahtarı açık, robot düz ve kenardan uzak bir masa noktasında (`90°` dik açılış).
- [ ] Masaüstünden `Vince` uygulaması açık; mikrofon/hoparlör ses düzeyi test edildi.
- [ ] Canlı demo için 4 kısa sesli komut hazır:
  1. *"Vince uyan, gözlerimin içine bak!"* (`look_at_me`: `90°` dik bakış + paletle yüze hizalama)
  2. *"Kendinin farkında mısın, bedeninin durumu ne?"* (`body_status` canlı telemetri)
  3. *"Elimdekine bak ve bunu öğren!"* (`see_world` + `learn_visual` kalıcı hafıza)
  4. *"Bize bir şov yap / dans et!"* (`emote('dance')` ile 90°–60° koreografi)
- [ ] **Yedek Plan (B Planı):** Salon gürültüsünde ses algılanmazsa `AYARLAR → 04 GELİŞTİRİCİ` ekranından `WASD + E` ile sıfır gecikmeli canlı manuel sürüş ve kafa hareketi göster.
