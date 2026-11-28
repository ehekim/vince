# VINCE — Masaüstü Robot & Kişisel Asistan

Kurulumsuz, siyah konsol penceresi açmayan, koyu/açık temalı HTML/Canvas kontrol paneli ve Windows sistem tepsisi desteğine sahip sesten sese masaüstü robot asistanı.

## Kullanım (Son Kullanıcı)
1. Masaüstündeki **`Vince`** kısayolundan veya **`Vince\Vince.exe`** dosyasından uygulamayı başlatın (aynı anda yalnızca tek örnek açılır).
2. İlk açılışta gelen kurulum ekranında **Gemini API Key** alanını doldurun (Spotify ve EVREN opsiyoneldir).
3. **Ayarlar → 03 Audio & Hardware** altından mikrofon/hoparlör cihazınızı ve varsa Arduino/ESP32 seri portunuzu seçebilirsiniz.
4. **"Okey — Kaydet ve Vince'i Başlat"** butonuna basın — Vince hazır!
5. Uyku modundayken varsayılan uyandırma kelimeleri (**`"vince"`**, `"Uyan"`, `"İşimiz Var"`) ile uyandırabilir, pencereyi kapattığınızda sistem tepsisinden arka planda dinlemeye devam etmesini sağlayabilirsiniz.

## Geliştiriciler İçin (.venv Kurulumu, Test ve .exe Derleme)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller pytest pytest-asyncio
.\.venv\Scripts\python.exe -m pytest -v
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```
Derlenen paket `dist\Vince\` klasörüne çıkar ve masaüstündeki `C:\Users\Efe Soner Hekim\Desktop\Vince` klasörü ile masaüstü kısayolunu mevcut `.env`, `config.yaml`, `karakter.txt`, `hafiza.txt` ve `data/` dosyalarınızı koruyarak otomatik günceller.
