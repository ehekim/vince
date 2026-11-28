"""SQLite yapılacaklar deposu ve asenkron zamanlayıcı / hatırlatıcı / pomodoro."""
from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Coroutine, Iterator

from vince.config import DATA_DIR, get_logger

logger = get_logger(__name__)

DEFAULT_DB = DATA_DIR / "vince.db"


class TodoStore:
    def __init__(self, db_path: Path | str = DEFAULT_DB) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    completed BOOLEAN NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    due_at TIMESTAMP NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.commit()

    def add_todo(self, text: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("INSERT INTO todos (text) VALUES (?)", (text.strip(),))
            conn.commit()
            return int(cur.lastrowid)

    def list_todos(self, only_pending: bool = True) -> list[dict[str, Any]]:
        q = "SELECT * FROM todos WHERE completed = 0 ORDER BY id ASC" if only_pending else "SELECT * FROM todos ORDER BY id ASC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(q).fetchall()]

    def set_todo_completed(self, todo_id: int, completed: bool) -> bool:
        with self._connect() as conn:
            cur = conn.execute("UPDATE todos SET completed = ? WHERE id = ?", (1 if completed else 0, todo_id))
            conn.commit()
            return cur.rowcount > 0

    def complete_todo(self, todo_id: int) -> bool:
        return self.set_todo_completed(todo_id, True)

    def remove_todo(self, todo_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
            conn.commit()
            return cur.rowcount > 0

    def clear_completed(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM todos WHERE completed = 1")
            conn.commit()
            return int(cur.rowcount)

    def add_reminder(self, text: str, due_at: datetime) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO reminders (text, due_at) VALUES (?, ?)",
                (text.strip(), due_at.isoformat()),
            )
            conn.commit()
            return int(cur.lastrowid)

    def deactivate_reminder(self, reminder_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("UPDATE reminders SET is_active = 0 WHERE id = ?", (reminder_id,))
            conn.commit()
            return cur.rowcount > 0

    def list_active_reminders(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return [
                dict(r)
                for r in conn.execute("SELECT * FROM reminders WHERE is_active = 1 ORDER BY due_at ASC").fetchall()
            ]

    def cancel_reminder(self, reminder_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("UPDATE reminders SET is_active = 0 WHERE id = ? AND is_active = 1", (reminder_id,))
            conn.commit()
            return cur.rowcount > 0

    def cancel_all_reminders(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("UPDATE reminders SET is_active = 0 WHERE is_active = 1")
            conn.commit()
            return int(cur.rowcount)

    def add_message(self, kind: str, text: str, max_rows: int = 2000) -> int:
        clean = str(text or "").strip()
        if not clean:
            return 0
        clean_kind = (str(kind or "info").strip().lower() or "info")[:24]
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO conversations (kind, text) VALUES (?, ?)",
                (clean_kind, clean),
            )
            rid = int(cur.lastrowid or 0)
            if max_rows > 0 and (max_rows <= 50 or (rid % 25) == 0):
                conn.execute(
                    "DELETE FROM conversations WHERE id NOT IN (SELECT id FROM conversations ORDER BY id DESC LIMIT ?)",
                    (int(max_rows),),
                )
            conn.commit()
            return rid

    def list_messages(self, limit: int = 80, query: str = "") -> list[dict[str, Any]]:
        lim = max(1, min(1000, int(limit)))
        q = str(query or "").strip()
        with self._connect() as conn:
            if q:
                rows = conn.execute(
                    "SELECT id, kind, text, created_at FROM conversations "
                    "WHERE text LIKE ? COLLATE NOCASE ORDER BY id DESC LIMIT ?",
                    (f"%{q}%", lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, kind, text, created_at FROM conversations ORDER BY id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def clear_messages(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM conversations")
            conn.commit()
            return int(cur.rowcount)

    def export_messages_markdown(self, limit: int = 500) -> str:
        rows = self.list_messages(limit=limit)
        roles = {"user": "SİZ", "bot": "VINCE", "tool": "TOOL", "error": "HATA", "info": "BİLGİ"}
        lines = [
            "# VINCE Sohbet Geçmişi",
            f"_Oluşturulma: {datetime.now():%Y-%m-%d %H:%M}_",
            "",
        ]
        if not rows:
            lines.append("*Kayıtlı mesaj yok.*")
            return "\n".join(lines)
        for r in rows:
            who = roles.get(str(r.get("kind", "")).lower(), str(r.get("kind", "")).upper())
            ts = str(r.get("created_at") or "")[:19]
            txt = str(r.get("text") or "").strip()
            lines.append(f"- **[{ts}] {who}:** {txt}")
        return "\n".join(lines)


class Scheduler:
    def __init__(self, todo_store: TodoStore) -> None:
        self.store = todo_store
        self._loop: asyncio.AbstractEventLoop | None = None
        self.active_timers: dict[str, asyncio.Task] = {}
        self.active_reminders: dict[int, asyncio.Task] = {}
        self.pomodoro_task: asyncio.Task | None = None
        self.pomodoro_state: dict[str, Any] = {"active": False, "mode": "idle", "end_time": None}
        self.on_alarm_trigger: Callable[[str], Coroutine[Any, Any, None]] | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop | None) -> None:
        self._loop = loop

    def set_alarm_callback(self, cb: Callable[[str], Coroutine[Any, Any, None]]) -> None:
        self.on_alarm_trigger = cb
        if self._loop is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                pass

    @staticmethod
    def _cancel_task(task: asyncio.Task | None) -> None:
        if task is None or task.done():
            return
        try:
            tloop = task.get_loop()
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is tloop:
                task.cancel()
            elif not tloop.is_closed():
                tloop.call_soon_threadsafe(task.cancel)
        except Exception:  # noqa: BLE001
            pass

    def _spawn(
        self,
        coro_factory: Callable[[], Coroutine[Any, Any, Any]],
        assign_fn: Callable[[asyncio.Task], None],
    ) -> bool:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None

        if running is not None and (self._loop is None or running is self._loop):
            if self._loop is None:
                self._loop = running
            assign_fn(running.create_task(coro_factory()))
            return True

        if self._loop is not None and not self._loop.is_closed():
            def _create() -> None:
                if self._loop is not None and not self._loop.is_closed():
                    assign_fn(self._loop.create_task(coro_factory()))

            self._loop.call_soon_threadsafe(_create)
            return True
        return False

    def _schedule_reminder_task(self, rid: int, text: str, delay_s: float) -> None:
        self._cancel_task(self.active_reminders.pop(rid, None))

        async def _worker() -> None:
            try:
                await asyncio.sleep(max(0.0, float(delay_s)))
                self.store.deactivate_reminder(rid)
                if self.on_alarm_trigger:
                    await self.on_alarm_trigger(f"Hatırlatıcı: {text}")
            except asyncio.CancelledError:
                return
            finally:
                if self.active_reminders.get(rid) is asyncio.current_task():
                    self.active_reminders.pop(rid, None)

        self._spawn(_worker, lambda t: self.active_reminders.__setitem__(rid, t))

    def set_timer(self, minutes: float) -> str:
        seconds = max(1, int(round(minutes * 60)))
        timer_id = f"timer_{int(datetime.now().timestamp() * 1000)}"
        label = f"{seconds} saniyelik" if seconds < 60 else f"{minutes:g} dakikalık"

        async def _worker() -> None:
            logger.info("Sayaç başladı: %s (%d sn)", label, seconds)
            try:
                await asyncio.sleep(seconds)
                logger.info("Sayaç süresi bitti: %s", label)
                if self.on_alarm_trigger:
                    await self.on_alarm_trigger(f"{label} sayaç süren bitti!")
            except asyncio.CancelledError:
                return
            finally:
                self.active_timers.pop(timer_id, None)

        self._spawn(_worker, lambda t: self.active_timers.__setitem__(timer_id, t))
        return f"{label} sayaç kuruldu."

    def set_reminder(self, minutes: float, text: str) -> str:
        seconds = max(1, int(round(minutes * 60)))
        due_at = datetime.now() + timedelta(seconds=seconds)
        rid = self.store.add_reminder(text, due_at)
        label = f"{seconds} saniye" if seconds < 60 else f"{minutes:g} dakika"
        self._schedule_reminder_task(rid, text, seconds)
        return f"{label} sonra hatırlatacağım (No: {rid}): {text}."

    def restore_pending_reminders(self, grace_past_s: float = 900.0) -> int:
        now = datetime.now()
        restored = 0
        for row in self.store.list_active_reminders():
            rid = int(row["id"])
            text = str(row["text"])
            try:
                due_dt = datetime.fromisoformat(str(row["due_at"]))
            except Exception:  # noqa: BLE001
                self.store.deactivate_reminder(rid)
                continue
            delay = (due_dt - now).total_seconds()
            if delay > 0:
                self._schedule_reminder_task(rid, text, delay)
                restored += 1
            elif -delay <= grace_past_s:
                self._schedule_reminder_task(rid, f"(Gecikmiş) {text}", 1.5)
                restored += 1
            else:
                self.store.deactivate_reminder(rid)
        return restored

    def list_reminders(self) -> str:
        items = self.store.list_active_reminders()
        if not items:
            return "Aktif hatırlatıcı yok."
        now = datetime.now()
        parts: list[str] = []
        for r in items:
            rid = int(r["id"])
            text = str(r["text"])
            try:
                due_dt = datetime.fromisoformat(str(r["due_at"]))
                rem_s = int((due_dt - now).total_seconds())
                if rem_s <= 0:
                    rem_str = "yaklaşıyor"
                elif rem_s < 60:
                    rem_str = f"{rem_s} sn kaldı"
                else:
                    rem_str = f"{max(1, round(rem_s / 60))} dk kaldı"
                parts.append(f"{rid}. {text} ({due_dt:%H:%M}, {rem_str})")
            except Exception:  # noqa: BLE001
                parts.append(f"{rid}. {text}")
        return "Aktif hatırlatıcılar: " + "; ".join(parts)

    def cancel_reminder(self, reminder_id: int) -> str:
        self._cancel_task(self.active_reminders.pop(int(reminder_id), None))
        if self.store.cancel_reminder(int(reminder_id)):
            return f"{int(reminder_id)} numaralı hatırlatıcı iptal edildi."
        return f"{int(reminder_id)} numaralı aktif hatırlatıcı bulunamadı."

    def cancel_all_reminders(self) -> str:
        for t in list(self.active_reminders.values()):
            self._cancel_task(t)
        self.active_reminders.clear()
        cnt = self.store.cancel_all_reminders()
        return f"{cnt} aktif hatırlatıcı iptal edildi." if cnt else "İptal edilecek aktif hatırlatıcı yok."

    def cancel_all_tasks(self) -> None:
        """Kapanışta bellek içi görevleri temizler; SQLite hatırlatıcılarını sonraki açılış için korur."""
        for t in list(self.active_timers.values()):
            self._cancel_task(t)
        self.active_timers.clear()
        for t in list(self.active_reminders.values()):
            self._cancel_task(t)
        self.active_reminders.clear()
        self._cancel_task(self.pomodoro_task)
        self.pomodoro_task = None
        self.pomodoro_state = {"active": False, "mode": "idle", "end_time": None}

    def pomodoro(self, action: str) -> str:
        act = action.lower().strip()
        if act == "start":
            if self.pomodoro_state["active"]:
                return "Zaten aktif bir pomodoro seansı var."
            self.pomodoro_state = {"active": True, "mode": "work", "end_time": datetime.now() + timedelta(minutes=25)}

            async def _worker() -> None:
                try:
                    await asyncio.sleep(25 * 60)
                    if self.on_alarm_trigger:
                        await self.on_alarm_trigger("Pomodoro çalışma seansı bitti! 5 dakika mola vakti.")
                    self.pomodoro_state = {"active": True, "mode": "break", "end_time": datetime.now() + timedelta(minutes=5)}
                    await asyncio.sleep(5 * 60)
                    if self.on_alarm_trigger:
                        await self.on_alarm_trigger("Mola bitti! Yeni seansa hazır mısın?")
                    self.pomodoro_state = {"active": False, "mode": "idle", "end_time": None}
                except asyncio.CancelledError:
                    return

            if not self._spawn(_worker, lambda t: setattr(self, "pomodoro_task", t)):
                self.pomodoro_state = {"active": False, "mode": "idle", "end_time": None}
                return "Pomodoro sayacı için Vince'in aktif olması gerekir."
            return "25 dakikalık pomodoro çalışma seansı başladı."

        if act == "stop":
            if not self.pomodoro_state["active"]:
                return "Aktif pomodoro seansı yok."
            self._cancel_task(self.pomodoro_task)
            self.pomodoro_task = None
            self.pomodoro_state = {"active": False, "mode": "idle", "end_time": None}
            return "Pomodoro durduruldu."

        if act == "status":
            if not self.pomodoro_state["active"]:
                return "Çalışan pomodoro seansı yok."
            mode = "çalışma" if self.pomodoro_state["mode"] == "work" else "mola"
            rem = max(0, int((self.pomodoro_state["end_time"] - datetime.now()).total_seconds() / 60))
            return f"Şu an {mode} aşamasındasın, kalan süre {rem} dakika."

        return "Geçersiz pomodoro komutu (start, stop, status)."


store = TodoStore()
scheduler = Scheduler(store)
