"""Vince Assistant paket testleri."""
import asyncio

import pytest

from vince.audio.wakeword import WakeWordDetector, is_sleep_phrase
from vince.tools.hardware import MockRobot, SafetyFilter
from vince.tools.productivity import Scheduler, TodoStore
from vince.tools.registry import TOOLS_DEFINITIONS, execute_tool, gemini_tools


def test_safety_filter_limits():
    sf = SafetyFilter()
    assert sf.validate_motor(200, 200, 1000)[0] is True
    assert sf.validate_motor(300, 0, 1000)[0] is False
    assert sf.validate_motor(100, 100, 9999)[0] is False
    assert sf.validate_head(90)[0] is True
    assert sf.validate_head(200)[0] is False


def test_mock_robot():
    r = MockRobot()
    assert r.send_motor(150, 150, 500) == "OK"
    assert r.send_motor(500, 0, 500).startswith("ERR")
    assert r.send_head(90) == "OK"


def test_todo_store_lifecycle(tmp_path):
    st = TodoStore(tmp_path / "test.db")
    tid = st.add_todo("Test görevi")
    assert len(st.list_todos(only_pending=True)) == 1
    assert st.complete_todo(tid) is True
    assert len(st.list_todos(only_pending=True)) == 0
    assert st.remove_todo(tid) is True


@pytest.mark.asyncio
async def test_scheduler_timer(tmp_path):
    st = TodoStore(tmp_path / "sched.db")
    sc = Scheduler(st)
    fired = []

    async def on_alarm(msg: str):
        fired.append(msg)

    sc.set_alarm_callback(on_alarm)
    res = sc.set_timer(0.01)  # 1 sn
    assert "sayaç" in res.lower()
    await asyncio.sleep(1.2)
    assert len(fired) == 1


def test_wakeword_and_sleep():
    from vince.audio.wakeword import DEFAULT_WAKE_VARIANTS, parse_wake_variants

    variants = parse_wake_variants(DEFAULT_WAKE_VARIANTS, primary="vince")
    assert variants == ["vince", "vins", "wince"]
    assert parse_wake_variants("Vince, Vins, Wince", primary="vince") == ["vince", "Vins", "Wince"]

    det = WakeWordDetector([*variants, "Uyan", "İşimiz Var"])
    assert det.check("Vince saat kaç?") == (True, "saat kaç?")
    assert det.check("vins müzik aç") == (True, "müzik aç")
    assert det.check("Wince ışığı kapat") == (True, "ışığı kapat")
    assert det.check("Uyan bakalım") == (True, "bakalım")
    assert det.check("isimiz var") == (True, "")
    assert det.check("Bugün hava güzel")[0] is False

    assert is_sleep_phrase("Tamam uyku modu", ["uyku modu", "uyu"]) is True
    assert is_sleep_phrase("Hadi gorusuruz", ["görüşürüz"]) is True
    assert is_sleep_phrase("Saat kaç", ["uyu"]) is False


def test_registry_and_pc_tools():
    names = {t["function"]["name"] for t in TOOLS_DEFINITIONS}
    expected = (
        "set_timer", "todo", "get_weather", "web_search", "get_news", "fetch_webpage",
        "get_finance", "spotify", "youtube_play", "go_to_sleep", "run_pc_command",
        "see_screen", "mouse_action", "type_text", "clipboard", "list_windows",
        "window_control", "close_app", "screen_brightness", "take_screenshot",
        "search_files", "camera_app", "read_file", "write_file", "list_directory",
    )
    for req in expected:
        assert req in names, f"Eksik araç: {req}"
    assert "butter_joke" not in names

    g_tools = gemini_tools(include_google_search=False)
    assert len(g_tools[0]["function_declarations"]) == len(TOOLS_DEFINITIONS)

    assert "vince_ok" in execute_tool("run_pc_command", {"command": "Write-Output 'vince_ok'"})
    assert execute_tool("go_to_sleep", {}) == "__SLEEP__"


def test_search_files(tmp_path):
    sub = tmp_path / "Belgelerim"
    sub.mkdir()
    (sub / "aylik_rapor_2026.txt").write_text("test", encoding="utf-8")
    (sub / "diger.txt").write_text("x", encoding="utf-8")

    res = execute_tool("search_files", {"query": "rapor", "folder": str(tmp_path)})
    assert "aylik_rapor_2026.txt" in res
    assert "diger.txt" not in res


def test_audio_levels():
    import numpy as np

    from vince.audio import levels

    # 24 kHz sine wave (440 Hz, 960 samples)
    t = np.arange(960, dtype=np.float32) / 24000.0
    sine = (np.sin(2 * np.pi * 440.0 * t) * 16000).astype(np.int16)
    levels.update_output(sine.tobytes())

    snap1 = levels.snapshot()
    assert len(snap1["bands"]) == levels.BANDS
    assert all(0.0 <= b <= 1.0 for b in snap1["bands"])
    assert snap1["out"] > 0.0

    # Empty PCM should decay cleanly
    levels.update_output(b"")
    snap2 = levels.snapshot()
    assert 0.0 <= snap2["out"] < snap1["out"]


def test_file_tools(tmp_path):
    target = tmp_path / "notlar.txt"

    res_write = execute_tool("write_file", {"path": str(target), "content": "merhaba ", "append": False})
    assert "yazıldı" in res_write

    res_append = execute_tool("write_file", {"path": str(target), "content": "vince", "append": True})
    assert "eklendi" in res_append

    res_read = execute_tool("read_file", {"path": str(target)})
    assert res_read == "merhaba vince"

    res_list = execute_tool("list_directory", {"path": str(tmp_path)})
    assert "notlar.txt" in res_list


def test_spotify_parse_desktop_title():
    from vince.tools.spotify import parse_desktop_title

    assert parse_desktop_title("Daft Punk - Instant Crush") == ("Daft Punk", "Instant Crush")
    assert parse_desktop_title("Radiohead - Karma Police - Remastered") == (
        "Radiohead",
        "Karma Police - Remastered",
    )
    assert parse_desktop_title("Solo Track") == ("", "Solo Track")
    assert parse_desktop_title("Spotify Premium") is None
    assert parse_desktop_title("Spotify Free") is None
    assert parse_desktop_title("Advertisement") is None
    assert parse_desktop_title("   ") is None


def test_hardware_controller_and_ports():
    from vince.tools.hardware import RobotController, list_serial_ports

    ctrl = RobotController(MockRobot())
    st = ctrl.status()
    assert st["mode"] == "mock"
    assert st["connected"] is True
    assert ctrl.send_motor(100, 100, 400) == "OK"
    st2 = ctrl.reconfigure(mode="mock")
    assert st2["mode"] == "mock"
    assert isinstance(list_serial_ports(), list)


def test_config_tray_default_and_audio_devices():
    from vince.audio.capture import list_audio_devices, resolve_audio_device
    from vince.config import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["ui"]["minimize_to_tray"] is True
    assert resolve_audio_device(None, "input") is None
    assert resolve_audio_device("   ", "output") is None
    devs = list_audio_devices()
    assert isinstance(devs, dict)
    assert isinstance(devs.get("inputs"), list)
    assert isinstance(devs.get("outputs"), list)


