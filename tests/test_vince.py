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
        root / "docs" / "KULLANIM_KILAVUZU.md",
        root / "docs" / "DEVIR_TESLIM_VE_MIMARI.md",
        root / "firmware" / "README.md",
    ]
    for path in check_files:
        txt = path.read_text(encoding="utf-8").lower()
        assert legacy_b not in txt and legacy_b_dots not in txt, f"Çalışma modu eski adı geçiyor: {path}"
        assert legacy_a not in txt or path.name == "config.py", f"Eski paket adı geçiyor: {path}"


def test_email_reader_readonly_imap_search_and_attachments(tmp_path, monkeypatch):
    from email.message import EmailMessage
    import imaplib

    from vince.tools import documents, email_reader, registry

    # İki gerçekçi RFC822 test e-postası oluştur (1: HTML + PDF ekli, 2: okunmamış düz metin)
    msg1 = EmailMessage()
    msg1["From"] = "Mehmet Kaya <mehmet@example.com>"
    msg1["To"] = "efe@gmail.com"
    msg1["Subject"] = "Proje Değerlendirme Raporu"
    msg1["Date"] = "Sat, 28 Nov 2026 10:15:00 +0300"
    msg1.add_alternative(
        "<html><head><style>body{color:red}</style><script>alert(1)</script></head>"
        "<body><p>Merhaba Efe,</p><p>Rapor ekte yer alıyor.</p>"
        "<p>https://example.com/very/long/tracking/link/that/should/be/shortened/1234567890</p></body></html>",
        subtype="html",
    )
    msg1.add_attachment(
        _build_minimal_pdf("Gmail Ek PDF Icerigi"),
        maintype="application",
        subtype="pdf",
        filename="proje_ozeti.pdf",
    )

    msg2 = EmailMessage()
    msg2["From"] = "Ayşe Yılmaz <ayse@example.com>"
    msg2["To"] = "efe@gmail.com"
    msg2["Subject"] = "Yarınki Toplantı"
    msg2["Date"] = "Sun, 29 Nov 2026 14:30:00 +0300"
    msg2.set_content("Selam Efe, yarın saat 11:00'de görüşelim.")

    raw_store = {"101": msg1.as_bytes(), "102": msg2.as_bytes()}
    unseen_uids = ["102"]
    observed: dict[str, object] = {"readonly": [], "login": None, "fetch_queries": []}

    class FakeIMAP4SSL:
        def __init__(self, host, port, ssl_context=None, timeout=None):
            observed["host"] = host
            observed["port"] = port

        def login(self, user, password):
            observed["login"] = (user, password)
            return ("OK", [b"Logged in"])

        def select(self, mailbox="INBOX", readonly=False):
            observed["readonly"].append((mailbox, readonly))
            return ("OK", [b"2"])

        def uid(self, cmd, *args):
            cmd_u = cmd.upper()
            if cmd_u == "SEARCH":
                crit = " ".join(str(a) for a in args if a is not None).upper()
                if "UNSEEN" in crit:
                    return ("OK", [" ".join(unseen_uids).encode("ascii")])
                return ("OK", [b"101 102"])
            if cmd_u == "FETCH":
                uid_str = str(args[0])
                q = str(args[1])
                observed["fetch_queries"].append(q)
                raw = raw_store.get(uid_str)
                if raw is None:
                    return ("NO", [])
                return ("OK", [(b"1 (RFC822 {10})", raw)])
            return ("NO", [])

        def close(self):
            return ("OK", [])

        def logout(self):
            return ("BYE", [])

    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP4SSL)
    monkeypatch.setattr(email_reader, "DATA_DIR", tmp_path)
    monkeypatch.setattr(documents, "_LAST_DOC_PATH", None)
    documents._DOC_CACHE.clear()

    # 1. Eksik kimlik bilgisi Türkçe yönlendirme döndürmeli
    monkeypatch.delenv("EMAIL_ADDRESS", raising=False)
    monkeypatch.delenv("EMAIL_APP_PASSWORD", raising=False)
    missing = email_reader.read_email(action="unread")
    assert "uygulama şifresini" in missing.lower()

    # 2. Boşluklu Google App Password temizlenmeli ve salt-okunur açılmalı
    monkeypatch.setenv("EMAIL_ADDRESS", "efe@gmail.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    tc = email_reader.test_connection()
    assert tc["ok"] is True
    assert tc["unread"] == 1 and tc["total"] == 2
    assert observed["host"] == "imap.gmail.com"
    assert observed["port"] == 993
    assert observed["login"] == ("efe@gmail.com", "abcdefghijklmnop")

    # 3. Okunmamışlar listesi
    res_unread = registry.execute_tool("read_email", {"action": "unread", "limit": 5})
    assert "1 okunmamış" in res_unread
    assert "Ayşe Yılmaz" in res_unread
    assert "Yarınki Toplantı" in res_unread

    # 4. Son mailler + #2 numarasıyla HTML/PDF ekli maili okuma
    res_list = email_reader.read_email(action="list", limit=5)
    assert "Mehmet Kaya" in res_list and "Ayşe Yılmaz" in res_list

    res_read = email_reader.read_email(action="read", email_id="2")
    assert "Proje Değerlendirme Raporu" in res_read
    assert "Rapor ekte yer alıyor." in res_read
    assert "alert(1)" not in res_read
    assert "color:red" not in res_read
    assert "[bağlantı]" in res_read
    assert "proje_ozeti.pdf" in res_read

    # 5. Son okunan mailin PDF ekini email_id vermeden doğrudan özetleme (_LAST_READ_UID)
    res_att_last = email_reader.read_email(action="attachment")
    assert "proje_ozeti.pdf" in res_att_last
    assert "Gmail Ek PDF Icerigi" in res_att_last

    # 6. Türkçe Unicode arama ve aramadan dönen #1 mailin ekini açma
    res_search = email_reader.read_email(action="search", query="değerlendirme")
    assert "Proje Değerlendirme Raporu" in res_search

    res_att = email_reader.read_email(action="attachment", email_id="1")
    assert "proje_ozeti.pdf" in res_att
    assert "Gmail Ek PDF Icerigi" in res_att

    # Tüm oturumlar kesinlikle readonly=True ve BODY.PEEK ile çalışmış olmalı
    assert observed["readonly"] and all(ro is True for _box, ro in observed["readonly"])
    assert observed["fetch_queries"] and all("BODY.PEEK" in q for q in observed["fetch_queries"])


def test_email_registry_ui_and_build_integration():
    from pathlib import Path

    from vince.config import DEFAULT_CONFIG
    from vince.tools import registry

    assert DEFAULT_CONFIG["email"]["imap_host"] == "imap.gmail.com"
    assert DEFAULT_CONFIG["email"]["imap_port"] == 993
    assert DEFAULT_CONFIG["email"]["mailbox"] == "INBOX"

    tool_names = {t["function"]["name"] for t in registry.TOOLS_DEFINITIONS}
    assert "read_email" in tool_names
    assert "read_email" not in registry.MAIN_LOOP_TOOLS
    assert registry.describe_critical_tool("read_email", {"action": "unread"}) is None

    root = Path(__file__).resolve().parent.parent
    html = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in (
        'id="email_address"',
        'id="email_app_password"',
        'id="btn-email-test"',
        'id="email-badge"',
        'id="email-test-res"',
    ):
        assert token in html, f"Eksik e-posta UI öğesi: {token}"

    ps1 = (root / "build_exe.ps1").read_text(encoding="utf-8")
    assert '--hidden-import "vince.tools.email_reader"' in ps1


def test_esp_cam_ui_drawer_and_bridge_helpers():
    from pathlib import Path

    from vince.config import DEFAULT_CONFIG
    from vince.ui.app import VinceBridge

    assert DEFAULT_CONFIG["camera"]["stream_url"] == "http://vince-cam.local:81/stream"

    s_url, c_url, st_url = VinceBridge._derive_cam_endpoints("192.168.112.108:81/stream")
    assert s_url == "http://192.168.112.108:81/stream"
    assert c_url == "http://192.168.112.108/capture"
    assert st_url == "http://192.168.112.108/status"

    root = Path(__file__).resolve().parent.parent
    html = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in (
        'id="btn-hdr-cam"',
        'id="pane-kamera"',
        'id="cam-stage"',
        'id="cam-stream-img"',
        'id="btn-cam-toggle"',
        'id="btn-aruco-toggle"',
        'id="opt-aruco-motors"',
        'id="btn-cam-snap"',
        'id="btn-cam-status"',
        'id="cam-url-input"',
        'id="cam-telemetry"',
    ):
        assert token in html, f"Eksik kamera UI öğesi: {token}"


def test_aruco_vision_end_to_end_and_registry():
    from pathlib import Path
    import cv2
    import numpy as np

    from vince.tools import registry, vision

    aruco_dict = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)

    def make_canvas(placements: list[tuple[int, int, int, int]]) -> np.ndarray:
        img = np.full((480, 640, 3), 240, dtype=np.uint8)
        for mid, cx, cy, sz in placements:
            m = cv2.aruco.generateImageMarker(aruco_dict, mid, sz)
            m_bgr = cv2.cvtColor(m, cv2.COLOR_GRAY2BGR)
            x0, y0 = cx - sz // 2, cy - sz // 2
            img[y0 : y0 + sz, x0 : x0 + sz] = m_bgr
        return img

    nav = vision.ArucoNavigator()

    # 1. Hedef solda -> SOLA_HIZALA + M,-pwm,+pwm,dur
    dec1, out1, ids1 = vision.process_bgr_frame(make_canvas([(1, 180, 240, 80)]), nav, draw=True, fps=7.1, now=1.0)
    assert ids1 == [1]
    assert dec1.state == "SOLA_HIZALA"
    assert dec1.left_pwm < 0 < dec1.right_pwm
    assert dec1.to_vince_command().startswith("M,")
    assert out1.shape == (480, 640, 3)

    # 2. Hedef 1 kare kaybolursa grace süresinde BEKLE + S
    dec2, _, ids2 = vision.process_bgr_frame(make_canvas([]), nav, draw=False, now=1.15)
    assert ids2 == []
    assert dec2.state == "BEKLE"
    assert dec2.to_vince_command() == "S"

    # 3. Hedef ortalı ve yakın -> HEDEF_TAMAM + S
    nav.reset()
    dec3, _, ids3 = vision.process_bgr_frame(make_canvas([(1, 320, 240, 160)]), nav, draw=False, now=2.0)
    assert ids3 == [1]
    assert dec3.state == "HEDEF_TAMAM"
    assert dec3.to_vince_command() == "S"

    # 4. Hedef + iki masa sınırı birlikte -> EN YAKIN sınır (ID 4, 110px) kazanır -> GERI_CEKIL
    nav.reset()
    dec4, _, ids4 = vision.process_bgr_frame(
        make_canvas([(1, 320, 240, 80), (2, 120, 240, 70), (4, 510, 240, 110)]),
        nav,
        draw=True,
        now=3.0,
    )
    assert set(ids4) == {1, 2, 4}
    assert dec4.state == "GERI_CEKIL"
    assert dec4.active_id == 4
    assert dec4.left_pwm < 0 and dec4.right_pwm < 0

    # 5. Registry + build_exe.ps1 kontrolleri
    tool_names = {t["function"]["name"] for t in registry.TOOLS_DEFINITIONS}
    assert "robot_vision" in tool_names
    assert "robot_vision" in registry.MAIN_LOOP_TOOLS
    assert "kapalı" in registry.execute_tool("robot_vision", {"action": "status"}).lower()

    root = Path(__file__).resolve().parent.parent
    ps1 = (root / "build_exe.ps1").read_text(encoding="utf-8")
    assert '--hidden-import "vince.tools.vision"' in ps1
    assert '--hidden-import "cv2"' in ps1


