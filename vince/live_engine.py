"""Gemini Live API — sesten sese + uyku modu + canlı 1/2 kamera + GUI olay akışı."""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import threading
import time
from typing import Any, Callable

import numpy as np

from vince.audio.capture import AudioCapture
from vince.audio.speaker import Speaker
from vince.audio.wakeword import WakeWordDetector, is_sleep_phrase
from vince.config import cfg, get_logger, load_config, setup_logging
from vince.core.state import AssistantState, state_machine
from vince.persona import get_system_prompt
from vince.tools import desktop_agent, embodiment, face_vision, pc, wellness
from vince.tools.productivity import scheduler
from vince.tools.registry import MAIN_LOOP_TOOLS, SEQUENTIAL_TOOLS, describe_critical_tool, execute_tool, gemini_tools

logger = get_logger(__name__)
IN_RATE = 16000

EventCallback = Callable[[str, str], None]


class _SleepRequested(Exception):
    pass


class _StopRequested(Exception):
    pass


class _ModeSwitchRequested(Exception):
    def __init__(self, target_mode: str = "normal") -> None:
        self.target_mode = target_mode
        super().__init__(target_mode)


class _ReconnectRequested(Exception):
    """Sunucu GoAway sinyali verdiğinde oturumu bağlamı koruyarak sessizce yeniler."""
    pass


def make_client():
    from google import genai

    key = os.environ.get("GEMINI_API_KEY", "").strip() or os.environ.get("GOOGLE_API_KEY", "").strip()
    if not key or key == "your_gemini_api_key_here":
        raise RuntimeError("GEMINI_API_KEY .env dosyasında tanımlı değil.")
    return genai.Client(api_key=key, http_options={"api_version": "v1beta"})


def list_live_models() -> list[str]:
    client = make_client()
    return [
        m.name.replace("models/", "")
        for m in client.models.list()
        if "bidiGenerateContent" in (getattr(m, "supported_actions", None) or [])
    ]


def pick_model() -> str:
    wanted = str(cfg("gemini", "model", default="gemini-3.1-flash-live-preview")).strip()
    if wanted and wanted != "auto":
        return wanted
    names = list_live_models()
    for pref in ("gemini-3.1-flash-live-preview", "gemini-2.5-flash-native-audio-latest"):
        if pref in names:
            return pref
    if not names:
        raise RuntimeError("Hesapta Live API destekleyen model bulunamadı.")
    return names[0]


def _build_gesture_detector():
    from vince.audio.gestures import GestureDetector

    return GestureDetector(
        sample_rate=IN_RATE,
        sensitivity=float(cfg("gestures", "sensitivity", default=0.60)),
        clap_min_gap_s=float(cfg("gestures", "clap_min_gap_s", default=0.14)),
        clap_max_gap_s=float(cfg("gestures", "clap_max_gap_s", default=0.75)),
        snap_cooldown_s=float(cfg("gestures", "snap_cooldown_s", default=0.65)),
    )


