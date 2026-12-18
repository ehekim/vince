"""
VINCE — Optimize ArUco Hedef Hizalama & Masa Kenarı Koruma Modülü (v2)

Önceki prototipe göre temel iyileştirmeler:
1. Sıfır gecikme (LatestFrameReader): Eski kare tamponu birikmez, Wi-Fi koparsa otomatik bağlanır.
2. Titreme / anlık kayıp koruması: Etiket 1-4 karecik kaybolsa da hemen panik yapmaz; EMA ile yumuşatır.
3. En yakın tehlike önceliği: Birden fazla masa kenarı (ID 2..5) görünürse en yakınını seçer.
4. 4 kenar ortalamalı mesafe hesabı: Çapraz yaklaşımlarda mesafe ölçümü şaşmaz.
5. Vince donanım protokolüyle doğrudan uyumlu (M,<sol>,<sag>,<ms> ve S) + güvenli dry-run test modu.

Örnek kullanımlar:
  # 1) Laptop kamerasıyla anında masaüstü testi (motor bağlı olmadan):
  python hedef_hizalama_v2.py --url 0

  # 2) ESP32-CAM yayınıyla test (sadece ekranda izleme):
  python hedef_hizalama_v2.py --url http://vince-cam.local:81/stream

  # 3) Ayrı ESP32'ye USB COM portundan gerçek motor komutu göndererek:
  python hedef_hizalama_v2.py --url http://vince-cam.local:81/stream --port COM3 --send
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import threading
import time
from typing import Any

import numpy as np


@dataclass
class VisionConfig:
    source: str | int = "http://vince-cam.local:81/stream"
    frame_width: int = 640
    frame_height: int = 480

    # ArUco kimlikleri
    target_id: int = 1
    border_ids: tuple[int, ...] = (2, 3, 4, 5)

    # Kontrol ve güvenlik eşikleri (640x480 piksel ölçeğinde)
    tolerance_px: int = 35           # Merkez ölü bölgesi (+- px)
    target_stop_px: float = 145.0    # Hedefe varış boyutu (4 kenar ortalaması)
    target_slow_px: float = 95.0     # Yumuşak yanaşmaya geçiş boyutu
    border_warn_px: float = 65.0     # Kenar erken durma eşiği
    border_crit_px: float = 95.0     # Kenar acil geri çekilme eşiği

    # Kararlılık / yumuşatma parametreleri
    ema_alpha: float = 0.45          # 0..1 (düşük = daha yumuşak, yüksek = daha seri)
    loss_grace_s: float = 0.45       # Etiket kısa süre kaybolursa son kararı koruma süresi
    search_pwm: int = 95             # Arama dönüş hızı (0..255 Vince ölçeği)
    max_pwm: int = 210               # Güvenli üst motor hızı (<= 255)
    min_turn_pwm: int = 105          # Motorların takılmadan dönmesi için minimum PWM
    step_duration_ms: int = 260      # Her komutun süresi (ESP32 500 ms emniyet kilidiyle uyumlu)
    cmd_interval_s: float = 0.12     # Saniyede en fazla ~8 komut (seri port taşmasını önler)


@dataclass
class NavigationDecision:
    state: str                       # GERI_CEKIL | ACIL_DUR | HEDEF_TAMAM | SOLA_HIZALA | SAGA_HIZALA | ILERI | ARAMA
    left_pwm: int                    # -255..255 (Vince M,sol,sag,ms formatı)
    right_pwm: int                   # -255..255
    duration_ms: int
    deviation_pct: int               # -100..+100
    status_text: str
    color_bgr: tuple[int, int, int]
    marker_size_px: float = 0.0
    active_id: int | None = None
    target_center: tuple[int, int] | None = None

    def to_vince_command(self) -> str:
        """Vince hardware.py ile birebir aynı seri port komutu."""
        if self.left_pwm == 0 and self.right_pwm == 0:
            return "S\n"
        return f"M,{self.left_pwm},{self.right_pwm},{self.duration_ms}\n"

    def to_legacy_packet(self) -> str:
        """Eski prototip ile kıyaslama için okunabilir özet paket."""
        mag = max(abs(self.left_pwm), abs(self.right_pwm))
        pct = int(round((mag / 255.0) * 100))
        return f"<{self.state},{pct},{self.deviation_pct}>"


def marker_mean_edge_px(pts: np.ndarray) -> float:
    """4 köşenin tüm kenarlarının ortalamasını hesaplar (açılı bakışta tutarlı mesafe)."""
    arr = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    edges = [
        float(np.linalg.norm(arr[0] - arr[1])),
        float(np.linalg.norm(arr[1] - arr[2])),
        float(np.linalg.norm(arr[2] - arr[3])),
        float(np.linalg.norm(arr[3] - arr[0])),
    ]
    return sum(edges) * 0.25


class ArucoNavigator:
    """Saf karar motoru (OpenCV penceresinden bağımsız — Vince'e doğrudan entegre edilebilir)."""

    def __init__(self, config: VisionConfig | None = None) -> None:
        self.cfg = config or VisionConfig()
        self._smooth_x: float | None = None
        self._smooth_size: float | None = None
        self._last_target_seen: float = 0.0
        self._last_border_seen: float = 0.0
        self._last_border_decision: NavigationDecision | None = None
        self._last_target_decision: NavigationDecision | None = None
        self._last_turn_dir: int = 1  # +1 sağa, -1 sola (hedef kaybolunca son yönde arar)

    def reset(self) -> None:
        self._smooth_x = None
        self._smooth_size = None
        self._last_target_seen = 0.0
        self._last_border_seen = 0.0
        self._last_border_decision = None
        self._last_target_decision = None

    def _ema(self, prev: float | None, val: float) -> float:
        if prev is None:
            return val
        a = self.cfg.ema_alpha
        return prev * (1.0 - a) + val * a

    def decide(
        self,
        detections: dict[int, np.ndarray],
        frame_width: int | None = None,
        now: float | None = None,
    ) -> NavigationDecision:
        """
        Tespit edilen ArUco köşelerinden ({id: 4x2 ndarray}) güvenli hareket kararı üretir.
        1. Katman: En yakın masa kenarı (ID 2..5) -> acil dur / geri çekil
        2. Katman: Hedef (ID 1) -> oransal hizalama + yumuşak yanaşma
        3. Katman: Kısa kayıp toleransı -> arama modu
        """
        t_now = time.monotonic() if now is None else float(now)
        w = int(frame_width or self.cfg.frame_width)
        center_x = w // 2
        dur = self.cfg.step_duration_ms

        # ── 1. KATMAN: DÜŞME KORUMASI (EN YAKIN SINIRI SEÇ) ──────────────────
        border_hits: list[tuple[float, int]] = []
        for bid in self.cfg.border_ids:
            if bid in detections:
                border_hits.append((marker_mean_edge_px(detections[bid]), bid))

        if border_hits:
            border_hits.sort(key=lambda item: item[0], reverse=True)
            size_px, active_bid = border_hits[0]  # En büyük = en yakın / en tehlikeli kenar
            if size_px >= self.cfg.border_crit_px:
                rev = -min(self.cfg.max_pwm, 175)
                dec = NavigationDecision(
                    state="GERI_CEKIL",
                    left_pwm=rev,
                    right_pwm=rev,
                    duration_ms=dur,
                    deviation_pct=0,
                    status_text=f"TEHLIKE! MASA KENARI (ID:{active_bid}) - GERI CEKILIYOR",
                    color_bgr=(0, 0, 255),
                    marker_size_px=size_px,
                    active_id=active_bid,
                )
            elif size_px >= self.cfg.border_warn_px:
                dec = NavigationDecision(
                    state="ACIL_DUR",
                    left_pwm=0,
                    right_pwm=0,
                    duration_ms=0,
                    deviation_pct=0,
                    status_text=f"SINIR ALGILANDI (ID:{active_bid}) - DURDURULDU",
                    color_bgr=(0, 120, 255),
                    marker_size_px=size_px,
                    active_id=active_bid,
                )
            else:
                dec = NavigationDecision(
                    state="ACIL_DUR",
                    left_pwm=0,
                    right_pwm=0,
                    duration_ms=0,
                    deviation_pct=0,
                    status_text=f"UZAK SINIR (ID:{active_bid}) - BEKLEMEDE",
                    color_bgr=(0, 165, 255),
                    marker_size_px=size_px,
                    active_id=active_bid,
                )
            self._last_border_seen = t_now
            self._last_border_decision = dec
            return dec

        # Kenar etiketi 1-2 kare kaybolduysa hemen ileri atlama (güvenlik payı)
        if self._last_border_decision is not None and (t_now - self._last_border_seen) < self.cfg.loss_grace_s:
            return NavigationDecision(
                state="ACIL_DUR",
                left_pwm=0,
                right_pwm=0,
                duration_ms=0,
                deviation_pct=0,
                status_text="SINIR KONTROL BEKLEMESI - DURDURULDU",
                color_bgr=(0, 120, 255),
            )

        # ── 2. KATMAN: HEDEF HİZALAMA VE YUMUŞAK YANAŞMA ─────────────────────
        if self.cfg.target_id in detections:
            pts = np.asarray(detections[self.cfg.target_id], dtype=np.float32).reshape(4, 2)
            raw_x = float(np.mean(pts[:, 0]))
            raw_y = float(np.mean(pts[:, 1]))
            raw_size = marker_mean_edge_px(pts)

            sx = self._ema(self._smooth_x, raw_x)
            ssize = self._ema(self._smooth_size, raw_size)
            self._smooth_x = sx
            self._smooth_size = ssize

            err_x = sx - center_x
            dev_pct = int(np.clip((err_x / max(1.0, w * 0.5)) * 100.0, -100.0, 100.0))

            if ssize >= self.cfg.target_stop_px:
                dec = NavigationDecision(
                    state="HEDEF_TAMAM",
                    left_pwm=0,
                    right_pwm=0,
                    duration_ms=0,
                    deviation_pct=dev_pct,
                    status_text="HEDEFE HIZALANDI VE ULASILDI!",
                    color_bgr=(0, 230, 80),
                    marker_size_px=ssize,
                    active_id=self.cfg.target_id,
                    target_center=(int(sx), int(raw_y)),
                )
            elif abs(err_x) > self.cfg.tolerance_px:
                turn_pwm = int(
                    np.clip(
                        self.cfg.min_turn_pwm + (abs(dev_pct) / 100.0) * (self.cfg.max_pwm - self.cfg.min_turn_pwm),
                        self.cfg.min_turn_pwm,
                        self.cfg.max_pwm,
                    )
                )
                if err_x < 0:
                    self._last_turn_dir = -1
                    dec = NavigationDecision(
                        state="SOLA_HIZALA",
                        left_pwm=-turn_pwm,
                        right_pwm=turn_pwm,
                        duration_ms=dur,
                        deviation_pct=dev_pct,
                        status_text=f"SOLA HIZALANIYOR | Hata: {int(err_x)}px | PWM: {turn_pwm}",
                        color_bgr=(0, 220, 255),
                        marker_size_px=ssize,
                        active_id=self.cfg.target_id,
                        target_center=(int(sx), int(raw_y)),
                    )
                else:
                    self._last_turn_dir = 1
                    dec = NavigationDecision(
                        state="SAGA_HIZALA",
                        left_pwm=turn_pwm,
                        right_pwm=-turn_pwm,
                        duration_ms=dur,
                        deviation_pct=dev_pct,
                        status_text=f"SAGA HIZALANIYOR | Hata: +{int(err_x)}px | PWM: {turn_pwm}",
                        color_bgr=(0, 220, 255),
                        marker_size_px=ssize,
                        active_id=self.cfg.target_id,
                        target_center=(int(sx), int(raw_y)),
                    )
            else:
                # Ortalı: uzaklığa göre yumuşak doğrusal hız düşüşü + ufak direksiyon düzeltmesi
                fwd = 190 if ssize < self.cfg.target_slow_px else 130
                fwd = min(self.cfg.max_pwm, fwd)
                trim = int(np.clip(err_x * 0.45, -20, 20))
                l_pwm = int(np.clip(fwd + trim, 90, self.cfg.max_pwm))
                r_pwm = int(np.clip(fwd - trim, 90, self.cfg.max_pwm))
                dec = NavigationDecision(
                    state="ILERI",
                    left_pwm=l_pwm,
                    right_pwm=r_pwm,
                    duration_ms=dur,
                    deviation_pct=dev_pct,
                    status_text=f"HIZALANDI - ILERLIYOR | Boyut: {int(ssize)}px | PWM: {l_pwm}/{r_pwm}",
                    color_bgr=(255, 200, 0),
                    marker_size_px=ssize,
                    active_id=self.cfg.target_id,
                    target_center=(int(sx), int(raw_y)),
                )

            self._last_target_seen = t_now
            self._last_target_decision = dec
            return dec

        # ── 3. KATMAN: KISA KAYIP TOLERANSI -> ARAMA ─────────────────────────
        if self._last_target_decision is not None and (t_now - self._last_target_seen) < self.cfg.loss_grace_s:
            # 1-4 karelik ışık/hareket bulanıklığında durup bekle, hemen dönmeye başlama
            return NavigationDecision(
                state="BEKLE",
                left_pwm=0,
                right_pwm=0,
                duration_ms=0,
                deviation_pct=self._last_target_decision.deviation_pct,
                status_text="HEDEF ANLIK KAYBOLDU - DOGRULANIYOR...",
                color_bgr=(180, 180, 180),
            )

        self._smooth_x = None
        self._smooth_size = None
        sp = self.cfg.search_pwm
        l_s, r_s = (sp, -sp) if self._last_turn_dir >= 0 else (-sp, sp)
        return NavigationDecision(
            state="ARAMA",
            left_pwm=l_s,
            right_pwm=r_s,
            duration_ms=dur,
            deviation_pct=0,
            status_text="HEDEF ARANIYOR - CEVRE YAVASCA TARANIYOR",
            color_bgr=(200, 200, 200),
        )


class LatestFrameReader:
    """Kamera tamponunda eski kare birikmesini önleyen ve otomatik yeniden bağlanan okuyucu."""

    def __init__(self, source: str | int, reconnect_delay_s: float = 1.5) -> None:
        self.source = source
        self.reconnect_delay_s = reconnect_delay_s
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._frame_ts: float = 0.0
        self._connected: bool = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def read(self) -> tuple[bool, np.ndarray | None, float]:
        with self._lock:
            if self._frame is None:
                return False, None, 0.0
            return self._connected, self._frame.copy(), self._frame_ts

    def _run(self) -> None:
        import cv2

        while not self._stop.is_set():
            cap = cv2.VideoCapture(self.source)
            if not cap.isOpened():
                with self._lock:
                    self._connected = False
                cap.release()
                self._stop.wait(self.reconnect_delay_s)
                continue

            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass

            with self._lock:
                self._connected = True

            fail_count = 0
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    fail_count += 1
                    if fail_count >= 15:
                        break  # Bağlantı koptu -> yeniden bağlan
                    time.sleep(0.02)
                    continue
                fail_count = 0
                with self._lock:
                    self._frame = frame
                    self._frame_ts = time.monotonic()
                    self._connected = True

            cap.release()
            with self._lock:
                self._connected = False
            if not self._stop.is_set():
                self._stop.wait(self.reconnect_delay_s)


class SerialMotorBridge:
    """Ayrı ESP32'ye USB COM portundan Vince protokolüyle (M,l,r,ms / S) güvenli gönderim."""

    def __init__(self, port: str | None = None, baud: int = 115200, enabled: bool = False) -> None:
        self.port = port
        self.baud = baud
        self.enabled = bool(enabled and port)
        self._ser: Any = None
        self._last_cmd = ""
        self._last_send_ts = 0.0

    def open(self) -> bool:
        if not self.enabled or not self.port:
            return False
        import serial

        self._ser = serial.Serial(self.port, self.baud, timeout=0.5)
        time.sleep(0.4)
        print(f"[SERI] Baglandi: {self.port} ({self.baud} baud)")
        return True

    def send(self, decision: NavigationDecision, min_interval_s: float = 0.12) -> None:
        cmd = decision.to_vince_command()
        now = time.monotonic()
        # Değişen komut anında gider; aynı hareket komutu ESP32 watchdog için periyodik yenilenir
        is_stop = cmd == "S\n"
        changed = cmd != self._last_cmd
        due_keepalive = (not is_stop) and ((now - self._last_send_ts) >= max(min_interval_s, 0.20))

        if not changed and not due_keepalive:
            return
        if changed and not is_stop and (now - self._last_send_ts) < min_interval_s:
            return

        self._last_cmd = cmd
        self._last_send_ts = now
        if self._ser is not None and getattr(self._ser, "is_open", False):
            self._ser.write(cmd.encode("ascii"))
        else:
            print(f"[SIM] {decision.to_legacy_packet():<22} | VINCE: {cmd.strip()}")

    def emergency_stop_and_close(self) -> None:
        if self._ser is not None and getattr(self._ser, "is_open", False):
            try:
                self._ser.write(b"S\n")
                self._ser.flush()
            except Exception:
                pass
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None


def parse_source(raw: str) -> str | int:
    s = str(raw or "").strip()
    return int(s) if s.isdigit() else s


def run_cli() -> None:
    import cv2

    parser = argparse.ArgumentParser(description="Vince Optimize ArUco Hedef Hizalama & Koruma v2")
    parser.add_argument("--url", default="http://vince-cam.local:81/stream", help="ESP32-CAM URL veya webcam indeksi (ör. 0)")
    parser.add_argument("--port", default="", help="Ayrı ESP32 USB COM portu (ör. COM3)")
    parser.add_argument("--baud", type=int, default=115200, help="Seri port hızı")
    parser.add_argument("--send", action="store_true", help="Seri porttan gerçek motor komutu gönder (yoksa simülasyon)")
    parser.add_argument("--headless", action="store_true", help="Önizleme penceresi açmadan çalış")
    args = parser.parse_args()

    cfg = VisionConfig(source=parse_source(args.url))
    aruco_dict = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    detector = cv2.aruco.ArucoDetector(aruco_dict, cv2.aruco.DetectorParameters())
    nav = ArucoNavigator(cfg)

    reader = LatestFrameReader(cfg.source)
    bridge = SerialMotorBridge(port=args.port or None, baud=args.baud, enabled=args.send)
    if args.send:
        bridge.open()

    print(f"[BASLADI] Kaynak: {cfg.source} | Mod: {'GERCEK MOTOR' if bridge.enabled else 'SIMULASYON'}")
    reader.start()

    try:
        while True:
            ok, frame, ts = reader.read()
            if not ok or frame is None or (time.monotonic() - ts) > 1.5:
                # Kamera kesildiyse robotu anında durdur!
                bridge.send(
                    NavigationDecision(
                        state="ACIL_DUR",
                        left_pwm=0,
                        right_pwm=0,
                        duration_ms=0,
                        deviation_pct=0,
                        status_text="KAMERA BAGLANTISI BEKLENIYOR - MOTORLAR DURDURULDU",
                        color_bgr=(0, 0, 255),
                    ),
                    min_interval_s=0.1,
                )
                if not args.headless:
                    blank = np.zeros((cfg.frame_height, cfg.frame_width, 3), dtype=np.uint8)
                    cv2.putText(blank, "Kamera akisi bekleniyor...", (150, 240), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2)
                    cv2.imshow("VINCE Vision v2", blank)
                    if cv2.waitKey(50) & 0xFF == ord("q"):
                        break
                else:
                    time.sleep(0.1)
                continue

            if frame.shape[1] != cfg.frame_width or frame.shape[0] != cfg.frame_height:
                frame = cv2.resize(frame, (cfg.frame_width, cfg.frame_height))

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            corners, ids, _ = detector.detectMarkers(gray)

            detections: dict[int, np.ndarray] = {}
            if ids is not None:
                for i, mid in enumerate(ids.flatten()):
                    detections[int(mid)] = corners[i][0]

            decision = nav.decide(detections, frame_width=cfg.frame_width)
            bridge.send(decision, min_interval_s=cfg.cmd_interval_s)

            if not args.headless:
                cx = cfg.frame_width // 2
                cv2.line(frame, (cx, 0), (cx, cfg.frame_height), (255, 255, 255), 1)
                cv2.line(frame, (cx - cfg.tolerance_px, 0), (cx - cfg.tolerance_px, cfg.frame_height), (120, 120, 120), 1)
                cv2.line(frame, (cx + cfg.tolerance_px, 0), (cx + cfg.tolerance_px, cfg.frame_height), (120, 120, 120), 1)

                if ids is not None:
                    cv2.aruco.drawDetectedMarkers(frame, corners, ids)
                if decision.target_center is not None:
                    tx, ty = decision.target_center
                    cv2.circle(frame, (tx, ty), 7, (0, 255, 0), -1)
                    cv2.line(frame, (cx, ty), (tx, ty), (0, 255, 255), 2)

                cv2.rectangle(frame, (0, 0), (cfg.frame_width, 36), (12, 12, 12), -1)
                cv2.putText(
                    frame,
                    f"VINCE VISION v2 | {decision.to_legacy_packet()} | CMD: {decision.to_vince_command().strip()}",
                    (10, 24),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.52,
                    (255, 255, 255),
                    1,
                )
                cv2.rectangle(frame, (0, cfg.frame_height - 40), (cfg.frame_width, cfg.frame_height), (12, 12, 12), -1)
                cv2.putText(
                    frame,
                    decision.status_text,
                    (10, cfg.frame_height - 14),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.56,
                    decision.color_bgr,
                    2,
                )
                cv2.imshow("VINCE Vision v2", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
            else:
                time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.emergency_stop_and_close()
        reader.stop()
        if not args.headless:
            cv2.destroyAllWindows()
        print("[DURDURULDU] Motorlara ACIL DUR (S) gonderildi.")


if __name__ == "__main__":
    run_cli()