def test_single_instance_mutex():
    from vince.ui.tray import acquire_single_instance, release_single_instance

    name = "Local\\VinceTestMutex_Unit_Check"
    ok1, h1 = acquire_single_instance(name)
    assert ok1 is True
    try:
        ok2, h2 = acquire_single_instance(name)
        assert ok2 is False
        assert h2 is None
    finally:
        release_single_instance(h1)

    ok3, h3 = acquire_single_instance(name)
    assert ok3 is True
    release_single_instance(h3)


def test_parse_hotkey():
    from vince.ui.tray import _MOD_ALT, _MOD_CONTROL, _MOD_NOREPEAT, _MOD_SHIFT, parse_hotkey

    assert parse_hotkey("Ctrl+Shift+V") == (_MOD_CONTROL | _MOD_SHIFT | _MOD_NOREPEAT, ord("V"))
    assert parse_hotkey("alt+space") == (_MOD_ALT | _MOD_NOREPEAT, 0x20)
    assert parse_hotkey("F9") == (_MOD_NOREPEAT, 0x78)
    assert parse_hotkey("kapalı") is None
    assert parse_hotkey("v") is None


def test_critical_tool_confirmation():
    from vince.tools.registry import describe_critical_tool, set_confirm_handler

    assert describe_critical_tool("system_power", {"action": "shutdown"}) is not None
    assert describe_critical_tool("system_power", {"action": "cancel_shutdown"}) is None
    assert describe_critical_tool("close_app", {"name": "chrome"}) == "Uygulamayı kapat: chrome"
    assert describe_critical_tool("run_pc_command", {"command": "Remove-Item foo"}) is not None
    assert describe_critical_tool("run_pc_command", {"command": "Write-Output 'ok'"}) is None

    seen = []

    def _deny(tool: str, summary: str, args: dict, timeout_s: float) -> bool:
        seen.append((tool, summary, timeout_s))
        return False

    set_confirm_handler(_deny)
    try:
        res = execute_tool("close_app", {"name": "notepad"})
        assert "iptal edildi" in res.lower()
        assert len(seen) == 1 and seen[0][0] == "close_app"
    finally:
        set_confirm_handler(None)


def test_todo_store_toggle_and_clear(tmp_path):
    st = TodoStore(tmp_path / "toggle.db")
    t1 = st.add_todo("İlk görev")
    t2 = st.add_todo("İkinci görev")
    assert st.set_todo_completed(t1, True) is True
    assert len(st.list_todos(only_pending=True)) == 1
    assert st.set_todo_completed(t1, False) is True
    assert len(st.list_todos(only_pending=True)) == 2
    assert st.set_todo_completed(t2, True) is True
    assert st.clear_completed() == 1
    rem = st.list_todos(only_pending=False)
    assert len(rem) == 1 and rem[0]["id"] == t1


def test_config_new_defaults():
    from vince.config import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["ui"]["hotkey"] == "Ctrl+Shift+V"
    assert DEFAULT_CONFIG["safety"]["confirm_critical_tools"] is True
    assert DEFAULT_CONFIG["safety"]["confirm_timeout_s"] == 5


def _synth_impulse(freq_a: float, freq_b: float, amp: float, start: int, length: int, decay: float, rate: int = 16000):
    import numpy as np

    buf = np.zeros(512, dtype=np.float32)
    idx = np.arange(length, dtype=np.float32)
    t = idx / float(rate)
    env = np.exp(-idx / float(decay))
    sig = amp * env * (np.sin(2 * np.pi * freq_a * t) + 0.7 * np.sin(2 * np.pi * freq_b * t)) / 1.4
    end = min(512, start + length)
    buf[start:end] = sig[: end - start]
    return buf


def test_gesture_detector_double_clap_and_rejections():
    import numpy as np

    from vince.audio.gestures import GestureDetector

    silence = np.zeros(512, dtype=np.float32)
    det = GestureDetector(sample_rate=16000, sensitivity=0.60)
    for _ in range(5):
        assert det.feed_clap(silence) is False

    clap_chunk = _synth_impulse(1600.0, 2900.0, amp=0.55, start=48, length=240, decay=85.0)
    assert det.feed_clap(clap_chunk) is False
    for _ in range(7):
        assert det.feed_clap(silence) is False

    # 8 chunks later (~256 ms) ikinci alkış + sessizlik
    events = [det.feed_clap(clap_chunk), det.feed_clap(silence), det.feed_clap(silence)]
    assert any(events) is True

    # Red testleri: düşük frekanslı masa vuruşu ve uzun konuşma sinyali
    det2 = GestureDetector(sample_rate=16000, sensitivity=0.60)
    for _ in range(5):
        det2.feed_clap(silence)
    thump = _synth_impulse(110.0, 140.0, amp=0.60, start=48, length=240, decay=90.0)
    for c in [thump, silence, silence, *([silence] * 6), thump, silence, silence]:
        assert det2.feed_clap(c) is False

    t = np.arange(512, dtype=np.float32) / 16000.0
    speech = 0.25 * (np.sin(2 * np.pi * 280.0 * t) + 0.4 * np.sin(2 * np.pi * 1100.0 * t))
    for c in [*([speech] * 8), silence, silence, *([silence] * 6), *([speech] * 8), silence, silence]:
        assert det2.feed_clap(c) is False


def test_gesture_detector_snap_and_rejections():
    import numpy as np

    from vince.audio.gestures import GestureDetector

    silence = np.zeros(512, dtype=np.float32)
    det = GestureDetector(sample_rate=16000, sensitivity=0.60, snap_cooldown_s=0.65)
    for _ in range(5):
        assert det.feed_snap(silence) is False

    snap_chunk = _synth_impulse(2800.0, 4200.0, amp=0.48, start=64, length=180, decay=45.0)
    assert any([det.feed_snap(snap_chunk), det.feed_snap(silence), det.feed_snap(silence)]) is True

    # Soğuma süresi içinde ikinci şıklatma yoksayılmalı
    for _ in range(4):
        assert det.feed_snap(silence) is False
    assert any([det.feed_snap(snap_chunk), det.feed_snap(silence), det.feed_snap(silence)]) is False

    # Soğuma (>0.65s) dolduktan sonra yeni şıklatma algılanmalı
    for _ in range(25):
        assert det.feed_snap(silence) is False
    assert any([det.feed_snap(snap_chunk), det.feed_snap(silence), det.feed_snap(silence)]) is True

    # Red: uzun konuşma, ünsüz tıslaması ('s'), patlamalı ünsüz + sesli harf ('t' + 'a')
    det2 = GestureDetector(sample_rate=16000, sensitivity=0.60)
    for _ in range(5):
        det2.feed_snap(silence)

    t = np.arange(512, dtype=np.float32) / 16000.0
    hiss = 0.08 * np.sin(2 * np.pi * 4500.0 * t)
    for _ in range(6):
        assert det2.feed_snap(hiss) is False
    for _ in range(3):
        assert det2.feed_snap(silence) is False

    vowel = 0.22 * np.sin(2 * np.pi * 240.0 * t)
    assert det2.feed_snap(snap_chunk) is False
    assert det2.feed_snap(vowel) is False
    assert det2.feed_snap(silence) is False
    assert det2.feed_snap(silence) is False


