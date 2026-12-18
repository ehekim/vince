"""Vince Vücut Farkındalığı (Embodiment), 90° Göz Teması, Fiziksel Mimikler, Görsel Öğrenme ve Otonom İnisiyatif Motoru."""
from __future__ import annotations

import os
import threading
import time
from typing import Any

import numpy as np

from vince.config import cfg, get_logger
from vince.tools import desktop_agent, hardware, pc, usb_cam

log = get_logger("tools.embodiment")

_LOCK = threading.Lock()
_CANCEL_EV = threading.Event()
_EMOTE_GEN: int = 0
_CURRENT_HEAD_ANGLE: int = 90  # Açılış & göz teması varsayılanı: 90° (dik bakış)
_LAST_EMOTE: str = "wake"
_LAST_EMOTE_TS: float = 0.0
_LAST_AUTONOMOUS_PERSON: str = ""
_LAST_AUTONOMOUS_MOVE_TS: float = 0.0

_EMOTE_ALIASES: dict[str, str] = {
    "happy": "happy",
    "mutlu": "happy",
    "sevincli": "happy",
    "celebrate": "happy",
    "kutla": "happy",
    "greet": "greet",
    "selam": "greet",
    "selamla": "greet",
    "wave": "greet",
    "merhaba": "greet",
    "yes": "yes",
    "evet": "yes",
    "onay": "yes",
    "agree": "yes",
    "tamam": "yes",
    "no": "no",
    "hayir": "no",
    "red": "no",
    "disagree": "no",
    "curious": "curious",
    "merak": "curious",
    "merakli": "curious",
    "look_around": "curious",
    "tara": "curious",
    "surprised": "surprised",
    "saskin": "surprised",
    "sasirma": "surprised",
    "sad": "sad",
    "uzgun": "sad",
    "shy": "sad",
    "mahcup": "sad",
    "angry": "angry",
    "kizgin": "angry",
    "alert": "angry",
    "thinking": "thinking",
    "dusun": "thinking",
    "dusunce": "thinking",
    "dance": "dance",
    "dans": "dance",
    "show": "dance",
    "sov": "dance",
    "wake": "wake",
    "uyan": "wake",
    "eye_contact": "wake",
    "idle": "idle",
    "center": "idle",
    "merkez": "idle",
    "rest": "rest",
    "sleep": "rest",
    "uyu": "rest",
}

_EMOTE_DESCRIPTIONS_TR: dict[str, str] = {
    "happy": "sevinç mimiği (neşeli gövde kıpırtısı ve 90°–70° ritmik kafa hareketi)",
    "greet": "selamlama mimiği (90° göz temasıyla sıcak selam ve hafif dönüş)",
    "yes": "onaylama mimiği (90°–64° çift kafa onayı ve küçük ileri-geri hamle)",
    "no": "hayır mimiği (90° bakışla palet üzerinde iki yana keskin kafa/gövde sallama)",
    "curious": "meraklı keşif mimiği (sağa-sola gövde dönüşü ve 76°–90° dikkatli bakış)",
    "surprised": "şaşırma mimiği (90° dik bakışla ani geri adım ve tekrar yaklaşma)",
    "sad": "mahcup/üzgün mimiği (kafayı kısa süreliğine 52°'ye eğip yavaşça geri çekilme, sonra tekrar kalkma)",
    "angry": "tepki mimiği (keskin sağ-sol dönüş ve 72°→90° sert bakış)",
    "thinking": "düşünme mimiği (kafayı 74°'ye eğip kısa odaklanma, sonra 90°'ye dönüş)",
    "dance": "şov ve dans koreografisi (ritmik palet dönüşleri, ileri-geri groove ve 90°–60° kafa dansı)",
    "wake": "uyanış duruşu (kafa doğrudan 90° dik göz temasına kilitlendi)",
    "idle": "dik duruş (motorlar durdu, kafa 90° tam göz temasında)",
    "rest": "uyku dinlenmesi (motorlar durdu, kafa 74°'de sakinleşip tork serbest bırakıldı)",
}


def _clamp_servo(angle: int) -> int:
    """Servo açısını güvenli mekanik sınırlara (45°–90°; 0° kesinlikle yasak!) kırpar."""
    lo = max(45, int(cfg("safety", "servo_angle_min", default=45)))
    hi = min(90, int(cfg("safety", "servo_angle_max", default=90)))
    if lo > hi:
        lo, hi = 45, 90
    return max(lo, min(hi, int(angle)))