def test_speaker_wasapi_preference_and_resampling(monkeypatch):
    import os
    import numpy as np
    import sounddevice as sd

    from vince.audio import capture, speaker

    # 1. Saf NumPy 24 kHz -> 48 kHz yeniden örnekleme doğrulaması
    t = np.arange(480, dtype=np.float32) / 24000.0
    pcm_24k = (np.sin(2.0 * np.pi * 440.0 * t) * 16000.0).astype(np.int16).tobytes()
    pcm_48k, last_s = speaker._resample_pcm16(pcm_24k, 24000, 48000, None)
    assert len(pcm_48k) == len(pcm_24k) * 2
    assert last_s is not None

    # 2. Windows'ta çıkış cihazı çözümlemesi MME yerine WASAPI'yi seçmeli
    fake_apis = [
        {"name": "MME"},
        {"name": "Windows DirectSound"},
        {"name": "Windows WASAPI"},
    ]
    fake_devs = [
        {"name": "Hoparlör (Realtek(R) Audio)", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 44100.0},
        {"name": "Kulaklık (EarPods)", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 44100.0},
        {"name": "Hoparlör (Realtek(R) Audio)", "hostapi": 2, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "Kulaklık (EarPods)", "hostapi": 2, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
    ]
    monkeypatch.setattr(sd, "query_hostapis", lambda: fake_apis)
    monkeypatch.setattr(sd, "query_devices", lambda idx=None, kind=None: fake_devs[idx] if isinstance(idx, int) else fake_devs)

    if os.name == "nt":
        assert capture.resolve_audio_device("Hoparlör (Realtek(R) Audio)", "output") == 2

    # 3. 24 kHz reddedildiğinde Speaker otomatik olarak WASAPI 48 kHz ile açılmalı
    opened: list[tuple[int | None, int, int]] = []

    class FakeStream:
        def __init__(self, samplerate, channels, dtype, device, blocksize, callback):
            if samplerate == 24000:
                raise RuntimeError("Invalid sample rate [-9997]")
            opened.append((device, samplerate, channels))
            self.callback = callback

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(sd, "RawOutputStream", FakeStream)
    sp = speaker.Speaker(device="Hoparlör (Realtek(R) Audio)", sample_rate=24000)
    try:
        assert sp._stream_rate == 48000
        assert opened == [(2 if os.name == "nt" else 0, 48000, 1)]
        sp.play(pcm_24k)
        assert sp.is_speaking() is True
    finally:
        sp.close()


def test_get_weather_includes_today_and_tomorrow(monkeypatch):
    from vince.tools import internet

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class FakeClient:
        def get(self, url, params=None, timeout=8.0):
            if "geocoding-api" in url:
                return FakeResp({"results": [{"name": "İzmit", "latitude": 40.76, "longitude": 29.92}]})
            assert "weather_code" in params["daily"]
            assert params["forecast_days"] == 2
            return FakeResp({
                "current": {
                    "temperature_2m": 12.4,
                    "apparent_temperature": 11.1,
                    "weather_code": 2,
                    "wind_speed_10m": 9.0,
                },
                "daily": {
                    "weather_code": [2, 61],
                    "temperature_2m_max": [15.0, 13.0],
                    "temperature_2m_min": [7.0, 6.0],
                },
            })

    internet.clear_cache()
    monkeypatch.setattr(internet, "_get_http_client", lambda: FakeClient())
    try:
        out = internet.get_weather("İzmit")
        assert "İzmit şu an 12.4 derece" in out
        assert "Bugün en düşük 7, en yüksek 15 derece." in out
        assert "Yarın hafif yağmurlu, en düşük 6, en yüksek 13 derece." in out
    finally:
        internet.clear_cache()


@pytest.mark.asyncio
async def test_live_engine_go_away_seamless_reconnect(monkeypatch):
    from types import SimpleNamespace
    import numpy as np

    from vince import live_engine

    connect_calls: list[dict] = []
    sent_prompts: list[str] = []
    played_cues: list[str] = []
    events: list[tuple[str, str]] = []
    stop_ev = asyncio.Event()

    class FakeCapture:
        def __init__(self):
            self.muted = False

        def start(self):
            pass

        def stop(self):
            pass

        async def stream_chunks(self):
            while True:
                await asyncio.sleep(0.05)
                yield np.zeros(512, dtype=np.int16)

    class FakeSpeaker:
        def __init__(self, device=None):
            pass

        def is_speaking(self, tail_s=0.0):
            return False

        def play(self, data):
            pass

        def play_cue(self, name):
            played_cues.append(name)

        def interrupt(self):
            pass

        def close(self):
            pass

    class FakeSession:
        def __init__(self, idx: int):
            self.idx = idx

        async def send_client_content(self, turns=None, turn_complete=True):
            if turns and getattr(turns, "parts", None):
                sent_prompts.append(str(turns.parts[0].text))

        async def send_realtime_input(self, **kwargs):
            pass

        async def send_tool_response(self, function_responses=None):
            pass

        async def receive(self):
            if self.idx == 0:
                yield SimpleNamespace(
                    session_resumption_update=SimpleNamespace(resumable=True, new_handle="hdl-123"),
                    go_away=None,
                    server_content=None,
                    tool_call=None,
                )
                yield SimpleNamespace(
                    session_resumption_update=None,
                    go_away=SimpleNamespace(time_left="30s"),
                    server_content=None,
                    tool_call=None,
                )
            else:
                stop_ev.set()
                await asyncio.sleep(0.5)

    class FakeConnectCtx:
        def __init__(self, idx: int):
            self._s = FakeSession(idx)

        async def __aenter__(self):
            return self._s

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeLive:
        def connect(self, model=None, config=None):
            idx = len(connect_calls)
            sr = getattr(config, "session_resumption", None)
            connect_calls.append({"model": model, "handle": getattr(sr, "handle", None)})
            return FakeConnectCtx(idx)

    fake_client = SimpleNamespace(aio=SimpleNamespace(live=FakeLive()))

    def fake_cfg(*keys, default=None):
        if keys == ("sleep_mode", "enabled"):
            return False
        if keys == ("camera", "enabled"):
            return False
        if keys == ("gestures", "enabled"):
            return False
        return default

    monkeypatch.setattr(live_engine, "cfg", fake_cfg)
    monkeypatch.setattr(live_engine, "load_config", lambda reload=False: {})
    monkeypatch.setattr(live_engine, "make_client", lambda: fake_client)
    monkeypatch.setattr(live_engine, "pick_model", lambda: "gemini-3.1-flash-live-preview")
    monkeypatch.setattr(live_engine, "AudioCapture", FakeCapture)
    monkeypatch.setattr(live_engine, "Speaker", FakeSpeaker)
    monkeypatch.setattr("vince.audio.capture.refresh_audio_devices", lambda: None)

    await live_engine.run_live(
        force_no_sleep=True,
        on_event=lambda k, v: events.append((k, v)),
        stop_event=stop_ev,
    )

    assert len(connect_calls) == 2
    assert connect_calls[0]["handle"] is None
    assert connect_calls[1]["handle"] == "hdl-123"
    assert played_cues == ["wake"]
    assert len(sent_prompts) == 1
    assert not any(k == "error" for k, _ in events)


def test_see_screen_thinking_config_and_fallback(monkeypatch):
    from types import SimpleNamespace
    from PIL import Image, ImageGrab
    from vince.tools import desktop_agent

    calls: list[tuple[str, object]] = []

    class FakeModels:
        def generate_content(self, model, contents, config=None):
            calls.append((model, config))
            if model == "gemini-3-flash-preview" and config is not None and getattr(config, "thinking_config", None) is not None:
                raise RuntimeError("400 INVALID_ARGUMENT: thinking_config unsupported")
            return SimpleNamespace(text="Masaüstünde sunum slaytı açık.")

    fake_client = SimpleNamespace(models=FakeModels())
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ImageGrab, "grab", lambda all_screens=False: Image.new("RGB", (640, 360), "black"))
    monkeypatch.setattr(desktop_agent, "_get_vision_client", lambda key: fake_client)
    monkeypatch.setattr(desktop_agent, "_preferred_vision_model", None)
    desktop_agent._no_thinking_vision_models.clear()
    desktop_agent._vision_model_cooldown_until.clear()

    out = desktop_agent.see_screen("Ekranda ne var?")
    assert "sunum slaytı" in out
    assert len(calls) == 2
    assert calls[0][0] == "gemini-3-flash-preview"
    assert getattr(calls[0][1], "thinking_config", None) is not None
    assert getattr(calls[1][1], "thinking_config", None) is None
    assert "gemini-3-flash-preview" in desktop_agent._no_thinking_vision_models


