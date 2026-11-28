# VINCE — A'dan Z'ye AI Devir & Mimari Dokümantasyonu

> **Bu belgenin amacı:** VINCE projesini devralacak herhangi bir yapay zeka asistanının (Antigravity, Claude, Gemini, GPT, Cursor vb.) estetik tercihlerden en ince Win32/PyInstaller/DSP teknik ayrıntılarına kadar **her şeyi tek seferde eksiksiz anlamasını** sağlamak.

---

## 0. Yeni AI İçin İlk Talimatlar (Bootstrap & Kırmızı Çizgiler)

1. **Kullanıcı Tercihleri:**
   - Kullanıcı **Efe** ile Türkçe iletişim kur (samimi, net, gereksiz dolgusuz).
   - **ASLA** kullanıcıdan PowerShell veya terminal komutu çalıştırmasını isteme: testleri (`pytest`) ve `.exe` derlemesini (`build_exe.ps1`) doğrudan kendin çalıştır.
   - Masaüstünde geçici/kalıntı klasör veya dosya bırakma (ör. yalnızca çalışma dizini gereksinimi için açılan geçici klasörleri işlem sonunda mutlaka sil ve masaüstünde yalnızca kullanıcının kendi `Desktop\Vince` ve `Desktop\Vince.lnk` öğeleri kalsın).
2. **Sıfır-Şişkinlik (Zero-Bloat) Kuralı:**
   - `torch`, `torchaudio`, `faster_whisper`, `onnxruntime`, `scipy`, `matplotlib`, `tkinter` gibi ağır bağımlılıklar **bilinçli olarak hariç tutulmuştur** (`build_exe.ps1`). Tüm DSP/VAD/jest analizleri saf `NumPy` + stdlib + hafif saf-Python paketlerle (`pypdf` vb.) yazılmalıdır.
3. **Estetik Kırmızı Çizgiler:**
   - Monokrom donanım/laboratuvar estetiğini koru.
   - `--accent` (`#FF4D3D`) **yalnızca** aktif canlı nokta (`#live-view .live-dot.AWAKE/SPEAKING`), 3B spektrum dağının en tepe %5 zirveleri (`CORAL_QUOTA`) ve oynat/başlat vurgusunda kullanılır; sıradan butonlara, rozetlere veya kart kenarlıklarına yayma.
   - Light mod **asla** saf `#FFFFFF` olmamalıdır; sıcak kırık beyaz (`#E5E2DA` / `#EFECE5`) korunmalıdır.