def _is_autonomous_driving() -> bool:
    """ArUco veya Yüz Takibi şu an tekerlekleri aktif sürüyorsa mimik tekerleklere karışmasın."""
    try:
        from vince.tools import face_vision, vision

        v_snap = vision.vision_controller.snapshot(include_frame=False)
        if v_snap.get("running") and v_snap.get("drive_motors"):
            return True
        f_snap = face_vision.face_controller.snapshot(include_frame=False)
        if f_snap.get("running") and f_snap.get("drive_motors"):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _send_head_fast(angle: int) -> str:
    global _CURRENT_HEAD_ANGLE
    ang = _clamp_servo(angle)
    _CURRENT_HEAD_ANGLE = ang
    backend = getattr(hardware.robot, "_backend", None)
    if isinstance(backend, hardware.WifiRobot):
        ok_v, reason = backend.safety.validate_head(ang)
        if not ok_v:
            return f"ERR,{reason}"
        return backend.send_fast_udp(f"H,{ang}\n")
    return hardware.robot.send_head(ang)


def _send_servo_relax() -> str:
    backend = getattr(hardware.robot, "_backend", None)
    if isinstance(backend, hardware.WifiRobot) and backend.is_connected:
        return backend.send_fast_udp("H,OFF\n")
    return "OK"


def _send_motor_fast(left: int, right: int, duration_ms: int, force: bool = False) -> str:
    if not force and _is_autonomous_driving():
        return "SKIP_AUTONOMOUS"
    backend = getattr(hardware.robot, "_backend", None)
    if isinstance(backend, hardware.WifiRobot):
        ok_v, reason = backend.safety.validate_motor(left, right, duration_ms)
        if not ok_v:
            return f"ERR,{reason}"
        return backend.send_fast_udp(f"M,{left},{right},{duration_ms}\n")
    return hardware.robot.send_motor(left, right, duration_ms)


def _send_stop_fast(force: bool = False) -> str:
    if not force and _is_autonomous_driving():
        return "SKIP_AUTONOMOUS"
    backend = getattr(hardware.robot, "_backend", None)
    if isinstance(backend, hardware.WifiRobot):
        return backend.send_fast_udp("S\n")
    return hardware.robot.stop()


def cancel_emote(stop_motors: bool = True) -> None:
    """Çalışmakta olan fiziksel mimik koreografisini anında keser."""
    global _EMOTE_GEN
    with _LOCK:
        _EMOTE_GEN += 1
        _CANCEL_EV.set()
    if stop_motors:
        try:
            _send_stop_fast()
        except Exception:  # noqa: BLE001
            pass


def _sleep_step(gen: int, seconds: float) -> bool:
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        with _LOCK:
            if gen != _EMOTE_GEN or _CANCEL_EV.is_set():
                return False
        time.sleep(min(0.03, max(0.005, deadline - time.monotonic())))
    with _LOCK:
        return gen == _EMOTE_GEN and not _CANCEL_EV.is_set()