def test_routines_fault_isolation(monkeypatch):
    from vince.tools import desktop_agent, internet, pc, routines
    from vince.tools.productivity import scheduler, store

    monkeypatch.setattr(pc, "spotify_control", lambda act: (_ for _ in ()).throw(RuntimeError("spotify offline")))
    monkeypatch.setattr(desktop_agent, "screen_brightness", lambda lvl: (_ for _ in ()).throw(RuntimeError("wmi error")))
    monkeypatch.setattr(pc, "get_system_info", lambda: "RAM %40")
    monkeypatch.setattr(store, "list_todos", lambda only_pending=True: [])

    sunum = routines.run_routine("sunum")
    assert "Sunum modu hazır" in sunum
    assert "RAM %40" in sunum
    assert "alınamadı" in sunum

    monkeypatch.setattr(internet, "get_weather", lambda city: (_ for _ in ()).throw(RuntimeError("timeout")))
    monkeypatch.setattr(internet, "get_finance", lambda asset: "1 USD = 35.00 TL")
    monkeypatch.setattr(scheduler, "list_reminders", lambda: "Bekleyen hatırlatıcı yok.")

    gunaydin = routines.run_routine("gunaydin")
    assert "Günaydın brifingi" in gunaydin
    assert "1 USD = 35.00 TL" in gunaydin


