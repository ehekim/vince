"""ESP32-CAM için yerel yüz tanıma (OpenCV YuNet + SFace), duygu durumu analizi ve kişiye özel tavır motoru."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

import numpy as np

from vince.config import DATA_DIR, cfg, get_logger
from vince.tools import hardware, usb_cam, vision

log = get_logger("tools.face_vision")

YUNET_FILENAME = "face_detection_yunet_2023mar.onnx"
SFACE_FILENAME = "face_recognition_sface_2021dec.onnx"
YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
SFACE_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"

_EMOTION_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
)
_EMOTION_429_COOLDOWN_S = 90.0

ATTITUDE_PRESETS: dict[str, tuple[str, str]] = {
    "samimi": ("Samimi / Kanka", "Samimi, esprili, kanka gibi rahat ve sıcak konuş; arada hafif takılabilirsin."),
    "resmi": ("Resmi / Saygılı", "Son derece saygılı, nazik, resmi ve profesyonel konuş; ölçülü ve net ol."),
    "neseli": ("Neşeli / Enerjik", "Çok enerjik, neşeli, şakacı ve motive edici bir tonda konuş."),
    "sakin": ("Sakin / Destekleyici", "Yumuşak, dingin, empatik ve destekleyici bir ton kullan."),
    "mesafeli": ("Kibar Misafir", "Kibar, ilgili ama ölçülü ve kısa bir misafir tonuyla konuş."),
}

STRANGER_ATTITUDE = (
    "Henüz tanımadığın bir misafir: kibar, sıcak ama ölçülü ol; gerekirse adını sorup tanışabilirsin."
)

EMOTION_TONE_HINTS: dict[str, tuple[str, str]] = {
    "mutlu": ("MUTLU", "Neşeli, enerjik ve pozitif bir tonla karşılık ver."),
    "yorgun": ("YORGUN", "Daha yumuşak, şefkatli ve destekleyici bir ses tonu kullan; kısa mola önerebilirsin."),
    "stresli": ("STRESLİ", "Sakinleştirici, güven verici, telaşsız ve çözüm odaklı konuş."),
    "uzgun": ("ÜZGÜN", "Empatik, nazik, sıcak ve moral verici bir tonda konuş."),
    "odakli": ("ODAKLI", "Kısa, net ve dikkat dağıtmadan doğrudan konuya giren bir ton kullan."),
    "saskin": ("ŞAŞKIN", "Açıklayıcı, sakin ve merak uyandırıcı bir tonla anlat."),
    "kizgin": ("GERGİN", "Alttan alan, soğukkanlı, sabırlı ve yapıcı bir tonla konuş."),
    "sakin": ("SAKİN", "Doğal, dengeli ve akıcı bir tonda konuş."),
}

_TR_SLUG = str.maketrans("çğıöşüÇĞİÖŞÜ ", "cgiosucgiosu_")

_context_sink_lock = threading.Lock()
_context_sink: Callable[[str, bool], None] | None = None

_emotion_client_lock = threading.Lock()
_emotion_client: Any = None
_emotion_client_key: str = ""
_no_thinking_emotion_models: set[str] = set()
_emotion_cooldown_until: dict[str, float] = {}


def set_context_sink(sink: Callable[[str, bool], None] | None) -> None:
    """Canlı Gemini oturumuna (text, turn_complete) kişi/duygu bağlamı ileten kancayı bağlar."""
    global _context_sink
    with _context_sink_lock:
        _context_sink = sink


def _push_live_context(text: str, turn_complete: bool = False) -> bool:
    with _context_sink_lock:
        sink = _context_sink
    if sink is None:
        return False
    try:
        sink(text, turn_complete)
        return True
    except Exception as e:  # noqa: BLE001
        log.debug("Canlı yüz bağlamı iletilemedi: %s", e)
        return False


def _slug_id(name: str) -> str:
    cleaned = name.strip().translate(_TR_SLUG).lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "", cleaned).strip("_")
    return cleaned or f"kisi_{int(time.time())}"


def _normalize_vec(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-8:
        arr = arr / norm
    return arr


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    va = _normalize_vec(a)
    vb = _normalize_vec(b)
    if va.shape != vb.shape or va.size == 0:
        return 0.0
    return float(np.dot(va, vb))


def resolve_attitude_text(attitude: str = "", preset: str = "samimi") -> tuple[str, str]:
    key = str(preset or "samimi").strip().lower()
    if key not in ATTITUDE_PRESETS:
        key = "samimi"
    custom = str(attitude or "").strip()
    if custom:
        return key, custom
    return key, ATTITUDE_PRESETS[key][1]


def build_attitude_directive(
    person_name: str,
    recognized: bool,
    relation: str = "",
    attitude: str = "",
    emotion: str = "",
    cue: str = "",
    tone_hint: str = "",
    proactive_greet: bool = False,
) -> str:
    """Gemini Live oturumu için kişiye ve duygu durumuna özel tavır yönergesi üretir."""
    em_key = str(emotion or "").strip().lower()
    em_label, default_hint = EMOTION_TONE_HINTS.get(em_key, ("", ""))
    final_hint = str(tone_hint or "").strip() or default_hint

    if recognized and person_name:
        who = f"{person_name}" + (f" ({relation})" if relation else "")
        att = attitude.strip() or ATTITUDE_PRESETS["samimi"][1]
    else:
        who = "Tanınmayan Misafir (yabancı)"
        att = STRANGER_ATTITUDE

    parts = [
        f"KAMERA KİŞİ BAĞLAMI — Şu an kamerada görünen kişi: {who}.",
        f"Kişiye özel tavır kuralı: {att}",
    ]
    if em_label:
        obs = f" ({cue.strip()})" if cue and cue.strip() else ""
        parts.append(f"Güncel duygu durumu: {em_label}{obs}.")
    if final_hint:
        parts.append(f"Ses tonu ve üslup uyarlaması: {final_hint}")

    if proactive_greet:
        parts.append(
            "Bu kişi kameranın önüne yeni geldi. Kişiye özel tavrına ve duygu durumuna uygun şekilde "
            "tek kısa, doğal bir cümleyle selam ver veya halini hatırını sor. Sistem mesajından veya kameradan teknik olarak bahsetme."
        )
    else:
        parts.append(
            "Bundan sonraki yanıtlarında ses tonunu, hitabını ve tavrını bu kişiye ve duygu durumuna göre doğal biçimde uyarla. "
            "Kullanıcı sormadıkça sistem bilgisini okuma."
        )
    return "[sistem: " + " ".join(parts) + "]"


# ── Model İndirme ve Yönetimi ───────────────────────────────────────────────

def models_dir() -> Path:
    return DATA_DIR / "models"


def _download_file(url: str, dest: Path, timeout_s: float = 90.0) -> None:
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    log.info("⬇️ Yüz modeli indiriliyor: %s", dest.name)
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout_s) as client:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
        tmp.replace(dest)
        log.info("✅ Yüz modeli hazır: %s (%d byte)", dest.name, dest.stat().st_size)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def ensure_face_models(auto_download: bool = True) -> tuple[Path, Path]:
    mdir = models_dir()
    yunet = mdir / YUNET_FILENAME
    sface = mdir / SFACE_FILENAME
    if auto_download:
        if not yunet.is_file() or yunet.stat().st_size < 100_000:
            _download_file(YUNET_URL, yunet, timeout_s=45.0)
        if not sface.is_file() or sface.stat().st_size < 10_000_000:
            _download_file(SFACE_URL, sface, timeout_s=120.0)
    if not yunet.is_file() or not sface.is_file():
        raise FileNotFoundError(f"Yüz modelleri eksik: {mdir}")
    return yunet, sface


# ── Kişi Profil Deposu (data/faces.json) ────────────────────────────────────

class FaceProfileStore:
    """Kayıtlı kişilerin yüz vektörleri ve kişiye özel tavır profilleri."""

    def __init__(self, path: Path | None = None) -> None:
        self._path_override = path
        self._lock = threading.RLock()
        self._profiles: dict[str, dict[str, Any]] = {}
        self._loaded_path: Path | None = None

    @property
    def path(self) -> Path:
        return self._path_override if self._path_override is not None else (DATA_DIR / "faces.json")

    def _ensure_loaded(self) -> None:
        p = self.path
        if self._loaded_path == p:
            return
        self._profiles = {}
        self._loaded_path = p
        if not p.is_file():
            return
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            items = raw.get("profiles") if isinstance(raw, dict) else []
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    pid = str(item.get("id") or "").strip()
                    name = str(item.get("name") or "").strip()
                    embs = item.get("embeddings") or []
                    if pid and name and isinstance(embs, list):
                        self._profiles[pid] = {
                            "id": pid,
                            "name": name,
                            "relation": str(item.get("relation") or "").strip(),
                            "attitude_preset": str(item.get("attitude_preset") or "samimi").strip(),
                            "attitude": str(item.get("attitude") or ATTITUDE_PRESETS["samimi"][1]).strip(),
                            "embeddings": [list(map(float, e)) for e in embs if isinstance(e, (list, tuple)) and len(e) > 0],
                            "updated_at": str(item.get("updated_at") or ""),
                        }
        except Exception as e:  # noqa: BLE001
            log.warning("Yüz profilleri okunamadı (%s): %s", p, e)

    def _save_locked(self) -> None:
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "profiles": list(self._profiles.values())}
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)

    def list_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_loaded()
            out: list[dict[str, Any]] = []
            for p in self._profiles.values():
                out.append({
                    "id": p["id"],
                    "name": p["name"],
                    "relation": p["relation"],
                    "attitude_preset": p["attitude_preset"],
                    "attitude": p["attitude"],
                    "samples": len(p["embeddings"]),
                    "updated_at": p["updated_at"],
                })
            out.sort(key=lambda item: item["name"].lower())
            return out

    def upsert_profile(
        self,
        name: str,
        embeddings: list[np.ndarray],
        relation: str = "",
        attitude: str = "",
        attitude_preset: str = "samimi",
        replace_embeddings: bool = False,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("Kişi adı boş olamaz.")
        pid = _slug_id(clean_name)
        preset_key, att_text = resolve_attitude_text(attitude, attitude_preset)
        norm_vecs = [_normalize_vec(e).tolist() for e in embeddings if np.asarray(e).size > 0]

        with self._lock:
            self._ensure_loaded()
            prev = self._profiles.get(pid)
            if prev is not None and not replace_embeddings:
                merged = list(prev.get("embeddings") or []) + norm_vecs
                merged = merged[-12:]  # Kişi başına en fazla 12 güncel vektör
            else:
                merged = norm_vecs[-12:]
            if not merged:
                raise ValueError("En az bir yüz örneği gerekli.")
            self._profiles[pid] = {
                "id": pid,
                "name": clean_name,
                "relation": str(relation or (prev.get("relation") if prev else "")).strip(),
                "attitude_preset": preset_key,
                "attitude": att_text,
                "embeddings": merged,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._save_locked()
            p = self._profiles[pid]
            return {
                "id": p["id"],
                "name": p["name"],
                "relation": p["relation"],
                "attitude_preset": p["attitude_preset"],
                "attitude": p["attitude"],
                "samples": len(p["embeddings"]),
            }

    def update_attitude(
        self, name_or_id: str, attitude: str = "", attitude_preset: str = "", relation: str | None = None
    ) -> dict[str, Any] | None:
        key = _slug_id(name_or_id)
        with self._lock:
            self._ensure_loaded()
            target = self._profiles.get(key)
            if target is None:
                low = str(name_or_id or "").strip().lower()
                for p in self._profiles.values():
                    if p["name"].lower() == low:
                        target = p
                        break
            if target is None:
                return None
            preset_key, att_text = resolve_attitude_text(
                attitude, attitude_preset or target.get("attitude_preset", "samimi")
            )
            target["attitude_preset"] = preset_key
            target["attitude"] = att_text
            if relation is not None:
                target["relation"] = relation.strip()
            target["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._save_locked()
            return {
                "id": target["id"],
                "name": target["name"],
                "relation": target["relation"],
                "attitude_preset": target["attitude_preset"],
                "attitude": target["attitude"],
                "samples": len(target["embeddings"]),
            }

    def delete_profile(self, name_or_id: str) -> bool:
        key = _slug_id(name_or_id)
        with self._lock:
            self._ensure_loaded()
            if key in self._profiles:
                del self._profiles[key]
                self._save_locked()
                return True
            low = str(name_or_id or "").strip().lower()
            for pid, p in list(self._profiles.items()):
                if p["name"].lower() == low:
                    del self._profiles[pid]
                    self._save_locked()
                    return True
            return False

    def match(self, embedding: np.ndarray, threshold: float = 0.38) -> tuple[dict[str, Any] | None, float]:
        vec = _normalize_vec(embedding)
        if vec.size == 0:
            return None, 0.0
        best_prof: dict[str, Any] | None = None
        best_score = -1.0
        with self._lock:
            self._ensure_loaded()
            for prof in self._profiles.values():
                embs = prof.get("embeddings") or []
                if not embs:
                    continue
                mat = np.asarray(embs, dtype=np.float32)
                if mat.ndim != 2 or mat.shape[1] != vec.size:
                    continue
                sims = mat @ vec
                max_sim = float(np.max(sims))
                mean_vec = _normalize_vec(np.mean(mat, axis=0))
                mean_sim = float(np.dot(mean_vec, vec))
                score = 0.65 * max_sim + 0.35 * mean_sim
                if score > best_score:
                    best_score = score
                    best_prof = prof
        if best_prof is not None and best_score >= threshold:
            return (
                {
                    "id": best_prof["id"],
                    "name": best_prof["name"],
                    "relation": best_prof["relation"],
                    "attitude_preset": best_prof["attitude_preset"],
                    "attitude": best_prof["attitude"],
                },
                best_score,
            )
        return None, max(0.0, best_score)


# ── Duygu Durumu Analizi (Tek Kare · Gemini Flash MINIMAL) ──────────────────

def _get_emotion_client(key: str):
    global _emotion_client, _emotion_client_key
    from google import genai

    with _emotion_client_lock:
        if _emotion_client is None or _emotion_client_key != key:
            _emotion_client = genai.Client(
                api_key=key,
                http_options={"api_version": "v1beta", "timeout": 15000},
            )
            _emotion_client_key = key
        return _emotion_client


def _build_emotion_config(types_mod: Any, model: str, include_thinking: bool = True):
    if not hasattr(types_mod, "GenerateContentConfig"):
        return None
    kwargs: dict[str, Any] = {
        "temperature": 0.2,
        "max_output_tokens": 180,
    }
    if include_thinking and hasattr(types_mod, "ThinkingConfig"):
        if model.startswith("gemini-3") and hasattr(types_mod, "ThinkingLevel"):
            kwargs["thinking_config"] = types_mod.ThinkingConfig(
                thinking_level=types_mod.ThinkingLevel.MINIMAL
            )
        else:
            kwargs["thinking_config"] = types_mod.ThinkingConfig(thinking_budget=0)
    return types_mod.GenerateContentConfig(**kwargs)


def _parse_emotion_json(raw_text: str) -> dict[str, Any]:
    txt = str(raw_text or "").strip()
    m = re.search(r"\{.*\}", txt, flags=re.S)
    data: dict[str, Any] = {}
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            data = {}
    em = str(data.get("emotion") or "sakin").strip().lower()
    em = em.translate(str.maketrans("çğıöşü", "cgiosu"))
    aliases = {
        "happy": "mutlu", "joy": "mutlu", "gulumsiyor": "mutlu", "neseli": "mutlu",
        "tired": "yorgun", "sleepy": "yorgun", "bitkin": "yorgun",
        "stressed": "stresli", "anxious": "stresli", "gergin": "stresli",
        "sad": "uzgun", "down": "uzgun", "moralsiz": "uzgun",
        "focused": "odakli", "serious": "odakli", "ciddi": "odakli",
        "surprised": "saskin",
        "angry": "kizgin", "sinirli": "kizgin",
        "calm": "sakin", "neutral": "sakin", "notr": "sakin",
    }
    em = aliases.get(em, em)
    if em not in EMOTION_TONE_HINTS:
        em = "sakin"
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence", 0.75))))
    except (TypeError, ValueError):
        conf = 0.75
    label, default_hint = EMOTION_TONE_HINTS[em]
    return {
        "ok": True,
        "emotion": em,
        "label": label,
        "confidence": round(conf, 2),
        "cue": str(data.get("cue") or "").strip()[:120],
        "tone_hint": str(data.get("tone_hint") or default_hint).strip()[:160],
    }


def analyze_emotion_jpeg(jpg_bytes: bytes, person_name: str = "") -> dict[str, Any]:
    """Kırpılmış yüz JPEG karesinden Gemini Flash (MINIMAL) ile hızlı duygu analizi yapar."""
    from google.genai import types

    key = os.environ.get("GEMINI_API_KEY", "").strip() or os.environ.get("GOOGLE_API_KEY", "").strip()
    if not key:
        return {"ok": False, "emotion": "sakin", "label": "SAKİN", "cue": "GEMINI_API_KEY yok", "tone_hint": ""}

    who = f" ({person_name})" if person_name else ""
    prompt = (
        f"Bu kamera karesindeki kişinin{who} yüz ifadesine ve duruşuna bakarak güncel duygu durumunu tahmin et. "
        "Yalnızca şu JSON formatında yanıt ver, başka metin ekleme:\n"
        '{"emotion":"mutlu|yorgun|stresli|odakli|uzgun|saskin|kizgin|sakin",'
        '"confidence":0.85,"cue":"kısa Türkçe görsel gözlem","tone_hint":"asistanın kullanması gereken kısa Türkçe ses tonu önerisi"}'
    )
    client = _get_emotion_client(key)
    now = time.monotonic()
    with _emotion_client_lock:
        models = [m for m in _EMOTION_MODELS if _emotion_cooldown_until.get(m, 0.0) <= now] or list(_EMOTION_MODELS)

    contents = [types.Part.from_bytes(data=jpg_bytes, mime_type="image/jpeg"), prompt]
    last_err = ""
    for model in models:
        use_thinking = model not in _no_thinking_emotion_models
        try:
            gen_cfg = _build_emotion_config(types, model, include_thinking=use_thinking)
            try:
                resp = (
                    client.models.generate_content(model=model, contents=contents, config=gen_cfg)
                    if gen_cfg is not None
                    else client.models.generate_content(model=model, contents=contents)
                )
            except TypeError:
                resp = client.models.generate_content(model=model, contents=contents)
            except Exception as e:  # noqa: BLE001
                err_low = str(e).lower()
                if use_thinking and ("thinking" in err_low or "400" in err_low or "invalid_argument" in err_low):
                    _no_thinking_emotion_models.add(model)
                    fb_cfg = _build_emotion_config(types, model, include_thinking=False)
                    resp = (
                        client.models.generate_content(model=model, contents=contents, config=fb_cfg)
                        if fb_cfg is not None
                        else client.models.generate_content(model=model, contents=contents)
                    )
                else:
                    raise
            txt = (resp.text or "").strip()
            if txt:
                return _parse_emotion_json(txt)
        except Exception as e:  # noqa: BLE001
            err_low = str(e).lower()
            if "429" in err_low or "resource_exhausted" in err_low or "quota" in err_low:
                with _emotion_client_lock:
                    _emotion_cooldown_until[model] = time.monotonic() + _EMOTION_429_COOLDOWN_S
            last_err = str(e)
    return {"ok": False, "emotion": "sakin", "label": "SAKİN", "cue": last_err[:100], "tone_hint": ""}


def _crop_face_jpeg(bgr: np.ndarray, bbox: tuple[int, int, int, int] | None = None, max_side: int = 384) -> bytes:
    import cv2

    h, w = bgr.shape[:2]
    crop = bgr
    if bbox is not None:
        x, y, bw, bh = bbox
        pad_x = int(bw * 0.45)
        pad_y = int(bh * 0.45)
        x0 = max(0, x - pad_x)
        y0 = max(0, y - pad_y)
        x1 = min(w, x + bw + pad_x)
        y1 = min(h, y + bh + pad_y)
        if x1 - x0 >= 32 and y1 - y0 >= 32:
            crop = bgr[y0:y1, x0:x1]
    ch, cw = crop.shape[:2]
    if max(ch, cw) > max_side:
        scale = max_side / float(max(ch, cw))
        crop = cv2.resize(crop, (max(1, int(cw * scale)), max(1, int(ch * scale))), interpolation=cv2.INTER_AREA)
    ok, enc = cv2.imencode(".jpg", crop, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    return enc.tobytes() if ok else b""


# ── Yüz Algılama, Tanıma ve HUD Çizimi ──────────────────────────────────────

@dataclass
class DetectedFace:
    bbox: tuple[int, int, int, int]
    det_score: float
    name: str
    recognized: bool
    similarity: float
    relation: str = ""
    attitude: str = ""
    profile_id: str = ""


class FaceEngine:
    """YuNet + SFace sarmalayıcısı (tek çekirdekte ~15–25 FPS)."""

    def __init__(self, score_threshold: float = 0.72, match_threshold: float = 0.38) -> None:
        self.score_threshold = float(score_threshold)
        self.match_threshold = float(match_threshold)
        self._lock = threading.Lock()
        self._detector: Any = None
        self._recognizer: Any = None
        self._input_size: tuple[int, int] = (0, 0)

    def ensure_loaded(self) -> None:
        with self._lock:
            if self._detector is not None and self._recognizer is not None:
                return
            import cv2

            yunet_path, sface_path = ensure_face_models(auto_download=True)
            self._detector = cv2.FaceDetectorYN_create(
                str(yunet_path), "", (320, 240), self.score_threshold, 0.3, 5000
            )
            self._recognizer = cv2.FaceRecognizerSF_create(str(sface_path), "")
            self._input_size = (320, 240)

    def detect_and_extract(self, bgr: np.ndarray, max_det_width: int = 320) -> list[tuple[np.ndarray, np.ndarray]]:
        """Karedeki tüm yüzler için (ham_yunet_satırı, 128d_embedding) çiftlerini döndürür."""
        import cv2

        self.ensure_loaded()
        h, w = bgr.shape[:2]
        if w > max_det_width:
            scale = w / float(max_det_width)
            dw, dh = max_det_width, max(1, int(round(h / scale)))
            det_img = cv2.resize(bgr, (dw, dh), interpolation=cv2.INTER_AREA)
        else:
            scale = 1.0
            dw, dh = w, h
            det_img = bgr

        out: list[tuple[np.ndarray, np.ndarray]] = []
        with self._lock:
            if self._input_size != (dw, dh):
                self._detector.setInputSize((dw, dh))
                self._input_size = (dw, dh)
            _, faces = self._detector.detect(det_img)
            if faces is None or len(faces) == 0:
                return []
            ordered = sorted(faces, key=lambda r: float(r[2] * r[3]), reverse=True)
            for raw_row in ordered[:5]:
                row = raw_row.astype(np.float32).copy()
                if scale != 1.0:
                    row[:14] *= scale
                aligned = self._recognizer.alignCrop(bgr, row)
                feat = self._recognizer.feature(aligned)
                out.append((row, _normalize_vec(feat)))
        return out

    def recognize_frame(
        self, bgr: np.ndarray, store: FaceProfileStore
    ) -> list[DetectedFace]:
        items = self.detect_and_extract(bgr)
        results: list[DetectedFace] = []
        for row, emb in items:
            x, y, bw, bh = int(row[0]), int(row[1]), int(row[2]), int(row[3])
            det_score = float(row[14]) if len(row) > 14 else 0.9
            prof, sim = store.match(emb, threshold=self.match_threshold)
            if prof is not None:
                results.append(
                    DetectedFace(
                        bbox=(x, y, bw, bh),
                        det_score=det_score,
                        name=prof["name"],
                        recognized=True,
                        similarity=sim,
                        relation=prof["relation"],
                        attitude=prof["attitude"],
                        profile_id=prof["id"],
                    )
                )
            else:
                results.append(
                    DetectedFace(
                        bbox=(x, y, bw, bh),
                        det_score=det_score,
                        name="YABANCI",
                        recognized=False,
                        similarity=sim,
                        attitude=STRANGER_ATTITUDE,
                    )
                )
        return results


def _ascii_hud(text: str) -> str:
    return (
        str(text or "")
        .translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU"))
        .encode("ascii", "ignore")
        .decode("ascii")
    )


def draw_face_hud(
    bgr: np.ndarray,
    faces: list[DetectedFace],
    emotion_label: str = "",
    fps: float = 0.0,
) -> np.ndarray:
    """Monokrom lab HUD stiliyle yüz köşe çerçevelerini ve duygu etiketini çizer."""
    import cv2

    out = bgr.copy()
    h, w = out.shape[:2]
    for idx, f in enumerate(faces):
        x, y, bw, bh = f.bbox
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(w - 1, x + bw), min(h - 1, y + bh)
        color = (235, 235, 235) if f.recognized else (61, 77, 255)  # Tanıdık beyaz, yabancı mercan (#FF4D3D)
        arm = max(10, min(22, bw // 5))
        t = 2
        # Köşe nişangahları
        cv2.line(out, (x0, y0), (x0 + arm, y0), color, t)
        cv2.line(out, (x0, y0), (x0, y0 + arm), color, t)
        cv2.line(out, (x1, y0), (x1 - arm, y0), color, t)
        cv2.line(out, (x1, y0), (x1, y0 + arm), color, t)
        cv2.line(out, (x0, y1), (x0 + arm, y1), color, t)
        cv2.line(out, (x0, y1), (x0, y1 - arm), color, t)
        cv2.line(out, (x1, y1), (x1 - arm, y1), color, t)
        cv2.line(out, (x1, y1), (x1, y1 - arm), color, t)

        pct = int(round(min(1.0, max(0.0, f.similarity)) * 100))
        tag = f"{_ascii_hud(f.name).upper()} {pct}%" if f.recognized else "YABANCI"
        if idx == 0 and emotion_label:
            tag += f" | {_ascii_hud(emotion_label).upper()}"
        (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
        ty = max(th + 8, y0 - 6)
        cv2.rectangle(out, (x0, ty - th - 6), (min(w - 1, x0 + tw + 10), ty + 2), (14, 14, 14), -1)
        cv2.putText(out, tag, (x0 + 5, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.48, color, 1, cv2.LINE_AA)

    cv2.rectangle(out, (0, h - 24), (w, h), (12, 12, 12), -1)
    foot = f"YUZ: {len(faces)}"
    if faces:
        foot += f" | AKTIF: {_ascii_hud(faces[0].name).upper()}"
    if emotion_label:
        foot += f" | DUYGU: {_ascii_hud(emotion_label).upper()}"
    foot += f" | {fps:.1f} FPS"
    cv2.putText(out, foot, (10, h - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (220, 220, 220), 1, cv2.LINE_AA)
    return out


# ── Arka Plan Canlı Yüz Tanıma & Duygu Kontrolcüsü ──────────────────────────

_JPEG_SOI = b"\xff\xd8"
_JPEG_EOI = b"\xff\xd9"
_MAX_STREAM_BUF = 512 * 1024


def iter_mjpeg_frames(url: str, stop_ev: threading.Event, on_client: Callable[[Any], None] | None = None):
    """ESP32-CAM MJPEG akışından sıfır gecikmeyle her zaman EN TAZE JPEG karesini üretir."""
    import httpx

    client = httpx.Client(timeout=httpx.Timeout(connect=3.5, read=5.0, write=3.0, pool=3.0))
    if on_client is not None:
        on_client(client)
    try:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            buf = bytearray()
            for chunk in resp.iter_bytes(chunk_size=4096):
                if stop_ev.is_set():
                    return
                if not chunk:
                    continue
                buf.extend(chunk)
                if len(buf) > _MAX_STREAM_BUF:
                    last_soi = buf.rfind(_JPEG_SOI)
                    buf = bytearray(buf[last_soi:]) if last_soi >= 0 else bytearray()
                    continue
                latest_jpg: bytes | None = None
                while True:
                    soi = buf.find(_JPEG_SOI)
                    if soi < 0:
                        buf.clear()
                        break
                    if soi > 0:
                        del buf[:soi]
                    eoi = buf.find(_JPEG_EOI, 2)
                    if eoi < 0:
                        break
                    latest_jpg = bytes(buf[: eoi + 2])
                    del buf[: eoi + 2]
                if latest_jpg is not None:
                    yield latest_jpg
    finally:
        if on_client is not None:
            on_client(None)
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass


class FaceVisionController:
    """ESP32-CAM MJPEG akışında yerel yüz tanıma, duygu analizi ve canlı Vince ton uyarlaması yürütür."""

    def __init__(self, store: FaceProfileStore | None = None, engine: FaceEngine | None = None) -> None:
        self.store = store or FaceProfileStore()
        self.engine = engine or FaceEngine()
        self._lock = threading.RLock()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_http: Any = None
        self._running = False
        self._connected = False
        self._url = ""
        self._drive_motors = False
        self._auto_tone = True
        self._fps = 0.0
        self._status_text = "Yüz tanıma kapalı."
        self._last_jpeg: bytes = b""
        self._last_raw_bgr: np.ndarray | None = None
        self._last_faces: list[DetectedFace] = []
        self._last_emotion: dict[str, Any] = {}
        self._last_emotion_ts: float = 0.0
        self._emotion_busy = False
        self._last_person_key: str = ""
        self._last_seen_ts: float = 0.0
        self._last_greet_by_person: dict[str, float] = {}
        self._last_motor_cmd_ts: float = 0.0
        self._last_vince_cmd: str = "S"

    def _default_url(self) -> str:
        return str(cfg("camera", "stream_url", default="http://vince-cam.local:81/stream") or "").strip()

    @staticmethod
    def _derive_capture_url(stream_url: str) -> str:
        from urllib.parse import urlparse

        raw = str(stream_url or "").strip() or "http://vince-cam.local:81/stream"
        if not raw.startswith(("http://", "https://")):
            raw = "http://" + raw
        p = urlparse(raw)
        return f"{p.scheme or 'http'}://{p.hostname or 'vince-cam.local'}/capture"

    def start(
        self, url: str = "", drive_motors: bool = False, auto_tone: bool = True
    ) -> dict[str, Any]:
        # Aynı anda ESP32-CAM'e iki akış açılmasın diye USB önizleme ve ArUco açıksa kapat
        try:
            usb_cam.usb_preview_controller.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            vision.vision_controller.stop()
        except Exception:  # noqa: BLE001
            pass

        target_url = str(url or "").strip() or self._default_url()
        with self._lock:
            self._drive_motors = bool(drive_motors)
            self._auto_tone = bool(auto_tone)
            if self._running and self._thread and self._thread.is_alive() and self._url == target_url:
                return {"ok": True, "running": True, "url": target_url, "message": "Yüz tanıma zaten aktif."}
            self._stop_locked()
            self._url = target_url
            self._stop_ev.clear()
            self._running = True
            self._connected = False
            self._status_text = "Yüz modelleri yükleniyor ve kameraya bağlanılıyor…"
            self._last_jpeg = b""
            self._last_faces = []
            self._thread = threading.Thread(target=self._worker, name="vince-face-vision", daemon=True)
            self._thread.start()
        return {"ok": True, "running": True, "url": target_url, "message": "Yüz tanıma başlatıldı."}

    def _stop_locked(self) -> None:
        was_running = self._running
        self._stop_ev.set()
        http_obj = self._active_http
        self._active_http = None
        th = self._thread
        self._running = False
        self._connected = False
        self._thread = None
        if http_obj is not None:
            try:
                http_obj.close()
            except Exception:  # noqa: BLE001
                pass
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)
        if was_running and self._drive_motors:
            try:
                hardware.robot.stop()
            except Exception:  # noqa: BLE001
                pass
        self._status_text = "Yüz tanıma durduruldu."
        self._last_vince_cmd = "S"

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._stop_locked()
        return {"ok": True, "running": False, "message": "Yüz tanıma durduruldu."}

    def set_options(self, drive_motors: bool | None = None, auto_tone: bool | None = None) -> dict[str, Any]:
        with self._lock:
            if drive_motors is not None:
                self._drive_motors = bool(drive_motors)
                if not self._drive_motors:
                    try:
                        hardware.robot.stop()
                    except Exception:  # noqa: BLE001
                        pass
            if auto_tone is not None:
                self._auto_tone = bool(auto_tone)
            return {"ok": True, "drive_motors": self._drive_motors, "auto_tone": self._auto_tone}

    def _trigger_emotion_async(self, bgr: np.ndarray, face: DetectedFace, proactive_greet: bool = False) -> None:
        with self._lock:
            if self._emotion_busy:
                return
            self._emotion_busy = True
        crop_jpg = _crop_face_jpeg(bgr, face.bbox)

        def _job() -> None:
            try:
                em = analyze_emotion_jpeg(crop_jpg, person_name=face.name if face.recognized else "")
                with self._lock:
                    self._last_emotion = em
                    self._last_emotion_ts = time.monotonic()
                    auto_tone = self._auto_tone
                if auto_tone:
                    directive = build_attitude_directive(
                        person_name=face.name,
                        recognized=face.recognized,
                        relation=face.relation,
                        attitude=face.attitude,
                        emotion=em.get("emotion", ""),
                        cue=em.get("cue", ""),
                        tone_hint=em.get("tone_hint", ""),
                        proactive_greet=proactive_greet,
                    )
                    _push_live_context(directive, turn_complete=proactive_greet)
            finally:
                with self._lock:
                    self._emotion_busy = False

        threading.Thread(target=_job, name="vince-emotion", daemon=True).start()

    def _drive_face_track(self, face: DetectedFace | None, frame_w: int, now: float) -> None:
        if not self._drive_motors or (now - self._last_motor_cmd_ts) < 0.16:
            return
        try:
            from vince.tools import embodiment

            embodiment.cancel_emote(stop_motors=False)
        except Exception:  # noqa: BLE001
            pass
        self._last_motor_cmd_ts = now
        if face is None:
            if self._last_vince_cmd != "S":
                hardware.robot.stop()
                self._last_vince_cmd = "S"
            return
        x, _y, bw, _bh = face.bbox
        cx = x + bw // 2
        err = cx - (frame_w // 2)
        if abs(err) <= 45:
            if self._last_vince_cmd != "S":
                hardware.robot.stop()
                self._last_vince_cmd = "S"
            return
        pwm = min(175, max(105, int(105 + abs(err) * 0.35)))
        if err < 0:
            hardware.robot.send_motor(-pwm, pwm, 200)
            self._last_vince_cmd = f"M,{-pwm},{pwm},200"
        else:
            hardware.robot.send_motor(pwm, -pwm, 200)
            self._last_vince_cmd = f"M,{pwm},{-pwm},200"

    def _worker(self) -> None:
        import cv2

        try:
            self.engine.ensure_loaded()
        except Exception as e:  # noqa: BLE001
            log.error("Yüz modelleri yüklenemedi: %s", e)
            with self._lock:
                self._status_text = f"Yüz modeli hatası: {e}"
                self._running = False
            return

        fps_frames = 0
        fps_t0 = time.monotonic()

        def _set_http(c: Any) -> None:
            with self._lock:
                self._active_http = c

        while not self._stop_ev.is_set():
            try:
                if not usb_cam.is_usb_source(self._url):
                    resolved_u = hardware.resolve_esp_cam_stream_url(self._url)
                    if resolved_u != self._url:
                        with self._lock:
                            self._url = resolved_u
                frame_iter = (
                    usb_cam.iter_usb_mjpeg_frames(self._url, self._stop_ev)
                    if usb_cam.is_usb_source(self._url)
                    else iter_mjpeg_frames(self._url, self._stop_ev, on_client=_set_http)
                )
                for raw_jpg in frame_iter:
                    if self._stop_ev.is_set():
                        break
                    arr = np.frombuffer(raw_jpg, dtype=np.uint8)
                    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if bgr is None:
                        continue

                    now = time.monotonic()
                    faces = self.engine.recognize_frame(bgr, self.store)

                    fps_frames += 1
                    dt = now - fps_t0
                    if dt >= 0.6:
                        cur_fps = fps_frames / dt
                        fps_frames = 0
                        fps_t0 = now
                    else:
                        cur_fps = self._fps

                    primary = faces[0] if faces else None
                    em_label = str(self._last_emotion.get("label") or "")

                    # Kişi değişimi / duygu yenileme mantığı
                    if primary is not None:
                        pkey = primary.profile_id if primary.recognized else "__stranger__"
                        was_away = (now - self._last_seen_ts) > 8.0
                        person_changed = (pkey != self._last_person_key)
                        self._last_seen_ts = now

                        if person_changed or was_away:
                            self._last_person_key = pkey
                            last_greet = self._last_greet_by_person.get(pkey, 0.0)
                            should_greet = (now - last_greet) >= 35.0
                            if should_greet:
                                self._last_greet_by_person[pkey] = now
                                if primary.recognized and not self._drive_motors:
                                    try:
                                        from vince.tools import embodiment

                                        embodiment.perform_emote("greet", blocking=False)
                                    except Exception:  # noqa: BLE001
                                        pass
                            self._trigger_emotion_async(bgr, primary, proactive_greet=should_greet)
                        elif (now - self._last_emotion_ts) >= 50.0:
                            self._trigger_emotion_async(bgr, primary, proactive_greet=False)
                    else:
                        if (now - self._last_seen_ts) > 10.0:
                            self._last_person_key = ""

                    self._drive_face_track(primary, bgr.shape[1], now)

                    hud = draw_face_hud(bgr, faces, emotion_label=em_label if primary else "", fps=cur_fps)
                    if hud.shape[1] > 640:
                        nh = max(1, int(round(hud.shape[0] * 640.0 / hud.shape[1])))
                        hud_out = cv2.resize(hud, (640, nh), interpolation=cv2.INTER_AREA)
                    else:
                        hud_out = hud
                    ok_enc, enc = cv2.imencode(".jpg", hud_out, [int(cv2.IMWRITE_JPEG_QUALITY), 76])
                    jpg_out = enc.tobytes() if ok_enc else raw_jpg

                    with self._lock:
                        self._connected = True
                        self._fps = round(cur_fps, 1)
                        self._last_raw_bgr = bgr
                        self._last_faces = faces
                        self._last_jpeg = jpg_out
                        if primary is not None:
                            em_txt = f" · DUYGU: {self._last_emotion.get('label')}" if self._last_emotion.get("label") else ""
                            self._status_text = (
                                f"{primary.name} (%{int(round(primary.similarity * 100))}){em_txt}"
                                if primary.recognized
                                else f"Yabancı algılandı{em_txt}"
                            )
                        else:
                            self._status_text = "Yüz bekleniyor…"
            except Exception as e:  # noqa: BLE001
                if not usb_cam.is_usb_source(self._url):
                    hardware.invalidate_esp_cam_cache()
                    found_ip = hardware.discover_esp_cam_ip(timeout_s=0.6)
                    if found_ip:
                        with self._lock:
                            self._url = f"http://{found_ip}:81/stream"
                with self._lock:
                    self._connected = False
                    self._status_text = f"Bağlantı bekleniyor: {e}"
                if self._stop_ev.wait(1.0):
                    break

    def _grab_single_bgr(self, url: str = "") -> np.ndarray | None:
        import cv2
        import httpx

        with self._lock:
            if self._running and self._connected and self._last_raw_bgr is not None:
                return self._last_raw_bgr.copy()

        target = str(url or "").strip() or self._default_url()
        if usb_cam.is_usb_source(target):
            data = usb_cam.capture_usb_jpeg(target)
            arr = np.frombuffer(data, dtype=np.uint8)
            return cv2.imdecode(arr, cv2.IMREAD_COLOR)

        target = hardware.resolve_esp_cam_stream_url(target)
        cap_url = self._derive_capture_url(target)
        resp = httpx.get(cap_url, timeout=6.0)
        resp.raise_for_status()
        arr = np.frombuffer(resp.content, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)

    def enroll_person(
        self,
        name: str,
        relation: str = "",
        attitude: str = "",
        attitude_preset: str = "samimi",
        samples: int = 3,
        url: str = "",
    ) -> dict[str, Any]:
        """Kameradan 3 kare alarak yeni kişiyi (veya mevcut kişiye ek örnekleri) kaydeder."""
        clean_name = str(name or "").strip()
        if not clean_name:
            return {"ok": False, "message": "Kişi adı boş olamaz."}
        try:
            self.engine.ensure_loaded()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"Yüz modelleri hazırlanamadı: {e}"}

        target_n = max(1, min(5, int(samples or 3)))
        collected: list[np.ndarray] = []
        attempts = target_n + 3
        for idx in range(attempts):
            if len(collected) >= target_n:
                break
            try:
                bgr = self._grab_single_bgr(url=url)
            except Exception as e:  # noqa: BLE001
                if not collected:
                    return {"ok": False, "message": f"Kameradan görüntü alınamadı: {e}"}
                break
            if bgr is not None:
                extracted = self.engine.detect_and_extract(bgr)
                if extracted:
                    collected.append(extracted[0][1])
            if len(collected) < target_n and idx + 1 < attempts:
                time.sleep(0.32)

        if not collected:
            return {"ok": False, "message": "Kamerada net bir yüz bulunamadı — yüzünü kameraya dönüp tekrar dene."}

        prof = self.store.upsert_profile(
            name=clean_name,
            embeddings=collected,
            relation=relation,
            attitude=attitude,
            attitude_preset=attitude_preset,
        )
        return {
            "ok": True,
            "profile": prof,
            "captured": len(collected),
            "message": f"'{prof['name']}' kaydedildi ({len(collected)} yüz örneği · toplam {prof['samples']}).",
        }

    def analyze_emotion_now(self, url: str = "", push_to_vince: bool = True) -> dict[str, Any]:
        """Anlık karede kişi tanıma + duygu analizi yapar ve isterse Vince'in tonunu günceller."""
        try:
            self.engine.ensure_loaded()
            bgr = self._grab_single_bgr(url=url)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"Kamera okunamadı: {e}"}
        if bgr is None:
            return {"ok": False, "message": "Kameradan geçerli kare alınamadı."}

        faces = self.engine.recognize_frame(bgr, self.store)
        primary = faces[0] if faces else None
        crop = _crop_face_jpeg(bgr, primary.bbox if primary else None)
        em = analyze_emotion_jpeg(crop, person_name=(primary.name if (primary and primary.recognized) else ""))

        with self._lock:
            self._last_emotion = em
            self._last_emotion_ts = time.monotonic()
            if faces:
                self._last_faces = faces

        if primary is None:
            return {
                "ok": True,
                "face_found": False,
                "emotion": em,
                "message": "Kamerada şu an net bir yüz görünmüyor.",
            }

        if push_to_vince:
            directive = build_attitude_directive(
                person_name=primary.name,
                recognized=primary.recognized,
                relation=primary.relation,
                attitude=primary.attitude,
                emotion=em.get("emotion", ""),
                cue=em.get("cue", ""),
                tone_hint=em.get("tone_hint", ""),
                proactive_greet=False,
            )
            _push_live_context(directive, turn_complete=False)

        who = f"{primary.name} (%{int(round(primary.similarity * 100))})" if primary.recognized else "Tanınmayan Misafir"
        cue_s = f" — {em['cue']}" if em.get("cue") else ""
        return {
            "ok": True,
            "face_found": True,
            "person": {
                "name": primary.name,
                "recognized": primary.recognized,
                "similarity": round(primary.similarity, 3),
                "relation": primary.relation,
                "attitude": primary.attitude,
            },
            "emotion": em,
            "message": f"Kişi: {who} | Duygu: {em.get('label', 'SAKİN')}{cue_s}",
        }

    def snapshot(self, include_frame: bool = True) -> dict[str, Any]:
        with self._lock:
            primary = self._last_faces[0] if self._last_faces else None
            out: dict[str, Any] = {
                "ok": True,
                "running": self._running,
                "connected": self._connected,
                "fps": self._fps,
                "drive_motors": self._drive_motors,
                "auto_tone": self._auto_tone,
                "status_text": self._status_text,
                "face_count": len(self._last_faces),
                "person": (
                    {
                        "name": primary.name,
                        "recognized": primary.recognized,
                        "similarity": round(primary.similarity, 3),
                        "relation": primary.relation,
                        "attitude": primary.attitude,
                    }
                    if primary is not None
                    else None
                ),
                "emotion": dict(self._last_emotion) if self._last_emotion else None,
            }
            if include_frame and self._last_jpeg:
                out["frame_b64"] = base64.b64encode(self._last_jpeg).decode("ascii")
            return out


