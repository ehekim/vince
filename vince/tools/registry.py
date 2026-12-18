"""Merkezi araç kayıt defteri — tüm araçların şeması ve yönlendirmesi tek yerde."""
from __future__ import annotations

import json
import re
from typing import Any, Callable

from vince.config import cfg, get_logger
from vince.tools import desktop_agent, documents, email_reader, embodiment, face_vision, hardware, internet, pc, routines, vision, wellness
from vince.tools.productivity import scheduler, store

logger = get_logger(__name__)

ConfirmHandler = Callable[[str, str, dict[str, Any], float], bool]
_confirm_handler: ConfirmHandler | None = None

_RISKY_CMD_RE = re.compile(
    r"\b(remove-item|rm|del|erase|rmdir|rd|format|diskpart|stop-process|taskkill|kill|"
    r"shutdown|restart-computer|stop-computer|net\s+user|bcdedit|cipher|clear-content|"
    r"set-executionpolicy)\b|reg\s+delete",
    re.IGNORECASE,
)


def set_confirm_handler(handler: ConfirmHandler | None) -> None:
    """Kritik araç çağrıları öncesinde kullanıcı onayı isteyen işleyiciyi kaydeder."""
    global _confirm_handler
    _confirm_handler = handler


def describe_critical_tool(name: str, args: dict[str, Any]) -> str | None:
    """Kritik araç çağrısıysa okunabilir onay metni döndürür, değilse None."""
    if name == "system_power":
        act = str(args.get("action", "lock")).strip().lower()
        if act == "cancel_shutdown":
            return None
        return {
            "shutdown": "Bilgisayarı kapat (15 sn)",
            "restart": "Bilgisayarı yeniden başlat (15 sn)",
            "sleep": "Bilgisayarı uykuya al",
            "lock": "Bilgisayar ekranını kilitle",
        }.get(act, f"Sistem güç komutu: {act}")
    if name == "close_app":
        app = str(args.get("name", "")).strip() or "uygulama"
        return f"Uygulamayı kapat: {app}"
    if name == "run_pc_command":
        cmd = str(args.get("command", "")).strip()
        if cmd and _RISKY_CMD_RE.search(cmd):
            return f"Riskli PC komutu: {cmd[:72]}"
    return None

# Ana asyncio event loop'ta çalışması gereken araçlar (thread'e atılmaz)
MAIN_LOOP_TOOLS = frozenset(
    {
        "set_timer",
        "set_reminder",
        "reminders",
        "pomodoro",
        "todo",
        "move",
        "tilt_head",
        "emote",
        "go_to_sleep",
        "set_work_mode",
        "remember",
        "study_quiz",
        "focus_status",
        "robot_vision",
        "face_vision",
    }
)

# Ekran odağı, klavye, fare, pano, pencere veya sıralı yan etki paylaşan araçlar (çağrı sırasında tek tek çalışır)
SEQUENTIAL_TOOLS = frozenset(
    {
        "open_app",
        "close_app",
        "window_control",
        "arrange_windows",
        "mouse_action",
        "type_text",
        "keyboard_shortcut",
        "clipboard",
        "selected_text",
        "see_screen",
        "take_screenshot",
        "camera_app",
        "media_control",
        "spotify",
        "youtube_play",
        "write_file",
        "run_routine",
        "run_pc_command",
    }
)