4. **Değişiklik Sonrası Zorunlu Döngü:**
   - Kod değiştirdikten sonra mutlaka `python -m compileall -q vince run_app.py tests` + `python -m pytest -v` (hepsi yeşil) çalıştır ve ardından `powershell -ExecutionPolicy Bypass -File .\build_exe.ps1` ile [Vince.exe](file:///C:/Users/Efe%20Soner%20Hekim/Desktop/Vince/Vince.exe) paketini güncelle.

---

## 1. Proje Kimliği ve Dizin Haritası

- **Proje Adı:** `VINCE` (Python paketi ve tüm dosya/DB/log adları `vince` olarak standardize edilmiştir).
- **Hedef Platform:** Windows 10/11 (x64), Python `3.13.17`, Edge WebView2 tabanlı masaüstü uygulaması + isteğe bağlı Arduino/ESP32 fiziksel robot köprüsü.
- **Konumlar:**
  - **Kaynak Depo (Kod):** `C:\Users\Efe Soner Hekim\Documents\Vince_Yedek\Vince_Kaynak`
  - **Çalıştırılan Masaüstü Paketi:** `C:\Users\Efe Soner Hekim\Desktop\Vince\Vince.exe` (ve masaüstü kısayolu `Desktop\Vince.lnk`)
  - **Otomatik Yedek Kopya:** `C:\Users\Efe Soner Hekim\Documents\Vince_Yedek\Vince_Uygulama\Vince.exe`

### Frozen (`.exe`) ve Dev Modu Yol Ayrımı (`vince/config.py`)

PyInstaller `--onedir --windowed` yapısında **iki ayrı kök kavramı** kritik öneme sahiptir:

| Sabit | Geliştirme Modu | Frozen (`Vince.exe`) Modu | İçerdiği Dosyalar |
|---|---|---|---|
| `ROOT_DIR` | `VINCE_HOME` veya kaynak kök | `Path(sys.executable).parent` (`Vince.exe` yanı) | `.env`, `config.yaml`, `karakter.txt`, `hafiza.txt`, `data/vince.db`, `data/vince.log`, `data/spotify_cache.json` |
| `BUNDLE_DIR` | `ROOT_DIR` | `sys._MEIPASS` (`_internal/`) | `vince/ui/index.html`, `vince/ui/vince.ico`, `vince/ui/icon_source.jpg` |
| `DATA_DIR` | `ROOT_DIR / "data"` | `Vince.exe` yanındaki `data/` | Kalıcı SQLite DB, log ve Spotify OAuth token önbelleği |

> Bu sayede `build_exe.ps1` her yeni derlemede `Desktop\Vince` içindeki `.env`, `config.yaml`, `karakter.txt`, `hafiza.txt` ve `data/` klasörünü `$env:TEMP\vince_deploy_bak` üzerinden otomatik yedekleyip geri yükler; kullanıcının ayarları ve hafızası asla silinmez.

### Dosya ve Modül Haritası

```text
Vince_Kaynak/
├── run_app.py                     # Giriş noktası (--minimized / --mini CLI bayrağı parser -> launch_app)
├── build_exe.ps1                  # .venv kurulumu, generate_icon.py, PyInstaller --onedir build, güvenli deploy
├── generate_icon.py               # icon_source.jpg -> 256px 4x-supersampled oval köşeli vince.ico (5 boyut)
├── config.yaml                    # Merkezi ayarlar (kullanıcıya özel YAML)
├── .env.example                   # GEMINI_API_KEY, EVREN_API_KEY, SPOTIFY_CLIENT_ID şablonu
├── pyproject.toml                 # Paket meta verisi, pytest ayarları
├── requirements.txt               # 12 runtime Python bağımlılığı
├── tests/
│   └── test_vince.py              # Birim testleri (saf-Python + Win32 + UI DOM/config doğrulamaları)
└── vince/
    ├── config.py                  # DEFAULT_CONFIG, load_config/cfg, utf-8 stdout/stderr, RotatingFileHandler (5MBx3)
    ├── persona.py                 # Normal Vince + WORK_KARAKTER çift kişilik prompt üreteci, karakter.txt & hafiza.txt
    ├── live_engine.py             # Çekirdek asyncio motoru (Uyku 0-kredi <-> Gemini Live <-> Çalışma Modu + _wellness_loop)
    ├── core/
    │   └── state.py               # AssistantState enum (SLEEPING, AWAKE, SPEAKING, ALARM) & StateMachine
    ├── audio/
    │   ├── capture.py             # 16kHz / 512 frame (32ms) int16 mikrofon akışı, ses cihazı listeleme/çözme
    │   ├── speaker.py             # 24kHz / 960 frame (40ms) callback PCM çıkışı + synthesize_cue (NumPy SFX)
    │   ├── levels.py              # 48 logaritmik frekans bandı FFT spektrum + input/output RMS (lock-free atama)
    │   ├── vad.py                 # SileroVAD (sıfır-torch saf NumPy adaptif RMS + noise floor + 3.5s max utterance)
    │   ├── stt.py                 # EvrenSTT (qwen3-asr-1.7b) + GeminiFlashSTT fallback + preferred-model önbelleği
    │   ├── wakeword.py            # Türkçe normalize_tr, çoklu varyant/ek ifade ("vince", "vins", "wince", "Uyan", "İşimiz Var")
    │   └── gestures.py            # Saf NumPy GestureDetector (çift alkış -> Çalışma Modu, parmak şıklatma -> snap_apps + auto_tile)
    ├── tools/
    │   ├── registry.py            # 44 Gemini tool şeması, MAIN_LOOP_TOOLS / SEQUENTIAL_TOOLS, kritik onay filtresi
    │   ├── desktop_agent.py       # DPI-aware Win32 SendInput/PostMessage, ekran görme (see_screen), pencere yönetimi, arrange_windows
    │   ├── pc.py                  # open_app_or_url, close_app, YouTube oynatma, media_control (Core Audio), system_info, PowerShell
    │   ├── internet.py            # Open-Meteo hava, çoklu yedekli web araması, Google News RSS, sayfa okuma, döviz/kripto (256-slot TTL)
    │   ├── spotify.py             # Spotify Web API PKCE + masaüstü pencere başlığından çalan şarkı yedek okuması (4s cache)
    │   ├── productivity.py        # SQLite WAL TodoStore (todos, reminders, conversations max 2000) & async TaskScheduler
    │   ├── routines.py            # gunaydin, odak, sunum, iyi_geceler ve config.yaml custom makroları
    │   ├── hardware.py            # RobotController + SafetyFilter + MockRobot / SerialRobot (M,l,r,ms | H,angle | S)
    │   ├── documents.py           # PDF (pypdf) + DOCX (zipfile/XML) + TXT/MD/kod okuma, arama & sözlü study_quiz oturumu
    │   └── wellness.py            # FocusHealthMonitor: Win32 idle/aktif pencere/RAM/pil telemetrisi, mola/pil/RAM uyarıları
    └── ui/
        ├── app.py                 # PyWebView (Edge WebView2) köprüsü VinceBridge, ana pencere + #mini kare pencere yaşam döngüsü
        ├── tray.py                # Saf Win32 ctypes SystemTray, tek-örnek Mutex, global kısayol, HKCU Run autostart
        ├── index.html             # Tek dosyalı brutalist UI: Live View + Setup View + #mini-shell + tüm Canvas/SVG/JS mantığı
        ├── icon_source.jpg        # Butter Robot portre görseli (gömülü ikon ve maskot temeli)
        └── vince.ico              # generate_icon.py çıktısı çok boyutlu Windows ikonu
```

---

## 2. Estetik Felsefe, Tasarım Sistemi ve UI/UX Kuralları

### Görsel Kimlik
- **Tarz:** Brutalist-minimalist teknik donanım arayüzü ("hardware telemetry HUD"). Cam efekti (glassmorphism), renkli gradyanlar veya pastel kartlar **kullanılmaz**.
- **Yüzeyler:** İnce hairline kenarlıklar (`1px solid var(--border)`), aktif kartlarda ve mini pencerede **köşe L-köşebentleri** (`::after` üzerinde 4 köşe CSS `linear-gradient` braketi, `10px × 1.5px`), hafif iç üst ışık (`inset 0 1px 0 var(--shadow-hi)`) ve derinlik gölgesi.
- **Tipografi:** `--mono: 'Cascadia Mono', 'Consolas', 'Courier New', monospace`. Etiketler büyük harf, geniş `letter-spacing` (`1.0px` – `7px`), okunabilir hiyerarşi.
- **Maskot ("Butter Robot"):** `icon_source.jpg` robot portresi, `#robot-rig` içerisinde tema-duyarlı CSS filtreleriyle (`dark`: `contrast(1.4) brightness(0.95)` + `mix-blend-mode: screen`; `light`: `invert(1)` + `mix-blend-mode: multiply`) arka planla bütünleşir. Üzerinde senkron SVG katmanları yer alır:
  - `#lens-lid-top` / `#lens-lid-bot`: Standby'da göz kırpma (`is-blinking`), Sleep'te kapalı yay göz (`path d="M 24 61 L 31 65 L 49 65 L 56 61"`).
  - `#robot-listen-ring`: Dinlerken kesikli fokus halkası + dönen `lensFocus` halkası.
  - `.fx-speaking`: Konuşurken ses şiddetine göre `rmb-0..4` çubuk ağız animasyonu + `--speak-bob`/`--speak-tilt` + ses dalgası yayları.
  - `#robot-zzz`: Uyurken yükselen üçlü `Z` animasyonu (`zFloat`).

### Tam Renk Tokenları (`vince/ui/index.html` CSS `@property` + `:root`)

Tema geçişi `300ms ease` (`:root.theme-ready`) ile akıcı gerçekleşir; `localStorage('vince_theme')` yoksa işletim sistemi teması, kullanıcı seçerse `config.yaml -> ui.theme` kalıcı kaydedilir.

| CSS Değişkeni | Dark Mod (`:root`) | Light Mod ("Kırık Beyaz" `:root[data-theme="light"]`) | Rol |
|---|---|---|---|
| `--bg` | `#0A0A0A` | `#E5E2DA` | Ana arka plan (kesinlikle saf beyaz değil) |
| `--surface` | `#0E0E0E` | `#EFECE5` | Kart, çekmece ve mini widget yüzeyi |
| `--fg` | `#FFFFFF` | `#1A1917` | Ana metin, aktif buton dolgusu |
| `--fg-dim` | `rgba(255, 255, 255, 0.45)` | `rgba(26, 25, 23, 0.54)` | İkincil etiket ve ipuçları |
| `--line` | `rgba(255, 255, 255, 0.20)` | `rgba(26, 25, 23, 0.22)` | Buton/rozet ince çizgileri |
| `--border` | `rgba(255, 255, 255, 0.08)` | `rgba(26, 25, 23, 0.11)` | Kart iç sınırları |
| `--border-strong` | `rgba(255, 255, 255, 0.14)` | `rgba(26, 25, 23, 0.18)` | Aktif kart ve mini çerçeve |
| `--corner-bracket` | `rgba(255, 255, 255, 0.60)` | `rgba(26, 25, 23, 0.58)` | Köşe braketleri |
| `--accent` | `#FF4D3D` | `#FF4D3D` | **Kısıtlı Mercan Vurgusu** |
| `--on-accent` | `#0A0A0A` | `#F4F1EA` | Accent zemin üzeri metin |

> **Mercan (`#FF4D3D`) Karantinası:** Başlat/Durdur birincil eylem butonu (`.ctrl-btn.primary-action`), canlı durum noktası (`AWAKE`/`SPEAKING`), 3B spektrum dağının en tepe %5 noktası (`CORAL_QUOTA`) ve müzik/çalma durumu dışında UI'da **hiçbir yere** renkli vurgu eklenmez.

### Arayüz Yüzeyleri (3 Görünüm Tek `index.html` İçinde)

1. **`#live-view` (Ana Panel — `1180×780`, min `980×660`):**
   - **Sol Kolon (`1.35fr`) — `01 VOICE SPECTRUM`:**
     - `#terrain` üzerinde **izometrik 3B nokta-matris dağ** (`ROWS = 36`, `COLS = 76` = `2736` nokta `<= 3000` performans sınırı; offscreen `isoCanvas` ızgara önbellekli). `CORAL_QUOTA = floor(2736 * 0.05) = 136` zirve mercan renginde.
     - Altında `74px` `#strip` yatay spektrum bandı (`48` frekans çubuğu) ve köşe HUD metinleri.
   - **Sağ Kolon (`1.25fr`):**
     - **Primary Kart (`02 AGENT & CONTROLS`):** Butter Robot yüzü, canlı durum (`STANDBY` / `SLEEPING...` / `LISTENING...` / `SPEAKING...`), kompakt sistem sağlığı satırı (`#sys-info` — düşük pil veya yüksek RAM uyarısı yanıp sönen `warn-ico` ile), `#hw-line` (`HW: MOCK` / `COM3`, `#focus-badge` ör. `ODAK 12/50 DK`, seri yeniden bağlan), `#mode-line` (Çalışma Modunda `ÇALIŞMA MODU · HAZIR` + tek tık `ÇIK` butonu) ve ızgara kontroller (`▶ BAŞLAT`, `☀ UYANDIR / ☾ UYUT`, `MİKROFON`, `AYARLAR`).
     - **Eğlence Kartı (`03 MEDIA & SPOTIFY`):** Dönen pikap vinil diski Canvas'ı (`drawVinyl`), parça/sanatçı bilgisi ve Spotify/medya butonları.
     - **Sohbet & Komut Kartı (`04 TRANSCRIPT & INPUT`):** `#chat` (mesaj arama `Ctrl+F`/buton, geçmişi temizle, Masaüstüne Markdown dışa aktar, kritik araç onay banner'ı `#confirm-banner` ile 5 saniyelik iptal geri sayımı) + `#cmd-input` (`ArrowUp`/`ArrowDown` komut geçmişi).
   - **Sağdan Kayan Çekmece (`.drawer`, 4 sekme):** `KARAKTER` (`karakter.txt`), `HAFIZA` (`hafiza.txt`), `TODOS` (SQLite görevler), `RUTİNLER` (`GUNAYDIN`, `ODAK`, `SUNUM`, `İYİ GECELER` + `WORK 65/35` / `SPLIT 50/50`).
   - **Footer:** Aktif uyandırma kelimeleri + global kısayol göstergesi (`WAKE: ... | CTRL+SHIFT+V`).

2. **`#setup-view` (Ayarlar Ekranı):**
   - Pencerelerin taşma/iç içe geçme sorununa karşı **üstte 4 sekme barı** (`TÜMÜ`, `01 API`, `02 MODÜLLER`, `03 DONANIM`) + iç kaydırmalı `.setup-scroll` container (`overflow-y: auto`).
   - **01 API:** `GEMINI_API_KEY` (zorunlu), `SPOTIFY_CLIENT_ID` + PKCE `SPOTIFY BAĞLA`, `EVREN_API_KEY`.
   - **02 MODÜLLER:**
     - Normal Vince Sesi (`Puck`, `Charon`, `Kore`, `Fenrir`, `Aoede`) + **Çalışma Modu Sesi** (`#opt_work_voice`, varsayılan `Fenrir`).
     - Uyandırma Kelimesi (`#opt_wake_word`) + Alternatifler (`#opt_wake_variants`) + Global Kısayol (`#opt_hotkey`).
     - **Çalışma Modu Uygulamaları** (`#opt_snap_apps`, ör. `spotify, antigravity, firefox`) + **Mola Hatırlatma (dk)** (`#opt_break_min`, `5..180`, varsayılan `50`).
     - Toggle'lar: Uyku Modu, Barge-In, Canlı Kamera, Tepsiye Küçült, Alt'a Alınca Sağ Altta Mini Robot (`#opt_mini_widget`), Kritik Komut Onayı (`#opt_confirm`), Çift Alkış & Parmak Şıklatma (`#opt_gestures`), Ses Efektleri (`#opt_sfx`), **Proaktif Odak & Sağlık Asistanı** (`#opt_wellness`), **Windows ile Otomatik Başlat** (`#opt_autostart`), **Otomatik Başlangıçta Mini Modda Başla** (`#opt_start_minimized`).
   - **03 DONANIM & SES:** Mikrofon/Hoparlör seçimi, `MOCK`/`SERIAL` (`COM` portu + baud hızı), canlı ses seviyesi barı + VAD eşiği kaydırıcısı + `UYANDIRMA TESTİ` (3 sn kayıt -> STT + eşleşme sonucu) + `ALKIŞ/ŞIKLATMA TESTİ`.

3. **`#mini-shell` (Alt'a Alınca Sağ Alt Köşe Widget'ı — `index.html#mini`):**
   - `168×168` mantıksal piksel (`compute_mini_rect` ile `GetDpiForWindow` fiziksel piksel ölçekli + çalışma alanından `18px` içeride).
   - WinForms `ShowInTaskbar=False`, `TopMost=True` (`native.Invoke` ile UI thread'inde + Win32 `WS_EX_TOOLWINDOW` + `SetWindowPos(HWND_TOPMOST, SWP_NOACTIVATE)`).
   - İmleç üzerinde değilken: durum noktası + `ÇALIŞMA` rozeti + animasyonlu Butter Robot + altta durum metni (`STANDBY`/`SLEEPING`/`LISTENING`/`SPEAKING`).
   - **Hover Kontrol Çubuğu (`.mini-dock`):** Fare widget üzerine gelince durum metni gizlenir, altta 3 monokrom buton görünür:
     - `#mini-btn-wake`: Başlat (`▶`) / Uyandır (`☀`) / Uyut (`☾`) -> `mini_wake_or_start()`
     - `#mini-btn-mic`: Mikrofon Aç/Kapat (ana pencere & tepsiyle çift yönlü senkron) -> `toggle_mute()`
     - `#mini-btn-work`: Çalışma Modu (`ÇM`) aç/kapat (uykudan veya kapalıyken doğrudan Çalışma Modunu başlatır) -> `set_work_mode(...)`
   - Tüm butonlarda `onmousedown="event.stopPropagation()"` ve `ondblclick="event.stopPropagation()"` vardır; böylece PyWebView `easy_drag` ve çift tıkla ana pencereyi büyütme (`restoreFromMini`) ile çakışmaz.

---

## 3. Kişilik Mimarisi, Sesler ve Çift Mod İzolasyonu (`vince/persona.py`)

Vince iki kesin ayrılmış kişiliğe sahiptir ve her ikisi de sese gideceği için **asla** markdown, emoji, `*`, madde imi veya parantez kullanmaz; doğal İstanbul Türkçesi vurgusuyla konuşur:

1. **Normal Vince (`mode="normal"`):**
   - `ROOT_DIR / "karakter.txt"` dosyasından canlı okunur (varsayılan: zeki, doğal, sıcak, özgüvenli kişisel PC asistanı).
   - `hafiza.txt` + güncel Türkçe tarih/saat (`_now_tr`) + bekleyen görevler (`_pending_todos`) sistem promptuna eklenir.
   - Araç zincirleme, dosya/belge/quiz (`read_document`, `study_quiz`), odak sağlığı (`focus_status`), müzik ayrımı (`spotify` vs `media_control`), kapanış ayrımı (`go_to_sleep` vs `system_power`) kurallarını içerir.
2. **Çalışma Modu (`mode="work"`):**
   - `karakter.txt` yerine `WORK_KARAKTER` yüklenir ("efendim" hitabı, seçkin, dingin, disiplinli ve kusursuz İstanbul Türkçesi).
   - `build_config(mode="work")` seçili `gestures.work_voice` sesini kullanır (yoksa ana `gemini.voice`).
   - Mod değişiminde `resume_handle["h"] = None` sıfırlanır, böylece Gemini önceki kişiliğin tonunu taşımaz.
   - **Kritik Test Kuralı (`test_work_mode_persona_isolation`):** `WORK_KARAKTER` veya Çalışma Modu karşılaması/mode promptu içerisinde `"parmak şıklat"`, `"şıklatma"` veya tetik mekaniklerini anlatan ifadeler **asla geçemez** (kullanıcı özellikle Çalışma Modunun arka plan jestlerinden söz etmemesini istemiştir).

---

## 4. Teknoloji Yığını ve Bağımlılıklar

- **Çalışma Zamanı (`requirements.txt` & `pyproject.toml`):**
  - `google-genai>=1.10.0` (Gemini Live `bidiGenerateContent` API + `generate_content` STT/Vision)
  - `pywebview>=5.3` (Windows Edge WebView2 GUI, `js_api` köprüsü)
  - `sounddevice>=0.5.1` (PortAudio callback audio I/O)
  - `numpy>=1.26.0` (VAD, Jest FFT/ZCR/spektrum, ses sentezi, 48-bant FFT seviyeler)
  - `httpx>=0.27.0` (Evren STT, hava/kur/haber/web scraping; ortak istemci ömrü)
  - `pyyaml>=6.0`, `python-dotenv>=1.0.0`
  - `ddgs>=7.0.0` (DuckDuckGo web araması)
  - `spotipy>=2.24.0` (Spotify PKCE)
  - `pyserial>=3.5` (Arduino/ESP32 UART)
  - `pillow>=10.0.0` (İkon üretimi + `ImageGrab` ekran yakalama + JPEG ölçekleme)
  - `pypdf>=5.0.0` (Saf-Python PDF metin çıkarımı)
- **Geliştirme/Derleme:** `pyinstaller`, `pytest`, `pytest-asyncio`
- **Bilerek Dışlananlar (`--exclude-module` in `build_exe.ps1`):** `torch`, `torchaudio`, `torchvision`, `faster_whisper`, `ctranslate2`, `onnxruntime`, `av`, `matplotlib`, `scipy`, `pytest`, `tkinter`.

---

## 5. Çekirdek Çalışma Zamanı, Ses Pipeline'ı ve Akustik DSP

### Thread ve Süreç Mimarisi
1. **Tek Örnek Kilidi (`acquire_single_instance`):** Windows Named Mutex (`Local\VinceDesktopAssistantSingleInstance`). İkinci bir `Vince.exe` açılırsa `FindWindowW` + `PostMessageW(_WM_SHOW_EXISTING)` ile mevcut pencereyi öne getirip sessizce kapanır.
2. **Ana Thread:** PyWebView WinForms + Edge WebView2 olay döngüsü (ana pencere + gizli/topmost `#mini` penceresi).
3. **Tepsi Thread (`SystemTray`):** Saf Win32 `ctypes` gizli penceresi; sağ tık bağlam menüsü, tooltip güncellemesi, balon bildirim (`Shell_NotifyIconW` / `_NIF_INFO`), küresel kısayol (`RegisterHotKey` — varsayılan `Ctrl+Shift+V`).
4. **Canlı Motor Thread (`live_engine.run_live`):** Kendi `asyncio` olay döngüsünü koşar (`stop_event`, `wake_event`, `sleep_event`, `mode_queue`, `text_queue`, `mute_flag`).

### Yaşam Döngüsü ve Sıfır-Kredi Uyku Modu
1. **Uyku (`AssistantState.SLEEPING`, 0 Gemini Live kredisi):**
   - `AudioCapture` 16 kHz / 512 frame (32 ms) int16 PCM okur.
   - `SileroVAD` adaptif gürültü tabanı (`noise_floor * 2.6`, min `0.015`, maks süre `max_utterance_s=3.5s`) ile söz öbeğini keser.
   - `EvrenSTT` (`EVREN_API_KEY` varsa `qwen3-asr-1.7b`, yoksa `GeminiFlashSTT` önbellekli model deneme listesiyle) metne çevirir.
   - `WakeWordDetector` Türkçe normalizasyon (`çğıöşü -> cgiosu`) ve kelime sınırı (`\b...\b`) ile uyandırmayı (`vince`, `vins`, `wince`, `Uyan`, `İşimiz Var`) + varsa aynı cümledeki komutu yakalar.
   - **Paralel Uyandırma Kaynakları (`asyncio.wait FIRST_COMPLETED`):** Sesle uyandırma, Çift Alkış (`"work"` modu), `mode_queue` (`#mini-btn-work` doğrudan `"work"` açabilir), `text_queue` (sohbet kutusundan yazılı komut), `wake_event` (buton/hotkey), `stop_event`.
2. **Aktif Gemini Live Oturumu (`AWAKE` / `SPEAKING`):**
   - `Speaker` 24 kHz int16 çıkış verir (`blocksize=960` = 40 ms). `barge_in=False` ise hoparlör susup `echo_tail_s` (`0.45s`) dolana dek mikrofondan sıfır PCM gider (yankı önleme) ve `GestureDetector.reset_transient()` tetiklenir.
   - `ContextWindowCompressionConfig(SlidingWindow)` + `SessionResumptionConfig` aktif.
   - **Araç Yürütme Politikası:**
     - Tek LLM turunda birden fazla araç çağrısı gelirse **kritik olmayan araçlar `asyncio.gather` ile paralel** çalışır.
     - Kritik araç (`describe_critical_tool`: `system_power` [cancel_shutdown hariç], `close_app`, veya `_RISKY_CMD_RE` eşleşen `run_pc_command`) GUI üzerinde **5 saniyelik iptal edilebilir onay banner'ına** (`confirm_req`) takılır; iptal edilmezse otomatik onaylanır (`confirm_critical_tools=True` ise) ve seri yürütülür.
     - `MAIN_LOOP_TOOLS` (zamanlayıcı/hatırlatıcı/pomodoro/todo/robot/uyku/mod/hafıza/quiz/focus) ana loop'ta; G/Ç, ağ, ekran ve PDF/DOCX okuma araçları thread executor'da koşar.
   - **Arka Plan Görevleri:** `sender`, `receiver`, `watchdog` (sessizlik zaman aşımı `90s` + mod/uyku kontrolü), `text_sender`, isteğe bağlı `_camera_sender` (`fps=1.0`, `width=640`, çoklu kamera desteği), `_sync_mute` (100 ms) ve `_wellness_loop` (30 sn).

### Saf NumPy Akustik Jest & SFX DSP
- **`GestureDetector` (`vince/audio/gestures.py`):**
  - Sessizlik hızlı-yolu: ham genlik eşik altındaysa pahalı `np.fft.rfft` hiç çağrılmaz (`spec_calls == 0`).
  - Örnek-tabanlı izole saatler (`_clap_clock_s`, `_snap_clock_s`), önbellekli Hanning/frekans maskeleri (`_fft_cache`).
  - **Çift Alkış (`double_clap`):** `>= 850 Hz` merkez frekanslı, kısa (`< 130 ms`), yüksek yüksek-frekans oranlı 2 darbe (`0.14s .. 0.75s` arası) -> Çalışma Modunu açar.
  - **Parmak Şıklatma (`snap`):** `>= 1500 Hz` merkezli keskin tek darbe (`0.65s` soğuma); yalnızca Çalışma Modunda aktif olup `gestures.snap_apps` listesini (`spotify`, `antigravity`, `firefox`) sırayla açar ve son uygulamadan `1.8s` sonra `auto_tile=True` ise pencereleri otomatik 65/35 (`arrange_windows`) dizer.
- **SFX (`synthesize_cue` in `speaker.py`):** Temel + 2. harmonik (%18) ve `8 ms` cosine fade-in/fade-out ile `wake`, `work`, `snap`, `sleep`, `alarm` PCM chimes üretir ve `_CUE_CACHE` içinde saklar (`audio.sfx_enabled` ile aç/kapat).

---

## 6. Tam Araç Kataloğu (44 Araç — `vince/tools/registry.py`)

`*` işareti `MAIN_LOOP_TOOLS` kümesini, `[ONAY]` kritik 5 sn kullanıcı onayına tabi araçları belirtir.

| Kategori | Araç Adı | İşlev / Önemli Parametreler |
|---|---|---|
| **Zaman & Görev** | `set_reminder`* | `minutes`, `text` — Sesli alarm kurar (SQLite kalıcı) |
| | `reminders`* | `action` (`list`/`cancel`/`cancel_all`), `id` |
| | `set_timer`* | `minutes` — Geri sayım sayacı |
| | `pomodoro`* | `action` (`start`/`stop`/`status`) — 25/5 Pomodoro |
| | `todo`* | `action` (`add`/`list`/`complete`/`remove`), `text`, `id` |
| **Belge & Çalışma** | `read_document` | `path_or_name`, `mode` (`summary`/`read`/`search`/`info`), `page_start`, `page_end`, `query` — PDF/DOCX/TXT/MD/kod |
| | `study_quiz`* | `action` (`start`/`record`/`status`/`stop`), `path_or_name`, `count`, `difficulty`, `correct`, `topic` |
| | `focus_status`* | `reset` — Odak süresi, ön plan uygulama, RAM/pil raporu |
| **Fiziksel Robot** | `move`* | `direction` (`forward`/`back`/`left`/`right`/`stop`), `duration_ms` |
| | `tilt_head`* | `angle` (`0..180`) |
| | `emote`* | `type` (`happy`/`sad`/`surprised`/`angry`/`idle`) |
| **İnternet** | `get_weather` | `city` — Open-Meteo anlık + günlük Türkçe tahmin |
| | `web_search` | `query` — DuckDuckGo araması |
| | `get_news` | `topic` — Google News TR RSS başlıkları |
| | `fetch_webpage` | `url` — Sayfa metnini temizleyip okur |
| | `get_finance` | `asset` — USD/EUR/GBP/CHF/JPY + BTC/ETH/SOL canlı fiyat |
| **Medya** | `spotify` | `action` (`open`/`play`/`pause`/`resume`/`play_pause`/`next`/`prev`/`now_playing`/`set_volume`/`volume_up`/`volume_down`), `query`, `volume` |
| | `youtube_play` | `query` — YouTube arayıp tarayıcıda oynatır |
| | `media_control` | `action` (`play_pause`/`next`/`prev`/`stop`/`volume_up`/`volume_down`/`mute`), `steps` |
| **Masaüstü & Otomasyon** | `open_app` | `target`, `query` — Uygulama, dosya veya URL açar |
| | `close_app` **[ONAY]** | `name` — Çalışan uygulamayı kapatır |
| | `see_screen` | `question` — Ekranı yakalar ve Vision modeli + canlı imge kanalıyla koordinat/içerik analiz eder |
| | `mouse_action` | `action` (`click`/`double_click`/`right_click`/`move`/`scroll`), `x`, `y`, `amount` |
| | `type_text` | `text`, `press_enter` — Unicode/Türkçe karakter destekli Win32 yazma |
| | `keyboard_shortcut` | `keys` (`ctrl+w`, `alt+tab`, `win+d`, `k`, `f5` vb.) |
| | `clipboard` | `action` (`read`/`write`), `text` |
| | `list_windows` | Açık görünür pencereleri listeler |
| | `window_control` | `action` (`focus`/`minimize`/`maximize`/`restore`/`close`), `title` |
| | `arrange_windows` | `layout` (`work` 65/35, `split` 50/50, `left`/`right`/`top`/`bottom`/`focus`), `left`, `right`, `minimize`, `target` |
| | `selected_text` | `action` (`read`/`replace`), `text` — Seçili metni ekran görüntüsü almadan okur/değiştirir |
| | `run_routine` | `name` (`gunaydin`, `odak`, `sunum`, `iyi_geceler`, `liste` veya custom) |
| | `screen_brightness` | `level` (`0..100`) — WMI/Monitör parlaklık ayarı |
| | `take_screenshot` | `filename` — Masaüstüne PNG kaydeder |
| | `camera_app` | `action` (`open`/`close`) — Windows Kamera |
| | `search_files` | `query`, `folder` (`desktop`/`documents`/`downloads`/`user`/yol) |
| **Sistem, Mod & Hafıza** | `system_info` | RAM, disk ve pil durumunu okur |
| | `system_power` **[ONAY]** | `action` (`lock`/`sleep`/`shutdown`/`restart`/`cancel_shutdown`) |
| | `go_to_sleep`* | Vince'i 0-kredi uykuya alır (PC'yi kapatmaz) |
| | `set_work_mode`* | `enabled` (`true` -> Çalışma Modu, `false` -> Normal Vince) |
| | `remember`* | `note` — `hafiza.txt` dosyasına kalıcı not ekler |
| | `list_directory` | `path` |
| | `read_file` | `path` |
| | `write_file` | `path`, `content`, `append` |
| | `run_pc_command` **[ONAY*]** | `command` — PowerShell komutu (`*` yalnızca `_RISKY_CMD_RE` eşleşirse onay ister) |

---

## 7. Alt Sistem Mimarisi (Detaylar)

### 7.1 SQLite WAL Deposu (`vince/tools/productivity.py`)
- Veritabanı: `data/vince.db` (`PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, bağlam yöneticili temiz kapanış).
- Tablolar:
  - `todos(id, text, completed, created_at)`
  - `reminders(id, text, due_at, is_active, created_at)` — başlangıçta kaçırılmamış aktif hatırlatıcılar otomatik geri yüklenir (`restore_pending_reminders`).
  - `conversations(id, kind, text, created_at)` — maksimum `2000` satır tutulur (`rid % 25 == 0` temizlik), Desktop'a `.md` olarak dışa aktarılabilir.

### 7.2 Belge Okuma & Sözlü Quiz Modu (`vince/tools/documents.py`)
- **Formatlar:** `.pdf` (`pypdf.PdfReader`, şifresiz/boş-parola decrypt), `.docx` (saf stdlib `zipfile` + `xml.etree.ElementTree` paragraf + tablo hücresi çıkarımı), ve 18 metin/kod uzantısı (`.txt`, `.md`, `.markdown`, `.rst`, `.tex`, `.csv`, `.tsv`, `.json`, `.yaml`, `.yml`, `.ini`, `.cfg`, `.log`, `.py`, `.js`, `.ts`, `.html`, `.css`, UTF-8-SIG / UTF-8 / cp1254 / latin-1 fallback).
- **Akıllı Yol Bulma (`resolve_document_path`):** Tam yol yoksa `Desktop`, `Documents`, `Downloads`, `OneDrive/Desktop`, `OneDrive/Documents`, `DATA_DIR`, `ROOT_DIR` altında maksimum depth=2 (`.venv`, `node_modules`, `.git` hariç) Türkçe-normalize tam ve kısmi ad araması yapar.
- **Önbellek:** En fazla `12` belgelik `OrderedDict` LRU önbelleği (`mtime_ns` + `size_bytes` değişirse otomatik yenilenir).
- **`study_quiz`:** Tek seferde 1 soru, cevabı önden vermeden bekleme, her kullanıcı cevabı sonrası `record(correct=true/false)` ile ilerleme ve sonunda final yüzde/puan özeti veren persistent `QuizSession`.

### 7.3 Proaktif Odak & Sağlık Asistanı (`vince/tools/wellness.py`)
- **Sıfır-API Telemetri (`_get_idle_seconds`, `_get_foreground_process`, `_get_memory_and_battery`):**
  - Win32 `GetLastInputInfo` (32-bit `GetTickCount()` wraparound güvenli)
  - `GetForegroundWindow` -> `GetWindowThreadProcessId` -> `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` -> `QueryFullProcessImageNameW`
  - `GlobalMemoryStatusEx` (`dwMemoryLoad`) & `GetSystemPowerStatus` (`BatteryLifePercent`, `ACLineStatus`, `BatteryFlag` 128/255 yoksa `None`)
- **Mantık (`FocusHealthMonitor.step`):**
  - `idle_sec < idle_reset_sec` (varsayılan `3 dk`) iken kesintisiz `active_streak_sec` artar; `>= break_interval_sec` (`50 dk`) olunca `"break"` uyarısı üretir.
  - Boşta kalma eşiği aşılınca sayaç sıfırlanır.
  - Pil prizde değilken `<= %20` -> `"battery"` uyarısı (şarja takılınca histerezis sıfırlanır).
  - RAM `>= %88` yalnızca **ardışık >= 2 kontrolde** kalıcıysa -> `"ram"` uyarısı (anlık sıçramalarda rahatsız etmez).
  - Tüm uyarılar `cooldown_min=25` dakikalık bekleme süresine tabidir; `live_engine._wellness_loop` 30 saniyede bir kontrol edip `#focus-badge`'i günceller, tepsi bildirimi gösterir ve asistan uyanık/sessizse nazik tek cümlelik sesli hatırlatma yaptırır.

### 7.4 Donanım Köprüsü (`vince/tools/hardware.py`)
- Singleton `hardware.robot = RobotController()`, çalışma anında `reconfigure(mode, port, baud)` ve `reconnect()` destekli.
- `SafetyFilter`: motor hızı `[-255, 255]`, süre `(0, 5000] ms`, servo açısı `[0, 180]°`.
- Seri Protokol: `M,<sol>,<sağ>,<ms>\n`, `H,<açı>\n`, `S\n`.

### 7.5 Sistem Tepsisi, Global Kısayol ve Windows Otomatik Başlatma (`vince/ui/tray.py`)
- `parse_hotkey`: `Ctrl+Shift+V`, `Ctrl+Alt+V`, `F9` vb. (`_MOD_NOREPEAT` destekli).
- Küresel kısayol mantığı (`on_global_hotkey`): `STOPPED` -> başlat & uyandır; `SLEEPING` -> uyandır & sesi aç; `AWAKE` & sessizde -> sesi aç; `AWAKE` -> uykuya al.
- Windows Açılışta Başlatma (`build_autostart_command`, `get_windows_autostart`, `set_windows_autostart`): `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` altında `VinceAssistant` anahtarını yazar/siler; `start_minimized=True` ise `--minimized` argümanı ekler ve uygulama açılışında ana pencereyi `hidden=True` tutarak doğrudan sağ alt mini widget ile canlı motoru başlatır.

---

## 8. Yapılandırma Şeması (`config.yaml` & `.env`)

```yaml
gemini:
  model: gemini-3.1-flash-live-preview
  voice: Puck                  # Puck | Charon | Kore | Fenrir | Aoede
  barge_in: false
  echo_tail_s: 0.45
  google_search: false
  sleep_mode:
    enabled: true
    idle_timeout_s: 90
    sleep_phrases: ["uyku modu", "uyu", "uyuyabilirsin", "görüşürüz", "şimdilik bu kadar"]

wakeword:
  primary: vince
  variants: ["vince", "vins", "wince"]
  phrases: ["Uyan", "İşimiz Var"]

gestures:
  enabled: true
  sensitivity: 0.60
  clap_min_gap_s: 0.14
  clap_max_gap_s: 0.75
  snap_cooldown_s: 0.65
  work_voice: null             # Çalışma Modu sesi (ör. Fenrir, Charon); UI varsayılanı Fenrir
  snap_apps: ["spotify", "antigravity", "firefox"]
  auto_tile: true
  tile_left_ratio: 0.65

routines:
  city: İstanbul
  custom: {}

camera:
  enabled: false
  indices: [0]
  fps: 1.0
  width: 640

audio:
  sample_rate: 16000
  chunk_ms: 32
  channels: 1
  input_device: null
  output_device: null
  sfx_enabled: true

vad:
  threshold: 0.015
  min_speech_ms: 180
  max_silence_ms: 600
  pre_buffer_ms: 250
  max_utterance_s: 3.5

stt:
  backend: auto
  language: tr
  evren_model: qwen3-asr-1.7b

robot:
  mode: mock
  port: COM3
  baud: 115200

safety:
  max_speed: 255
  max_duration_ms: 5000
  servo_angle_min: 0
  servo_angle_max: 180
  confirm_critical_tools: true
  confirm_timeout_s: 5

logging:
  level: INFO
  file: data/vince.log

ui:
  theme: null                  # null (sistem) | "dark" | "light"
  minimize_to_tray: true
  mini_widget_on_minimize: true
  mini_widget_size: 168
  hotkey: Ctrl+Shift+V
  autostart: false
  start_minimized: false

wellness:
  enabled: true
  break_interval_min: 50
  idle_reset_min: 3
  battery_warn_pct: 20
  ram_warn_pct: 88
  cooldown_min: 25
```

`.env` değişkenleri (`ROOT_DIR/.env`): `GEMINI_API_KEY` (zorunlu), `EVREN_API_KEY` (opsiyonel), `SPOTIFY_CLIENT_ID` (opsiyonel).

---

## 9. Derleme, Dağıtım ve Doğrulama Komutları

Tüm komutlar `C:\Users\Efe Soner Hekim\Documents\Vince_Yedek\Vince_Kaynak` kökünde `.venv` ile çalıştırılır:

```powershell
# 1. Sözdizimi ve bytecode derleme kontrolü
.\.venv\Scripts\python.exe -m compileall -q vince run_app.py tests

# 2. Tam birim test paketi (test_vince.py)
.\.venv\Scripts\python.exe -m pytest -v --basetemp=".\.pytest_tmp"

# 3. İkon + Vince.exe derleme + masaüstü & yedek klasörüne veri-korumalı dağıtım
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

---

## 10. Kritik Tuzaklar, Çözülmüş Hatalar ve Korunması Gereken Optimizasyonlar

Gelecek geliştirmelerde aynı hatalara düşmemek için şu **11 kurala** kesinlikle uy:

1. **Mini Widget URL Fragment (`#mini` vs `?mini=1`):** `.NET System.Uri` yerel dosya yollarındaki `?mini=1` sorgu dizesini `%3Fmini=1` olarak encode eder ve açılışı bozar. Mini pencere URL'si **her zaman** `html_path.as_uri() + "#mini"` olmalıdır (`test_mini_widget_rect_and_url` bunu denetler).
2. **WinForms UI Thread Güvenliği:** Arka plan thread'inden doğrudan `mini_window.on_top = True` veya WinForms property set etmek çapraz-thread çökmesine yol açar. Bunun yerine `_configure_mini_native()` içinde `native.Invoke(Func[Object](...))` + Win32 `SetWindowPos(HWND_TOPMOST)` kullanılmalıdır.
3. **DPI-Duyarlı Mini Konumlandırma:** `desktop_agent._get_work_area()` fiziksel piksel döndürür; `GetDpiForWindow(hwnd)` ile ölçek okunup `compute_mini_rect(...)` ile sağ alt köşe hesaplanmalıdır.
4. **Arka Plan Timer'larda `.daemon = True`:** Tüm `threading.Timer` örnekleri mutlaka `.daemon = True` olmalıdır; aksi halde uygulama kapanırken Python süreci asılı kalır.
5. **PyInstaller `--hidden-import` Listesi:** `vince/` altına yeni modül veya `requirements.txt`'e yeni saf-Python paket (ör. `pypdf`) eklendiğinde **mutlaka** `build_exe.ps1` içindeki `--hidden-import` listesine ve başlangıç paket kontrolüne (`import PyInstaller, webview, pypdf`) eklenmelidir.
6. **Windows `--windowed` / `cp1254` Çökmesi:** Başlıksız Windows exe'sinde emoji/Türkçe log atarken `UnicodeEncodeError` olmaması için `config.py` başında `sys.stdout`/`sys.stderr.reconfigure(encoding="utf-8", errors="replace")` korunmalıdır.
7. **`--minimized` Başlangıç Senkronizasyonu:** Ana pencere `hidden=True` açıldığında sonradan kullanıcı widget'tan ana pencereyi büyütürse (`refreshStats`) canlı durum (`state`) ve mikrofon susturma (`mute`) durumu her iki pencerede senkron olmalıdır.
8. **Tek Örnek & Açık `.exe` Güncellemesi:** `build_exe.ps1` dağıtım öncesi açık `Vince` süreçlerini kapatır ki `Vince.exe`, SQLite `vince.db` veya DLL'ler kilitli kalmasın.
9. **Çalışma Modu Kişilik İzolasyonu:** `persona.py` ve `live_engine.py` içindeki Çalışma Modu metinlerinde arka plan mekanizmalarına ("parmak şıklat" vb.) asla gönderme yapılmaz (`test_work_mode_persona_isolation`).
10. **Korunan Performans Optimizasyonları:**
    - `GestureDetector`: sessizlikte sıfır FFT hızlı-yolu ve önbellekli FFT pencereleri.
    - `levels.py`: önbellekli `_band_slices_cache` logaritmik frekans dilimleri.
    - `internet.py`: sınırlı (`_CACHE_MAX=256`) TTL önbelleği + paylaşımlı `httpx.Client`.
    - `spotify.py`: 4 saniyelik `get_playback_status` önbelleği ve anında geçersiz kılma.
    - `stt.py` & `desktop_agent.py`: en hızlı çalışan Gemini modelini ilk başarılı çağrıdan sonra `_preferred_model` olarak önbellekleme.
    - `live_engine.py`: paralel non-critical tool çalıştırma (`asyncio.gather`) + tek seferde konuşma/ses uyandırma.
    - `productivity.py`: SQLite WAL modu + `max_rows` budamasını her yazmada değil periyodik yapma.
    - `index.html`: sabit `<= 3000` noktalı terrain (`2736`), offscreen `isoCanvas` ızgara önbelleği, gizli/uykuda düşük `pollLevels` frekansı.
11. **Gemini Live `send_realtime_input` Parametre Kuralı:** `session.send_realtime_input(...)` çağrılarında **asla** eski `media=` parametresi kullanma! `google-genai` içinde `media=` parametresi `realtime_input.mediaChunks` (`media_chunks`) alanına dönüştürülür ve `gemini-3.1-flash-live-preview` bu alanı `1007 (invalid frame payload data)` ile reddedip oturumu düşürür. Ses akışı için `audio=types.Blob(...)`, kamera/ekran JPEG kareleri için `video=types.Blob(data=..., mime_type="image/jpeg")` kullan (`test_live_realtime_input_no_deprecated_media_chunks`).