async def _wait_for_wake(
    capture: AudioCapture,
    vad,
    stt,
    detector: WakeWordDetector,
    wake_event: asyncio.Event | None = None,
    stop_event: asyncio.Event | None = None,
    emit: EventCallback | None = None,
    text_queue: asyncio.Queue[str] | None = None,
    mode_queue: asyncio.Queue[str] | None = None,
    speaker: Speaker | None = None,
) -> tuple[str, str]:
    loop = asyncio.get_running_loop()
    gestures_enabled = bool(cfg("gestures", "enabled", default=True))
    state_machine.set(AssistantState.SLEEPING)
    clap_hint = " · 2x Alkış: Çalışma Modu" if gestures_enabled else ""
    if emit:
        emit("mode", "normal")
        emit("state", "SLEEPING")
        emit("info", f"Uyku modu aktif ({', '.join(detector.phrases)}{clap_hint}) — 0 Gemini kredisi.")
    logger.info(
        "😴 Uyku modu (%s diyerek%s uyandır) — 0 Gemini kredisi.",
        ", ".join(detector.phrases),
        " veya 2x alkışla" if gestures_enabled else "",
    )

    clear_fn = getattr(capture, "clear_queue", None)
    if callable(clear_fn):
        clear_fn()

    stream = capture.stream_chunks()
    clap_event = asyncio.Event() if gestures_enabled else None
    gesture_det = _build_gesture_detector() if gestures_enabled else None
    stt_cancel = threading.Event()
    utt_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=2)
    wake_match_event = asyncio.Event()
    wake_rest = [""]
    stt_tasks: set[asyncio.Task] = set()

    try:
        supports_cancel = "cancel_event" in inspect.signature(stt.transcribe).parameters
    except (TypeError, ValueError):
        supports_cancel = False

    def _call_stt(utt: bytes) -> str:
        if supports_cancel:
            return stt.transcribe(utt, cancel_event=stt_cancel)
        return stt.transcribe(utt)

    async def _tapped_stream():
        try:
            async for chunk in stream:
                if speaker is not None and speaker.is_speaking(tail_s=0.25):
                    if gesture_det is not None:
                        gesture_det.reset_transient()
                    yield np.zeros_like(chunk)
                    continue
                if gesture_det is not None and clap_event is not None and not clap_event.is_set():
                    if gesture_det.feed_clap(chunk):
                        clap_event.set()
                yield chunk
        finally:
            try:
                await stream.aclose()
            except Exception:  # noqa: BLE001
                pass

    async def _audio_and_vad() -> None:
        tapped = _tapped_stream()
        try:
            async for utterance in vad.iter_utterances(tapped):
                if utt_queue.full():
                    try:
                        utt_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    utt_queue.put_nowait(utterance)
                except asyncio.QueueFull:
                    pass
        finally:
            try:
                await tapped.aclose()
            except Exception:  # noqa: BLE001
                pass

    sem = asyncio.Semaphore(2)

    async def _process_one(utt: bytes) -> None:
        async with sem:
            if stt_cancel.is_set() or wake_match_event.is_set():
                return
            try:
                text = await loop.run_in_executor(None, _call_stt, utt)
            except Exception as e:  # noqa: BLE001
                if not stt_cancel.is_set():
                    logger.warning("Uyku STT hatası: %s", e)
                return
            if stt_cancel.is_set() or wake_match_event.is_set():
                return
            if not text or not text.strip():
                return
            woke, rest = detector.check(text)
            if woke and not wake_match_event.is_set():
                logger.info("☀️ Uyandırma algılandı: %r (komut: %r)", text, rest)
                wake_rest[0] = rest
                wake_match_event.set()

    async def _stt_dispatcher() -> None:
        while True:
            utt = await utt_queue.get()
            if stt_cancel.is_set() or wake_match_event.is_set():
                continue
            t = asyncio.create_task(_process_one(utt))
            stt_tasks.add(t)
            t.add_done_callback(stt_tasks.discard)

    audio_task = asyncio.create_task(_audio_and_vad())
    disp_task = asyncio.create_task(_stt_dispatcher())

    async def _wait_stream_drained() -> None:
        await audio_task
        while not utt_queue.empty():
            await asyncio.sleep(0.01)
        while stt_tasks:
            await asyncio.gather(*list(stt_tasks), return_exceptions=True)

    wake_match_task = asyncio.create_task(wake_match_event.wait())
    drain_task = asyncio.create_task(_wait_stream_drained())
    waiters: list[asyncio.Task] = [wake_match_task, drain_task]
    clap_task = asyncio.create_task(clap_event.wait()) if clap_event else None
    wake_task = asyncio.create_task(wake_event.wait()) if wake_event else None
    stop_task = asyncio.create_task(stop_event.wait()) if stop_event else None
    text_task = asyncio.create_task(text_queue.get()) if text_queue is not None else None
    mode_task = asyncio.create_task(mode_queue.get()) if mode_queue is not None else None
    if clap_task:
        waiters.append(clap_task)
    if wake_task:
        waiters.append(wake_task)
    if stop_task:
        waiters.append(stop_task)
    if text_task:
        waiters.append(text_task)
    if mode_task:
        waiters.append(mode_task)

    try:
        done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        if stop_task and stop_task in done:
            raise _StopRequested()
        if mode_task and mode_task in done:
            target = str(mode_task.result() or "work").strip().lower()
            return "", ("work" if target == "work" else "normal")
        if clap_task and clap_task in done:
            logger.info("👏👏 Çift alkış algılandı — Çalışma Modu başlatılıyor.")
            return "", "work"
        if text_task and text_task in done:
            return str(text_task.result() or "").strip(), "normal"
        if wake_task and wake_task in done:
            if wake_event:
                wake_event.clear()
            return "", "normal"
        if wake_match_task in done:
            return wake_rest[0], "normal"
        return "", "normal"
    finally:
        stt_cancel.set()
        to_cancel = [audio_task, disp_task, *waiters, *list(stt_tasks)]
        for t in to_cancel:
            if not t.done():
                t.cancel()
        await asyncio.gather(*to_cancel, return_exceptions=True)
        try:
            await stream.aclose()
        except Exception:  # noqa: BLE001
            pass