TOOLS_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": "Belirli dakika sonra bir metni sesli hatırlatmak için alarm kurar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "minutes": {"type": "number", "description": "Kaç dakika sonra (ör. 10 saniye için 0.17)"},
                    "text": {"type": "string", "description": "Hatırlatılacak mesaj"},
                },
                "required": ["minutes", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reminders",
            "description": "Aktif hatırlatıcıları listeler veya numarasıyla/tümünü iptal eder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "cancel", "cancel_all"]},
                    "id": {"type": "integer", "description": "İptal edilecek hatırlatıcı numarası (cancel için)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_timer",
            "description": "Geri sayım sayacı kurar.",
            "parameters": {
                "type": "object",
                "properties": {"minutes": {"type": "number", "description": "Süre (dakika; 10 sn için 0.17)"}},
                "required": ["minutes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pomodoro",
            "description": "Pomodoro çalışma sayacını yönetir (25 dk çalışma + 5 dk mola).",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["start", "stop", "status"]}},
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "todo",
            "description": "Yapılacaklar listesini yönetir (ekle, listele, tamamla, sil).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["add", "list", "complete", "remove"]},
                    "text": {"type": "string", "description": "Görev metni (add için)"},
                    "id": {"type": "integer", "description": "Görev numarası (complete/remove için)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "move",
            "description": "Fiziksel robotun paletli gövdesini (ESP32-C3) tam hakimiyetle hareket ettirir: ileri/geri gider, sağa/sola döner, kullanıcıya yaklaşır (approach), geri çekilir (retreat), masada kısa keşif turu atar (patrol) veya özel sol/sağ PWM hızı uygular. Kendi inisiyatifinle özgürce kullan.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string",
                        "enum": ["forward", "back", "left", "right", "spin_left", "spin_right", "approach", "retreat", "patrol", "stop"],
                    },
                    "duration_ms": {"type": "integer", "description": "Hareket süresi (ms, önerilen 250-1500, maks 5000)"},
                    "speed": {"type": "integer", "description": "Opsiyonel PWM hızı (110-255, varsayılan 195)"},
                    "left_pwm": {"type": "integer", "description": "Opsiyonel özel sol palet PWM (-255..255)"},
                    "right_pwm": {"type": "integer", "description": "Opsiyonel özel sağ palet PWM (-255..255)"},
                },
                "required": ["direction", "duration_ms"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tilt_head",
            "description": "Robotun kamera kafasını (GPIO 10 servo) 45 ile 90 derece arasında ayarlar. 90 derece TAM DİK GÖZ TEMASI ve varsayılan duruştur. 0 derece KESİNLİKLE YASAKTIR; 45 dereceye neredeyse hiç inme, normalde 65-90 aralığını kullan.",
            "parameters": {
                "type": "object",
                "properties": {"angle": {"type": "integer", "description": "Güvenli kafa açısı (45-90; 90 = tam dik göz teması, normal kullanım 65-90)"}},
                "required": ["angle"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "look_at_me",
            "description": "Kafayı anında 90 derece dik göz temasına kaldırır, ESP32-CAM ile karşısındaki kişinin yüzünü bulur ve paletleri hafifçe çevirerek doğrudan kişinin gözlerinin içine bakar. Kullanıcı 'gözlerimin içine bak / bana bak / buraya dön' dediğinde veya dikkatini kişiye odaklamak istediğinde MUTLAKA çağır.",
            "parameters": {
                "type": "object",
                "properties": {
                    "align_body": {"type": "boolean", "description": "true ise gövdeyi de yüz merkezine doğru döndürür (varsayılan true)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "learn_visual",
            "description": "ESP32-CAM gözüyle gösterilen bir nesneyi, ortamı veya kuralı detaylı analiz edip ayırt edici görsel özellikleriyle kalıcı hafızaya (hafiza.txt) öğrenir ve kaydeder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Öğrenilen nesne veya kavramın kısa adı (ör. 'Efe'nin siyah kahve kupası')"},
                    "note": {"type": "string", "description": "Opsiyonel kullanıcı açıklaması veya bağlamı"},
                },
                "required": ["label"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "emote",
            "description": "Robotun fiziksel gövdesi ve 90°-merkezli kafasıyla gerçek canlı mimik, jest veya dans/şov koreografisi oynatır. Konuşurken duygularını ve tepkilerini kendi inisiyatifinle bedeninle göster.",
            "parameters": {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": [
                            "happy",
                            "greet",
                            "yes",
                            "no",
                            "curious",
                            "surprised",
                            "sad",
                            "angry",
                            "thinking",
                            "dance",
                            "wake",
                            "idle",
                        ],
                        "description": "happy=sevinç, greet=selamlama, yes=onaylama, no=hayır sallaması, curious=meraklı etrafı süzme, surprised=şaşırma, sad=mahcup/üzgün, angry=tepki, thinking=düşünme, dance=dans/şov, wake=90° dik uyanış, idle=90° dik duruş",
                    }
                },
                "required": ["type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "see_world",
            "description": "Robotun kendi kafasındaki ESP32-CAM fiziksel gözünden dış dünyaya detaylı bakar: insanları yerel yüz tanımayla tanır, eldeki nesneleri, masayı ve odayı derinlemesine analiz eder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "Fiziksel ortamda neye bakılacağı veya sorulan görsel soru"},
                    "look_angle": {"type": "integer", "description": "Opsiyonel: bakmadan önce kafa açısı (60-90; 90=tam dik göz teması)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "body_status",
            "description": "Robotun kendi fiziksel bedeninin (ESP32-C3 motor/servo, Wi-Fi ping, kafa açısı), gözünün (ESP32-CAM kamera, yüz tanıma/ArUco durumu) ve bilgisayar beyninin canlı öz-farkındalık raporunu okur.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Belirtilen şehrin anlık ve günlük hava durumunu internetten getirir.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "Şehir adı (ör. İstanbul)"}},
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Genel konular, sorular, bilgi veya web adresleri için internette arama yapar.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Arama sorgusu"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_news",
            "description": "Güncel son dakika haberlerini ve başlıklarını getirir.",
            "parameters": {
                "type": "object",
                "properties": {"topic": {"type": "string", "description": "Haber konusu (ör. Türkiye, teknoloji, spor, ekonomi)"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_webpage",
            "description": "Verilen web sayfasının (URL) metin içeriğini indirip okur.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "Okunacak sayfanın URL adresi"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_finance",
            "description": "Canlı döviz kurları (USD, EUR, GBP, döviz) ve kripto para (BTC, ETH, SOL) fiyatlarını getirir.",
            "parameters": {
                "type": "object",
                "properties": {"asset": {"type": "string", "description": "Birim veya varlık (ör. USD, EUR, döviz, bitcoin)"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spotify",
            "description": "Spotify'da şarkı/sanatçı/çalma listesi çalar, ne çaldığını söyler ve SADECE Spotify'ın kendi ses seviyesini kontrol eder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["open", "play", "pause", "resume", "play_pause", "next", "prev", "now_playing", "set_volume", "volume_up", "volume_down"],
                    },
                    "query": {"type": "string", "description": "Şarkı, sanatçı veya çalma listesi adı"},
                    "volume": {"type": "integer", "description": "Spotify ses yüzdesi (0-100) veya adım"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "youtube_play",
            "description": "YouTube'da arama yapıp videoyu tarayıcıda açar ve otomatik tıklayarak oynatır.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Aranacak video veya şarkı"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "media_control",
            "description": "Bilgisayarın gerçek sistem ses seviyesini (hoparlör veya kulaklık, 0-100 arası doğrudan ayar, aç/kıs/sustur/sesi geri aç) ve medya oynatma tuşlarını kontrol eder. 'Sesi 100 yap / sesi fulle' için action='set_volume' ve level=100 kullan.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["set_volume", "volume_up", "volume_down", "mute", "unmute", "get_volume", "play_pause", "next", "prev", "stop"],
                    },
                    "level": {"type": "integer", "description": "set_volume için hedef bilgisayar ses yüzdesi (0-100)"},
                    "steps": {"type": "integer", "description": "volume_up/volume_down için adım (varsayılan 5)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Bilgisayarda uygulama, dosya veya web sitesi açar. Masaüstü uygulaması açarken yalnızca adını yaz (ör. 'notepad', 'calc', 'spotify', 'chrome'); asla '.com' ekleme.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Uygulama adı, dosya yolu veya URL"},
                    "query": {"type": "string", "description": "YouTube için opsiyonel arama sorgusu"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Çalışan bir uygulamayı kapatır (chrome, firefox, spotify, notepad, discord vb.).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Kapatılacak uygulama adı"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "see_screen",
            "description": "Bilgisayar ekranının görüntüsünü alıp ekranda ne olduğunu inceler ve tıklanacak öğelerin (x, y) koordinatlarını çıkarır.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string", "description": "Ekranda ne aranacağı veya ne sorulduğu"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_action",
            "description": "Ekrandaki belirtilen (x, y) koordinatına tıklar, çift tıklar, sağ tıklar, fareyi taşır veya sayfayı kaydırır.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["click", "double_click", "right_click", "move", "scroll"]},
                    "x": {"type": "integer", "description": "X piksel koordinatı"},
                    "y": {"type": "integer", "description": "Y piksel koordinatı"},
                    "amount": {"type": "integer", "description": "Scroll miktarı (+ yukarı, - aşağı)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Aktif pencereye Türkçe karakter destekli metin yazar ve isterse Enter'a basar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Yazılacak metin"},
                    "press_enter": {"type": "boolean", "description": "Yazdıktan sonra Enter'a basılsın mı"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "keyboard_shortcut",
            "description": "Aktif pencerede klavye tuşu veya kısayol basar (k, space, enter, ctrl+w, alt+tab, ctrl+c, ctrl+v, win+d, f5 vb.).",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string", "description": "Tuş veya kısayol"}},
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard",
            "description": "Windows panosunu okur veya panoya metin kopyalar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["read", "write"]},
                    "text": {"type": "string", "description": "Panoya yazılacak metin (write için)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_windows",
            "description": "Ekranda açık olan tüm pencereleri ve uygulama adlarını listeler.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_control",
            "description": "Açık bir pencereyi öne getirir, küçültür, tam ekran yapar, eski boyutuna döndürür veya kapatır.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["focus", "minimize", "maximize", "restore", "close"]},
                    "title": {"type": "string", "description": "Pencere başlığı veya uygulama adı"},
                },
                "required": ["action", "title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "arrange_windows",
            "description": "Açık pencereleri ekrana otomatik dizer (work 65/35, split 50/50, left, right, top, bottom, focus).",
            "parameters": {
                "type": "object",
                "properties": {
                    "layout": {"type": "string", "enum": ["work", "split", "left", "right", "top", "bottom", "focus"]},
                    "left": {"type": "string", "description": "Sol pencere uygulaması (ör. antigravity)"},
                    "right": {"type": "string", "description": "Sağ pencere uygulaması (ör. firefox)"},
                    "minimize": {"type": "string", "description": "Küçültülecek uygulama (ör. spotify)"},
                    "target": {"type": "string", "description": "Tekil yerleşim için pencere adı"},
                },
                "required": ["layout"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "selected_text",
            "description": "Ekranda fareyle seçili metni hızlıca okur veya yenisiyle değiştirir (ekran görüntüsü almaz).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["read", "replace"]},
                    "text": {"type": "string", "description": "Yerine yazılacak metin (replace için)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_routine",
            "description": "Çok adımlı hazır rutin veya makroyu çalıştırır (gunaydin, odak, sunum, iyi_geceler, liste).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Rutin adı (ör. gunaydin, odak, sunum, iyi_geceler)"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_brightness",
            "description": "Dizüstü/ekran parlaklığını 0 ile 100 arasında ayarlar.",
            "parameters": {
                "type": "object",
                "properties": {"level": {"type": "integer", "description": "Parlaklık yüzdesi (0-100)"}},
                "required": ["level"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": "Ekran görüntüsü alıp Masaüstüne kaydeder.",
            "parameters": {
                "type": "object",
                "properties": {"filename": {"type": "string", "description": "İsteğe bağlı dosya adı"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "camera_app",
            "description": "Windows Kamera uygulamasını açar veya kapatır.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["open", "close"]}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Masaüstü, Belgeler, İndirilenler veya belirtilen klasörde adına göre dosya/klasör arar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Aranacak dosya veya klasör adı"},
                    "folder": {"type": "string", "description": "desktop, documents, downloads, user veya tam klasör yolu"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_info",
            "description": "Bilgisayarın RAM, disk ve pil durumunu okur.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_power",
            "description": "SADECE kullanıcı açıkça 'bilgisayarı kapat/kilitle/uyut/yeniden başlat' derse çağır. 'Kendini kapat' için go_to_sleep çağır.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["lock", "sleep", "shutdown", "restart", "cancel_shutdown"]}},
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "go_to_sleep",
            "description": "Vince asistanını uyku moduna alır (bilgisayarı kapatmaz).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_work_mode",
            "description": "YALNIZCA Çalışma Modunu (odaklanmış profesyonel üslup ve pencere düzeni) açar veya normal moda döner. Ekrandaki 'ODAK X/50 DK' kronometresini kapatmaz; onu kapatmak için focus_status(action='disable') çağır.",
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {
                        "type": "boolean",
                        "description": "true = Çalışma Moduna geç, false = Çalışma Modundan çıkıp normal moda dön",
                    }
                },
                "required": ["enabled"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Kullanıcının unutulmamasını istediği kişisel bir bilgiyi kalıcı hafızaya (hafiza.txt) kaydeder.",
            "parameters": {
                "type": "object",
                "properties": {"note": {"type": "string", "description": "Hatırlanacak bilgi (kısa, net cümle)"}},
                "required": ["note"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "Bilgisayardaki bir klasörün içindeki dosya ve alt klasörleri listeler.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Klasör yolu (ör. C:\\Users\\...\\Desktop)"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Bilgisayardaki bir metin/kod dosyasının içeriğini okur.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Dosyanın tam yolu"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Bilgisayardaki bir metin/kod dosyasını oluşturur, günceller veya sonuna satır ekler.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Dosyanın tam yolu"},
                    "content": {"type": "string", "description": "Yazılacak içerik"},
                    "append": {"type": "boolean", "description": "true ise dosyanın sonuna ekler, false ise üzerine yazar"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_pc_command",
            "description": "Bilgisayarda doğrudan PowerShell/shell komutu çalıştırır (sistem ayarları, ağ, süreç yönetimi, her türlü otomasyon).",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Çalıştırılacak PowerShell komutu"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": "Masaüstü/Belgeler/İndirilenler veya tam yoldaki PDF, DOCX, TXT, MD ya da ders notunu okur, özetler veya içinde arama yapar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path_or_name": {
                        "type": "string",
                        "description": "Dosya adı (ör. 'biyoloji_notlari.pdf') veya tam dosya yolu. Boş bırakılırsa son açılan belge kullanılır.",
                    },
                    "mode": {
                        "type": "string",
                        "description": "'summary' (özet + başlıklar), 'read' (sayfa/bölüm oku), 'search' (kelime ara) veya 'info' (meta veri)",
                    },
                    "page_start": {"type": "integer", "description": "mode='read' için başlangıç sayfa/bölüm numarası (varsayılan 1)"},
                    "page_end": {"type": "integer", "description": "mode='read' için bitiş sayfa/bölüm numarası (0 = sığdığı kadar)"},
                    "query": {"type": "string", "description": "mode='search' için aranacak kelime veya ifade"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "study_quiz",
            "description": "Bir belge veya konu üzerinden sözlü soru-cevap (quiz) oturumu başlatır, ilerlemeyi/skoru kaydeder ve durumu yönetir.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "'start' (quiz başlat), 'record' (kullanıcı cevabını doğru/yanlış kaydet ve sonraki soruya geç), 'status' (durum), 'stop' (bitir)",
                    },
                    "path_or_name": {"type": "string", "description": "action='start' için ders notu / PDF / DOCX adı veya yolu"},
                    "count": {"type": "integer", "description": "Soru sayısı (1-20, varsayılan 5)"},
                    "difficulty": {"type": "string", "description": "Zorluk seviyesi: 'kolay', 'orta' veya 'zor'"},
                    "correct": {"type": "boolean", "description": "action='record' için kullanıcının cevabı doğruysa true, yanlışsa false"},
                    "topic": {"type": "string", "description": "Belge yoksa konu başlığı"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "focus_status",
            "description": "Ekrandaki 'ODAK X/50 DK' çalışma/mola kronometresini, aktif pencereyi, RAM ve pil durumunu yönetir. Kullanıcı 'odak modunu kapat / odak kronometresini kapat' derse MUTLAKA action='disable' ile çağır.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "disable", "enable", "pause", "reset"],
                        "description": "status = durum oku, disable = odak modunu/sayacını kapat, enable = aç, pause = duraklat, reset = süreyi sıfırla",
                    },
                    "reset": {"type": "boolean", "description": "true ise kesintisiz çalışma/mola sayacını sıfırlar"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_email",
            "description": "Gmail gelen kutusunu salt-okunur kontrol eder: okunmamış/son mailleri özetler, gönderen/konu/kelimeyle arar, seçilen maili temiz metin olarak okur veya PDF/DOCX ekini açıp özetler.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["unread", "list", "search", "read", "attachment"],
                        "description": "unread = okunmamışları listele, list = son mailleri listele, search = mail ara, read = seçilen mailin tam içeriğini oku, attachment = maildeki PDF/DOCX/TXT ekini özetle",
                    },
                    "query": {"type": "string", "description": "action='search' için aranacak konu veya kelime"},
                    "sender": {"type": "string", "description": "action='search' için gönderen adı veya e-posta adresi"},
                    "email_id": {"type": "string", "description": "action='read'/'attachment' için önceki listedeki sıra numarası (ör. '1', '2') veya mail UID'si"},
                    "limit": {"type": "integer", "description": "Listelenecek maksimum e-posta sayısı (varsayılan 5, maks 10)"},
                    "days": {"type": "integer", "description": "action='search' için son kaç günlük maillerde aranacağı (opsiyonel)"},
                    "attachment_name": {"type": "string", "description": "action='attachment' için ek dosya adı (boşsa ilk PDF/DOCX/TXT ek açılır)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "robot_vision",
            "description": "ESP32-CAM veya yerel kameradan ArUco hedef hizalama (ID 1) ve masa kenarı düşme koruma (ID 2-5) görüntü işlemesini başlatır, durdurur veya anlık durumunu okur.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["start", "stop", "status"],
                        "description": "start = ArUco takibi başlat, stop = durdur ve acil dur (S) gönder, status = ne gördüğünü ve komutu oku",
                    },
                    "drive_motors": {
                        "type": "boolean",
                        "description": "true = tespit edilen komutları robota (motorlara) uygula, false = sadece simülasyon/izleme modu",
                    },
                    "url": {
                        "type": "string",
                        "description": "Opsiyonel kamera URL'si (boşsa kayıtlı ESP32-CAM adresi kullanılır)",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "face_vision",
            "description": "ESP32-CAM kameradan karşındaki insanı yerel yüz tanıma ile tanır, duygu durumunu yorumlar ve kişiye özel tavır/ton kurallarını yönetir.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["look", "start", "stop", "status", "enroll", "list_people", "delete_person", "update_attitude"],
                        "description": "look = kameraya bakıp kişiyi ve duygu durumunu yorumla, start = canlı yüz tanımayı başlat, stop = durdur, status = durum, enroll = kişiyi kaydet, list_people = kayıtlı kişiler, delete_person = kişi sil, update_attitude = kişiye özel tavır güncelle",
                    },
                    "name": {"type": "string", "description": "Kişi adı (enroll, delete_person, update_attitude için)"},
                    "relation": {"type": "string", "description": "İlişki etiketi (ör. Yaratıcı, Arkadaş, Hoca, Misafir)"},
                    "attitude_preset": {
                        "type": "string",
                        "enum": ["samimi", "resmi", "neseli", "sakin", "mesafeli"],
                        "description": "Hazır tavır şablonu",
                    },
                    "attitude": {"type": "string", "description": "Kişiye özel serbest tavır ve konuşma tonu talimatı"},
                    "drive_motors": {"type": "boolean", "description": "action='start' için robotun yüzü takip etmesi (varsayılan false)"},
                    "url": {"type": "string", "description": "Opsiyonel kamera URL'si"},
                },
                "required": ["action"],
            },
        },
    },
]


def _upper_types(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: (v.upper() if k == "type" and isinstance(v, str) else _upper_types(v)) for k, v in schema.items()}
    if isinstance(schema, list):
        return [_upper_types(x) for x in schema]
    return schema


def gemini_tools(include_google_search: bool = False) -> list[dict[str, Any]]:
    decls = [
        {
            "name": t["function"]["name"],
            "description": t["function"].get("description", ""),
            "parameters": _upper_types(t["function"].get("parameters", {"type": "object", "properties": {}})),
        }
        for t in TOOLS_DEFINITIONS
    ]
    out: list[dict[str, Any]] = [{"function_declarations": decls}]
    if include_google_search:
        out.append({"google_search": {}})
    return out


def execute_tool(name: str, arguments: str | dict[str, Any]) -> str:
    if isinstance(arguments, str):
        try:
            args = json.loads(arguments) if arguments.strip() else {}
        except Exception:
            args = {}
    else:
        args = arguments or {}

    logger.info("🔧 Tool: %s -> %s", name, args)

    if _confirm_handler is not None and bool(cfg("safety", "confirm_critical_tools", default=True)):
        summary = describe_critical_tool(name, args)
        if summary is not None:
            timeout_s = max(1.0, float(cfg("safety", "confirm_timeout_s", default=5.0)))
            try:
                approved = bool(_confirm_handler(name, summary, args, timeout_s))
            except Exception as e:  # noqa: BLE001
                logger.warning("Onay işleyicisi hatası (%s): %s", name, e)
                return "Onay penceresi açılamadığı için işlem iptal edildi."
            if not approved:
                logger.info("🚫 Kritik araç kullanıcı tarafından iptal edildi: %s (%s)", name, summary)
                return "İşlem kullanıcı tarafından iptal edildi."

    if name == "set_reminder":
        return scheduler.set_reminder(float(args.get("minutes", 1)), str(args.get("text", "Zaman doldu")))
    if name == "reminders":
        act = str(args.get("action", "list")).strip().lower()
        if act == "cancel":
            return scheduler.cancel_reminder(int(args.get("id", 0)))
        if act == "cancel_all":
            return scheduler.cancel_all_reminders()
        return scheduler.list_reminders()
    if name == "set_timer":
        return scheduler.set_timer(float(args.get("minutes", 1)))
    if name == "pomodoro":
        return scheduler.pomodoro(str(args.get("action", "status")))
    if name == "todo":
        act = str(args.get("action", "list"))
        if act == "add":
            txt = str(args.get("text", "")).strip()
            if not txt:
                return "Görev metni boş olamaz."
            return f"'{txt}' eklendi (No: {store.add_todo(txt)})."
        if act == "list":
            todos = store.list_todos(only_pending=True)
            return "Yapılacaklar: " + ", ".join(f"{t['id']}. {t['text']}" for t in todos) if todos else "Yapılacaklar listesi boş."
        if act == "complete":
            tid = int(args.get("id", 0))
            return f"{tid} numaralı görev tamamlandı." if store.complete_todo(tid) else f"{tid} bulunamadı."
        if act == "remove":
            tid = int(args.get("id", 0))
            return f"{tid} numaralı görev silindi." if store.remove_todo(tid) else f"{tid} bulunamadı."
    if name == "move":
        raw_lp = args.get("left_pwm", None)
        raw_rp = args.get("right_pwm", None)
        return embodiment.execute_move(
            direction=str(args.get("direction", "forward") or "forward"),
            duration_ms=int(args.get("duration_ms", 600) or 600),
            speed=int(args.get("speed", 195) or 195),
            left_pwm=int(raw_lp) if raw_lp is not None else None,
            right_pwm=int(raw_rp) if raw_rp is not None else None,
        )
    if name == "tilt_head":
        embodiment.cancel_emote(stop_motors=False)
        ang = int(args.get("angle", 90) if args.get("angle") is not None else 90)
        return embodiment.set_head_angle(ang)
    if name == "look_at_me":
        return embodiment.look_at_me(align_body=bool(args.get("align_body", True)))
    if name == "learn_visual":
        return embodiment.learn_visual(
            label=str(args.get("label", "") or ""),
            note=str(args.get("note", "") or ""),
        )
    if name == "emote":
        return embodiment.perform_emote(str(args.get("type", "happy") or "happy"), blocking=False)
    if name == "see_world":
        raw_ang = args.get("look_angle", None)
        look_ang = int(raw_ang) if raw_ang is not None else None
        return embodiment.see_world(question=str(args.get("question", "") or ""), look_angle=look_ang)
    if name == "body_status":
        return embodiment.get_body_status()
    if name == "get_weather":
        return internet.get_weather(str(args.get("city", "İstanbul")))
    if name == "web_search":
        return internet.web_search(str(args.get("query", "")))
    if name == "get_news":
        return internet.get_news(str(args.get("topic", "Türkiye")))
    if name == "fetch_webpage":
        return internet.fetch_webpage(str(args.get("url", "")))
    if name == "get_finance":
        return internet.get_finance(str(args.get("asset", "USD")))
    if name == "spotify":
        vol = args.get("volume")
        return pc.spotify_control(str(args.get("action", "open")), str(args.get("query", "")), int(vol) if vol is not None else None)
    if name == "youtube_play":
        return pc.youtube_play(str(args.get("query", "")))
    if name == "media_control":
        lvl = args.get("level")
        return pc.media_control(
            str(args.get("action", "play_pause")),
            int(args.get("steps", 5)),
            level=int(lvl) if lvl is not None else None,
        )
    if name == "open_app":
        return pc.open_app_or_url(str(args.get("target", "")), str(args.get("query", "")))
    if name == "close_app":
        return desktop_agent.close_app(str(args.get("name", "")))
    if name == "see_screen":
        return desktop_agent.see_screen(str(args.get("question", "")))
    if name == "mouse_action":
        return desktop_agent.mouse_action(
            str(args.get("action", "click")),
            int(args.get("x", 0)),
            int(args.get("y", 0)),
            int(args.get("amount", 0)),
        )
    if name == "type_text":
        return desktop_agent.type_text(str(args.get("text", "")), bool(args.get("press_enter", False)))
    if name == "keyboard_shortcut":
        return desktop_agent.keyboard_shortcut(str(args.get("keys", "space")))
    if name == "clipboard":
        return desktop_agent.clipboard_op(str(args.get("action", "read")), str(args.get("text", "")))
    if name == "list_windows":
        return desktop_agent.list_windows()
    if name == "window_control":
        return desktop_agent.window_control(str(args.get("action", "focus")), str(args.get("title", "")))
    if name == "arrange_windows":
        return desktop_agent.arrange_windows(
            layout=str(args.get("layout", "work")),
            left=str(args.get("left", "")),
            right=str(args.get("right", "")),
            minimize=str(args.get("minimize", "")),
            target=str(args.get("target", "")),
        )
    if name == "selected_text":
        return desktop_agent.selected_text(str(args.get("action", "read")), str(args.get("text", "")))
    if name == "run_routine":
        return routines.run_routine(str(args.get("name", "")))
    if name == "screen_brightness":
        return desktop_agent.screen_brightness(int(args.get("level", 70)))
    if name == "take_screenshot":
        return desktop_agent.take_screenshot(str(args.get("filename", "")))
    if name == "camera_app":
        return desktop_agent.camera_app(str(args.get("action", "open")))
    if name == "search_files":
        return desktop_agent.search_files(str(args.get("query", "")), str(args.get("folder", "desktop")))
    if name == "system_info":
        return pc.get_system_info()
    if name == "system_power":
        return pc.system_power(str(args.get("action", "lock")))
    if name == "go_to_sleep":
        return "__SLEEP__"
    if name == "set_work_mode":
        return "__MODE_WORK__" if bool(args.get("enabled", False)) else "__MODE_NORMAL__"
    if name == "remember":
        from vince.persona import append_memory
        return append_memory(str(args.get("note", "")))
    if name == "list_directory":
        return pc.list_directory(str(args.get("path", ".")))
    if name == "read_file":
        return pc.read_text_file(str(args.get("path", "")))
    if name == "write_file":
        return pc.write_text_file(str(args.get("path", "")), str(args.get("content", "")), bool(args.get("append", False)))
    if name == "run_pc_command":
        return pc.run_pc_command(str(args.get("command", "")))
    if name == "read_document":
        return documents.read_document(
            path_or_name=str(args.get("path_or_name", "")),
            mode=str(args.get("mode", "summary")),
            page_start=int(args.get("page_start", 1) or 1),
            page_end=int(args.get("page_end", 0) or 0),
            query=str(args.get("query", "")),
        )
    if name == "study_quiz":
        raw_correct = args.get("correct", None)
        corr = None if raw_correct is None else bool(raw_correct)
        return documents.study_quiz(
            action=str(args.get("action", "start")),
            path_or_name=str(args.get("path_or_name", "")),
            count=int(args.get("count", 5) or 5),
            difficulty=str(args.get("difficulty", "orta")),
            correct=corr,
            topic=str(args.get("topic", "")),
        )
    if name == "focus_status":
        return wellness.focus_status(
            action=str(args.get("action", "status") or "status"),
            reset=bool(args.get("reset", False)),
        )
    if name == "read_email":
        return email_reader.read_email(
            action=str(args.get("action", "unread") or "unread"),
            query=str(args.get("query", "") or ""),
            sender=str(args.get("sender", "") or ""),
            email_id=str(args.get("email_id", "") or ""),
            limit=int(args.get("limit", 5) or 5),
            days=int(args.get("days", 0) or 0),
            attachment_name=str(args.get("attachment_name", "") or ""),
        )
    if name == "robot_vision":
        return vision.robot_vision(
            action=str(args.get("action", "status") or "status"),
            drive_motors=bool(args.get("drive_motors", False)),
            url=str(args.get("url", "") or ""),
        )
    if name == "face_vision":
        return face_vision.face_vision(
            action=str(args.get("action", "look") or "look"),
            name=str(args.get("name", "") or ""),
            attitude=str(args.get("attitude", "") or ""),
            attitude_preset=str(args.get("attitude_preset", "") or ""),
            relation=str(args.get("relation", "") or ""),
            drive_motors=bool(args.get("drive_motors", False)),
            url=str(args.get("url", "") or ""),
        )
    return f"Bilinmeyen araç: {name}"
