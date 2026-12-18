"""Vince uzaktan güncelleme modülü (GitHub Releases / main dalı kontrolü ve güvenli uygulama)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from vince import __version__
from vince.config import ROOT_DIR, get_logger

log = get_logger("tools.updater")

GITHUB_REPO = "ehekim/vince"


def _parse_semver(ver: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(ver or ""))]
    return tuple(nums) if nums else (0,)


def is_newer_version(remote: str, current: str = __version__) -> bool:
    r = _parse_semver(remote)
    c = _parse_semver(current)
    n = max(len(r), len(c))
    r_pad = r + (0,) * (n - len(r))
    c_pad = c + (0,) * (n - len(c))
    return r_pad > c_pad


def check_remote_update(repo: str = GITHUB_REPO) -> dict[str, Any]:
    """GitHub Releases (yoksa main dalı __version__) üzerinden yeni sürüm kontrolü yapar."""
    import httpx

    cur = str(__version__ or "1.0.0")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": f"Vince/{cur}"}
    api_rel = f"https://api.github.com/repos/{repo}/releases/latest"
    repo_url = f"https://github.com/{repo}"

    try:
        r = httpx.get(api_rel, headers=headers, timeout=5.0, follow_redirects=True)
        if r.status_code == 200:
            data = r.json()
            tag = str(data.get("tag_name") or data.get("name") or "").lstrip("vV").strip()
            assets = data.get("assets") or []
            zip_url = ""
            for a in assets:
                name = str(a.get("name") or "").lower()
                if name.endswith(".zip"):
                    zip_url = str(a.get("browser_download_url") or "")
                    break
            avail = bool(tag) and is_newer_version(tag, cur)
            return {
                "ok": True,
                "current_version": cur,
                "remote_version": tag or cur,
                "update_available": avail,
                "release_url": str(data.get("html_url") or repo_url),
                "download_url": zip_url,
                "notes": str(data.get("body") or "").strip()[:280],
                "message": (
                    f"Yeni sürüm bulundu: v{tag} (mevcut: v{cur})"
                    if avail
                    else f"Vince güncel (v{cur})."
                ),
            }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "current_version": cur,
            "remote_version": cur,
            "update_available": False,
            "release_url": repo_url,
            "download_url": "",
            "message": f"Güncelleme sunucusuna erişilemedi: {e}",
        }

    # Release yoksa main dalındaki __version__ dosyasını kontrol et
    try:
        raw_url = f"https://raw.githubusercontent.com/{repo}/main/vince/__init__.py"
        r2 = httpx.get(raw_url, headers=headers, timeout=5.0, follow_redirects=True)
        remote_ver = cur
        if r2.status_code == 200:
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', r2.text)
            if m:
                remote_ver = m.group(1).strip()
        avail = is_newer_version(remote_ver, cur)
        return {
            "ok": True,
            "current_version": cur,
            "remote_version": remote_ver,
            "update_available": avail,
            "release_url": repo_url,
            "download_url": "",
            "notes": "",
            "message": (
                f"Yeni sürüm bulundu: v{remote_ver} (mevcut: v{cur})"
                if avail
                else f"Vince güncel (v{cur})."
            ),
        }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "current_version": cur,
            "remote_version": cur,
            "update_available": False,
            "release_url": repo_url,
            "download_url": "",
            "message": f"Güncelleme kontrolü başarısız: {e}",
        }


def apply_remote_update(download_url: str = "", release_url: str = "") -> dict[str, Any]:
    """GitHub Release zip paketini indirip kullanıcı verilerini koruyarak Vince'i günceller."""
    import httpx

    url = str(download_url or "").strip()
    if not url:
        # Kaynak klasörden (git) çalışılıyorsa git pull dene
        if (ROOT_DIR / ".git").exists():
            try:
                proc = subprocess.run(
                    ["git", "pull", "--ff-only"],
                    cwd=str(ROOT_DIR),
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if proc.returncode == 0:
                    return {
                        "ok": True,
                        "restarting": False,
                        "message": f"Depo güncellendi: {(proc.stdout or '').strip() or 'Tamamlandı'}",
                    }
            except Exception:  # noqa: BLE001
                pass
        return {
            "ok": False,
            "restarting": False,
            "open_url": release_url or f"https://github.com/{GITHUB_REPO}/releases",
            "message": "Otomatik zip paketi bulunamadı; GitHub sayfası açılabilir.",
        }

    if not getattr(sys, "frozen", False):
        return {
            "ok": False,
            "restarting": False,
            "open_url": release_url or url,
            "message": "Geliştirme modundasın — güncelleme yalnızca paketlenmiş Vince.exe üzerinde otomatik uygulanır.",
        }

    tmp_root = Path(tempfile.mkdtemp(prefix="vince_upd_"))
    zip_path = tmp_root / "vince_update.zip"
    ext_dir = tmp_root / "extracted"
    try:
        with httpx.stream("GET", url, timeout=30.0, follow_redirects=True) as resp:
            resp.raise_for_status()
            with zip_path.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(ext_dir)
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(tmp_root, ignore_errors=True)
        return {"ok": False, "restarting": False, "message": f"Güncelleme indirilemedi: {e}"}

    # Paketin içindeki kök klasörü bul (Vince.exe içeren dizin)
    src_root = ext_dir
    for cand in ext_dir.rglob("Vince.exe"):
        src_root = cand.parent
        break

    app_dir = Path(sys.executable).resolve().parent
    pid = os.getpid()
    bat_path = tmp_root / "apply_update.bat"
    bat_content = (
        "@echo off\r\n"
        "timeout /t 2 /nobreak >nul\r\n"
        f":wait\r\ntasklist /FI \"PID eq {pid}\" 2>NUL | find /I \"{pid}\" >NUL && (timeout /t 1 /nobreak >nul & goto wait)\r\n"
        f"robocopy \"{src_root}\" \"{app_dir}\" /E /IS /IT /XF .env config.yaml karakter.txt hafiza.txt /XD data >nul\r\n"
        f"start \"\" \"{app_dir / 'Vince.exe'}\"\r\n"
        f"rmdir /S /Q \"{tmp_root}\"\r\n"
    )
    bat_path.write_text(bat_content, encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(["cmd.exe", "/c", str(bat_path)], creationflags=flags)
    return {
        "ok": True,
        "restarting": True,
        "message": "Güncelleme indirildi — Vince birkaç saniye içinde yeniden başlayacak…",
    }