def test_work_mode_persona_isolation(tmp_path, monkeypatch):
    from vince import persona

    k_file = tmp_path / "karakter.txt"
    h_file = tmp_path / "hafiza.txt"
    k_file.write_text("Özel Vince karakter işareti XYZ_MARKER.", encoding="utf-8")
    h_file.write_text("- Kullanıcının adı Efe.\n", encoding="utf-8")
    monkeypatch.setattr(persona, "KARAKTER_FILE", k_file)
    monkeypatch.setattr(persona, "HAFIZA_FILE", h_file)

    normal_prompt = persona.get_system_prompt("normal")
    work_prompt = persona.get_system_prompt("work")

    assert "XYZ_MARKER" in normal_prompt
    assert "Çalışma Modu" not in normal_prompt
    assert "set_work_mode" in normal_prompt
    assert "Çalışma Modu" in work_prompt
    assert "efendim" in work_prompt
    assert ("j" + "arvis") not in work_prompt.lower()
    assert ("j.a.r." + "v.i.s") not in work_prompt.lower()
    assert "XYZ_MARKER" not in work_prompt
    assert "Kullanıcının adı Efe." in work_prompt
    assert "parmak şıklat" not in work_prompt.lower()
    assert "şıklatma" not in work_prompt.lower()


def test_config_gestures_defaults():
    from vince.config import DEFAULT_CONFIG

    g = DEFAULT_CONFIG["gestures"]
    assert g["enabled"] is True
    assert g["sensitivity"] == 0.60
    assert g["clap_min_gap_s"] == 0.14
    assert g["clap_max_gap_s"] == 0.75
    assert g["snap_cooldown_s"] == 0.65
    assert g["snap_apps"] == ["spotify", "antigravity", "firefox"]


@pytest.mark.asyncio
async def test_parallel_tool_execution_and_critical_serialization():
    import threading
    import time
    from types import SimpleNamespace

    from vince.live_engine import execute_tool_calls

    barrier = threading.Barrier(2, timeout=2.0)
    crit_lock = threading.Lock()
    active_crit = [0]
    max_crit = [0]

    def fake_exec(name: str, args: dict) -> str:
        if name in ("get_weather", "get_finance"):
            barrier.wait()
            return f"ok:{name}"
        if name == "close_app":
            with crit_lock:
                active_crit[0] += 1
                max_crit[0] = max(max_crit[0], active_crit[0])
            time.sleep(0.05)
            with crit_lock:
                active_crit[0] -= 1
            return f"closed:{args.get('name')}"
        return f"main:{name}"

    calls = [
        SimpleNamespace(name="todo", args={"action": "list"}, id="1"),
        SimpleNamespace(name="get_weather", args={"city": "Ankara"}, id="2"),
        SimpleNamespace(name="close_app", args={"name": "chrome"}, id="3"),
        SimpleNamespace(name="get_finance", args={"asset": "USD"}, id="4"),
        SimpleNamespace(name="close_app", args={"name": "firefox"}, id="5"),
    ]
    out = await execute_tool_calls(calls, asyncio.get_running_loop(), executor_fn=fake_exec)
    assert [res for _fc, res in out] == [
        "main:todo",
        "ok:get_weather",
        "closed:chrome",
        "ok:get_finance",
        "closed:firefox",
    ]
    assert max_crit[0] == 1


@pytest.mark.asyncio
async def test_scheduler_restore_list_and_cancel_reminders(tmp_path):
    from datetime import datetime, timedelta

    st = TodoStore(tmp_path / "reminders.db")
    now = datetime.now()
    r_future = st.add_reminder("Gelecek alarm", now + timedelta(seconds=0.8))
    r_recent = st.add_reminder("Yakın gecikmiş", now - timedelta(seconds=10))
    r_stale = st.add_reminder("Çok eski", now - timedelta(hours=3))
    r_keep = st.add_reminder("İptal edilecek", now + timedelta(minutes=10))

    sc = Scheduler(st)
    fired: list[str] = []

    async def on_alarm(msg: str) -> None:
        fired.append(msg)

    sc.set_alarm_callback(on_alarm)
    restored = sc.restore_pending_reminders(grace_past_s=900.0)
    assert restored == 3

    listing = sc.list_reminders()
    assert f"{r_future}. Gelecek alarm" in listing
    assert f"{r_recent}. Yakın gecikmiş" in listing
    assert f"{r_keep}. İptal edilecek" in listing
    assert "Çok eski" not in listing

    assert "iptal edildi" in sc.cancel_reminder(r_keep).lower()
    assert all(int(r["id"]) != r_keep for r in st.list_active_reminders())

    await asyncio.sleep(1.9)
    assert any("Gelecek alarm" in m for m in fired)
    assert any("Yakın gecikmiş" in m for m in fired)

    added = sc.set_reminder(5, "Son görev")
    assert "(No:" in added
    assert "1 aktif" in sc.cancel_all_reminders()
    assert sc.list_reminders() == "Aktif hatırlatıcı yok."


def test_internet_ttl_cache(monkeypatch):
    from vince.tools import internet

    internet.clear_cache()
    calls: list[str] = []

    class FakeResp:
        def __init__(self, payload: dict):
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            return None

    class FakeClient:
        def get(self, url: str, **_kwargs):
            calls.append(url)
            if "geocoding-api" in url:
                return FakeResp({"results": [{"name": "İstanbul", "latitude": 41.0, "longitude": 29.0}]})
            if "forecast" in url:
                return FakeResp({
                    "current": {"temperature_2m": 18.5, "apparent_temperature": 17.5, "weather_code": 0, "wind_speed_10m": 12},
                    "daily": {"temperature_2m_max": [20.0], "temperature_2m_min": [11.0]},
                })
            if "open.er-api.com" in url:
                return FakeResp({"rates": {"USD": 0.025, "EUR": 0.023, "GBP": 0.020}})
            return FakeResp({})

    monkeypatch.setattr(internet, "_get_http_client", lambda: FakeClient())
    try:
        w1 = internet.get_weather("İstanbul")
        w2 = internet.get_weather("istanbul")
        assert w1 == w2 and "18.5 derece" in w1
        assert len(calls) == 2

        calls.clear()
        f_all = internet.get_finance("döviz")
        f_usd = internet.get_finance("USD")
        f_eur = internet.get_finance("EUR")
        assert "USD" in f_all and "40.00" in f_usd and "EUR" in f_eur
        assert len(calls) == 1
    finally:
        internet.clear_cache()


@pytest.mark.asyncio
async def test_vad_max_utterance_filter():
    import numpy as np

    from vince.audio.vad import SileroVAD

    vad = SileroVAD()
    vad.sample_rate = 16000
    vad.chunk_ms = 32
    vad.min_rms = 0.01
    vad.min_speech_ms = 64
    vad.max_silence_ms = 128
    vad.pre_buffer_ms = 64
    vad.max_utterance_s = 0.6

    silence = np.zeros(512, dtype=np.int16)
    loud = np.full(512, 8000, dtype=np.int16)

    async def _gen():
        for c in [*([loud] * 10), *([silence] * 6), *([loud] * 25), *([silence] * 6)]:
            yield c

    utts = [u async for u in vad.iter_utterances(_gen())]
    assert len(utts) == 1
    assert 0.25 <= (len(utts[0]) / 2) / 16000.0 <= 0.6


