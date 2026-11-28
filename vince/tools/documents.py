"""PDF, DOCX ve metin/ders notu okuma, arama ve sözlü quiz modu."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import threading
import time
from typing import Sequence
import xml.etree.ElementTree as ET
import zipfile

from vince.config import DATA_DIR, ROOT_DIR, get_logger
from vince.tools.desktop_agent import _norm_tr

log = get_logger("tools.documents")

TEXT_EXTENSIONS = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".rst",
        ".tex",
        ".csv",
        ".tsv",
        ".json",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".log",
        ".py",
        ".js",
        ".ts",
        ".html",
        ".css",
    }
)
SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | frozenset({".pdf", ".docx"})
_SKIP_DIRS = frozenset({".venv", "venv", "node_modules", ".git", "__pycache__", "dist", "build", ".pytest_cache"})
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MAX_CACHE_ITEMS = 12


@dataclass
class DocumentData:
    path: Path
    fmt: str
    mtime_ns: int
    size_bytes: int
    pages: list[str]
    full_text: str
    word_count: int
    char_count: int


@dataclass
class QuizSession:
    doc_name: str
    doc_path: str
    total_questions: int
    difficulty: str
    topic: str = ""
    asked: int = 0
    correct: int = 0
    history: list[bool] = field(default_factory=list)
    cursor_page: int = 1
    started_at: float = field(default_factory=time.time)


_CACHE_LOCK = threading.Lock()
_DOC_CACHE: OrderedDict[Path, DocumentData] = OrderedDict()
_LAST_DOC_PATH: Path | None = None
_ACTIVE_QUIZ: QuizSession | None = None


def _default_search_dirs() -> list[Path]:
    home = Path.home()
    candidates = [
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
        home / "OneDrive" / "Desktop",
        home / "OneDrive" / "Documents",
        DATA_DIR,
        ROOT_DIR,
    ]
    unique: list[Path] = []
    seen: set[Path] = set()
    for folder in candidates:
        try:
            resolved = folder.resolve()
        except Exception:
            resolved = folder
        if folder.is_dir() and resolved not in seen:
            seen.add(resolved)
            unique.append(folder)
    return unique


def resolve_document_path(
    path_or_name: str,
    extra_dirs: Sequence[Path] | None = None,
) -> tuple[Path | None, list[Path]]:
    """Verilen yol veya dosya adından desteklenen bir belgeyi bulur."""
    raw = (path_or_name or "").strip().strip('"').strip("'")
    if not raw:
        return (None, [])

    expanded = Path(os.path.expandvars(os.path.expanduser(raw)))
    direct_candidates = [expanded] if expanded.is_absolute() else [Path.cwd() / expanded, ROOT_DIR / expanded]
    for candidate in direct_candidates:
        if candidate.is_file() and candidate.suffix.lower() in SUPPORTED_EXTENSIONS:
            return (candidate.resolve(), [])

    search_dirs = list(extra_dirs) if extra_dirs is not None else _default_search_dirs()
    target_norm = _norm_tr(Path(raw).name)
    target_stem = _norm_tr(Path(raw).stem)
    exact_matches: list[Path] = []
    partial_matches: list[Path] = []
    seen: set[Path] = set()

    for base_dir in search_dirs:
        if not base_dir.is_dir():
            continue
        base_depth = len(base_dir.parts)
        for root, dirs, files in os.walk(base_dir):
            root_path = Path(root)
            if len(root_path.parts) - base_depth >= 2:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
            for filename in files:
                fpath = root_path / filename
                if fpath.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                try:
                    resolved = fpath.resolve()
                except Exception:
                    resolved = fpath
                if resolved in seen:
                    continue
                seen.add(resolved)
                fn_norm = _norm_tr(filename)
                stem_norm = _norm_tr(fpath.stem)
                if fn_norm == target_norm or (target_stem and stem_norm == target_stem):
                    exact_matches.append(resolved)
                elif target_norm in fn_norm or (target_stem and target_stem in stem_norm):
                    partial_matches.append(resolved)

    if len(exact_matches) == 1:
        return (exact_matches[0], exact_matches)
    if exact_matches:
        return (exact_matches[0], exact_matches[:6])
    if len(partial_matches) == 1:
        return (partial_matches[0], partial_matches)
    if partial_matches:
        partial_matches.sort(key=lambda p: (len(p.name), str(p)))
        return (None, partial_matches[:6])
    return (None, [])


def _split_into_virtual_pages(text: str, page_chars: int = 2400) -> list[str]:
    clean = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        return [""]
    if len(clean) <= page_chars:
        return [clean]

    pages: list[str] = []
    current: list[str] = []
    current_len = 0
    for block in re.split(r"\n{2,}", clean):
        block = block.strip()
        if not block:
            continue
        if len(block) > page_chars:
            if current:
                pages.append("\n\n".join(current))
                current = []
                current_len = 0
            for start in range(0, len(block), page_chars):
                pages.append(block[start : start + page_chars])
            continue
        if current and current_len + len(block) + 2 > page_chars:
            pages.append("\n\n".join(current))
            current = [block]
            current_len = len(block)
        else:
            current.append(block)
            current_len += len(block) + (2 if current_len else 0)
    if current:
        pages.append("\n\n".join(current))
    return pages or [clean]


def _extract_pdf(path: Path) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("PDF okuma için `pypdf` paketi kurulu değil.") from exc

    reader = PdfReader(str(path))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:
            raise RuntimeError("Bu PDF dosyası şifreli olduğu için açılamadı.") from exc

    pages: list[str] = []
    for page in reader.pages:
        raw = page.extract_text() or ""
        cleaned = "\n".join(line.rstrip() for line in raw.splitlines()).strip()
        pages.append(cleaned)
    return pages or [""]


def _paragraph_text(elem: ET.Element) -> str:
    parts: list[str] = []
    for node in elem.iter():
        tag = node.tag
        if tag == f"{_W_NS}t" and node.text:
            parts.append(node.text)
        elif tag == f"{_W_NS}tab":
            parts.append("\t")
        elif tag in (f"{_W_NS}br", f"{_W_NS}cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _extract_docx(path: Path) -> list[str]:
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise RuntimeError("Geçersiz DOCX arşivi: word/document.xml bulunamadı.")
        xml_bytes = zf.read("word/document.xml")

    root = ET.fromstring(xml_bytes)
    body = root.find(f"{_W_NS}body")
    if body is None:
        return [""]

    blocks: list[str] = []
    for child in body:
        if child.tag == f"{_W_NS}p":
            txt = _paragraph_text(child)
            if txt:
                blocks.append(txt)
        elif child.tag == f"{_W_NS}tbl":
            for row in child.findall(f".//{_W_NS}tr"):
                cells = []
                for cell in row.findall(f"{_W_NS}tc"):
                    cell_lines = [_paragraph_text(p) for p in cell.findall(f".//{_W_NS}p")]
                    cell_text = " ".join(c for c in cell_lines if c)
                    if cell_text:
                        cells.append(cell_text)
                if cells:
                    blocks.append(" | ".join(cells))

    return _split_into_virtual_pages("\n\n".join(blocks))


def _extract_text(path: Path) -> list[str]:
    raw = path.read_bytes()
    text = ""
    for enc in ("utf-8-sig", "utf-8", "cp1254", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text and raw:
        text = raw.decode("utf-8", errors="replace")
    return _split_into_virtual_pages(text)


def load_document(path_or_name: str, extra_dirs: Sequence[Path] | None = None) -> DocumentData:
    """Belgeyi önbellekten veya diskten yükler."""
    global _LAST_DOC_PATH

    resolved, candidates = resolve_document_path(path_or_name, extra_dirs=extra_dirs)
    if resolved is None:
        if candidates:
            listed = "\n".join(f"- {p}" for p in candidates)
            raise FileNotFoundError(
                f"'{path_or_name}' için birden fazla eşleşme bulundu, tam dosya adını veya yolunu belirt:\n{listed}"
            )
        raise FileNotFoundError(
            f"'{path_or_name}' bulunamadı. Desteklenen türler: PDF, DOCX, TXT, MD, CSV, kod/yapılandırma dosyaları."
        )

    stat = resolved.stat()
    with _CACHE_LOCK:
        cached = _DOC_CACHE.get(resolved)
        if cached and cached.mtime_ns == stat.st_mtime_ns and cached.size_bytes == stat.st_size:
            _DOC_CACHE.move_to_end(resolved)
            _LAST_DOC_PATH = resolved
            return cached

    suffix = resolved.suffix.lower()
    if suffix == ".pdf":
        pages = _extract_pdf(resolved)
        fmt = "PDF"
    elif suffix == ".docx":
        pages = _extract_docx(resolved)
        fmt = "DOCX"
    else:
        pages = _extract_text(resolved)
        fmt = suffix.lstrip(".").upper() or "TEXT"

    full_text = "\n\n".join(p for p in pages if p).strip()
    doc = DocumentData(
        path=resolved,
        fmt=fmt,
        mtime_ns=stat.st_mtime_ns,
        size_bytes=stat.st_size,
        pages=pages,
        full_text=full_text,
        word_count=len(full_text.split()),
        char_count=len(full_text),
    )

    with _CACHE_LOCK:
        _DOC_CACHE[resolved] = doc
        _DOC_CACHE.move_to_end(resolved)
        while len(_DOC_CACHE) > _MAX_CACHE_ITEMS:
            _DOC_CACHE.popitem(last=False)
        _LAST_DOC_PATH = resolved

    return doc


def _extract_headings(text: str, limit: int = 8) -> list[str]:
    headings: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or len(line) > 90:
            continue
        is_md_heading = line.startswith("#")
        is_numbered = bool(re.match(r"^(?:\d+(?:\.\d+)*[.)]\s+|[A-ZÇĞİÖŞÜ0-9][A-ZÇĞİÖŞÜ0-9\s\-:]{4,60}$)", line))
        if is_md_heading or is_numbered:
            cleaned = line.lstrip("#").strip()
            if cleaned and cleaned not in headings:
                headings.append(cleaned)
            if len(headings) >= limit:
                break
    return headings


def read_document(
    path_or_name: str = "",
    mode: str = "summary",
    page_start: int = 1,
    page_end: int = 0,
    query: str = "",
    max_chars: int = 6000,
) -> str:
    """PDF, DOCX veya metin belgesini okur, özetler veya içinde arama yapar."""
    target = (path_or_name or "").strip()
    if not target:
        if _LAST_DOC_PATH is not None:
            target = str(_LAST_DOC_PATH)
        else:
            return "Hangi belgeyi açmamı istersin? Dosya adını veya yolunu söyle (ör. 'fizik_notlari.pdf')."

    try:
        doc = load_document(target)
    except Exception as exc:
        log.warning("Belge okuma hatası (%s): %s", target, exc)
        return str(exc)

    mode_norm = (mode or "summary").strip().lower()
    cap = max(800, min(int(max_chars or 6000), 16000))
    total_pages = len(doc.pages)
    header = (
        f"Belge: {doc.path.name} ({doc.fmt})\n"
        f"Yol: {doc.path}\n"
        f"Sayfa/Bölüm: {total_pages} | Kelime: {doc.word_count} | Boyut: {doc.size_bytes} bayt"
    )

    if not doc.full_text:
        return f"{header}\n\nNot: Belgeden okunabilir metin çıkarılamadı (taranmış görsel PDF olabilir)."

    if mode_norm == "info":
        headings = _extract_headings(doc.full_text)
        heading_block = "\nBaşlıklar:\n- " + "\n- ".join(headings) if headings else ""
        return f"{header}{heading_block}"

    if mode_norm == "search":
        q = (query or "").strip()
        if not q:
            return "Arama modu için aranacak kelimeyi (`query`) belirt."
        q_norm = _norm_tr(q)
        hits: list[str] = []
        for idx, page_text in enumerate(doc.pages, start=1):
            norm_page = _norm_tr(page_text)
            pos = norm_page.find(q_norm)
            if pos < 0:
                continue
            start = max(0, pos - 120)
            end = min(len(page_text), pos + len(q) + 220)
            snippet = " ".join(page_text[start:end].split())
            hits.append(f"[Bölüm {idx}] ...{snippet}...")
            if len(hits) >= 8:
                break
        if not hits:
            return f"{header}\n\n'{q}' için eşleşme bulunamadı."
        body = "\n".join(hits)[:cap]
        return f"{header}\n\n'{q}' için {len(hits)} eşleşme:\n{body}"

    if mode_norm == "read":
        p_start = max(1, min(int(page_start or 1), total_pages))
        p_end = total_pages if int(page_end or 0) <= 0 else max(p_start, min(int(page_end), total_pages))
        chunks: list[str] = []
        used = 0
        last_page = p_start - 1
        for idx in range(p_start, p_end + 1):
            label = f"--- Bölüm {idx}/{total_pages} ---\n{doc.pages[idx - 1].strip()}"
            if chunks and used + len(label) > cap:
                break
            if not chunks and len(label) > cap:
                label = label[:cap] + "\n...[kısaltıldı]"
            chunks.append(label)
            used += len(label) + 2
            last_page = idx
        remaining = max(0, total_pages - last_page)
        footer = f"\n\n(Kalan bölüm: {remaining}. Devam etmek için page_start={last_page + 1} kullan.)" if remaining else ""
        return f"{header}\n\n" + "\n\n".join(chunks) + footer

    # summary
    headings = _extract_headings(doc.full_text)
    head_str = ("Tespit Edilen Başlıklar:\n- " + "\n- ".join(headings) + "\n\n") if headings else ""
    if len(doc.full_text) <= cap:
        return f"{header}\n\n{head_str}Tam İçerik:\n{doc.full_text}"

    opening_len = int(cap * 0.65)
    closing_len = max(500, cap - opening_len - 200)
    opening = doc.full_text[:opening_len].rstrip()
    closing = doc.full_text[-closing_len:].lstrip()
    return (
        f"{header}\n\n{head_str}"
        f"Başlangıç Bölümü:\n{opening}\n\n"
        f"... [orta kısım özet için atlandı; belirli bölüm için mode='read' kullan] ...\n\n"
        f"Son Bölüm:\n{closing}"
    )


def _quiz_excerpt(doc: DocumentData | None, page_hint: int, max_chars: int = 2400) -> str:
    if doc is None or not doc.pages:
        return ""
    idx = (max(1, page_hint) - 1) % len(doc.pages)
    excerpt = doc.pages[idx].strip()
    if len(excerpt) < 400 and idx + 1 < len(doc.pages):
        excerpt = f"{excerpt}\n\n{doc.pages[idx + 1].strip()}".strip()
    return excerpt[:max_chars]


def study_quiz(
    action: str = "start",
    path_or_name: str = "",
    count: int = 5,
    difficulty: str = "orta",
    correct: bool | None = None,
    topic: str = "",
) -> str:
    """Belge veya konu üzerinden interaktif sözlü quiz oturumunu yönetir."""
    global _ACTIVE_QUIZ

    act = (action or "start").strip().lower()
    if act == "status":
        if _ACTIVE_QUIZ is None:
            return "Şu anda aktif bir quiz oturumu yok."
        q = _ACTIVE_QUIZ
        return (
            f"Aktif Quiz — Belge/Konu: {q.doc_name} | Zorluk: {q.difficulty} | "
            f"İlerleme: {q.asked}/{q.total_questions} soru | Doğru: {q.correct}"
        )

    if act == "stop":
        if _ACTIVE_QUIZ is None:
            return "Zaten aktif bir quiz yok."
        q = _ACTIVE_QUIZ
        _ACTIVE_QUIZ = None
        pct = int(round((q.correct / q.asked) * 100)) if q.asked else 0
        return f"Quiz sonlandırıldı. Sonuç ({q.doc_name}): {q.asked} soruda {q.correct} doğru (%{pct})."

    if act == "record":
        if _ACTIVE_QUIZ is None:
            return "Kayıt yapılacak aktif quiz oturumu yok; önce action='start' ile quiz başlat."
        if correct is None:
            return "Kullanıcının cevabı doğruysa correct=true, yanlışsa correct=false gönder."
        q = _ACTIVE_QUIZ
        is_right = bool(correct)
        q.asked += 1
        if is_right:
            q.correct += 1
        q.history.append(is_right)
        q.cursor_page += 1

        if q.asked >= q.total_questions:
            pct = int(round((q.correct / q.total_questions) * 100))
            _ACTIVE_QUIZ = None
            return (
                f"Quiz tamamlandı! Belge/Konu: {q.doc_name}\n"
                f"Final Skoru: {q.correct}/{q.total_questions} doğru (%{pct}).\n"
                f"Kullanıcıya skoru söyle ve kısa, yapıcı bir değerlendirme yap."
            )

        doc = load_document(q.doc_path) if q.doc_path else None
        excerpt = _quiz_excerpt(doc, q.cursor_page)
        source_block = f"\n\nKaynak Metin (Bölüm {((q.cursor_page - 1) % max(1, len(doc.pages))) + 1}):\n{excerpt}" if excerpt else ""
        return (
            f"Cevap kaydedildi ({'Doğru' if is_right else 'Yanlış'}). "
            f"Güncel Skor: {q.correct}/{q.asked}. "
            f"Şimdi {q.asked + 1}/{q.total_questions}. soruyu (zorluk: {q.difficulty}) TEK soru olarak sor, cevabı önceden söyleme."
            f"{source_block}"
        )

    if act == "start":
        total = max(1, min(int(count or 5), 20))
        diff = (difficulty or "orta").strip().lower()
        if diff not in {"kolay", "orta", "zor"}:
            diff = "orta"

        target = (path_or_name or "").strip()
        if not target and _LAST_DOC_PATH is not None and not (topic or "").strip():
            target = str(_LAST_DOC_PATH)

        doc: DocumentData | None = None
        if target:
            try:
                doc = load_document(target)
            except Exception as exc:
                return str(exc)

        if doc is None and not (topic or "").strip():
            return "Quiz başlatmak için bir belge adı/yolu veya konu belirt."

        name = doc.path.name if doc else topic.strip()
        _ACTIVE_QUIZ = QuizSession(
            doc_name=name,
            doc_path=str(doc.path) if doc else "",
            total_questions=total,
            difficulty=diff,
            topic=(topic or "").strip(),
        )
        excerpt = _quiz_excerpt(doc, 1, max_chars=3200) if doc else ""
        source_block = f"\n\nKaynak Metin:\n{excerpt}" if excerpt else f"\nKonu: {topic.strip()}"
        return (
            f"Quiz başlatıldı: {name} | Toplam {total} soru | Zorluk: {diff}.\n"
            f"Kurallar: Her turda SADECE 1 soru sor, kullanıcının sözlü cevabını bekle, cevabı önden verme. "
            f"Her cevap sonrası `study_quiz(action='record', correct=...)` çağır.\n"
            f"Şimdi 1/{total}. soruyu sor.{source_block}"
        )

    return f"Bilinmeyen quiz eylemi: {action}. Desteklenenler: start, record, status, stop."