async def _camera_sender(session, types_mod) -> None:
    try:
        import cv2
    except ImportError:
        logger.warning("camera.enabled=true ama opencv-python kurulu değil (`pip install opencv-python`).")
        return

    indices = list(cfg("camera", "indices", default=[0]))
    fps = max(0.2, float(cfg("camera", "fps", default=1.0)))
    width = int(cfg("camera", "width", default=640))
    interval = 1.0 / fps
    loop = asyncio.get_running_loop()
    caps: list[tuple[int, Any]] = []

    def _grab() -> bytes | None:
        # 1) Önce robotun kendi kafasındaki ESP32-CAM gözünden (veya açık yüz tanıma akışından) kare al
        try:
            esp_jpg = embodiment.grab_robot_eye_jpeg()
            if esp_jpg:
                return esp_jpg
        except Exception:  # noqa: BLE001
            pass

        # 2) ESP32-CAM kapalıysa yerel bilgisayar kamerasına geri düş
        if not caps:
            for idx in indices:
                cap = cv2.VideoCapture(int(idx))
                if cap.isOpened():
                    caps.append((int(idx), cap))
        frames = []
        target_h = None
        for _i, cap in caps:
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            resized = cv2.resize(frame, (width, max(1, int(h * width / float(w)))))
            if target_h is None:
                target_h = resized.shape[0]
            elif resized.shape[0] != target_h:
                resized = cv2.resize(resized, (width, target_h))
            frames.append(resized)
        if not frames:
            return None
        combined = frames[0] if len(frames) == 1 else cv2.hconcat(frames)
        ok, buf = cv2.imencode(".jpg", combined, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
        return buf.tobytes() if ok else None

    logger.info("📷 Canlı kamera akışı başladı (ESP32-CAM öncelikli, %.1f FPS)", fps)
    try:
        while True:
            jpg = await loop.run_in_executor(None, _grab)
            if jpg:
                await session.send_realtime_input(video=types_mod.Blob(data=jpg, mime_type="image/jpeg"))
            await asyncio.sleep(interval)
    finally:
        for _i, cap in caps:
            cap.release()


_GUI_FOCUS_FOLLOWUPS = frozenset(
    {"type_text", "keyboard_shortcut", "mouse_action", "window_control", "arrange_windows", "see_screen"}
)


async def execute_tool_calls(
    function_calls: list[Any],
    loop: asyncio.AbstractEventLoop,
    executor_fn: Callable[[str, dict[str, Any]], str] = execute_tool,
) -> list[tuple[Any, str]]:
    """Bağımsız araçları paralel çalıştırır; ana-döngü, GUI ve kritik onay araçlarını sırayla işler."""
    calls = list(function_calls or [])
    results: list[str] = [""] * len(calls)
    concurrent_calls: list[tuple[int, str, dict[str, Any]]] = []
    ordered_calls: list[tuple[int, str, dict[str, Any]]] = []

    for idx, fc in enumerate(calls):
        args = dict(getattr(fc, "args", None) or {})
        name = str(getattr(fc, "name", ""))
        if name in MAIN_LOOP_TOOLS:
            try:
                results[idx] = str(executor_fn(name, args))
            except Exception as e:  # noqa: BLE001
                results[idx] = f"Hata: {e}"
        elif describe_critical_tool(name, args) is not None or name in SEQUENTIAL_TOOLS:
            ordered_calls.append((idx, name, args))
        else:
            concurrent_calls.append((idx, name, args))

    if concurrent_calls:
        async def _run_one(i: int, tool_name: str, tool_args: dict[str, Any]) -> None:
            try:
                results[i] = str(await loop.run_in_executor(None, executor_fn, tool_name, tool_args))
            except Exception as e:  # noqa: BLE001
                results[i] = f"Hata: {e}"

        await asyncio.gather(*(_run_one(i, n, a) for i, n, a in concurrent_calls))

    for pos, (i, n, a) in enumerate(ordered_calls):
        try:
            res_str = str(await loop.run_in_executor(None, executor_fn, n, a))
        except Exception as e:  # noqa: BLE001
            res_str = f"Hata: {e}"
        results[i] = res_str
        if (
            executor_fn is execute_tool
            and n == "open_app"
            and pos + 1 < len(ordered_calls)
            and ordered_calls[pos + 1][1] in _GUI_FOCUS_FOLLOWUPS
            and not res_str.startswith("Tarayıcıda açıldı:")
            and "açılamadı" not in res_str
        ):
            await asyncio.sleep(0.7)

    return list(zip(calls, results))


async def run_live(
    force_no_sleep: bool = False,
    on_event: EventCallback | None = None,
    stop_event: asyncio.Event | None = None,
    wake_event: asyncio.Event | None = None,
    sleep_event: asyncio.Event | None = None,
    mute_flag: list[bool] | None = None,
    text_queue: asyncio.Queue[str] | None = None,
    mode_queue: asyncio.Queue[str] | None = None,
    initial_mode: str = "normal",
) -> None:
    from google.genai import types

    def emit(kind: str, text: str) -> None:
        if on_event:
            try:
                on_event(kind, text)
            except Exception:  # noqa: BLE001
                pass

    setup_logging()
    load_config(reload=True)
    emit("info", "Vince başlatılıyor…")
    logger.info("🤖 Vince başlatılıyor…")

    client = make_client()
    model = pick_model()
    voice = str(cfg("gemini", "voice", default="Puck"))
    barge_in = bool(cfg("gemini", "barge_in", default=False))
    tail_s = float(cfg("gemini", "echo_tail_s", default=0.45))
    use_search = bool(cfg("gemini", "google_search", default=False))
    cam_enabled = bool(cfg("camera", "enabled", default=False))
    output_device = cfg("audio", "output_device")

    sleep_enabled = False if force_no_sleep else bool(cfg("gemini", "sleep_mode", "enabled", default=True))
    gestures_enabled = bool(cfg("gestures", "enabled", default=True))
    idle_timeout_s = float(cfg("gemini", "sleep_mode", "idle_timeout_s", default=90))
    sleep_phrases = list(
        cfg("gemini", "sleep_mode", "sleep_phrases", default=["uyku modu", "uyu", "uyuyabilirsin", "görüşürüz", "şimdilik bu kadar"])
    )

    vad = stt = detector = None
    if sleep_enabled:
        from vince.audio.stt import STT
        from vince.audio.vad import SileroVAD

        emit("info", "Uyku modu dinleyicisi yükleniyor (Silero VAD)…")
        vad = SileroVAD()
        vad.load()
        stt = STT()
        stt.load()
        detector = WakeWordDetector()

    from vince.audio.capture import refresh_audio_devices

    refresh_audio_devices()
    capture = AudioCapture()
    capture.start()
    speaker = Speaker(device=output_device)
    loop = asyncio.get_running_loop()

    async def _sync_mute() -> None:
        if mute_flag is None:
            return
        while True:
            capture.muted = bool(mute_flag[0])
            await asyncio.sleep(0.1)

    mute_sync_task = asyncio.create_task(_sync_mute())
    wellness.monitor.reload_config()
    session_ref: dict[str, Any] = {"s": None}
    resume_handle: dict[str, str | None] = {"h": None}

    async def _wellness_loop() -> None:
        while True:
            try:
                alerts = await loop.run_in_executor(None, wellness.monitor.step)
                emit("wellness", json.dumps(wellness.monitor.status_dict(), ensure_ascii=False))
                for alert in alerts:
                    emit("info", f"💡 {alert.title}: {alert.message}")
                    emit(
                        "alert",
                        json.dumps({"kind": alert.kind, "title": alert.title, "message": alert.message}, ensure_ascii=False),
                    )
                    s = session_ref["s"]
                    if (
                        s is not None
                        and state_machine.state != AssistantState.SLEEPING
                        and not speaker.is_speaking(tail_s=0.3)
                    ):
                        await s.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[types.Part.from_text(text=f"[sistem: {alert.spoken_hint}]")],
                            ),
                            turn_complete=True,
                        )
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.debug("Wellness döngü hatası: %s", e)
            await asyncio.sleep(30.0)

    wellness_task = asyncio.create_task(_wellness_loop())

    async def on_alarm(msg: str) -> None:
        s = session_ref["s"]
        emit("info", f"🚨 Alarm: {msg}")
        emit("alarm", msg)
        try:
            speaker.play_cue("alarm")
        except Exception:  # noqa: BLE001
            if os.name == "nt":
                try:
                    import winsound
                    for _ in range(3):
                        winsound.Beep(1000, 220)
                except Exception:  # noqa: BLE001
                    pass
        if s is None:
            logger.info("ALARM: %s", msg)
            return
        await s.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part.from_text(text=f"[sistem: Süre doldu: {msg}. Kullanıcıya hemen sesli haber ver.]")],
            ),
            turn_complete=True,
        )

    scheduler.bind_loop(loop)
    scheduler.set_alarm_callback(on_alarm)
    restored = scheduler.restore_pending_reminders()
    if restored > 0:
        logger.info("⏰ %d bekleyen hatırlatıcı geri yüklendi.", restored)
        emit("info", f"⏰ {restored} bekleyen hatırlatıcı geri yüklendi.")

    def build_config(mode: str = "normal"):
        active_voice = (
            str(cfg("gestures", "work_voice") or voice).strip() or voice
            if mode == "work"
            else voice
        )
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=get_system_prompt(mode=mode),
            tools=gemini_tools(include_google_search=use_search),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=active_voice))
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            session_resumption=types.SessionResumptionConfig(handle=resume_handle["h"]),
        )

    reconnect_backoff = 2.0

    async def active_session(initial_cmd: str = "", mode: str = "normal", silent: bool = False) -> None:
        nonlocal reconnect_backoff
        last_activity = time.monotonic()
        is_work = mode == "work"
        seamless_reconnect = False
        raw_apps = cfg("gestures", "snap_apps", default=["spotify", "antigravity", "firefox"]) or []
        snap_apps = [str(a).strip() for a in raw_apps if str(a).strip()]
        snap_detector = _build_gesture_detector() if (is_work and gestures_enabled and snap_apps) else None
        snap_step = 0
        snap_guard_until = time.monotonic() + 0.65

        async def _trigger_snap_app(session, idx: int, target: str) -> None:
            nonlocal last_activity
            last_activity = time.monotonic()
            step_tag = f"{idx + 1}/{len(snap_apps)}"
            speaker.play_cue("snap")
            emit("snap", f"{step_tag}:{target}")
            emit("tool", f"work_snap [{step_tag}]: {target} açılıyor…")
            try:
                res = await loop.run_in_executor(None, pc.open_app_or_url, target)
            except Exception as e:  # noqa: BLE001
                res = f"{target} açılamadı: {e}"
            logger.info("🫰 Parmak şıklatma [%s] %s -> %s", step_tag, target, res)
            emit("tool", f"work_snap [{step_tag}]: {res}")
            if idx + 1 == len(snap_apps):
                if bool(cfg("gestures", "auto_tile", default=True)) and len(snap_apps) >= 2:
                    await asyncio.sleep(1.8)
                    tile_res = await loop.run_in_executor(
                        None,
                        lambda: desktop_agent.arrange_windows(
                            "work",
                            left=snap_apps[1],
                            right=(snap_apps[2] if len(snap_apps) >= 3 else ""),
                            minimize=snap_apps[0],
                        ),
                    )
                    logger.info("🪟 Çalışma Modu otomatik dizilim -> %s", tile_res)
                    emit("tool", f"work_tile: {tile_res}")
                else:
                    await asyncio.sleep(0.4)
                if session_ref["s"] is session and not speaker.is_speaking(tail_s=0.3):
                    try:
                        await session.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[
                                    types.Part.from_text(
                                        text="[sistem: Çalışma uygulamaları açılıp ekrana yerleştirildi. Tek kısa cümleyle çalışma ortamının hazır olduğunu dingin ve profesyonel bir tonla bildir; arka plan adımlarından söz etme.]"
                                    )
                                ],
                            ),
                            turn_complete=True,
                        )
                    except Exception:  # noqa: BLE001
                        pass

        async def sender(session) -> None:
            nonlocal snap_step
            stream = capture.stream_chunks()
            snap_tasks: set[asyncio.Task] = set()
            try:
                async for chunk in stream:
                    speaking = speaker.is_speaking(tail_s=tail_s)
                    if snap_detector is not None and snap_step < len(snap_apps):
                        if time.monotonic() < snap_guard_until or speaking:
                            snap_detector.reset_transient()
                        elif snap_detector.feed_snap(chunk):
                            idx = snap_step
                            snap_step += 1
                            t = asyncio.create_task(_trigger_snap_app(session, idx, snap_apps[idx]))
                            snap_tasks.add(t)
                            t.add_done_callback(snap_tasks.discard)
                    data = bytes(len(chunk) * 2) if (not barge_in and speaking) else chunk.tobytes()
                    await session.send_realtime_input(audio=types.Blob(data=data, mime_type=f"audio/pcm;rate={IN_RATE}"))
            finally:
                await stream.aclose()

        async def watchdog() -> None:
            while True:
                await asyncio.sleep(0.4)
                if stop_event and stop_event.is_set():
                    raise _StopRequested()
                if sleep_event and sleep_event.is_set():
                    sleep_event.clear()
                    raise _SleepRequested("gui")
                if mode_queue is not None and not mode_queue.empty():
                    try:
                        req_mode = str(mode_queue.get_nowait() or "").strip().lower()
                    except asyncio.QueueEmpty:
                        req_mode = ""
                    if req_mode in ("normal", "work") and req_mode != mode:
                        raise _ModeSwitchRequested(req_mode)
                if sleep_enabled and idle_timeout_s > 0:
                    if not speaker.is_speaking(tail_s=1.0) and (time.monotonic() - last_activity >= idle_timeout_s):
                        logger.info("💤 %.0f sn sessizlik — uyku moduna geçiliyor.", idle_timeout_s)
                        raise _SleepRequested("idle")

        async def text_sender(session) -> None:
            nonlocal last_activity
            if text_queue is None:
                return
            while True:
                msg = await text_queue.get()
                clean = str(msg or "").strip()
                if not clean:
                    continue
                last_activity = time.monotonic()
                speaker.interrupt()
                if sleep_enabled and is_sleep_phrase(clean, sleep_phrases):
                    raise _SleepRequested("text")
                logger.info("Siz (yazılı): %s", clean)
                await session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part.from_text(text=clean)]),
                    turn_complete=True,
                )

        async def receiver(session) -> None:
            nonlocal last_activity, seamless_reconnect
            user_line, bot_line = "", ""
            go_away_pending = False
            in_turn = False
            while True:
                async for resp in session.receive():
                    sru = getattr(resp, "session_resumption_update", None)
                    if sru and getattr(sru, "resumable", False) and getattr(sru, "new_handle", None):
                        resume_handle["h"] = sru.new_handle

                    go_away = getattr(resp, "go_away", None)
                    if go_away is not None:
                        time_left = getattr(go_away, "time_left", None)
                        logger.info(
                            "🔄 Gemini Live GoAway sinyali alındı (kalan=%s) — oturum kesintisiz yenileniyor…",
                            time_left or "bilinmiyor",
                        )
                        go_away_pending = True
                        if (
                            not in_turn
                            and not resp.tool_call
                            and not speaker.is_speaking(tail_s=0.15)
                        ):
                            seamless_reconnect = True
                            raise _ReconnectRequested("go_away")

                    sc = resp.server_content
                    if sc:
                        last_activity = time.monotonic()
                        if getattr(sc, "interrupted", False):
                            in_turn = False
                            speaker.interrupt()
                            emit("state", "AWAKE")
                        if sc.model_turn:
                            in_turn = True
                            for part in sc.model_turn.parts:
                                if part.inline_data and part.inline_data.data:
                                    emit("state", "SPEAKING")
                                    speaker.play(part.inline_data.data)
                        if sc.input_transcription and sc.input_transcription.text:
                            user_line += sc.input_transcription.text
                        if sc.output_transcription and sc.output_transcription.text:
                            bot_line += sc.output_transcription.text
                        if sc.turn_complete:
                            in_turn = False
                            u, b = user_line.strip(), bot_line.strip()
                            if u:
                                logger.info("Siz: %s", u)
                                emit("user", u)
                            if b:
                                logger.info("Vince: %s", b)
                                emit("bot", b)
                            emit("state", "AWAKE")
                            user_line, bot_line = "", ""
                            if sleep_enabled and u and is_sleep_phrase(u, sleep_phrases):
                                while speaker.is_speaking(tail_s=0.3):
                                    await asyncio.sleep(0.1)
                                raise _SleepRequested("phrase")
                            if go_away_pending:
                                while speaker.is_speaking(tail_s=0.25):
                                    await asyncio.sleep(0.1)
                                seamless_reconnect = True
                                raise _ReconnectRequested("go_away")

                    if resp.tool_call:
                        last_activity = time.monotonic()
                        out = []
                        sleep_after = False
                        mode_switch_to: str | None = None
                        wellness_dirty = False
                        for fc, res in await execute_tool_calls(resp.tool_call.function_calls, loop):
                            if fc.name == "focus_status":
                                wellness_dirty = True
                            if res == "__SLEEP__":
                                sleep_after = True
                                res = "Uyku moduna geçiliyor."
                            elif res == "__MODE_NORMAL__":
                                mode_switch_to = "normal"
                                res = "Çalışma modundan çıkılıyor, normal Vince kişiliğine dönülüyor."
                            elif res == "__MODE_WORK__":
                                mode_switch_to = "work"
                                res = "Çalışma moduna geçiliyor."
                            logger.info("Tool %s -> %s", fc.name, res)
                            emit("tool", f"{fc.name}: {str(res)[:120]}")
                            out.append(types.FunctionResponse(name=fc.name, id=fc.id, response={"result": str(res)}))
                        await session.send_tool_response(function_responses=out)
                        if wellness_dirty:
                            emit("wellness", json.dumps(wellness.monitor.status_dict(), ensure_ascii=False))
                        if sleep_after:
                            await asyncio.sleep(1.2)
                            while speaker.is_speaking(tail_s=0.3):
                                await asyncio.sleep(0.1)
                            raise _SleepRequested("tool")
                        if mode_switch_to and mode_switch_to != mode:
                            await asyncio.sleep(1.0)
                            while speaker.is_speaking(tail_s=0.3):
                                await asyncio.sleep(0.1)
                            raise _ModeSwitchRequested(mode_switch_to)
                        if go_away_pending:
                            seamless_reconnect = True
                            raise _ReconnectRequested("go_away")

        async with client.aio.live.connect(model=model, config=build_config(mode=mode)) as session:
            reconnect_backoff = 2.0
            session_ref["s"] = session
            state_machine.set(AssistantState.AWAKE)
            emit("state", "AWAKE")
            emit("mode", mode)
            if not silent:
                speaker.play_cue("work" if is_work else "wake")
                try:
                    # Açılır açılmaz doğrudan 90° dik göz temasına kalk!
                    embodiment.set_head_angle(90)
                    if not is_work:
                        embodiment.perform_emote("greet", blocking=False)
                except Exception:  # noqa: BLE001
                    pass
            if silent:
                logger.info("✅ Oturum kesintisiz yenilendi (mod=%s, handle=%s).", mode, bool(resume_handle["h"]))
            elif is_work:
                active_voice = str(cfg("gestures", "work_voice") or voice).strip() or voice
                emit("snap", f"0/{len(snap_apps)}:{snap_apps[0]}" if snap_apps else "0/0:")
                emit("info", f"🎩 Çalışma Modu aktif ({model} • {active_voice})")
                logger.info("✅ Çalışma Modu uyandı (snap=%s).", snap_apps)
            else:
                emit("info", f"Vince uyandı ({model} • {voice})")
                logger.info("✅ Vince uyandı (model=%s, ses=%s, kamera=%s).", model, voice, cam_enabled)

            def _live_img_sink(jpg_bytes: bytes) -> None:
                if loop.is_closed():
                    return

                async def _push_img() -> None:
                    try:
                        await session.send_realtime_input(
                            video=types.Blob(data=jpg_bytes, mime_type="image/jpeg")
                        )
                    except Exception:  # noqa: BLE001
                        pass

                def _sched() -> None:
                    if session_ref["s"] is session:
                        asyncio.create_task(_push_img())

                loop.call_soon_threadsafe(_sched)

            def _face_ctx_sink(ctx_text: str, turn_complete: bool = False) -> None:
                if loop.is_closed() or is_work or not ctx_text:
                    return

                async def _push_ctx() -> None:
                    if session_ref["s"] is not session or state_machine.state == AssistantState.SLEEPING:
                        return
                    if turn_complete and speaker.is_speaking(tail_s=0.35):
                        return
                    try:
                        await session.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[types.Part.from_text(text=ctx_text)],
                            ),
                            turn_complete=bool(turn_complete),
                        )
                    except Exception:  # noqa: BLE001
                        pass

                def _sched_ctx() -> None:
                    if session_ref["s"] is session:
                        asyncio.create_task(_push_ctx())

                loop.call_soon_threadsafe(_sched_ctx)

            desktop_agent.set_live_image_sink(_live_img_sink)
            face_vision.set_context_sink(_face_ctx_sink)
            try:
                prompt: str | None = None
                if initial_cmd:
                    prompt = initial_cmd
                elif not silent:
                    if is_work:
                        prompt = (
                            "[sistem: Kullanıcı Çalışma Modunu başlattı. 'Hoş geldiniz efendim, çalışma modu aktif.' "
                            "şeklinde çok kısa, dingin ve profesyonel bir karşılama yap. Başlatma tetikleyicilerinden "
                            "veya arka plan mekaniklerinden bahsetme.]"
                        )
                    else:
                        prompt = "[sistem: Kullanıcı seni uyandırdı. Kısa ve doğal bir şekilde hazır olduğunu söyle.]"
                if prompt:
                    await session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part.from_text(text=prompt)]),
                        turn_complete=True,
                    )
                async def autonomous_loop() -> None:
                    """Vince uyanık ama boştayken canlı inisiyatif alır: yüzlere hizalanır, 90° göz teması korur, meraklı bakış atar."""
                    if is_work:
                        return
                    await asyncio.sleep(8.0)
                    while True:
                        await asyncio.sleep(10.0)
                        if session_ref["s"] is not session or state_machine.state == AssistantState.SLEEPING:
                            continue
                        if speaker.is_speaking(tail_s=0.6):
                            continue
                        idle_s = time.monotonic() - last_activity
                        if idle_s < 8.0:
                            continue
                        try:
                            hint = await loop.run_in_executor(None, embodiment.autonomous_tick, idle_s)
                            if (
                                hint
                                and session_ref["s"] is session
                                and not speaker.is_speaking(tail_s=0.4)
                            ):
                                await session.send_client_content(
                                    turns=types.Content(
                                        role="user",
                                        parts=[types.Part.from_text(text=hint)],
                                    ),
                                    turn_complete=True,
                                )
                        except asyncio.CancelledError:
                            raise
                        except Exception as e:  # noqa: BLE001
                            logger.debug("Otonom inisiyatif adımı atlandı: %s", e)

                tasks = [
                    asyncio.create_task(sender(session)),
                    asyncio.create_task(receiver(session)),
                    asyncio.create_task(watchdog()),
                    asyncio.create_task(autonomous_loop()),
                ]
                if text_queue is not None:
                    tasks.append(asyncio.create_task(text_sender(session)))
                if cam_enabled:
                    tasks.append(asyncio.create_task(_camera_sender(session, types)))
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for t in done:
                    t.result()
            finally:
                desktop_agent.set_live_image_sink(None)
                face_vision.set_context_sink(None)
                session_ref["s"] = None
                if not seamless_reconnect:
                    emit("mode", "normal")

    init_mode = "work" if str(initial_mode or "").strip().lower() == "work" else "normal"
    last_mode = "normal"
    pending_mode_switch: str | None = init_mode if init_mode == "work" else None
    pending_reconnect_mode: str | None = None
    try:
        while True:
            if stop_event and stop_event.is_set():
                break
            silent_connect = False
            if pending_reconnect_mode is not None:
                wake_mode = pending_reconnect_mode
                pending_reconnect_mode = None
                cmd = ""
                silent_connect = True
            elif pending_mode_switch is not None:
                wake_mode = pending_mode_switch
                pending_mode_switch = None
                resume_handle["h"] = None
                last_mode = wake_mode
                cmd = (
                    ""
                    if wake_mode == "work"
                    else "[sistem: Çalışma modundan çıkıldı ve kendi normal Vince kişiliğine geri döndün. Kısa, samimi ve doğal bir şekilde normal moduna döndüğünü söyle.]"
                )
            elif sleep_enabled:
                cmd, wake_mode = await _wait_for_wake(
                    capture,
                    vad,
                    stt,
                    detector,
                    wake_event,
                    stop_event,
                    emit,
                    text_queue=text_queue,
                    mode_queue=mode_queue,
                    speaker=speaker,
                )
            else:
                cmd, wake_mode = "", "normal"
                if text_queue is not None and not text_queue.empty():
                    try:
                        cmd = str(text_queue.get_nowait() or "").strip()
                    except asyncio.QueueEmpty:
                        pass
            if wake_mode != last_mode:
                resume_handle["h"] = None
                last_mode = wake_mode
            try:
                await active_session(initial_cmd=cmd, mode=wake_mode, silent=silent_connect)
            except _ReconnectRequested:
                pending_reconnect_mode = wake_mode
                continue
            except _ModeSwitchRequested as ms:
                speaker.interrupt()
                pending_mode_switch = ms.target_mode
                resume_handle["h"] = None
                continue
            except _SleepRequested:
                speaker.interrupt()
                speaker.play_cue("sleep")
                try:
                    embodiment.perform_emote("rest", blocking=False)
                except Exception:  # noqa: BLE001
                    pass
                continue
            except _StopRequested:
                speaker.interrupt()
                try:
                    embodiment.perform_emote("rest", blocking=False)
                except Exception:  # noqa: BLE001
                    pass
                break
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                session_ref["s"] = None
                err = str(e)
                low = err.lower()
                if any(k in low for k in ("expired", "1008", "1007", "invalid")):
                    resume_handle["h"] = None
                if "quota" in low or "1011" in err or "429" in err:
                    msg = "Gemini API kotası aşıldı. AI Studio → Billing / Rate Limit ekranını kontrol et."
                    logger.error("⚠️ %s", msg)
                    emit("error", msg)
                    if not sleep_enabled:
                        await asyncio.sleep(15)
                elif "certificate_verify_failed" in low or "ssl" in low:
                    wait_s = reconnect_backoff
                    reconnect_backoff = min(15.0, reconnect_backoff * 2.0)
                    msg = "Ağ/SSL sertifika hatası (okul/Wi-Fi giriş ekranı olabilir). Tekrar deneniyor…"
                    logger.warning("SSL/Ağ hatası: %s — %.0f sn sonra tekrar denenecek…", e, wait_s)
                    emit("error", msg)
                    await asyncio.sleep(wait_s)
                else:
                    wait_s = reconnect_backoff
                    reconnect_backoff = min(15.0, reconnect_backoff * 2.0)
                    logger.warning("Oturum koptu: %s — %.0f sn sonra tekrar bağlanıyor…", e, wait_s)
                    emit("error", f"Bağlantı koptu: {err[:100]}")
                    await asyncio.sleep(wait_s)
    except _StopRequested:
        pass
    finally:
        scheduler.cancel_all_tasks()
        scheduler.bind_loop(None)
        wellness_task.cancel()
        mute_sync_task.cancel()
        capture.stop()
        speaker.close()
        if stt is not None:
            stt.close()
        emit("mode", "normal")
        emit("state", "STOPPED")
        emit("info", "Vince durduruldu.")
        logger.info("Çıkılıyor.")
