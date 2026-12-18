"""Salt-okunur IMAP e-posta okuyucu (Gmail Uygulama Şifresi, sıfır ek bağımlılık)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.header import decode_header
from email.message import Message
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
import html
import imaplib
import os
from pathlib import Path
import re
import socket
import ssl
import threading
from typing import Any

from vince.config import DATA_DIR, cfg, get_logger
from vince.tools import documents
from vince.tools.desktop_agent import _norm_tr

log = get_logger("tools.email_reader")

_IMAP_HOST_MAP: dict[str, str] = {
    "gmail.com": "imap.gmail.com",
    "googlemail.com": "imap.gmail.com",
    "icloud.com": "imap.mail.me.com",
    "me.com": "imap.mail.me.com",
    "mac.com": "imap.mail.me.com",
    "yandex.com": "imap.yandex.com",
    "yandex.com.tr": "imap.yandex.com",
    "yandex.ru": "imap.yandex.com",
    "yahoo.com": "imap.mail.yahoo.com",
    "yahoo.com.tr": "imap.mail.yahoo.com",
    "outlook.com": "outlook.office365.com",
    "hotmail.com": "outlook.office365.com",
    "live.com": "outlook.office365.com",
}

_AYLAR_KISA = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
_ENG_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

_SCRIPT_STYLE_RE = re.compile(r"<(script|style|head|noscript)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_BLOCK_BREAK_RE = re.compile(r"<(?:br|hr|/p|/div|/li|/tr|/h[1-6])[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_LONG_URL_RE = re.compile(r"https?://\S{45,}", re.IGNORECASE)
_MULTI_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-çğıöşüÇĞİÖŞÜ ]+")

_STATE_LOCK = threading.Lock()
_LAST_LIST_UIDS: list[str] = []
_LAST_READ_UID: str | None = None


@dataclass
class EmailSummary:
    uid: str
    sender_name: str
    sender_email: str
    subject: str
    date_label: str
    snippet: str = ""
    attachments: tuple[str, ...] = ()


def _clean_password(raw: str) -> str:
    """Google Uygulama Şifresi boşluklarını (xxxx xxxx xxxx xxxx) temizler."""
    return re.sub(r"\s+", "", str(raw or "").strip())


def resolve_imap_host(address: str, configured_host: str | None = None) -> str:
    host = str(configured_host or "").strip()
    if host:
        return host
    addr = str(address or "").strip().lower()
    if "@" in addr:
        domain = addr.rsplit("@", 1)[1].strip()
        if domain in _IMAP_HOST_MAP:
            return _IMAP_HOST_MAP[domain]
    return "imap.gmail.com"


def get_credentials(address: str | None = None, app_password: str | None = None) -> tuple[str, str]:
    addr = str(address if address is not None else os.environ.get("EMAIL_ADDRESS", "")).strip()
    pw = _clean_password(app_password if app_password is not None else os.environ.get("EMAIL_APP_PASSWORD", ""))
    if addr.lower() in ("your_email@gmail.com", "ornek@gmail.com"):
        addr = ""
    if pw.lower() in ("your_gmail_app_password", "your_app_password"):
        pw = ""
    return addr, pw


def is_configured() -> bool:
    addr, pw = get_credentials()
    return bool(addr and pw)


def _decode_mime_header(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(str(raw)):
        if isinstance(chunk, bytes):
            enc = (charset or "utf-8").strip().lower()
            if enc in ("unknown-8bit", "x-unknown", ""):
                enc = "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return _MULTI_SPACE_RE.sub(" ", "".join(parts)).strip()


def _parse_sender(raw_from: str | None) -> tuple[str, str]:
    decoded = _decode_mime_header(raw_from)
    name, addr = parseaddr(decoded)
    name = _decode_mime_header(name).strip().strip('"').strip("'")
    addr = (addr or "").strip()
    if not name:
        name = addr.split("@", 1)[0] if "@" in addr else (decoded or "Bilinmeyen Gönderen")
    return name, addr


def _format_date_tr(raw_date: str | None, now: datetime | None = None) -> str:
    if not raw_date:
        return ""
    try:
        dt = parsedate_to_datetime(str(raw_date))
    except Exception:
        return str(raw_date)[:20].strip()
    if dt is None:
        return ""
    local_now = now or datetime.now().astimezone()
    try:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=local_now.tzinfo or timezone.utc)
        local_dt = dt.astimezone(local_now.tzinfo)
    except Exception:
        local_dt = dt

    if local_dt.date() == local_now.date():
        return f"Bugün {local_dt:%H:%M}"
    if local_dt.date() == (local_now.date() - timedelta(days=1)):
        return f"Dün {local_dt:%H:%M}"
    month = _AYLAR_KISA[max(0, min(11, local_dt.month - 1))]
    return f"{local_dt.day} {month} {local_dt:%H:%M}"


def html_to_clean_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    cleaned = _SCRIPT_STYLE_RE.sub(" ", raw_html)
    cleaned = _COMMENT_RE.sub(" ", cleaned)
    cleaned = _BLOCK_BREAK_RE.sub("\n", cleaned)
    cleaned = _TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    return clean_email_text(cleaned)


def clean_email_text(raw_text: str) -> str:
    if not raw_text:
        return ""
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ").replace("\u200c", "").replace("\u200b", "")
    text = _LONG_URL_RE.sub("[bağlantı]", text)
    lines: list[str] = []
    for ln in text.splitlines():
        s = _MULTI_SPACE_RE.sub(" ", ln).strip()
        if not s:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        # Alıntılanmış uzun geçmiş zincirini kes
        if s.startswith(">") and len(lines) >= 6:
            continue
        lines.append(s)
    out = "\n".join(lines).strip()
    return _MULTI_NL_RE.sub("\n\n", out)


def _decode_part_payload(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw = part.get_payload()
        return str(raw) if isinstance(raw, str) else ""
    charset = (part.get_content_charset() or "utf-8").strip()
    for enc in (charset, "utf-8", "cp1254", "iso-8859-9", "latin-1"):
        try:
            return payload.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return payload.decode("utf-8", errors="replace")


def _extract_body_and_attachments(msg: Message) -> tuple[str, list[dict[str, Any]]]:
    plain_chunks: list[str] = []
    html_chunks: list[str] = []
    attachments: list[dict[str, Any]] = []

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            disp = str(part.get_content_disposition() or "").lower()
            raw_fname = part.get_filename()
            fname = _decode_mime_header(raw_fname) if raw_fname else ""
            ctype = str(part.get_content_type() or "").lower()
            if disp == "attachment" or fname:
                payload = part.get_payload(decode=True) or b""
                attachments.append(
                    {
                        "name": fname or f"ek_{len(attachments) + 1}",
                        "content_type": ctype,
                        "size": len(payload),
                        "data": payload,
                    }
                )
                continue
            if ctype == "text/plain":
                plain_chunks.append(_decode_part_payload(part))
            elif ctype == "text/html":
                html_chunks.append(_decode_part_payload(part))
    else:
        ctype = str(msg.get_content_type() or "").lower()
        if ctype == "text/html":
            html_chunks.append(_decode_part_payload(msg))
        else:
            plain_chunks.append(_decode_part_payload(msg))

    plain = clean_email_text("\n\n".join(c for c in plain_chunks if c.strip()))
    if plain:
        return plain, attachments
    html_txt = html_to_clean_text("\n\n".join(c for c in html_chunks if c.strip()))
    return html_txt, attachments


def _connect_imap(
    address: str | None = None,
    app_password: str | None = None,
    host: str | None = None,
    port: int | None = None,
    mailbox: str | None = None,
    timeout_s: float | None = None,
) -> tuple[imaplib.IMAP4_SSL, str]:
    addr, pw = get_credentials(address, app_password)
    if not addr or not pw:
        raise ValueError(
            "E-posta henüz ayarlanmamış. Ayarlar -> 01 API ekranından Gmail adresini ve "
            "Google Uygulama Şifresini girip kaydet."
        )
    imap_host = resolve_imap_host(addr, host if host is not None else cfg("email", "imap_host", default=None))
    imap_port = int(port or cfg("email", "imap_port", default=993) or 993)
    box = str(mailbox or cfg("email", "mailbox", default="INBOX") or "INBOX").strip() or "INBOX"
    timeout = max(3.0, float(timeout_s or cfg("email", "timeout_s", default=12) or 12))

    ctx = ssl.create_default_context()
    conn = imaplib.IMAP4_SSL(imap_host, imap_port, ssl_context=ctx, timeout=timeout)
    try:
        conn.login(addr, pw)
        status, _ = conn.select(box, readonly=True)
        if status != "OK":
            raise RuntimeError(f"Posta kutusu ({box}) salt-okunur açılamadı.")
    except Exception:
        try:
            conn.logout()
        except Exception:
            pass
        raise
    return conn, box


def _safe_logout(conn: imaplib.IMAP4_SSL | None) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass
    try:
        conn.logout()
    except Exception:
        pass


def _friendly_imap_error(exc: Exception) -> str:
    msg = str(exc).strip()
    low = msg.lower()
    if isinstance(exc, ValueError):
        return msg
    if "authenticationfailed" in low or "invalid credentials" in low or "application-specific password" in low or "web login required" in low:
        return (
            "Gmail girişi reddedildi. Normal şifren değil, Google Hesabından alınan 16 haneli "
            "Uygulama Şifresi (App Password) kullanılmalı ve 2 Adımlı Doğrulama açık olmalı."
        )
    if isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in low:
        return "E-posta sunucusuna bağlanırken zaman aşımı oldu. İnternet bağlantını kontrol edip tekrar dene."
    if isinstance(exc, socket.gaierror) or "getaddrinfo" in low:
        return "E-posta sunucusuna ulaşılamadı (DNS/ağ hatası)."
    return f"E-posta okunamadı: {msg}"


def _parse_uid_list(data: list[Any]) -> list[str]:
    if not data or not data[0]:
        return []
    raw = data[0].decode("ascii", errors="ignore") if isinstance(data[0], (bytes, bytearray)) else str(data[0])
    return [tok for tok in raw.split() if tok.isdigit()]


def _extract_raw_bytes(fetch_data: list[Any]) -> bytes:
    if not fetch_data:
        return b""
    for item in fetch_data:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            return bytes(item[1])
    return b""


def _fetch_header_message(conn: imaplib.IMAP4_SSL, uid: str) -> Message | None:
    status, data = conn.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
    if status != "OK":
        return None
    raw = _extract_raw_bytes(data)
    if not raw:
        return None
    return BytesParser(policy=policy.default).parsebytes(raw)


def _fetch_full_message(conn: imaplib.IMAP4_SSL, uid: str) -> Message | None:
    status, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
    if status != "OK":
        return None
    raw = _extract_raw_bytes(data)
    if not raw:
        return None
    return BytesParser(policy=policy.default).parsebytes(raw)


def _imap_since_date(days: int) -> str:
    target = datetime.now() - timedelta(days=max(1, int(days)))
    return f"{target.day:02d}-{_ENG_MONTHS[target.month - 1]}-{target.year}"


def _remember_uids(uids: list[str]) -> None:
    global _LAST_READ_UID
    with _STATE_LOCK:
        _LAST_LIST_UIDS.clear()
        _LAST_LIST_UIDS.extend(uids)
        _LAST_READ_UID = None


def _remember_read_uid(uid: str) -> None:
    global _LAST_READ_UID
    with _STATE_LOCK:
        _LAST_READ_UID = uid


def _resolve_target_uid(conn: imaplib.IMAP4_SSL, email_id: str | int | None) -> str | None:
    raw = str(email_id or "").strip().lstrip("#")
    if raw.isdigit():
        num = int(raw)
        with _STATE_LOCK:
            if 1 <= num <= len(_LAST_LIST_UIDS):
                return _LAST_LIST_UIDS[num - 1]
        return raw

    with _STATE_LOCK:
        if _LAST_READ_UID:
            return _LAST_READ_UID
        if _LAST_LIST_UIDS:
            return _LAST_LIST_UIDS[0]

    status, data = conn.uid("SEARCH", None, "ALL")
    if status != "OK":
        return None
    uids = _parse_uid_list(data)
    return uids[-1] if uids else None


def _search_uids(
    conn: imaplib.IMAP4_SSL,
    query: str = "",
    sender: str = "",
    days: int = 0,
    only_unread: bool = False,
) -> list[str]:
    q = str(query or "").strip()
    snd = str(sender or "").strip()
    day_n = max(0, int(days or 0))

    # 1. ASCII uyumluysa doğrudan sunucu tarafı IMAP araması dene
    def _is_ascii(s: str) -> bool:
        try:
            s.encode("ascii")
            return True
        except UnicodeEncodeError:
            return False

    criteria: list[str] = []
    if only_unread:
        criteria.append("UNSEEN")
    if day_n > 0:
        criteria.extend(["SINCE", _imap_since_date(day_n)])
    if snd and _is_ascii(snd):
        safe_snd = snd.replace('"', "")
        criteria.extend(["FROM", f'"{safe_snd}"'])

    used_local_filter = False
    if q and _is_ascii(q):
        safe_q = q.replace('"', "")
        criteria.extend(["TEXT", f'"{safe_q}"'])
    elif q or (snd and not _is_ascii(snd)):
        used_local_filter = True

    if not criteria:
        criteria = ["ALL"]

    uids: list[str] = []
    try:
        status, data = conn.uid("SEARCH", None, *criteria)
        if status == "OK":
            uids = _parse_uid_list(data)
    except Exception:
        used_local_filter = True
        status, data = conn.uid("SEARCH", None, "UNSEEN" if only_unread else "ALL")
        if status == "OK":
            uids = _parse_uid_list(data)

    if not used_local_filter:
        return uids

    # Türkçe/Unicode sorgular için son 60 postanın başlık/göndereninde güvenli yerel arama
    q_norm = _norm_tr(q)
    snd_norm = _norm_tr(snd)
    matched: list[str] = []
    for uid in reversed(uids[-60:]):
        hdr = _fetch_header_message(conn, uid)
        if hdr is None:
            continue
        s_name, s_addr = _parse_sender(hdr.get("From"))
        subj = _decode_mime_header(hdr.get("Subject"))
        hay_sender = _norm_tr(f"{s_name} {s_addr}")
        hay_all = _norm_tr(f"{s_name} {s_addr} {subj}")
        if snd_norm and snd_norm not in hay_sender:
            continue
        if q_norm and q_norm not in hay_all:
            # Gövdede de kontrol et (en fazla son 20 adayda)
            full_msg = _fetch_full_message(conn, uid)
            if full_msg is None:
                continue
            body_txt, _ = _extract_body_and_attachments(full_msg)
            if q_norm not in _norm_tr(body_txt):
                continue
        matched.append(uid)
        if len(matched) >= 15:
            break
    matched.reverse()
    return matched


def _summarize_uids(conn: imaplib.IMAP4_SSL, uids: list[str], limit: int) -> list[EmailSummary]:
    lim = max(1, min(15, int(limit or 5)))
    selected = list(reversed(uids[-lim:]))
    _remember_uids(selected)
    out: list[EmailSummary] = []
    for uid in selected:
        hdr = _fetch_header_message(conn, uid)
        if hdr is None:
            continue
        s_name, s_addr = _parse_sender(hdr.get("From"))
        subj = _decode_mime_header(hdr.get("Subject")) or "(Konu yok)"
        dt_lbl = _format_date_tr(hdr.get("Date"))
        out.append(
            EmailSummary(
                uid=uid,
                sender_name=s_name,
                sender_email=s_addr,
                subject=subj,
                date_label=dt_lbl,
            )
        )
    return out


def test_connection(address: str | None = None, app_password: str | None = None) -> dict[str, Any]:
    """Ayarlar ekranındaki 'TEST ET' butonu için salt-okunur IMAP bağlantı doğrulaması."""
    conn: imaplib.IMAP4_SSL | None = None
    try:
        conn, box = _connect_imap(address=address, app_password=app_password, timeout_s=10.0)
        st_all, d_all = conn.uid("SEARCH", None, "ALL")
        st_unseen, d_unseen = conn.uid("SEARCH", None, "UNSEEN")
        total = len(_parse_uid_list(d_all)) if st_all == "OK" else 0
        unread = len(_parse_uid_list(d_unseen)) if st_unseen == "OK" else 0
        return {
            "ok": True,
            "mailbox": box,
            "total": total,
            "unread": unread,
            "message": f"Gmail bağlantısı başarılı ({box}: {unread} okunmamış, {total} toplam e-posta).",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": _friendly_imap_error(exc)}
    finally:
        _safe_logout(conn)


def _save_attachment_safe(uid: str, name: str, data: bytes) -> Path:
    out_dir = DATA_DIR / "email_attachments"
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_name = _SAFE_FILENAME_RE.sub("_", Path(name or "ek.bin").name).strip(" ._") or "ek.bin"
    target = out_dir / f"{uid}_{clean_name}"
    target.write_bytes(data)
    return target


def read_email(
    action: str = "unread",
    query: str = "",
    sender: str = "",
    email_id: str = "",
    limit: int = 5,
    days: int = 0,
    attachment_name: str = "",
) -> str:
    """Gmail gelen kutusunu salt-okunur okur, arar ve belge eklerini özetler."""
    act = str(action or "unread").strip().lower()
    max_def = int(cfg("email", "max_results", default=10) or 10)
    lim = max(1, min(max(5, max_def), int(limit or 5)))

    conn: imaplib.IMAP4_SSL | None = None
    try:
        conn, _ = _connect_imap()

        if act in ("unread", "list"):
            only_unread = act == "unread"
            status, data = conn.uid("SEARCH", None, "UNSEEN" if only_unread else "ALL")
            if status != "OK":
                return "E-posta listesi alınamadı."
            uids = _parse_uid_list(data)
            if not uids:
                return "Okunmamış yeni e-posta yok." if only_unread else "Gelen kutusu boş."
            items = _summarize_uids(conn, uids, lim)
            header = (
                f"Toplam {len(uids)} okunmamış e-posta var (en yeni {len(items)} tanesi):"
                if only_unread
                else f"Gelen kutusundaki en yeni {len(items)} e-posta (toplam {len(uids)}):"
            )
            lines = [header]
            for idx, it in enumerate(items, 1):
                when = f" [{it.date_label}]" if it.date_label else ""
                lines.append(f"{idx}. {it.sender_name}{when} — {it.subject}")
            lines.append("Birini detaylı okumak için numarasını söyleyebilirsin (ör. 1).")
            return "\n".join(lines)

        if act == "search":
            if not str(query or "").strip() and not str(sender or "").strip() and not int(days or 0):
                return "Arama için bir kelime, gönderen adı veya gün sayısı belirt."
            uids = _search_uids(conn, query=query, sender=sender, days=days, only_unread=False)
            if not uids:
                return "Bu kriterlere uyan e-posta bulunamadı."
            items = _summarize_uids(conn, uids, lim)
            lines = [f"Arama sonucunda {len(uids)} e-posta bulundu (en yeni {len(items)} tanesi):"]
            for idx, it in enumerate(items, 1):
                when = f" [{it.date_label}]" if it.date_label else ""
                lines.append(f"{idx}. {it.sender_name}{when} — {it.subject}")
            return "\n".join(lines)

        if act == "read":
            uid = _resolve_target_uid(conn, email_id)
            if not uid:
                return "Okunacak e-posta bulunamadı."
            msg = _fetch_full_message(conn, uid)
            if msg is None:
                return f"{email_id or uid} numaralı e-posta indirilemedi."
            _remember_read_uid(uid)
            s_name, s_addr = _parse_sender(msg.get("From"))
            subj = _decode_mime_header(msg.get("Subject")) or "(Konu yok)"
            dt_lbl = _format_date_tr(msg.get("Date"))
            body, atts = _extract_body_and_attachments(msg)
            max_chars = 2400
            truncated = len(body) > max_chars
            body_out = body[:max_chars].rstrip() + ("… (kısaltıldı)" if truncated else "")
            if not body_out:
                body_out = "(Metin içeriği boş.)"
            who = f"{s_name} ({s_addr})" if s_addr and s_addr.lower() != s_name.lower() else s_name
            parts = [
                f"Gönderen: {who}",
                f"Konu: {subj}",
            ]
            if dt_lbl:
                parts.append(f"Tarih: {dt_lbl}")
            if atts:
                att_names = ", ".join(f"{a['name']} ({max(1, a['size'] // 1024)} KB)" for a in atts)
                parts.append(f"Ekler: {att_names}")
            parts.append(f"İçerik:\n{body_out}")
            return "\n".join(parts)

        if act == "attachment":
            uid = _resolve_target_uid(conn, email_id)
            if not uid:
                return "Eki okunacak e-posta bulunamadı."
            msg = _fetch_full_message(conn, uid)
            if msg is None:
                return "E-posta indirilemedi."
            _, atts = _extract_body_and_attachments(msg)
            if not atts:
                return "Bu e-postada ek dosya bulunmuyor."

            target_att: dict[str, Any] | None = None
            req_name = _norm_tr(attachment_name)
            if req_name:
                for a in atts:
                    if req_name in _norm_tr(a["name"]):
                        target_att = a
                        break
            if target_att is None:
                for a in atts:
                    if Path(a["name"]).suffix.lower() in documents.SUPPORTED_EXTENSIONS:
                        target_att = a
                        break
            if target_att is None:
                names = ", ".join(a["name"] for a in atts)
                return f"Bu e-postada okunabilir belge eki (PDF/DOCX/TXT) bulunamadı. Mevcut ekler: {names}"

            saved = _save_attachment_safe(uid, target_att["name"], target_att["data"])
            summary = documents.read_document(str(saved), mode="summary")
            return f"E-posta eki açıldı ({target_att['name']}):\n{summary}"

        return f"Bilinmeyen e-posta işlemi: {act}. Desteklenenler: unread, list, search, read, attachment."
    except Exception as exc:  # noqa: BLE001
        log.warning("E-posta okuma hatası (%s): %s", act, exc)
        return _friendly_imap_error(exc)
    finally:
        _safe_logout(conn)