def test_stt_preferred_model_caching():
    from types import SimpleNamespace

    from vince.audio.stt import GeminiFlashSTT

    g = GeminiFlashSTT()
    tried: list[str] = []
    fail_second_time = [False]

    class FakeModels:
        def generate_content(self, model: str, contents):
            tried.append(model)
            if model == GeminiFlashSTT.MODELS[0]:
                raise RuntimeError("model busy")
            if fail_second_time[0] and model == GeminiFlashSTT.MODELS[1]:
                raise RuntimeError("temporary glitch")
            return SimpleNamespace(text="vince")

    g._client = SimpleNamespace(models=FakeModels())
    pcm = b"\x00\x00" * 160

    assert g.transcribe(pcm) == "vince"
    assert tried == [GeminiFlashSTT.MODELS[0], GeminiFlashSTT.MODELS[1]]
    assert g._preferred_model == GeminiFlashSTT.MODELS[1]

    tried.clear()
    assert g.transcribe(pcm) == "vince"
    assert tried == [GeminiFlashSTT.MODELS[1]]

    tried.clear()
    fail_second_time[0] = True
    assert g.transcribe(pcm) == "vince"
    assert g._preferred_model == GeminiFlashSTT.MODELS[2]


def test_synthesize_cue_pcm():
    import numpy as np

    from vince.audio.speaker import synthesize_cue

    for kind in ("wake", "work", "snap", "sleep", "alarm"):
        pcm = synthesize_cue(kind, 24000)
        assert len(pcm) > 0 and len(pcm) % 2 == 0
        arr = np.frombuffer(pcm, dtype=np.int16)
        assert np.max(np.abs(arr)) > 500

    assert synthesize_cue("unknown_cue", 24000) == b""


def test_compute_tile_rects_and_window_matching():
    from vince.tools.desktop_agent import _find_window_match, compute_tile_rects

    area = (0, 0, 1920, 1040)
    work = compute_tile_rects("work", area, left_ratio=0.65)
    assert work == {"left": (0, 0, 1248, 1040), "right": (1248, 0, 672, 1040)}

    split = compute_tile_rects("split", area, left_ratio=0.65)
    assert split == {"left": (0, 0, 960, 1040), "right": (960, 0, 960, 1040)}

    assert compute_tile_rects("top", area) == {"target": (0, 0, 1920, 520)}
    assert compute_tile_rects("bottom", area) == {"target": (0, 520, 1920, 520)}
    assert compute_tile_rects("work", area, left_ratio=0.95)["left"][2] == int(round(1920 * 0.80))
    assert compute_tile_rects("invalid_layout", area) == {}

    wins = [
        (1, "butter_robot — Antigravity", "antigravity"),
        (2, "Mozilla Firefox", "firefox"),
        (3, "Spotify Premium", "spotify"),
    ]
    assert _find_window_match("antigravity", wins)[0] == 1
    assert _find_window_match(r"C:\Programs\Antigravity\Antigravity.exe", wins)[0] == 1
    assert _find_window_match("mozilla", wins)[0] == 2
    assert _find_window_match("nonexistent", wins) is None


def test_selected_text_read_and_replace(monkeypatch):
    from vince.tools import desktop_agent

    clip = ["ESKİ_PANO"]
    typed: list[tuple[str, bool]] = []

    monkeypatch.setattr(desktop_agent.time, "sleep", lambda _s: None)
    monkeypatch.setattr(desktop_agent, "_clipboard_get", lambda: clip[0])

    def fake_set(val: str) -> bool:
        clip[0] = val
        return True

    def fake_shortcut(keys: str) -> str:
        if keys == "ctrl+c":
            clip[0] = "SEÇİLİ METİN ÖRNEĞİ"
        return "ok"

    def fake_type(txt: str, press_enter: bool = False) -> str:
        typed.append((txt, press_enter))
        return "ok"

    monkeypatch.setattr(desktop_agent, "_clipboard_set", fake_set)
    monkeypatch.setattr(desktop_agent, "keyboard_shortcut", fake_shortcut)
    monkeypatch.setattr(desktop_agent, "type_text", fake_type)

    res_read = desktop_agent.selected_text("read")
    assert res_read == "Seçili metin: SEÇİLİ METİN ÖRNEĞİ"
    assert clip[0] == "ESKİ_PANO"

    res_rep = desktop_agent.selected_text("replace", "Düzeltilmiş cümle")
    assert "değiştirildi" in res_rep.lower()
    assert typed == [("Düzeltilmiş cümle", False)]
    assert "boş" in desktop_agent.selected_text("replace", "").lower()


def test_conversation_history_store_and_export(tmp_path):
    st = TodoStore(tmp_path / "chat.db")
    st.add_message("user", "İlk eski mesaj", max_rows=5)
    st.add_message("bot", "İkinci mesaj", max_rows=5)
    st.add_message("user", "Ankara hava durumu nedir?", max_rows=5)
    st.add_message("bot", "Ankara 16 derece.", max_rows=5)
    st.add_message("tool", "get_weather: 16C", max_rows=5)
    st.add_message("error", "Örnek uyarı", max_rows=5)

    rows = st.list_messages(limit=20)
    assert len(rows) == 5
    assert [r["text"] for r in rows] == [
        "İkinci mesaj",
        "Ankara hava durumu nedir?",
        "Ankara 16 derece.",
        "get_weather: 16C",
        "Örnek uyarı",
    ]

    filtered = st.list_messages(limit=20, query="Ankara")
    assert len(filtered) == 2

    md = st.export_messages_markdown(limit=50)
    assert "# VINCE Sohbet Geçmişi" in md
    assert "SİZ:" in md and "VINCE:" in md and "TOOL:" in md

    assert st.clear_messages() == 5
    assert st.list_messages() == []


def test_routines_engine_builtin_and_custom(monkeypatch, tmp_path):
    from vince.tools import registry, routines

    test_store = TodoStore(tmp_path / "routine.db")
    test_store.add_todo("Raporu tamamla")
    test_sched = Scheduler(test_store)
    monkeypatch.setattr(routines, "store", test_store)
    monkeypatch.setattr(routines, "scheduler", test_sched)
    monkeypatch.setattr(routines.internet, "get_weather", lambda c: f"{c} 19C açık")
    monkeypatch.setattr(routines.internet, "get_finance", lambda a: "1 USD = 40.00 TL")
    monkeypatch.setattr(routines.pc, "spotify_control", lambda act: f"sp:{act}")
    monkeypatch.setattr(routines.desktop_agent, "screen_brightness", lambda lvl: f"parlaklık:{lvl}")
    monkeypatch.setattr(routines.desktop_agent, "list_windows", lambda: "Pencereler: Code")

    def fake_cfg(*keys, default=None):
        if keys == ("routines", "city"):
            return "İzmir"
        if keys == ("routines", "custom"):
            return {"sabah_ozel": [{"tool": "system_info", "args": {}}]}
        return default

    monkeypatch.setattr(routines, "cfg", fake_cfg)
    monkeypatch.setattr(registry, "execute_tool", lambda name, args: f"ran:{name}")

    items = routines.list_routines()
    ids = {r["id"] for r in items}
    assert {"gunaydin", "odak", "sunum", "iyi_geceler", "sabah_ozel"}.issubset(ids)

    morning = routines.run_routine("günaydın")
    assert "İzmir 19C açık" in morning
    assert "1 USD = 40.00 TL" in morning
    assert "Raporu tamamla" in morning

    pres = routines.run_routine("sunum")
    assert "sp:pause" in pres and "parlaklık:85" in pres

    custom_res = routines.run_routine("sabah_ozel")
    assert "ran:system_info" in custom_res
    assert "Bilinmeyen rutin" in routines.run_routine("olmayan_rutin")