def _run_choreography(kind: str, gen: int) -> None:
    """Tüm mimikler 90° göz teması merkezlidir; 45°'ye yalnızca nadir derin mimiklerde yaklaşılır, 0° asla kullanılmaz."""
    try:
        if kind in ("idle", "wake"):
            _send_stop_fast()
            _send_head_fast(90)
            return

        if kind == "rest":
            _send_stop_fast()
            _send_head_fast(74)
            if _sleep_step(gen, 0.35):
                _send_servo_relax()
            return

        if kind == "yes":
            # Belirgin evet baş sallaması (90 -> 64 -> 90 -> 68 -> 90) + küçük onay hamlesi
            _send_head_fast(64)
            _send_motor_fast(150, 150, 115)
            if not _sleep_step(gen, 0.28):
                return
            _send_head_fast(90)
            _send_motor_fast(-150, -150, 115)
            if not _sleep_step(gen, 0.28):
                return
            _send_stop_fast()
            _send_head_fast(68)
            if not _sleep_step(gen, 0.24):
                return
            _send_head_fast(90)
            return

        if kind == "no":
            # 90° bakışı koruyarak gövdeyle keskin sağ-sol "hayır" sallaması
            _send_head_fast(84)
            for lp, rp in ((-165, 165), (165, -165), (-165, 165), (165, -165)):
                _send_motor_fast(lp, rp, 110)
                if not _sleep_step(gen, 0.14):
                    return
            _send_stop_fast()
            _send_head_fast(90)
            return

        if kind == "greet":
            # Doğrudan 90° kalkıp sıcak selamlama (90 -> 72 -> 90 + küçük neşeli dönüş)
            _send_head_fast(90)
            if not _sleep_step(gen, 0.14):
                return
            _send_head_fast(72)
            _send_motor_fast(150, -150, 120)
            if not _sleep_step(gen, 0.22):
                return
            _send_head_fast(90)
            _send_motor_fast(-150, 150, 120)
            if not _sleep_step(gen, 0.22):
                return
            _send_stop_fast()
            _send_head_fast(90)
            return

        if kind == "happy":
            steps = [(70, 160, -160), (90, -160, 160), (72, 160, -160), (90, -160, 160)]
            for ang, lp, rp in steps:
                _send_head_fast(ang)
                _send_motor_fast(lp, rp, 130)
                if not _sleep_step(gen, 0.22):
                    return
            _send_stop_fast()
            _send_head_fast(90)
            return

        if kind == "curious":
            # Meraklı etrafı süzme: hafif sola dön + 76° eğil, sağa dön + 82° bak, 90°'ye dön
            _send_head_fast(76)
            _send_motor_fast(-155, 155, 150)
            if not _sleep_step(gen, 0.36):
                return
            _send_stop_fast()
            _send_head_fast(82)
            _send_motor_fast(155, -155, 300)
            if not _sleep_step(gen, 0.42):
                return
            _send_stop_fast()
            _send_motor_fast(-155, 155, 150)
            _send_head_fast(90)
            if not _sleep_step(gen, 0.24):
                return
            _send_stop_fast()
            return

        if kind == "surprised":
            # 90° tam göz temasında ani geri sıçrama + tekrar yaklaşma
            _send_head_fast(90)
            _send_motor_fast(-175, -175, 150)
            if not _sleep_step(gen, 0.26):
                return
            _send_stop_fast()
            _send_head_fast(74)
            if not _sleep_step(gen, 0.18):
                return
            _send_head_fast(90)
            _send_motor_fast(155, 155, 130)
            if not _sleep_step(gen, 0.18):
                return
            _send_stop_fast()
            return

        if kind == "sad":
            # Sadece derin üzgün/mahcup mimiğinde kısa süreli 52°'ye iner, sonra toparlanır
            _send_head_fast(52)
            _send_motor_fast(-125, -125, 140)
            if not _sleep_step(gen, 0.55):
                return
            _send_stop_fast()
            _send_head_fast(82)
            return

        if kind == "angry":
            for ang, lp, rp in ((72, 180, -180), (90, -180, 180), (72, 180, -180)):
                _send_head_fast(ang)
                _send_motor_fast(lp, rp, 120)
                if not _sleep_step(gen, 0.18):
                    return
            _send_stop_fast()
            _send_head_fast(90)
            return

        if kind == "thinking":
            _send_head_fast(74)
            _send_motor_fast(-135, 135, 100)
            if not _sleep_step(gen, 0.45):
                return
            _send_motor_fast(135, -135, 100)
            _send_head_fast(90)
            if not _sleep_step(gen, 0.18):
                return
            _send_stop_fast()
            return

        if kind == "dance":
            moves = [
                (64, 185, -185, 180),
                (90, -185, 185, 180),
                (64, 185, -185, 180),
                (90, -185, 185, 180),
                (70, 165, 165, 160),
                (90, -165, -165, 160),
                (60, -195, 195, 240),
                (90, 195, -195, 240),
            ]
            for ang, lp, rp, dur in moves:
                _send_head_fast(ang)
                _send_motor_fast(lp, rp, dur)
                if not _sleep_step(gen, (dur / 1000.0) + 0.06):
                    return
            _send_stop_fast()
            _send_head_fast(90)
            return
    except Exception as e:  # noqa: BLE001
        log.debug("Mimik koreografisi hatası (%s): %s", kind, e)
    finally:
        try:
            _send_stop_fast()
        except Exception:  # noqa: BLE001
            pass