face_controller = FaceVisionController()


def face_vision(
    action: str = "look",
    name: str = "",
    attitude: str = "",
    attitude_preset: str = "",
    relation: str = "",
    drive_motors: bool = False,
    url: str = "",
) -> str:
    """Vince sesli aracı: yüz tanıma, duygu okuma ve kişiye özel tavır yönetimi."""
    act = str(action or "look").strip().lower()
    if act in ("start", "ac", "baslat"):
        res = face_controller.start(url=url, drive_motors=drive_motors, auto_tone=True)
        return str(res.get("message") or "Yüz tanıma başlatıldı.")
    if act in ("stop", "kapat", "durdur"):
        res = face_controller.stop()
        return str(res.get("message") or "Yüz tanıma durduruldu.")
    if act in ("status", "durum"):
        snap = face_controller.snapshot(include_frame=False)
        if not snap["running"]:
            profs = face_controller.store.list_profiles()
            return f"Canlı yüz tanıma kapalı. Kayıtlı kişi sayısı: {len(profs)}."
        return f"Yüz tanıma aktif ({snap['fps']} FPS) — {snap['status_text']}"
    if act in ("list_people", "list", "liste"):
        profs = face_controller.store.list_profiles()
        if not profs:
            return "Henüz kayıtlı kimse yok. KAMERA sekmesinden YÜZ modunu açıp kişi ekleyebilirsin."
        lines = [f"{p['name']} ({p['attitude_preset']}, {p['samples']} örnek)" for p in profs]
        return "Kayıtlı kişiler: " + ", ".join(lines) + "."
    if act in ("delete_person", "delete", "sil"):
        if not name.strip():
            return "Silinecek kişinin adını belirtmelisin."
        ok = face_controller.store.delete_profile(name)
        return f"'{name}' profili silindi." if ok else f"'{name}' adında kayıtlı kişi bulunamadı."
    if act in ("update_attitude", "tavir"):
        if not name.strip():
            return "Tavır güncellenecek kişinin adını belirtmelisin."
        updated = face_controller.store.update_attitude(
            name, attitude=attitude, attitude_preset=attitude_preset, relation=relation or None
        )
        if updated is None:
            return f"'{name}' adında kayıtlı kişi bulunamadı."
        return f"'{updated['name']}' için yeni tavır kaydedildi: {updated['attitude']}"
    if act in ("enroll", "kaydet"):
        res = face_controller.enroll_person(
            name=name, relation=relation, attitude=attitude, attitude_preset=attitude_preset or "samimi", url=url
        )
        return str(res.get("message") or "Kişi kaydedilemedi.")

    # Varsayılan: "look" — anlık kişi + duygu + tavır yönergesi
    res = face_controller.analyze_emotion_now(url=url, push_to_vince=False)
    if not res.get("ok"):
        return str(res.get("message") or "Kamera okunamadı.")
    if not res.get("face_found"):
        return "Kamerada şu an net bir yüz görünmüyor."
    p = res["person"]
    em = res.get("emotion") or {}
    who = f"{p['name']} (%{int(round(p['similarity'] * 100))} eşleşme)" if p["recognized"] else "Tanınmayan bir misafir"
    rel = f", ilişki: {p['relation']}" if p.get("relation") else ""
    cue = f" ({em['cue']})" if em.get("cue") else ""
    return (
        f"Kamerada görünen kişi: {who}{rel}. "
        f"Duygu durumu: {em.get('label', 'SAKİN')}{cue}. "
        f"Bu kişiye özel tavır kuralın: {p['attitude']} "
        f"Ton önerisi: {em.get('tone_hint', 'Doğal konuş.')} "
        "Şimdi cevabını bu kişiye ve duygu durumuna uygun ses tonu ve üslupla ver."
    )