def test_registry_paket_b_tools():
    names = {t["function"]["name"] for t in TOOLS_DEFINITIONS}
    for req in ("arrange_windows", "selected_text", "run_routine", "reminders", "set_work_mode"):
        assert req in names, f"Eksik araç: {req}"
    assert len(gemini_tools(include_google_search=False)[0]["function_declarations"]) == len(TOOLS_DEFINITIONS)
    lst = execute_tool("run_routine", {"name": "liste"})
    assert "gunaydin" in lst and "odak" in lst


def test_work_mode_tool_and_clean_prompt():
    from pathlib import Path

    from vince.config import DEFAULT_CONFIG
    from vince.tools.registry import MAIN_LOOP_TOOLS

    assert "set_work_mode" in MAIN_LOOP_TOOLS
    assert execute_tool("set_work_mode", {"enabled": True}) == "__MODE_WORK__"
    assert execute_tool("set_work_mode", {"enabled": False}) == "__MODE_NORMAL__"
    assert DEFAULT_CONFIG["ui"]["mini_widget_on_minimize"] is True
    assert DEFAULT_CONFIG["ui"]["mini_widget_size"] == 168

    root = Path(__file__).resolve().parent.parent
    live_src = (root / "vince" / "live_engine.py").read_text(encoding="utf-8")
    assert "parmak şıklatma sırasının" not in live_src.lower()
    assert ("j" + "arvis") not in live_src.lower()

    html_src = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "--bg: #E5E2DA;" in html_src
    assert "--surface: #EFECE5;" in html_src
    assert ".setup-scroll > .card { flex: 0 0 auto; overflow: visible; }" in html_src
    assert "opt_mini_widget" in html_src
    assert "switchSetupTab(" in html_src
    assert "id=\"mini-shell\"" in html_src
    assert "location.hash === '#mini'" in html_src
    assert ("j" + "arvis") not in html_src.lower()


def test_mini_widget_rect_and_url():
    from pathlib import Path

    from vince.ui.app import compute_mini_rect

    # 100% DPI (1920x1040 çalışma alanı)
    assert compute_mini_rect((0, 0, 1920, 1040), logical_size=168, scale=1.0, margin_logical=18) == (
        1734,
        854,
        168,
        168,
    )
    # 125% DPI + üst görev çubuğu ofsetli çalışma alanı (left=0, top=40, w=2400, h=1300)
    assert compute_mini_rect((0, 40, 2400, 1300), logical_size=168, scale=1.25, margin_logical=18) == (
        2168,
        1108,
        210,
        210,
    )

    root = Path(__file__).resolve().parent.parent
    app_src = (root / "vince" / "ui" / "app.py").read_text(encoding="utf-8")
    assert 'html_path.as_uri() + "#mini"' in app_src
    assert "?mini=1" not in app_src


def test_optimizations_wakeword_gestures_cache_sqlite_levels(tmp_path):
    import numpy as np

    from vince.audio import levels
    from vince.audio.gestures import GestureDetector
    from vince.tools import internet

    # 1. Wakeword leading whitespace offset alignment
    det_w = WakeWordDetector(["vince", "vins", "wince"])
    assert det_w.check("   Vince saat kaç?") == (True, "saat kaç?")

    # 2. GestureDetector silence fast-path skips FFT while keeping double-clap detection intact
    det_g = GestureDetector(sample_rate=16000, sensitivity=0.60)
    spec_calls = [0]
    orig_spec = det_g._spectral

    def tracked_spec(*args, **kwargs):
        spec_calls[0] += 1
        return orig_spec(*args, **kwargs)

    det_g._spectral = tracked_spec  # type: ignore[method-assign]
    silence = np.zeros(512, dtype=np.float32)
    for _ in range(20):
        assert det_g.feed_clap(silence) is False
        assert det_g.feed_snap(silence) is False
    assert spec_calls[0] == 0

    clap = _synth_impulse(1600.0, 2900.0, amp=0.55, start=48, length=240, decay=85.0)
    det_g.feed_clap(clap)
    for _ in range(7):
        det_g.feed_clap(silence)
    assert any([det_g.feed_clap(clap), det_g.feed_clap(silence), det_g.feed_clap(silence)]) is True
    assert spec_calls[0] >= 2

    # 3. Bounded internet cache
    internet.clear_cache()
    try:
        for i in range(internet._CACHE_MAX + 40):
            internet._cache_set(f"k:{i}", i, ttl_s=60.0 + i)
        assert len(internet._cache) <= internet._CACHE_MAX
    finally:
        internet.clear_cache()

    # 4. TodoStore WAL mode and connection hygiene
    st = TodoStore(tmp_path / "wal.db")
    with st._connect() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"

    # 5. Levels band slice cache and reset helpers
    s1 = levels._band_slices(481)
    assert levels._band_slices(481) is s1
    levels.reset_output()
    levels.reset_input()
    snap = levels.snapshot()
    assert snap["out"] == 0.0 and snap["in"] == 0.0
    assert all(b == 0.0 for b in snap["bands"])


def _build_minimal_pdf(text: str) -> bytes:
    """Saf Python ile tek sayfalı geçerli minimal bir PDF üretir."""
    esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({esc}) Tj ET\n".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"endstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(out)


def test_documents_docx_txt_pdf_and_quiz(tmp_path, monkeypatch):
    import zipfile

    from vince.tools import documents, registry

    monkeypatch.setattr(documents, "_LAST_DOC_PATH", None)
    monkeypatch.setattr(documents, "_ACTIVE_QUIZ", None)
    documents._DOC_CACHE.clear()

    # 1. TXT belgesi
    txt_path = tmp_path / "fizik_ders_notu.txt"
    txt_path.write_text("# Termodinamik\nBirinci yasa enerjinin korunumu ilkesidir.\n", encoding="utf-8")
    resolved, _ = documents.resolve_document_path("fizik_ders_notu", extra_dirs=[tmp_path])
    assert resolved == txt_path.resolve()

    out_txt = documents.read_document(str(txt_path), mode="summary")
    assert "Termodinamik" in out_txt
    assert "korunumu" in out_txt

    # 2. DOCX belgesi (stdlib zipfile + XML)
    docx_path = tmp_path / "ozet_notlar.docx"
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>Hücre Biyolojisi</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Mitokondri ATP üretiminden sorumludur.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("word/document.xml", doc_xml)

    search_docx = documents.read_document(str(docx_path), mode="search", query="mitokondri")
    assert "ATP" in search_docx

    # 3. PDF belgesi (pypdf)
    pdf_path = tmp_path / "lineer_cebir.pdf"
    pdf_path.write_bytes(_build_minimal_pdf("Ozdeger ve Ozvektor Temelleri"))
    out_pdf = documents.read_document(str(pdf_path), mode="read", page_start=1, page_end=1)
    assert "Ozdeger" in out_pdf

    # 4. Etkileşimli Quiz akışı
    q_start = documents.study_quiz(action="start", path_or_name=str(docx_path), count=3, difficulty="orta")
    assert "1/3" in q_start
    assert "Mitokondri" in q_start
    assert "1/3" in documents.study_quiz(action="status") or "0/3" in documents.study_quiz(action="status")
    r1 = documents.study_quiz(action="record", correct=True)
    assert "2/3" in r1 and "1/1" in r1
    r2 = documents.study_quiz(action="record", correct=False)
    assert "3/3" in r2 and "1/2" in r2
    r3 = documents.study_quiz(action="record", correct=True)
    assert "2/3 doğru" in r3
    assert documents._ACTIVE_QUIZ is None

    # 5. Registry kontrolleri
    tool_names = {t["function"]["name"] for t in registry.TOOLS_DEFINITIONS}
    assert {"read_document", "study_quiz", "focus_status"}.issubset(tool_names)
    assert {"study_quiz", "focus_status"}.issubset(registry.MAIN_LOOP_TOOLS)