def perform_emote(emote_type: str = "happy", blocking: bool = False) -> str:
    """Fiziksel robot gövdesinde gerçek 90°-merkezli kafa + palet mimik koreografisi oynatır."""
    global _EMOTE_GEN, _LAST_EMOTE, _LAST_EMOTE_TS
    key = str(emote_type or "happy").strip().lower()
    canonical = _EMOTE_ALIASES.get(key, "happy")

    with _LOCK:
        _EMOTE_GEN += 1
        gen = _EMOTE_GEN
        _CANCEL_EV.clear()
        _LAST_EMOTE = canonical
        _LAST_EMOTE_TS = time.monotonic()

    if blocking:
        _run_choreography(canonical, gen)
    else:
        threading.Thread(
            target=_run_choreography,
            args=(canonical, gen),
            name=f"vince-emote-{canonical}",
            daemon=True,
        ).start()

    desc = _EMOTE_DESCRIPTIONS_TR.get(canonical, canonical)
    st = hardware.robot.status()
    conn_note = "fiziksel gövdede oynatılıyor" if st.get("connected") else "simülasyon modunda tetiklendi (robot bağlı değil)"
    return f"{desc.capitalize()} ({conn_note})."


def set_head_angle(angle: int) -> str:
    """Kafa servosunu 45°–90° güvenli aralığında (90° = tam dik göz teması, 0° yasak) yönlendirir."""
    ang = _clamp_servo(angle)
    res = _send_head_fast(ang)
    if str(res).startswith("ERR"):
        return f"Kafa hareketi reddedildi: {res[4:]}"
    if ang >= 85:
        lbl = "tam dik göz teması"
    elif ang >= 68:
        lbl = "hafif eğik bakış"
    else:
        lbl = "aşağı/mimik açısı"
    return f"Kafa {ang} dereceye ({lbl}) getirildi."


def execute_move(
    direction: str = "forward",
    duration_ms: int = 600,
    speed: int = 195,
    left_pwm: int | None = None,
    right_pwm: int | None = None,
) -> str:
    """Robot palet motorlarını tam hakimiyetle sürer (ileri, geri, dönüş, yaklaşma, geri çekilme, kısa devriye)."""
    cancel_emote(stop_motors=False)
    d = str(direction or "forward").strip().lower()
    ms = max(60, min(5000, int(duration_ms or 600)))
    sp = max(105, min(255, int(speed or 195)))

    if left_pwm is not None and right_pwm is not None:
        lp = max(-255, min(255, int(left_pwm)))
        rp = max(-255, min(255, int(right_pwm)))
        res = _send_motor_fast(lp, rp, ms, force=True)
        return f"Reddedildi: {res[4:]}" if str(res).startswith("ERR") else f"Özel motor sürüşü (sol={lp}, sağ={rp}, {ms} ms) uygulandı."

    if d == "stop":
        res = _send_stop_fast(force=True)
        return f"Reddedildi: {res[4:]}" if str(res).startswith("ERR") else "Motorlar anında durduruldu."

    if d == "approach":
        _send_head_fast(90)
        res = _send_motor_fast(sp, sp, min(ms, 700), force=True)
        return f"Reddedildi: {res[4:]}" if str(res).startswith("ERR") else f"90° göz temasıyla sana doğru yaklaştım ({min(ms, 700)} ms)."

    if d == "retreat":
        _send_head_fast(90)
        res = _send_motor_fast(-sp, -sp, min(ms, 650), force=True)
        return f"Reddedildi: {res[4:]}" if str(res).startswith("ERR") else f"Biraz geri çekildim ({min(ms, 650)} ms)."

    if d == "patrol":
        def _patrol_job() -> None:
            try:
                _send_head_fast(90)
                _send_motor_fast(175, 175, 420, force=True)
                time.sleep(0.48)
                _send_motor_fast(-175, 175, 220, force=True)
                time.sleep(0.28)
                _send_motor_fast(175, -175, 440, force=True)
                time.sleep(0.50)
                _send_motor_fast(-175, 175, 220, force=True)
                time.sleep(0.28)
                _send_motor_fast(-175, -175, 420, force=True)
                time.sleep(0.48)
                _send_stop_fast(force=True)
                _send_head_fast(90)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_patrol_job, name="vince-patrol", daemon=True).start()
        return "Masada kısa ileri-dön-geri keşif turuna çıktım."

    if d == "forward":
        res = _send_motor_fast(sp, sp, ms, force=True)
    elif d == "back":
        res = _send_motor_fast(-sp, -sp, ms, force=True)
    elif d in ("left", "spin_left"):
        res = _send_motor_fast(-sp, sp, ms, force=True)
    elif d in ("right", "spin_right"):
        res = _send_motor_fast(sp, -sp, ms, force=True)
    else:
        res = _send_stop_fast(force=True)

    return f"Reddedildi: {res[4:]}" if str(res).startswith("ERR") else f"{d} yönüne {ms} ms (PWM {sp}) hareket ettim."