def test_ui_push_guards_disposed_window():
    from types import SimpleNamespace
    from vince.ui.app import VinceBridge

    bridge = VinceBridge()
    eval_calls: list[str] = []

    class FakeWin:
        def __init__(self, disposed: bool):
            self.native = SimpleNamespace(IsDisposed=disposed, Disposing=False)

        def evaluate_js(self, js: str):
            eval_calls.append(js)

    bridge._window = FakeWin(disposed=True)
    bridge._mini_window = FakeWin(disposed=True)
    bridge._mini_visible = True
    bridge._push("state", "AWAKE")
    assert eval_calls == []

    bridge._window = FakeWin(disposed=False)
    bridge._push("state", "AWAKE")
    assert len(eval_calls) == 1


def test_audio_capture_alternate_hostapi_fallback(monkeypatch):
    import sounddevice as sd
    from vince.audio import capture

    fake_apis = [{"name": "MME"}, {"name": "Windows DirectSound"}]
    fake_devs = [
        {"name": "Mikrofon Dizisi", "hostapi": 0, "max_input_channels": 2, "max_output_channels": 0},
        {"name": "Mikrofon Dizisi", "hostapi": 1, "max_input_channels": 2, "max_output_channels": 0},
    ]
    attempts: list[int | None] = []

    class FakeInputStream:
        def __init__(self, samplerate, blocksize, device, channels, dtype, callback):
            attempts.append(device)
            if device == 0:
                raise RuntimeError("MME error 2")

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(sd, "query_hostapis", lambda: fake_apis)
    monkeypatch.setattr(sd, "query_devices", lambda idx=None, kind=None: fake_devs[idx] if isinstance(idx, int) else fake_devs)
    monkeypatch.setattr(sd, "InputStream", FakeInputStream)
    monkeypatch.setattr(capture, "_get_default_hostapi", lambda: 0)

    cap = capture.AudioCapture()
    cap.device = "Mikrofon Dizisi"
    try:
        cap.start()
        assert attempts == [0, 1]
        assert cap._running is True
    finally:
        cap.stop()