def test_wellness_focus_health_monitor():
    from vince.tools.wellness import FocusHealthMonitor, focus_status, monitor

    m = FocusHealthMonitor()
    m.reload_config(enabled=True, break_interval_min=50)
    m.idle_reset_sec = 180.0
    m.cooldown_sec = 1500.0
    m.ram_warn_pct = 88
    m.battery_warn_pct = 20

    # Aktif çalışma: mola eşiğine kadar uyarısız, geçince tek break uyarısı
    assert m.step(now=0.0, idle_sec=0.0, app_name="code.exe", ram_pct=45, battery_pct=80, on_ac=True) == []
    for t in range(60, 2941, 60):
        assert m.step(now=float(t), idle_sec=2.0, app_name="code.exe", ram_pct=45, battery_pct=80, on_ac=True) == []
    alerts = m.step(now=3000.0, idle_sec=1.0, app_name="code.exe", ram_pct=45, battery_pct=80, on_ac=True)
    assert [a.kind for a in alerts] == ["break"]

    # Cooldown içinde tekrar uyarmaz
    assert m.step(now=3060.0, idle_sec=1.0, ram_pct=45, battery_pct=80, on_ac=True) == []

    # Boşta kalınca odak sayacı sıfırlanır
    m.step(now=3120.0, idle_sec=200.0, ram_pct=45, battery_pct=80, on_ac=True)
    assert m.active_streak_sec == 0.0

    # Pil uyarısı ve RAM 2-ardışık-tik histerezisi
    a_ram1 = m.step(now=3180.0, idle_sec=0.0, ram_pct=92, battery_pct=15, on_ac=False)
    assert [a.kind for a in a_ram1] == ["battery"]
    a_ram2 = m.step(now=3240.0, idle_sec=0.0, ram_pct=92, battery_pct=15, on_ac=False)
    assert [a.kind for a in a_ram2] == ["ram"]

    # Genel focus_status sıfırlaması
    monitor.active_streak_sec = 600.0
    assert "sıfırlandı" in focus_status(reset=True)
    assert monitor.active_streak_sec == 0.0


def test_autostart_command_and_registry_helpers(tmp_path):
    import os
    from pathlib import Path
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import run_app
    from vince.ui.tray import build_autostart_command, get_windows_autostart, set_windows_autostart

    exe_cmd = build_autostart_command(
        minimized=True, frozen=True, executable=r"C:\Program Files\Vince\Vince.exe"
    )
    assert exe_cmd == '"C:\\Program Files\\Vince\\Vince.exe" --minimized'

    dev_cmd = build_autostart_command(
        minimized=False, frozen=False, executable=tmp_path / "python.exe", root_dir=tmp_path
    )
    assert "run_app.py" in dev_cmd
    assert "--minimized" not in dev_cmd

    assert run_app._parse_start_minimized(["--minimized"]) is True
    assert run_app._parse_start_minimized(["--mini"]) is True
    assert run_app._parse_start_minimized(["--other"]) is False

    if os.name == "nt":
        import winreg

        test_reg = r"Software\VinceAssistantUnitTest"
        try:
            ok, cmd = set_windows_autostart(True, minimized=True, reg_path=test_reg, command=exe_cmd)
            assert ok and "--minimized" in cmd
            en, mini = get_windows_autostart(reg_path=test_reg)
            assert (en, mini) == (True, True)
            ok2, _ = set_windows_autostart(False, reg_path=test_reg)
            assert ok2
            assert get_windows_autostart(reg_path=test_reg) == (False, False)
        finally:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_reg)
            except OSError:
                pass


def test_ui_new_controls_and_config_defaults():
    from pathlib import Path

    from vince.config import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["ui"]["autostart"] is False
    assert DEFAULT_CONFIG["ui"]["start_minimized"] is False
    assert DEFAULT_CONFIG["wellness"]["enabled"] is True
    assert DEFAULT_CONFIG["wellness"]["break_interval_min"] == 50

    root = Path(__file__).resolve().parent.parent
    html = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in (
        'class="mini-dock"',
        'id="mini-btn-wake"',
        'id="mini-btn-mic"',
        'id="mini-btn-work"',
        'id="opt_work_voice"',
        'id="opt_snap_apps"',
        'id="opt_autostart"',
        'id="opt_start_minimized"',
        'id="opt_wellness"',
        'id="opt_break_min"',
        'id="focus-badge"',
    ):
        assert token in html, f"Eksik UI öğesi: {token}"

    ps1 = (root / "build_exe.ps1").read_text(encoding="utf-8")
    for mod in ("vince.tools.documents", "vince.tools.wellness", "pypdf"):
        assert f'--hidden-import "{mod}"' in ps1


def test_live_realtime_input_no_deprecated_media_chunks():
    from pathlib import Path
    import re

    from google.genai import _live_converters as lc
    from google.genai import types

    root = Path(__file__).resolve().parent.parent
    engine_src = (root / "vince" / "live_engine.py").read_text(encoding="utf-8")

    # Eski deprecated `media=` parametresi hiçbir send_realtime_input çağrısında kullanılmamalı
    assert re.search(r"send_realtime_input\([^)]*\bmedia\s*=", engine_src) is None
    assert "video=types.Blob(data=jpg_bytes" in engine_src
    assert "video=types_mod.Blob(data=jpg" in engine_src
    assert "audio=types.Blob(data=data" in engine_src

    # google-genai mldev dönüştürücüsü video= ile `video` üretmeli, `mediaChunks` üretmemeli
    params = types.LiveSendRealtimeInputParameters(
        video=types.Blob(data=b"\xff\xd8\xff", mime_type="image/jpeg")
    )
    payload = lc._LiveSendRealtimeInputParameters_to_mldev(from_object=params)
    assert "video" in payload
    assert "mediaChunks" not in payload