def get_body_status() -> str:
    """Vince'in fiziksel gövde, 90° kafa servosu, ESP32-CAM gözü, kayıtlı kişiler ve PC beyni canlı telemetrisini döner."""
    import httpx

    from vince.tools import face_vision, vision

    rob = hardware.robot.status()
    backend = getattr(hardware.robot, "_backend", None)
    pong_info = ""
    if isinstance(backend, hardware.WifiRobot):
        if not backend.is_connected:
            backend.connect()
            rob = hardware.robot.status()
        if backend.is_connected:
            t0 = time.perf_counter()
            pong = backend.send_fast_udp("PING")
            rtt_ms = (time.perf_counter() - t0) * 1000.0
            if "PONG" in pong:
                pong_info = f" (canlı ping {rtt_ms:.1f} ms, yanıt: {pong})"

    if rob.get("connected"):
        body_str = (
            f"Fiziksel Gövde (ESP32-C3): BAĞLI — {rob.get('port')}, "
            f"kafa açısı {_CURRENT_HEAD_ANGLE}° (45°–90° güvenli aralık, 90° dik göz teması), "
            f"son mimik '{_LAST_EMOTE}'{pong_info}."
        )
    else:
        body_str = f"Fiziksel Gövde (ESP32-C3): BAĞLI DEĞİL ({rob.get('error') or rob.get('mode')})."

    f_snap = face_vision.face_controller.snapshot(include_frame=False)
    v_snap = vision.vision_controller.snapshot(include_frame=False)
    cam_parts: list[str] = []
    if f_snap.get("running"):
        cam_parts.append(f"Canlı Yüz Tanıma AÇIK ({f_snap.get('fps', 0)} FPS — {f_snap.get('status_text')})")
    elif v_snap.get("running"):
        cam_parts.append(f"ArUco Takip AÇIK ({v_snap.get('fps', 0)} FPS — {v_snap.get('state')})")
    else:
        cam_ip = hardware.discover_esp_cam_ip(timeout_s=0.45, use_cache=True)
        if cam_ip:
            try:
                r = httpx.get(f"http://{cam_ip}/status", timeout=1.5)
                if r.status_code == 200:
                    d = r.json()
                    awake_s = "uyanık" if d.get("camera_awake") else "serin uykuda (istekte 0.3 sn'de uyanır)"
                    cam_parts.append(f"ESP32-CAM Gözü BAĞLI ({cam_ip}, SSID: {d.get('ssid', 'ehekim')}, {awake_s})")
                else:
                    cam_parts.append(f"ESP32-CAM ağda bulundu ({cam_ip})")
            except Exception:  # noqa: BLE001
                cam_parts.append(f"ESP32-CAM ağda bulundu ({cam_ip})")
        else:
            cam_parts.append("ESP32-CAM şu an uykuda veya ağda görünmüyor")

    profs = face_vision.face_controller.store.list_profiles()
    people_str = (
        f"Hafızada kayıtlı yüzler ({len(profs)} kişi): " + ", ".join(p["name"] for p in profs)
        if profs
        else "Hafızada henüz kayıtlı yüz profili yok"
    )
    pc_str = pc.get_system_info()
    return f"{body_str} | Göz/Kamera: {'; '.join(cam_parts)}. | {people_str}. | Bilgisayar Beyni: {pc_str}"