def test_developer_options_section_in_settings_ui():
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'data-setup-tab="developer"' in html
    assert 'data-setup-pane="developer"' in html
    assert "04 GELİŞTİRİCİ SEÇENEKLERİ" in html
    assert "Efe Soner Hekim" in html
    assert "efesonerhkm@gmail.com" in html
    assert "https://github.com/ehekim/vince" in html


def test_camera_fps_resolution_and_photo_capture(tmp_path, monkeypatch):
    from pathlib import Path
    import httpx
    from vince.ui import app as ui_app

    calls: list[tuple[str, dict | None]] = []
    fake_jpeg = b"\xff\xd8\xff\xe0" + (b"\x00" * 512) + b"\xff\xd9"

    class FakeResp:
        def __init__(self, content=b"", payload=None):
            self.content = content
            self._payload = payload or {}

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    def fake_get(url, params=None, timeout=3.0):
        calls.append((url, params))
        if url.endswith("/config"):
            return FakeResp(payload={"ok": True, "fps": params["fps"], "res": params["res"]})
        if url.endswith("/capture"):
            return FakeResp(content=fake_jpeg)
        return FakeResp(payload={"ok": True, "fps_limit": 15, "res": "hd", "width": 1280, "height": 720, "camera_awake": False, "pid": "0x5640", "ip": "192.168.1.50"})

    fake_cfg_path = tmp_path / "config.yaml"
    fake_cfg_path.write_text("camera:\n  stream_url: http://vince-cam.local:81/stream\n", encoding="utf-8")
    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr(ui_app, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(ui_app, "load_config", lambda reload=False: {"camera": {"stream_url": "http://vince-cam.local:81/stream"}})
    monkeypatch.setattr(ui_app.VinceBridge, "_camera_photos_dir", staticmethod(lambda: tmp_path / "Vince_Kamera"))

    bridge = ui_app.VinceBridge()
    res_apply = bridge.apply_camera_settings(fps=15, resolution="hd", url="http://vince-cam.local:81/stream")
    assert res_apply["ok"] is True
    assert res_apply["applied_live"] is True
    assert res_apply["fps"] == 15
    assert res_apply["resolution"] == "hd"
    assert calls[-1] == ("http://vince-cam.local/config", {"fps": 15, "res": "hd"})

    res_photo = bridge.take_camera_photo(url="http://vince-cam.local:81/stream", resolution="hd")
    assert res_photo["ok"] is True
    assert res_photo["filename"].startswith("vince_foto_") and res_photo["filename"].endswith(".jpg")
    saved = Path(res_photo["path"])
    assert saved.is_file() and saved.read_bytes() == fake_jpeg
    assert res_photo["frame_b64"]

    html = (Path(__file__).resolve().parent.parent / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ('id="cam-res-select"', 'id="cam-fps-select"', 'id="btn-photo-mode"', 'id="btn-photo-shutter"', 'id="btn-cam-gallery"'):
        assert token in html, f"Eksik kamera kontrolü: {token}"


def test_camera_wifi_provisioning_serial_and_http(tmp_path, monkeypatch):
    from pathlib import Path
    import httpx
    from vince.ui import app as ui_app

    fake_cfg_path = tmp_path / "config.yaml"
    fake_cfg_path.write_text("camera:\n  stream_url: http://vince-cam.local:81/stream\n", encoding="utf-8")
    monkeypatch.setattr(ui_app, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(ui_app, "load_config", lambda reload=False: {"camera": {"stream_url": "http://vince-cam.local:81/stream"}})

    bridge = ui_app.VinceBridge()

    # 1. USB Seri Port başarı yolu
    monkeypatch.setattr(
        ui_app.VinceBridge,
        "_send_wifi_over_serial",
        staticmethod(lambda port, ssid, pw: {
            "ok": True, "found": True, "via": "usb", "port": port, "ip": "192.168.1.44", "ssid": ssid,
            "message": f"USB ({port}) ile '{ssid}' ağına bağlandı! IP: 192.168.1.44",
        }),
    )
    res_usb = bridge.configure_camera_wifi("Efe2.4GHz", "gizli123", port="COM3")
    assert res_usb["ok"] is True
    assert res_usb["via"] == "usb"
    assert res_usb["stream_url"] == "http://192.168.1.44:81/stream"

    # 2. Kablosuz HTTP fallback yolu
    http_calls: list[tuple[str, dict]] = []

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"ok": True, "ssid": "YeniAg"}

    monkeypatch.setattr(httpx, "get", lambda u, params=None, timeout=4.0: (http_calls.append((u, params)), FakeResp())[1])
    res_wifi = bridge.configure_camera_wifi("YeniAg", "sifre99", port="wifi")
    assert res_wifi["ok"] is True
    assert res_wifi["via"] == "wifi"
    assert http_calls and http_calls[0][0].endswith("/wifi")
    assert http_calls[0][1] == {"ssid": "YeniAg", "pass": "sifre99"}

    # 3. UI öğeleri kontrolü
    html = (Path(__file__).resolve().parent.parent / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ('id="cam-wifi-box"', 'id="opt_cam_wifi_ssid"', 'id="opt_cam_wifi_pass"', 'id="opt_cam_wifi_port"', 'id="btn-cam-wifi-connect"'):
        assert token in html, f"Eksik kamera Wi-Fi UI öğesi: {token}"


def test_face_vision_profiles_emotion_attitude_and_registry(tmp_path, monkeypatch):
    from pathlib import Path
    import numpy as np

    from vince.tools import face_vision, registry

    # 1. Profil deposu: kaydet, eşleştir, tavır güncelle, yabancı reddet, sil
    store = face_vision.FaceProfileStore(path=tmp_path / "faces.json")
    v_efe = np.zeros(128, dtype=np.float32)
    v_efe[0] = 1.0
    v_hoca = np.zeros(128, dtype=np.float32)
    v_hoca[1] = 1.0
    v_stranger = np.zeros(128, dtype=np.float32)
    v_stranger[2] = 1.0

    p_efe = store.upsert_profile("Efe", [v_efe], relation="Yaratıcı", attitude_preset="samimi")
    p_hoca = store.upsert_profile("Hoca", [v_hoca], relation="Jüri", attitude_preset="resmi")
    assert p_efe["samples"] == 1 and p_hoca["samples"] == 1

    # Diskten yeniden okuma doğrulaması
    store2 = face_vision.FaceProfileStore(path=tmp_path / "faces.json")
    m_efe, sim_efe = store2.match(v_efe, threshold=0.38)
    assert m_efe is not None and m_efe["name"] == "Efe" and sim_efe > 0.99
    m_hoca, sim_hoca = store2.match(v_hoca, threshold=0.38)
    assert m_hoca is not None and m_hoca["name"] == "Hoca" and sim_hoca > 0.99
    m_str, _ = store2.match(v_stranger, threshold=0.38)
    assert m_str is None

    upd = store2.update_attitude("Efe", attitude="Çok esprili ve rahat konuş.")
    assert upd is not None and "esprili" in upd["attitude"]

    # 2. Duygu JSON ayrıştırıcı & tavır yönergesi üretici
    em = face_vision._parse_emotion_json('```json\n{"emotion":"tired","confidence":0.9,"cue":"gözleri yorgun","tone_hint":"yumuşak konuş"}\n```')
    assert em["emotion"] == "yorgun" and em["label"] == "YORGUN" and em["cue"] == "gözleri yorgun"

    dir_efe = face_vision.build_attitude_directive(
        person_name="Efe", recognized=True, relation="Yaratıcı", attitude=upd["attitude"],
        emotion=em["emotion"], cue=em["cue"], tone_hint=em["tone_hint"], proactive_greet=True,
    )
    assert "Efe" in dir_efe and "YORGUN" in dir_efe and "esprili" in dir_efe and "selam ver" in dir_efe

    dir_stranger = face_vision.build_attitude_directive(person_name="YABANCI", recognized=False, emotion="sakin")
    assert "Misafir" in dir_stranger

    # 3. HUD çizimi hatasız çalışmalı
    canvas = np.zeros((240, 320, 3), dtype=np.uint8)
    hud = face_vision.draw_face_hud(
        canvas,
        [face_vision.DetectedFace(bbox=(80, 50, 90, 90), det_score=0.95, name="Efe", recognized=True, similarity=0.92)],
        emotion_label="YORGUN",
        fps=18.5,
    )
    assert hud.shape == canvas.shape

    # 4. Registry & UI & build_exe.ps1 kontrolleri
    monkeypatch.setattr(face_vision.face_controller, "store", store2)
    tool_names = {t["function"]["name"] for t in registry.TOOLS_DEFINITIONS}
    assert "face_vision" in tool_names
    assert "face_vision" in registry.MAIN_LOOP_TOOLS
    assert "Efe" in registry.execute_tool("face_vision", {"action": "list_people"})
    assert store2.delete_profile("Hoca") is True

    root = Path(__file__).resolve().parent.parent
    html = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ('id="btn-face-toggle"', 'id="cam-face-panel"', 'id="face-name-input"', 'id="face-preset-select"', 'id="btn-face-enroll"', 'id="btn-face-emotion"', 'id="opt-face-auto-tone"'):
        assert token in html, f"Eksik yüz tanıma UI öğesi: {token}"
    ps1 = (root / "build_exe.ps1").read_text(encoding="utf-8")
    assert '--hidden-import "vince.tools.face_vision"' in ps1


def test_usb_camera_protocol_bridge_and_build(monkeypatch, tmp_path):
    from pathlib import Path
    import struct

    from vince.tools import hardware, usb_cam
    from vince.ui import app as ui_app

    # 1. URL algılama ve port çözme
    assert usb_cam.is_usb_source("usb://auto") is True
    assert usb_cam.is_usb_source("usb://COM3") is True
    assert usb_cam.is_usb_source("COM3") is True
    assert usb_cam.is_usb_source("usb") is True
    assert usb_cam.is_usb_source("http://vince-cam.local:81/stream") is False
    assert usb_cam.is_usb_source("0") is False

    monkeypatch.setattr(
        hardware,
        "list_serial_ports",
        lambda: [
            {"device": "COM1", "description": "Communications Port"},
            {"device": "COM3", "description": "USB-SERIAL CH340 (COM3)"},
        ],
    )
    assert usb_cam.resolve_usb_port("usb://auto") == "COM3"
    assert usb_cam.resolve_usb_port("usb://com7") == "COM7"
    assert usb_cam.resolve_usb_port("com5") == "COM5"

    # 2. Binary çerçeve ayrıştırıcı: gürültü + art arda 2 kare (en tazeyi seç) + yarım kare
    jpg1 = b"\xff\xd8" + (b"\x11" * 200) + b"\xff\xd9"
    jpg2 = b"\xff\xd8" + (b"\x22" * 260) + b"\xff\xd9"
    pkt1 = usb_cam.FRAME_MAGIC + struct.pack("<I", len(jpg1)) + jpg1
    pkt2 = usb_cam.FRAME_MAGIC + struct.pack("<I", len(jpg2)) + jpg2
    partial = usb_cam.FRAME_MAGIC + struct.pack("<I", 400) + b"\xff\xd8" + (b"\x33" * 50)
    buf = bytearray(b"BOOT NOISE\r\n" + pkt1 + pkt2 + partial)
    got = usb_cam._extract_framed_jpeg(buf)
    assert got == jpg2
    assert buf.startswith(usb_cam.FRAME_MAGIC)

    # 3. VinceBridge USB normalizasyon & dağıtım (HTTP'ye dokunmadan)
    s_u, c_u, st_u = ui_app.VinceBridge._derive_cam_endpoints("usb")
    assert s_u == "usb://auto" and c_u == "usb://auto" and st_u == "usb://auto"
    assert ui_app.VinceBridge._normalize_cam_url("com3") == "usb://COM3"

    bridge = ui_app.VinceBridge()
    monkeypatch.setattr(usb_cam, "get_usb_cam_status", lambda spec: {"ok": True, "online": True, "summary": f"USB OK {spec}"})
    st = bridge.get_esp_cam_status("usb://COM3")
    assert st["ok"] is True and "COM3" in st["summary"]

    monkeypatch.setattr(usb_cam, "capture_usb_jpeg", lambda spec, resolution="": jpg2)
    monkeypatch.setattr(ui_app.VinceBridge, "_camera_photos_dir", staticmethod(lambda: tmp_path / "Vince_Kamera"))
    ph = bridge.take_camera_photo("usb://COM3", resolution="vga")
    assert ph["ok"] is True and Path(ph["path"]).exists() and Path(ph["path"]).read_bytes() == jpg2

    # 4. UI ve build_exe.ps1 entegrasyonu
    root = Path(__file__).resolve().parent.parent
    html = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in ('id="btn-cam-usb"', "setCameraUsbMode", "start_usb_preview", "get_usb_preview_snapshot"):
        assert token in html, f"Eksik USB kamera UI öğesi: {token}"
    ps1 = (root / "build_exe.ps1").read_text(encoding="utf-8")
    assert '--hidden-import "vince.tools.usb_cam"' in ps1


def test_wifi_robot_udp_controller_and_ui():
    import socket
    import threading
    from pathlib import Path

    from vince.tools import hardware

    # Yerel sahte ESP32-U UDP sunucusu
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(2.0)
    srv_port = srv.getsockname()[1]
    received: list[str] = []
    stop_ev = threading.Event()

    def _serve() -> None:
        while not stop_ev.is_set():
            try:
                data, addr = srv.recvfrom(256)
            except OSError:
                break
            msg = data.decode("ascii", errors="ignore").strip()
            received.append(msg)
            reply = b"PONG,VINCE_ROBOT,PINS:33-25-26-27,IP:127.0.0.1\n" if msg == "PING" else b"OK\n"
            srv.sendto(reply, addr)

    th = threading.Thread(target=_serve, daemon=True)
    th.start()
    ctrl = hardware.RobotController(hardware.MockRobot())
    try:
        st = ctrl.reconfigure(mode="wifi", wifi_host="127.0.0.1", wifi_port=srv_port)
        assert st["mode"] == "wifi" and st["connected"] is True and st["ip"] == "127.0.0.1"
        assert ctrl.send_motor(150, 150, 400) == "OK"
        assert ctrl.send_head(90) == "OK"
        assert ctrl.stop() == "OK"
        assert ctrl.send_motor(999, 0, 500).startswith("ERR,")
        assert "PING" in received
        assert "M,150,150,400" in received
        assert "H,90" in received
        assert "S" in received
    finally:
        stop_ev.set()
        ctrl.close()
        srv.close()
        th.join(timeout=1.0)

    root = Path(__file__).resolve().parent.parent
    html = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'value="wifi"' in html and 'id="opt_robot_wifi_host"' in html


def test_developer_manual_drive_bridge_and_ui(monkeypatch):
    from pathlib import Path

    from vince.tools import hardware
    from vince.ui.app import VinceBridge

    ctrl = hardware.RobotController(hardware.MockRobot())
    monkeypatch.setattr(hardware, "robot", ctrl)
    bridge = VinceBridge()

    r_fwd = bridge.manual_robot_drive(180, 180, 340)
    assert r_fwd["ok"] is True and r_fwd["cmd"] == "M,180,180,340" and r_fwd["reply"] == "OK"

    r_stop = bridge.manual_robot_stop()
    assert r_stop["ok"] is True and r_stop["cmd"] == "S"

    r_head = bridge.manual_robot_head(75)
    assert r_head["ok"] is True and r_head["angle"] == 75 and r_head["cmd"] == "H,75"

    r_clamp_hi = bridge.manual_robot_head(999)
    assert r_clamp_hi["ok"] is True and r_clamp_hi["angle"] == 90

    r_clamp_lo = bridge.manual_robot_head(0)
    assert r_clamp_lo["ok"] is True and r_clamp_lo["angle"] == 45

    root = Path(__file__).resolve().parent.parent
    html = (root / "vince" / "ui" / "index.html").read_text(encoding="utf-8")
    for token in (
        'id="dev-drive-box"',
        'id="btn-drive-w"',
        'id="btn-drive-a"',
        'id="btn-drive-s"',
        'id="btn-drive-d"',
        'id="btn-drive-e"',
        'id="dev-drive-speed"',
        'id="dev-servo-angle"',
        'id="btn-dev-check-upd"',
        "manual_robot_drive",
        "manual_robot_head",
        "check_vince_update",
    ):
        assert token in html, f"Eksik manuel sürüş UI öğesi: {token}"


def test_remote_updater_version_comparison_and_build(monkeypatch):
    from pathlib import Path
    import httpx
    from vince.tools import updater

    assert updater.is_newer_version("1.2.0", "1.0.0") is True
    assert updater.is_newer_version("1.0.0", "1.0.0") is False
    assert updater.is_newer_version("0.9.9", "1.0.0") is False

    class _Resp:
        status_code = 200
        def json(self):
            return {
                "tag_name": "v9.9.0",
                "html_url": "https://github.com/ehekim/vince/releases/tag/v9.9.0",
                "assets": [{"name": "Vince-win64.zip", "browser_download_url": "https://example.com/Vince.zip"}],
                "body": "OTA + WASD",
            }

    monkeypatch.setattr(httpx, "get", lambda *a, **kw: _Resp())
    res = updater.check_remote_update()
    assert res["ok"] is True and res["update_available"] is True and res["remote_version"] == "9.9.0"
    assert res["download_url"] == "https://example.com/Vince.zip"

    root = Path(__file__).resolve().parent.parent
    ps1 = (root / "build_exe.ps1").read_text(encoding="utf-8")
    assert '--hidden-import "vince.tools.updater"' in ps1


def test_embodiment_physical_mimics_and_self_awareness(monkeypatch):
    from vince.persona import get_system_prompt
    from vince.tools import embodiment, hardware, registry, routines

    class _SpyRobot(hardware.MockRobot):
        def __init__(self):
            super().__init__()
            self.sent: list[str] = []

        def _send_raw(self, cmd: str) -> str:
            self.sent.append(cmd.strip())
            return super()._send_raw(cmd)

    spy_bot = _SpyRobot()
    ctrl = hardware.RobotController(spy_bot)
    monkeypatch.setattr(hardware, "robot", ctrl)

    # 1) Gerçek fiziksel mimik koreografisi — 90° merkezli, 0° asla gönderilmez!
    res_emote = embodiment.perform_emote("greet", blocking=True)
    assert "selamlama" in res_emote.lower()
    assert any(cmd.startswith("H,") for cmd in spy_bot.sent)
    assert any(cmd.startswith("M,") for cmd in spy_bot.sent)
    assert "H,90" in spy_bot.sent and "S" in spy_bot.sent
    assert all(cmd != "H,0" for cmd in spy_bot.sent)

    # 2) 0° sert engel: 0 istense bile 45° alt sınırına kırpılır!
    r_zero = registry.execute_tool("tilt_head", {"angle": 0})
    assert "45" in r_zero
    r_tilt = registry.execute_tool("tilt_head", {"angle": 90})
    assert "90" in r_tilt

    # 3) Registry üzerinden yeni araçlar: look_at_me, learn_visual, approach, see_world, body_status
    tool_names = {t["function"]["name"] for t in registry.TOOLS_DEFINITIONS}
    assert {"emote", "tilt_head", "move", "look_at_me", "learn_visual", "see_world", "body_status"}.issubset(tool_names)

    r_app = registry.execute_tool("move", {"direction": "approach", "duration_ms": 400})
    assert "90°" in r_app

    r_body = registry.execute_tool("body_status", {})
    assert "Fiziksel Gövde" in r_body and "Bilgisayar Beyni" in r_body

    # 4) Şov modu rutini ve öz-farkındalık sistem istemi
    r_sov = routines.run_routine("sov")
    assert "Şov modu" in r_sov
    prompt = get_system_prompt("normal")
    assert "ESP32-C3" in prompt and "look_at_me" in prompt and "learn_visual" in prompt and "90" in prompt