def test_stt_evren_timeout_cooldown_and_cancel(monkeypatch):
    import threading
    import httpx

    from vince.audio.stt import STT, EvrenSTT, GeminiFlashSTT

    EvrenSTT.reset_cooldown()
    probe = EvrenSTT()
    try:
        client = probe._get_http()
        assert float(client.timeout.read) <= 4.0
    finally:
        probe.close()

    evren_calls = 0
    gemini_calls = 0

    def fake_evren(self, pcm_bytes: bytes) -> str:
        nonlocal evren_calls
        evren_calls += 1
        raise httpx.ReadTimeout("timed out")

    def fake_gemini(self, pcm_bytes: bytes) -> str:
        nonlocal gemini_calls
        gemini_calls += 1
        return "Uyan."

    monkeypatch.setattr(EvrenSTT, "has_key", staticmethod(lambda: True))
    monkeypatch.setattr(EvrenSTT, "transcribe", fake_evren)
    monkeypatch.setattr(GeminiFlashSTT, "transcribe", fake_gemini)

    pcm = b"\x01\x00" * 1600
    try:
        assert STT().transcribe(pcm) == "Uyan."
        assert evren_calls == 1
        assert gemini_calls == 1
        assert EvrenSTT.is_available() is False

        # İkinci yeni STT() örneği Evren cooldown'unu paylaşmalı ve 3.5 sn bile beklememeli
        assert STT().transcribe(pcm) == "Uyan."
        assert evren_calls == 1
        assert gemini_calls == 2

        cancel_ev = threading.Event()
        cancel_ev.set()
        assert STT().transcribe(pcm, cancel_event=cancel_ev) == ""
        assert gemini_calls == 2
    finally:
        EvrenSTT.reset_cooldown()


@pytest.mark.asyncio
async def test_wait_for_wake_nonblocking_stt_and_clap():
    import asyncio
    import time
    import numpy as np

    from vince.audio.vad import SileroVAD
    from vince.audio.wakeword import WakeWordDetector
    from vince.live_engine import _wait_for_wake

    vad = SileroVAD()
    vad.sample_rate = 16000
    vad.chunk_ms = 32
    vad.min_rms = 0.01
    vad.min_speech_ms = 64
    vad.max_silence_ms = 128
    vad.pre_buffer_ms = 64
    vad.max_utterance_s = 2.0

    loud = np.full(512, 8000, dtype=np.int16)
    silence = np.zeros(512, dtype=np.int16)

    class FakeCapture:
        def __init__(self) -> None:
            self.cleared = 0

        def clear_queue(self) -> int:
            self.cleared += 1
            return 0

        async def stream_chunks(self):
            for c in [*([loud] * 8), *([silence] * 6), *([loud] * 8), *([silence] * 6)]:
                yield c
                await asyncio.sleep(0.002)
            while True:
                await asyncio.sleep(0.05)
                yield silence

    seen_cancels = []

    class FakeSTT:
        def __init__(self) -> None:
            self.n = 0

        def transcribe(self, pcm_bytes: bytes, cancel_event=None) -> str:
            self.n += 1
            if cancel_event is not None:
                seen_cancels.append(cancel_event)
            if self.n == 1:
                if cancel_event is not None:
                    cancel_event.wait(1.5)
                else:
                    time.sleep(1.5)
                return "bir"
            return "Uyan"

    cap = FakeCapture()
    stt = FakeSTT()
    det = WakeWordDetector(["vince", "Uyan"])

    t0 = time.perf_counter()
    cmd, mode = await asyncio.wait_for(_wait_for_wake(cap, vad, stt, det), timeout=1.0)
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.8
    assert cmd == ""
    assert mode == "normal"
    assert cap.cleared == 1
    assert seen_cancels and seen_cancels[0].is_set()


def test_gemini_stt_deadline_and_429_rotation():
    import inspect
    import re
    from types import SimpleNamespace

    from vince.audio.stt import GeminiFlashSTT

    GeminiFlashSTT.reset_cooldowns()
    src = inspect.getsource(GeminiFlashSTT._get_client)
    m = re.search(r'"timeout"\s*:\s*(\d+)', src)
    assert m is not None and int(m.group(1)) >= 10000

    g = GeminiFlashSTT()
    calls: list[tuple[str, bool]] = []

    class FakeModels:
        def generate_content(self, model: str, contents, config=None):
            has_thinking = getattr(config, "thinking_config", None) is not None
            calls.append((model, has_thinking))
            if model == GeminiFlashSTT.MODELS[0]:
                raise RuntimeError("400 INVALID_ARGUMENT: generic bad request")
            if model == GeminiFlashSTT.MODELS[1]:
                if has_thinking:
                    raise RuntimeError("400 thinking_config unsupported")
                raise RuntimeError("429 RESOURCE_EXHAUSTED quota")
            return SimpleNamespace(text="Uyan.")

    g._client = SimpleNamespace(models=FakeModels())
    pcm = b"\x01\x00" * 1600
    try:
        assert g.transcribe(pcm) == "Uyan."
        # Model 0: generic 400 -> tek deneme; Model 1: thinking -> 1 retry -> 429 cooldown; Model 2: başarılı
        assert calls == [
            (GeminiFlashSTT.MODELS[0], True),
            (GeminiFlashSTT.MODELS[1], True),
            (GeminiFlashSTT.MODELS[1], False),
            (GeminiFlashSTT.MODELS[2], True),
        ]
        assert GeminiFlashSTT.MODELS[1] in g._no_thinking_models

        # İkinci çağrıda preferred=Model 2 doğrudan seçilir; Model 2 429 verirse cooldown'daki Model 1 atlanıp Model 3'e geçer
        calls.clear()

        class FakeModels2:
            def generate_content(self, model: str, contents, config=None):
                has_thinking = getattr(config, "thinking_config", None) is not None
                calls.append((model, has_thinking))
                if model == GeminiFlashSTT.MODELS[2]:
                    raise RuntimeError("429 RESOURCE_EXHAUSTED")
                return SimpleNamespace(text="Vince")

        g._client = SimpleNamespace(models=FakeModels2())
        assert g.transcribe(pcm) == "Vince"
        assert calls == [
            (GeminiFlashSTT.MODELS[2], True),
            (GeminiFlashSTT.MODELS[0], True),
        ]
    finally:
        GeminiFlashSTT.reset_cooldowns()