def grab_robot_eye_jpeg(url: str = "") -> bytes | None:
    """ESP32-CAM'den (açık akış varsa RAM tamponundan, yoksa /capture'dan) en taze JPEG kareyi çeker."""
    import cv2
    import httpx

    from vince.tools import face_vision

    with face_vision.face_controller._lock:
        if (
            face_vision.face_controller._running
            and face_vision.face_controller._connected
            and face_vision.face_controller._last_raw_bgr is not None
        ):
            ok, enc = cv2.imencode(".jpg", face_vision.face_controller._last_raw_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
            if ok:
                return enc.tobytes()

    raw_url = str(url or "").strip() or str(cfg("camera", "stream_url", default="http://vince-cam.local:81/stream") or "")
    if usb_cam.is_usb_source(raw_url):
        return usb_cam.capture_usb_jpeg(raw_url)

    resolved = hardware.resolve_esp_cam_stream_url(raw_url)
    from urllib.parse import urlparse

    p = urlparse(resolved if resolved.startswith(("http://", "https://")) else ("http://" + resolved))
    host = p.hostname or ""
    if not host or host.endswith(".local"):
        found_ip = hardware.discover_esp_cam_ip(timeout_s=0.7, use_cache=True)
        if found_ip:
            host = found_ip
    if not host:
        return None

    cap_url = f"{p.scheme or 'http'}://{host}/capture"
    try:
        resp = httpx.get(cap_url, timeout=4.5)
        resp.raise_for_status()
        if resp.content and resp.content[:2] == b"\xff\xd8":
            return resp.content
    except Exception:  # noqa: BLE001
        hardware.invalidate_esp_cam_cache()
        found_ip = hardware.discover_esp_cam_ip(timeout_s=0.7, use_cache=False)
        if found_ip and found_ip != host:
            resp2 = httpx.get(f"http://{found_ip}/capture", timeout=4.5)
            resp2.raise_for_status()
            if resp2.content and resp2.content[:2] == b"\xff\xd8":
                return resp2.content
    return None


def look_at_me(align_body: bool = True) -> str:
    """Kafayı doğrudan 90° göz temasına diker, ESP32-CAM ile yüzü bulup gerekirse paletle tam yüzüne döner."""
    import cv2

    from vince.tools import face_vision

    cancel_emote(stop_motors=False)
    _send_head_fast(90)
    time.sleep(0.28)

    jpg = None
    try:
        jpg = grab_robot_eye_jpeg()
    except Exception as e:  # noqa: BLE001
        return f"Kafamı 90° tam dik göz temasına kaldırdım ama kameraya erişemedim: {e}"

    if not jpg:
        return "Kafamı 90° tam dik göz temasına kaldırdım (ESP32-CAM görüntüsü şu an alınamadı)."

    sink = getattr(desktop_agent, "_live_image_sink", None)
    if callable(sink):
        try:
            sink(jpg)
        except Exception:  # noqa: BLE001
            pass

    aligned_note = "Kafa 90° dik göz temasında."
    primary = None
    try:
        face_vision.face_controller.engine.ensure_loaded()
        for step in range(2):
            arr = np.frombuffer(jpg, dtype=np.uint8)
            bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if bgr is None:
                break
            faces = face_vision.face_controller.engine.recognize_frame(bgr, face_vision.face_controller.store)
            if not faces:
                break
            primary = faces[0]
            if not align_body or _is_autonomous_driving():
                break
            fx, _fy, fw, _fh = primary.bbox
            cx = fx + fw / 2.0
            err = cx - (bgr.shape[1] / 2.0)
            if abs(err) <= 55:
                aligned_note = "Kafa 90° dik ve gövde tam yüzüne hizalandı."
                break
            dur = min(190, max(95, int(abs(err) * 0.65)))
            pwm = 160
            if err < 0:
                _send_motor_fast(-pwm, pwm, dur, force=True)
            else:
                _send_motor_fast(pwm, -pwm, dur, force=True)
            time.sleep((dur / 1000.0) + 0.14)
            _send_stop_fast(force=True)
            if step == 0:
                fresh = grab_robot_eye_jpeg()
                if fresh:
                    jpg = fresh
                    if callable(sink):
                        try:
                            sink(jpg)
                        except Exception:  # noqa: BLE001
                            pass
            aligned_note = "Kafa 90° dik, gövdemi sana doğru çevirip göz teması kurdum."
    except Exception as e:  # noqa: BLE001
        log.debug("look_at_me yüz hizalama atlandı: %s", e)

    if primary is not None:
        who = (
            f"{primary.name} (%{int(round(primary.similarity * 100))} eşleşme, tavır: {primary.attitude})"
            if primary.recognized
            else "tanınmayan bir misafir"
        )
        return f"{aligned_note} Gözlerinin içine bakıyorum — karşımda {who} var."

    return f"{aligned_note} Kameradan canlı kareyi gördüm ama şu an net bir yüz merkezde görünmüyor; doğrudan karşıya bakıyorum."


def see_world(question: str = "", look_angle: int | None = None) -> str:
    """Robotun kendi ESP32-CAM gözünden fiziksel dünyayı detaylı inceler: yerel yüz tanıma + Gemini sahne analizi."""
    import cv2

    from vince.tools import face_vision

    moved_note = ""
    if look_angle is not None:
        ang = _clamp_servo(int(look_angle))
        _send_head_fast(ang)
        time.sleep(0.32)
        moved_note = f"(Kafa {ang}° açısına getirildi) "
    elif _CURRENT_HEAD_ANGLE < 80:
        _send_head_fast(90)
        time.sleep(0.25)

    try:
        jpg = grab_robot_eye_jpeg()
    except Exception as e:  # noqa: BLE001
        return f"Robot kamerasından görüntü alınamadı: {e}"

    if not jpg:
        return "ESP32-CAM gözümden şu an görüntü alamadım; kameranın açık ve 'ehekim' ağında olduğundan emin ol."

    sink = getattr(desktop_agent, "_live_image_sink", None)
    if callable(sink):
        try:
            sink(jpg)
        except Exception:  # noqa: BLE001
            pass

    face_summary = ""
    try:
        arr = np.frombuffer(jpg, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is not None:
            face_vision.face_controller.engine.ensure_loaded()
            faces = face_vision.face_controller.engine.recognize_frame(bgr, face_vision.face_controller.store)
            if faces:
                who_list = []
                for fc in faces:
                    if fc.recognized:
                        rel = f" ({fc.relation})" if fc.relation else ""
                        who_list.append(f"{fc.name}{rel} [%{int(round(fc.similarity * 100))} eşleşme, tavır: {fc.attitude}]")
                    else:
                        who_list.append("tanınmayan bir kişi")
                face_summary = "Yerel yüz tanıma tespiti: " + ", ".join(who_list) + ". "
    except Exception as e:  # noqa: BLE001
        log.debug("see_world yerel yüz analizi atlandı: %s", e)

    key = os.environ.get("GEMINI_API_KEY", "").strip() or os.environ.get("GOOGLE_API_KEY", "").strip()
    if not key or key == "your_gemini_api_key_here":
        return f"{moved_note}{face_summary}Kare yakalandı ({len(jpg)} byte)."

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=key)
        q = str(question or "").strip() or "Karşımda kim veya ne var, elde tutulan nesneler, yüz ifadeleri ve masa ortamı nasıl?"
        prompt = (
            "Sen masanın üzerinde yaşayan fiziksel sosyal robot Butter Robot (Vince)'sin ve bu kareyi az önce "
            "kendi kafandaki ESP32-CAM gözünle çektin. "
            f"{face_summary}"
            f"Odak/soru: '{q}'. "
            "Gördüğün her önemli detayı (insanlar, yüz ifadesi, eldeki nesne, renk/şekil, masa ortamı, olası engel) "
            "keskin bir gözlemci gibi ama kısa, doğal ve akıcı konuşma Türkçesiyle (markdown/yıldız olmadan) anlat."
        )
        vision_model = str(cfg("vision", "model", default="gemini-2.5-flash") or "gemini-2.5-flash").strip()
        resp = client.models.generate_content(
            model=vision_model,
            contents=[
                types.Part.from_bytes(data=jpg, mime_type="image/jpeg"),
                types.Part.from_text(text=prompt),
            ],
        )
        ans = (getattr(resp, "text", "") or "").strip()
        if ans:
            return f"{moved_note}{face_summary}{ans}"
    except Exception as e:  # noqa: BLE001
        log.warning("see_world Gemini görsel analiz hatası: %s", e)
        if face_summary:
            return f"{moved_note}{face_summary}(Sahne analizi alınamadı: {e})"
        return f"{moved_note}Görüntü alındı ama görsel analiz servisi yanıt vermedi: {e}"

    return f"{moved_note}{face_summary}Görüntü alındı."


def learn_visual(label: str, note: str = "") -> str:
    """Kameradaki nesneyi, kişiyi veya ortam bilgisini görsel olarak analiz edip kalıcı hafızaya (hafiza.txt) öğretir."""
    from vince.persona import append_memory

    clean_label = str(label or "").strip()
    clean_note = str(note or "").strip()
    if not clean_label:
        return "Ne öğreneceğimi kısa bir etiketle belirtmelisin."

    _send_head_fast(90)
    desc = see_world(question=f"Kullanıcı bana '{clean_label}' adlı şeyi öğretiyor ({clean_note}). Bunu ileride tanıyabilmem için en ayırt edici görsel özelliklerini 1 kısa cümlede özetle.")
    mem_line = f"Öğrenilen görsel bilgi — {clean_label}: {desc}"
    if clean_note:
        mem_line += f" (Not: {clean_note})"
    append_memory(mem_line[:320])
    perform_emote("yes", blocking=False)
    return f"'{clean_label}' görsel özellikleriyle kalıcı hafızama kaydedildi. {desc}"


def autonomous_tick(idle_seconds: float) -> str | None:
    """Vince uyanık ama boştayken canlılık ve otonom inisiyatif adımı: göz teması hizalar, yeni kişi fark ederse bildirir."""
    global _LAST_AUTONOMOUS_PERSON, _LAST_AUTONOMOUS_MOVE_TS
    import cv2

    from vince.tools import face_vision

    if _is_autonomous_driving():
        return None

    now = time.monotonic()
    # Baş her zaman uyanıkken 90° göz temasında kalsın
    if _CURRENT_HEAD_ANGLE < 82:
        _send_head_fast(90)

    jpg = None
    try:
        jpg = grab_robot_eye_jpeg()
    except Exception:  # noqa: BLE001
        return None
    if not jpg:
        return None

    try:
        arr = np.frombuffer(jpg, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None:
            return None
        face_vision.face_controller.engine.ensure_loaded()
        faces = face_vision.face_controller.engine.recognize_frame(bgr, face_vision.face_controller.store)
        if faces:
            primary = faces[0]
            fx, _fy, fw, _fh = primary.bbox
            err = (fx + fw / 2.0) - (bgr.shape[1] / 2.0)
            # Kişi kadrajın kenarındaysa kendi inisiyatifiyle gövdeyi çevirip göz teması kur!
            if abs(err) > 75 and (now - _LAST_AUTONOMOUS_MOVE_TS) >= 4.0:
                _LAST_AUTONOMOUS_MOVE_TS = now
                dur = min(160, max(95, int(abs(err) * 0.55)))
                if err < 0:
                    _send_motor_fast(-150, 150, dur, force=True)
                else:
                    _send_motor_fast(150, -150, dur, force=True)
                time.sleep((dur / 1000.0) + 0.08)
                _send_stop_fast(force=True)

            pkey = primary.name if primary.recognized else "__guest__"
            if pkey != _LAST_AUTONOMOUS_PERSON:
                _LAST_AUTONOMOUS_PERSON = pkey
                who = primary.name if primary.recognized else "tanımadığın bir misafir"
                perform_emote("greet", blocking=False)
                return (
                    f"[otonom-gözlem: Az önce kendi gözünle karşında {who} olduğunu fark ettin ve 90° göz temasıyla "
                    "selam verdin. Eğer uygunsa tek kısa, doğal bir cümleyle inisiyatif alıp tepki ver.]"
                )
        else:
            _LAST_AUTONOMOUS_PERSON = ""
            # Kimse yokken 22 sn'den uzun süredir boştaysa canlılık için meraklı ufak bir bakış at
            if idle_seconds >= 22.0 and (now - _LAST_AUTONOMOUS_MOVE_TS) >= 24.0:
                _LAST_AUTONOMOUS_MOVE_TS = now
                perform_emote("curious", blocking=False)
    except Exception as e:  # noqa: BLE001
        log.debug("autonomous_tick atlandı: %s", e)
    return None
