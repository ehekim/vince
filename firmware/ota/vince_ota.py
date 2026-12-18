"""
VINCE — Kablosuz HTTP Push OTA Yükleyici (ESP32-C3 Robot & ESP32-CAM)

Kullanım:
  python vince_ota.py --target robot             # ESP32-C3 derle + kablosuz yükle + doğrula
  python vince_ota.py --target cam               # ESP32-CAM derle + kablosuz yükle + doğrula
  python vince_ota.py --target robot --skip-build
  python vince_ota.py --target robot --ip 192.168.64.74
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
FIRMWARE_ROOT = ROOT.parent


def find_pio_exe() -> str:
    """PlatformIO CLI (pio) yolunu ortam değişkeni, PATH veya varsayılan kurulumdan bulur."""
    env_pio = os.environ.get("PIO_EXE", "").strip()
    if env_pio and Path(env_pio).exists():
        return env_pio
    which_pio = shutil.which("pio") or shutil.which("platformio")
    if which_pio:
        return which_pio
    candidates = [
        Path.home() / ".platformio" / "penv" / "Scripts" / "pio.exe",
        Path.home() / ".platformio" / "penv" / "bin" / "pio",
        FIRMWARE_ROOT.parent / ".venv" / "Scripts" / "pio.exe",
    ]
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return "pio"


TARGETS = {
    "robot": {
        "name": "ESP32-C3 SuperMini (Robot)",
        "project_dir": FIRMWARE_ROOT / "esp32_robot_firmware",
        "pio_env": "esp32c3",
        "bin_rel": Path(".pio/build/esp32c3/firmware.bin"),
        "udp_port": 4210,
        "udp_probe": b"PING\n",
        "udp_tag": "VINCE_ROBOT",
        "http_port": 8080,
        "upload_mode": "multipart",
    },
    "cam": {
        "name": "ESP32-CAM (OV5640 Kamera)",
        "project_dir": FIRMWARE_ROOT / "esp32_cam_firmware",
        "pio_env": "esp32cam",
        "bin_rel": Path(".pio/build/esp32cam/firmware.bin"),
        "udp_port": 4211,
        "udp_probe": b"VINCE_CAM_DISCOVER\n",
        "udp_tag": "VINCE_CAM",
        "http_port": 80,
        "upload_mode": "raw",
    },
}


def _local_subnets() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip.startswith(("127.", "169.254.")):
                continue
            parts = ip.split(".")
            if len(parts) == 4:
                pref = f"{parts[0]}.{parts[1]}.{parts[2]}"
                if pref not in seen:
                    seen.add(pref)
                    out.append((pref, ip))
    except OSError:
        pass
    return out


def _arp_ips(prefixes: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    try:
        res = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=1.5)
        for ip in re.findall(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", res.stdout or ""):
            if ip.endswith((".0", ".255")) or ip in seen:
                continue
            if any(ip.startswith(p + ".") for p in prefixes):
                seen.add(ip)
                out.append(ip)
    except Exception:
        pass
    return out


def discover_board(port: int, probe: bytes, tag: str, timeout_s: float = 1.2) -> tuple[str, str] | None:
    """Windows ARP kuyruğunu taşırmadan (broadcast + ARP + 24'lü blok) kartın IP'sini bulur."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        def drain(wait_s: float) -> tuple[str, str] | None:
            end_ts = time.monotonic() + max(0.02, wait_s)
            while time.monotonic() < end_ts:
                sock.settimeout(max(0.01, end_ts - time.monotonic()))
                try:
                    data, addr = sock.recvfrom(256)
                except OSError:
                    return None
                txt = data.decode("ascii", errors="ignore").strip()
                if tag in txt or "PONG" in txt:
                    return str(addr[0]), txt
            return None

        subnets = _local_subnets()
        prefixes = [p for p, _ in subnets]
        own_ips = {ip for _, ip in subnets}

        for tgt in ["255.255.255.255"] + [f"{p}.255" for p in prefixes]:
            try:
                sock.sendto(probe, (tgt, port))
            except OSError:
                pass
        for ip in _arp_ips(prefixes):
            if ip not in own_ips:
                try:
                    sock.sendto(probe, (ip, port))
                except OSError:
                    pass
        found = drain(0.15)
        if found:
            return found

        all_ips = [
            f"{pref}.{h}"
            for pref, own in subnets
            for h in range(1, 255)
            if f"{pref}.{h}" != own
        ]
        for i in range(0, len(all_ips), 24):
            for ip in all_ips[i : i + 24]:
                try:
                    sock.sendto(probe, (ip, port))
                except OSError:
                    pass
            found = drain(0.04)
            if found:
                return found

        return drain(min(0.5, timeout_s))
    finally:
        sock.close()


def probe_udp_rtt(ip: str, port: int, probe: bytes, count: int = 3) -> tuple[float, str]:
    rtts: list[float] = []
    last_txt = ""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(0.4)
        for _ in range(count):
            t0 = time.perf_counter()
            sock.sendto(probe, (ip, port))
            data, _ = sock.recvfrom(256)
            rtts.append((time.perf_counter() - t0) * 1000.0)
            last_txt = data.decode("ascii", errors="ignore").strip()
    finally:
        sock.close()
    return (sum(rtts) / len(rtts) if rtts else -1.0), last_txt


def build_firmware(cfg: dict) -> Path:
    proj: Path = cfg["project_dir"]
    env_name: str = cfg["pio_env"]
    print(f"[1/4] Derleniyor: {cfg['name']} ({env_name})...")
    pio_exe = find_pio_exe()
    if pio_exe == "pio" and not shutil.which("pio"):
        raise RuntimeError(
            "PlatformIO (pio) bulunamadı. Kurmak için: pip install platformio (veya PIO_EXE ortam değişkenini ayarlayın)."
        )
    proc = subprocess.run(
        [pio_exe, "run", "-e", env_name],
        cwd=str(proj),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"PlatformIO derleme hatası (exit={proc.returncode})")
    bin_path = proj / cfg["bin_rel"]
    if not bin_path.exists():
        raise RuntimeError(f"firmware.bin bulunamadı: {bin_path}")
    print(f"      Hazır: {bin_path.name} ({bin_path.stat().st_size:,} byte)")
    return bin_path


def run_ota(target_key: str, ip_override: str = "", skip_build: bool = False) -> int:
    cfg = TARGETS[target_key]
    print("=" * 64)
    print(f" VINCE KABLOSUZ HTTP PUSH OTA — {cfg['name']}")
    print("=" * 64)

    if skip_build:
        bin_path = cfg["project_dir"] / cfg["bin_rel"]
        if not bin_path.exists():
            print(f"[HATA] Hazır firmware.bin yok: {bin_path}")
            return 1
        print(f"[1/4] Derleme atlandı -> {bin_path.name} ({bin_path.stat().st_size:,} byte)")
    else:
        bin_path = build_firmware(cfg)

    print(f"[2/4] Kart Wi-Fi ağında aranıyor (UDP {cfg['udp_port']})...")
    ip = ip_override.strip()
    if not ip:
        found = None
        for _ in range(2):
            found = discover_board(cfg["udp_port"], cfg["udp_probe"], cfg["udp_tag"])
            if found:
                break
            time.sleep(0.3)
        if not found:
            print("[HATA] Kart Wi-Fi ağında bulunamadı! Kart açık ve bilgisayar ile aynı 2.4 GHz Wi-Fi ağında mı?")
            return 2
        ip, reply = found
        print(f"      Bulundu: {ip} -> {reply}")
    else:
        print(f"      Manuel IP: {ip}")

    base_url = f"http://{ip}" if cfg["http_port"] == 80 else f"http://{ip}:{cfg['http_port']}"
    try:
        st = httpx.get(f"{base_url}/status", timeout=4.0)
        st.raise_for_status()
        print(f"      Ön durum ({st.status_code}): {st.text}")
    except Exception as e:
        print(f"[HATA] {base_url}/status erişilemedi (kartta HTTP OTA yazılımı yüklü mü?): {e}")
        return 3

    print(f"[3/4] Kablosuz yazılım yükleniyor -> {base_url}/update ...")
    t_start = time.perf_counter()
    try:
        # Windows'un yerleşik curl.exe'si HTTP/1.1 + Connection: close ile ESP32 WebServer'da takılmaz ve canlı ilerleme gösterir
        curl_cmd = [
            "curl.exe",
            "-sS",
            "--show-error",
            "--max-time", "60",
            "--http1.1",
            "--no-keepalive",
            "-H", "Expect:",
            "-H", "Connection: close",
            "-w", "\nHTTP_CODE:%{http_code}",
        ]
        if cfg["upload_mode"] == "multipart":
            curl_cmd += ["-F", f"firmware=@{bin_path}", f"{base_url}/update"]
        else:
            curl_cmd += [
                "-X", "POST",
                "-H", "Content-Type: application/octet-stream",
                "--data-binary", f"@{bin_path}",
                f"{base_url}/update",
            ]
        proc = subprocess.run(curl_cmd, capture_output=True, text=True, timeout=65)
        dt = time.perf_counter() - t_start
        out = (proc.stdout or "").strip()
        code = 0
        body = out
        if "HTTP_CODE:" in out:
            body, code_str = out.rsplit("HTTP_CODE:", 1)
            body = body.strip()
            try:
                code = int(code_str.strip())
            except ValueError:
                code = 0
        print(f"      Yanıt ({code}) [{dt:.2f} sn]: {body}")
        if proc.returncode != 0 or code != 200 or "OK,OTA_SUCCESS" not in body:
            err_detail = (proc.stderr or "").strip()
            print(f"[HATA] OTA yüklemesi onaylanmadı! (rc={proc.returncode}, stderr={err_detail})")
            return 4
    except Exception as e:
        print(f"[HATA] OTA gönderim hatası: {e}")
        return 4

    print("[4/4] Kartın yeni OTA slotundan yeniden başlaması bekleniyor...")
    time.sleep(4.0)
    post_ip = ""
    for attempt in range(8):
        found2 = discover_board(cfg["udp_port"], cfg["udp_probe"], cfg["udp_tag"], timeout_s=1.0)
        if found2:
            post_ip = found2[0]
            break
        time.sleep(0.8)

    if not post_ip:
        print("[UYARI] Kart yeniden başladı ama henüz ağda görünmedi; birkaç saniye sonra tekrar kontrol et.")
        return 5

    avg_rtt, pong = probe_udp_rtt(post_ip, cfg["udp_port"], cfg["udp_probe"], count=3)
    post_base = f"http://{post_ip}" if cfg["http_port"] == 80 else f"http://{post_ip}:{cfg['http_port']}"
    st2 = httpx.get(f"{post_base}/status", timeout=4.0)
    print(f"      Yeni slot doğrulandı! IP: {post_ip} | Ort. UDP Ping: {avg_rtt:.1f} ms")
    print(f"      PONG  : {pong}")
    print(f"      STATUS: {st2.text}")
    print("=" * 64)
    print(" BAŞARILI — KABLOSUZ OTA GÜNCELLEMESİ TAMAMLANDI!")
    print("=" * 64)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="VINCE Kablosuz HTTP Push OTA Yükleyici")
    parser.add_argument("--target", choices=("robot", "cam"), required=True, help="Hedef kart: robot veya cam")
    parser.add_argument("--ip", default="", help="Opsiyonel sabit IP (boş bırakılırsa otomatik bulur)")
    parser.add_argument("--skip-build", action="store_true", help="Derlemeyi atla, mevcut firmware.bin dosyasını yükle")
    args = parser.parse_args()
    try:
        return run_ota(args.target, ip_override=args.ip, skip_build=args.skip_build)
    except Exception as exc:
        print(f"[HATA] {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