def test_focus_status_disable_enable_and_pause(tmp_path, monkeypatch):
    from vince.tools import wellness
    from vince.tools.registry import execute_tool

    prev_enabled = wellness.monitor.enabled
    prev_paused = wellness.monitor.paused
    prev_streak = wellness.monitor.active_streak_sec
    fake_cfg = tmp_path / "config.yaml"
    fake_cfg.write_text("wellness:\n  enabled: true\n", encoding="utf-8")
    monkeypatch.setattr(wellness, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(wellness, "load_config", lambda reload=False: {"wellness": {"enabled": True}})

    try:
        wellness.monitor.set_enabled(True, persist=False)
        res_dis = wellness.focus_status(action="disable", persist=False)
        assert "kapatıldı" in res_dis.lower()
        assert wellness.monitor.enabled is False
        assert wellness.monitor.status_dict()["label"] == "ODAK KAPALI"

        res_en = wellness.focus_status(action="enable", persist=False)
        assert "açıldı" in res_en.lower()
        assert wellness.monitor.enabled is True
        assert wellness.monitor.status_dict()["enabled"] is True

        res_pause = wellness.focus_status(action="pause", persist=False)
        assert "duraklatıldı" in res_pause.lower()
        assert wellness.monitor.paused is True
        assert wellness.monitor.status_dict()["label"] == "ODAK KAPALI"

        res_tool = execute_tool("focus_status", {"action": "disable"})
        assert "kapatıldı" in res_tool.lower()
        assert wellness.monitor.enabled is False
        assert "enabled: false" in fake_cfg.read_text(encoding="utf-8").lower()
    finally:
        wellness.monitor.enabled = prev_enabled
        wellness.monitor.paused = prev_paused
        wellness.monitor.active_streak_sec = prev_streak


def test_web_search_multi_backend_fallback(monkeypatch):
    import ddgs
    from vince.tools.internet import clear_cache, web_search

    calls: list[tuple[str, str]] = []

    class FakeDDGS:
        def __init__(self, timeout=8):
            self.timeout = timeout

        def text(self, query, region="wt-wt", max_results=5, backend="auto"):
            calls.append((backend, region))
            if backend == "yahoo":
                raise RuntimeError("No results found.")
            if backend == "startpage":
                return [{"title": "Startpage Sonuç", "href": "https://example.com", "body": "Çalışan arama sonucu."}]
            return []

    monkeypatch.setattr(ddgs, "DDGS", FakeDDGS)
    clear_cache()
    try:
        res1 = web_search("test yedekli arama")
        assert "Startpage Sonuç" in res1
        assert calls == [("yahoo", "tr-tr"), ("startpage", "tr-tr")]

        # Önbellekten dönmeli (ek DDGS çağrısı yapmamalı)
        res2 = web_search("test yedekli arama")
        assert res2 == res1
        assert len(calls) == 2
    finally:
        clear_cache()


def test_media_control_core_audio_actions(monkeypatch):
    from vince.tools import pc
    from vince.tools.registry import execute_tool

    state = {"pct": 30, "muted": True}

    def fake_get():
        return state["pct"], state["muted"]

    def fake_set(percent: int, unmute: bool = True):
        state["pct"] = max(0, min(100, int(percent)))
        if unmute and state["pct"] > 0:
            state["muted"] = False
        return state["pct"], state["muted"]

    def fake_mute(muted: bool):
        state["muted"] = bool(muted)
        return state["pct"], state["muted"]

    monkeypatch.setattr(pc, "_is_windows", lambda: True)
    monkeypatch.setattr(pc, "_get_system_volume_state", fake_get)
    monkeypatch.setattr(pc, "_set_system_volume", fake_set)
    monkeypatch.setattr(pc, "_set_system_mute", fake_mute)

    assert "%30" in pc.media_control("get_volume")
    res_up = pc.media_control("volume_up", steps=5)
    assert "%30 -> %40" in res_up and state == {"pct": 40, "muted": False}

    res_full = pc.media_control("set_volume", level=100)
    assert "%100" in res_full and state == {"pct": 100, "muted": False}

    res_down = pc.media_control("volume_down", steps=10)
    assert "%100 -> %80" in res_down and state["pct"] == 80

    assert "sessiz" in pc.media_control("mute").lower() and state["muted"] is True
    state["pct"] = 0
    res_unmute = pc.media_control("unmute")
    assert "%25" in res_unmute and state == {"pct": 25, "muted": False}

    res_tool = execute_tool("media_control", {"action": "set_volume", "level": 75})
    assert "%75" in res_tool and state["pct"] == 75


def test_sleep_phrase_no_false_positives():
    from vince.audio.wakeword import is_sleep_phrase

    phrases = ["uyku modu", "uyu", "uyuyabilirsin", "görüşürüz", "şimdilik bu kadar"]
    for false_pos in (
        "Duyuyor musun Vince?",
        "Bana uyu demeden uyuma",
        "Suyu kapat",
        "Buyurun efendim",
        "Uyku moduna geçme lütfen",
    ):
        assert is_sleep_phrase(false_pos, phrases) is False, f"Yanlış uyku tetiği: {false_pos}"

    for true_pos in (
        "Tamam uyku modu",
        "Uyku moduna geç",
        "Tamam, uyu.",
        "Uyuyabilirsin",
        "Hadi görüşürüz",
    ):
        assert is_sleep_phrase(true_pos, phrases) is True, f"Uyku tetiği kaçtı: {true_pos}"


@pytest.mark.asyncio
async def test_sequential_gui_tools_preserve_order():
    import threading
    import time
    from types import SimpleNamespace

    from vince.live_engine import execute_tool_calls

    barrier = threading.Barrier(2, timeout=2.0)
    seq_lock = threading.Lock()
    active_seq = [0]
    max_seq = [0]
    seq_order: list[str] = []

    def fake_exec(name: str, args: dict) -> str:
        if name in ("get_weather", "get_finance"):
            barrier.wait()
            return f"ok:{name}"
        with seq_lock:
            active_seq[0] += 1
            max_seq[0] = max(max_seq[0], active_seq[0])
        time.sleep(0.03)
        tag = f"{name}:{args.get('target') or args.get('text', '')}"
        with seq_lock:
            seq_order.append(tag)
            active_seq[0] -= 1
        return tag

    calls = [
        SimpleNamespace(name="open_app", args={"target": "notepad"}, id="1"),
        SimpleNamespace(name="get_weather", args={"city": "Istanbul"}, id="2"),
        SimpleNamespace(name="type_text", args={"text": "A"}, id="3"),
        SimpleNamespace(name="get_finance", args={"asset": "USD"}, id="4"),
        SimpleNamespace(name="type_text", args={"text": "B"}, id="5"),
        SimpleNamespace(name="type_text", args={"text": "C"}, id="6"),
    ]
    out = await execute_tool_calls(calls, asyncio.get_running_loop(), executor_fn=fake_exec)
    assert max_seq[0] == 1
    assert seq_order == ["open_app:notepad", "type_text:A", "type_text:B", "type_text:C"]
    assert [res for _fc, res in out] == [
        "open_app:notepad",
        "ok:get_weather",
        "type_text:A",
        "ok:get_finance",
        "type_text:B",
        "type_text:C",
    ]


def test_open_app_normalizes_dot_com_hallucination(monkeypatch):
    import os
    import webbrowser
    from vince.tools import pc

    started: list[str] = []
    opened_urls: list[str] = []

    monkeypatch.setattr(pc, "_is_windows", lambda: True)
    monkeypatch.setattr(os, "startfile", lambda target: started.append(str(target)), raising=False)
    monkeypatch.setattr(webbrowser, "open", lambda url: opened_urls.append(str(url)) or True)

    res_local = pc.open_app_or_url("notepad.com")
    assert "Açıldı:" in res_local
    assert started == ["notepad"]
    assert opened_urls == []

    res_web = pc.open_app_or_url("google.com")
    assert "Tarayıcıda açıldı:" in res_web
    assert opened_urls == ["https://google.com"]


def test_no_legacy_names_in_tree():
    import os
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    legacy_a = "mor" + "uk"
    legacy_b = "jar" + "vis"
    legacy_b_dots = "j.a.r." + "v.i.s"
    skip_dirs = {".venv", "build", "dist", "__pycache__", ".pytest_cache"}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for name in [*dirnames, *filenames]:
            low = name.lower()
            assert legacy_a not in low and legacy_b not in low, f"Eski ad dosya/klasörde kaldı: {dirpath}\\{name}"

    check_files = [
        *sorted((root / "vince").rglob("*.py")),
        root / "vince" / "ui" / "index.html",
        root / "config.yaml",
        root / "run_app.py",
        root / "generate_icon.py",
        root / "pyproject.toml",
        root / "README.md",
        root / "VINCE_AI_HANDOFF.md",
    ]
    for path in check_files:
        txt = path.read_text(encoding="utf-8").lower()
        assert legacy_b not in txt and legacy_b_dots not in txt, f"Çalışma modu eski adı geçiyor: {path}"
        assert legacy_a not in txt or path.name == "config.py", f"Eski paket adı geçiyor: {path}"
