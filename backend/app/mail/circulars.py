"""Upload a circular (photo, scanned or text PDF, or text) so office replies can quote it.

Flow:  upload ──► extract text (PDF text layer; OCR for photos and scanned pages) ──► the AI splits it into the
circular's own sections and reads its title / dates (wording copied, never rewritten) ──► PENDING: staff read the
extracted text, correct it, and click Publish ──► written to the office's notices folder as <date>-<slug>.md,
used by the very next email (faq.load_notices is cached by file time).

Nothing an upload says is used for replies until a person has checked it and published it.
OCR runs on this machine (RapidOCR, offline), so a circular never leaves the university.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import yaml

from app.mail import faq as F

TEXT_EXT = {".txt", ".md"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
PDF_EXT = {".pdf"}
ALLOWED = TEXT_EXT | IMAGE_EXT | PDF_EXT
MAX_BYTES = 15 * 1024 * 1024
MAX_PAGES = 15

_ocr_engine = None
_ocr_lock = threading.Lock()


def _dirs(notices_dir: str) -> tuple[Path, Path, Path]:
    base = F._path(notices_dir)
    pending, originals, archived = base / "pending", base / "originals", base / "archived"
    for d in (pending, originals, archived):
        d.mkdir(parents=True, exist_ok=True)
    return pending, originals, archived


# ---------------------------------------------------------------- text extraction
def _ocr_image_bytes(data: bytes) -> str:
    """OCR one image; lines are re-joined in reading order (top to bottom, left to right)."""
    global _ocr_engine
    with _ocr_lock:
        if _ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _ocr_engine = RapidOCR()
        result, _ = _ocr_engine(data)
    if not result:
        return ""
    boxes = []
    for box, text, _score in result:
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        boxes.append((min(ys), max(ys), min(xs), text))
    boxes.sort(key=lambda b: (b[0], b[2]))
    lines: list[list[tuple]] = []
    for b in boxes:  # boxes whose vertical centre falls inside the current line's band join that line
        if lines:
            top, bottom = lines[-1][0][0], lines[-1][0][1]
            if (b[0] + b[1]) / 2 < bottom and (b[0] + b[1]) / 2 > top:
                lines[-1].append(b)
                continue
        lines.append([b])
    return "\n".join(" ".join(t for *_, t in sorted(line, key=lambda b: b[2])) for line in lines)


def extract_text(filename: str, data: bytes, ocr: Callable[[bytes], str] | None = None) -> tuple[str, str]:
    """(text, how): how is 'text', 'pdf text', 'OCR (photo)' or 'OCR (scanned PDF)'."""
    ocr = ocr or _ocr_image_bytes
    ext = Path(filename).suffix.lower()
    if ext in TEXT_EXT:
        return data.decode("utf-8", errors="replace"), "text"
    if ext in IMAGE_EXT:
        return ocr(data), "OCR (photo)"
    if ext in PDF_EXT:
        import pymupdf as fitz
        doc = fitz.open(stream=data, filetype="pdf")
        pages = [doc[i] for i in range(min(len(doc), MAX_PAGES))]
        text = "\n\n".join(p.get_text() for p in pages).strip()
        if len(text) >= 80:
            return text, "pdf text"
        return "\n\n".join(ocr(p.get_pixmap(dpi=200).tobytes("png")) for p in pages).strip(), "OCR (scanned PDF)"
    raise ValueError(f"Unsupported file type {ext or '(none)'}: use a photo (PNG/JPG), a PDF or a text file")


# ---------------------------------------------------------------- splitting into sections
STRUCTURE = """Below is the text of a university circular from the {team}, extracted from {how} (OCR may have small
errors). Split it into the circular's OWN sections and read its details.

Rules:
- Use the circular's own headings (e.g. "Reporting Time:", "Prohibited Items"). If a part has no heading, give it a
  short heading of 2-5 words describing it.
- COPY each section's text exactly as written. Do not summarise, rewrite, add or drop rules, dates, numbers or names.
  You may only fix obvious OCR letter errors (e.g. "Exarnination" -> "Examination") and join broken lines.
- Leave out letterhead, reference numbers, signatures, "Copy to" lists and page numbers.
- issued: the date the circular was issued (YYYY-MM-DD), or "" if not stated.
- valid_until: the last date it applies to (e.g. the last exam date), or "" if it is a standing rule.
- relates_to: a short phrase saying what it is about (e.g. "End-semester exams, December 2026").

Circular text:
\"\"\"
{text}
\"\"\""""
SCHEMA = ('{"title": "...", "relates_to": "...", "issued": "YYYY-MM-DD or empty", "valid_until": "YYYY-MM-DD or empty", '
          '"sections": [{"heading": "...", "text": "..."}]}')


def _words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def _iso(v) -> str:
    v = str(v or "").strip()
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        return ""


def structure(text: str, team: str, how: str, llm: Callable | None = None) -> dict:
    """Title, dates and sections. Every section is checked against the extracted text: a section whose words mostly
    don't appear in the source is flagged for staff (the AI may have rewritten it)."""
    if llm is None:
        from app.llm.llm_client import chat_json
        llm = lambda prompt: chat_json([{"role": "user", "content": prompt}], SCHEMA, max_tokens=3500)  # noqa: E731
    warnings: list[str] = []
    try:
        raw = llm(STRUCTURE.format(team=team, how=how, text=text[:12000]))
    except Exception as e:  # noqa: BLE001
        raw = {}
        warnings.append(f"The AI could not split the circular ({e}); it is kept as one section.")
    src = _words(text)
    compact = re.sub(r"[^a-z0-9]", "", text.lower())  # OCR often runs words together ("borrowor"): still the source
    sections = []
    for s in raw.get("sections") or []:
        h, t = str(s.get("heading") or "").strip().rstrip(":"), str(s.get("text") or "").strip()
        if not h or not t:
            continue
        w = _words(t)
        new = [x for x in w - src if x not in compact]
        if w and len(new) / len(w) > 0.15:
            warnings.append(f"Section “{h}”: some words are not in the original text. Compare it with the file before publishing.")
        sections.append({"heading": h[:80], "text": t})
    if not sections:
        sections = [{"heading": "Circular", "text": text.strip()}]
    if len(text) > 12000:
        warnings.append("The circular is long: only the first part was split. Check that nothing is missing.")
    if how.startswith("OCR"):
        warnings.append("Text was read from an image (OCR): check names, dates and numbers against the original.")
    return {"title": str(raw.get("title") or "").strip()[:200] or "Untitled circular",
            "relates_to": str(raw.get("relates_to") or "").strip()[:200],
            "issued": _iso(raw.get("issued")), "valid_until": _iso(raw.get("valid_until")),
            "sections": sections, "warnings": warnings}


# ---------------------------------------------------------------- pending uploads
def _pending_file(notices_dir: str, pid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", pid):
        raise ValueError("bad id")
    return _dirs(notices_dir)[0] / f"{pid}.json"


def _save(notices_dir: str, rec: dict) -> None:
    _pending_file(notices_dir, rec["id"]).write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")


def get_pending(notices_dir: str, pid: str) -> dict:
    f = _pending_file(notices_dir, pid)
    if not f.exists():
        raise KeyError(pid)
    return json.loads(f.read_text(encoding="utf-8"))


def process(notices_dir: str, pid: str, team: str, llm: Callable | None = None, ocr: Callable | None = None) -> dict:
    rec = get_pending(notices_dir, pid)
    try:
        data = (_dirs(notices_dir)[1] / rec["original"]).read_bytes()
        text, how = extract_text(rec["filename"], data, ocr=ocr)
        if len(text.strip()) < 20:
            raise ValueError("No readable text found. Try a clearer, straight photo or the PDF.")
        rec.update({"text": text, "how": how, **structure(text, team, how, llm=llm), "status": "ready"})
    except Exception as e:  # noqa: BLE001
        rec.update({"status": "failed", "error": str(e)})
    _save(notices_dir, rec)
    return rec


def upload(notices_dir: str, filename: str, data: bytes, team: str, user: str, background: bool = True,
           llm: Callable | None = None, ocr: Callable | None = None) -> dict:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED:
        raise ValueError(f"Unsupported file type {ext or '(none)'}: use a photo (PNG/JPG), a PDF or a text file")
    if len(data) > MAX_BYTES:
        raise ValueError("File is larger than 15 MB")
    pid = uuid.uuid4().hex
    original = f"{pid}{ext}"
    (_dirs(notices_dir)[1] / original).write_bytes(data)
    rec = {"id": pid, "filename": Path(filename).name, "original": original, "uploaded_by": user,
           "uploaded_at": datetime.now().isoformat(timespec="seconds"), "status": "processing"}
    _save(notices_dir, rec)
    if background:
        threading.Thread(target=process, args=(notices_dir, pid, team, llm, ocr), daemon=True, name="circular").start()
        return rec
    return process(notices_dir, pid, team, llm=llm, ocr=ocr)


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "circular"


def publish(notices_dir: str, pid: str, edited: dict, user: str) -> str:
    """Write the checked circular as a notice file. Returns its file name. From now on replies may quote it."""
    rec = get_pending(notices_dir, pid)
    if rec.get("status") != "ready":
        raise ValueError("This upload is not ready to publish")
    title = str(edited.get("title") or rec["title"]).strip()
    sections = [{"heading": str(s.get("heading") or "").strip().rstrip(":"), "text": str(s.get("text") or "").strip()}
                for s in (edited.get("sections") or rec["sections"])]
    sections = [s for s in sections if s["heading"] and s["text"]]
    if not title or not sections:
        raise ValueError("A title and at least one section are needed")
    issued, valid = _iso(edited.get("issued", rec.get("issued"))), _iso(edited.get("valid_until", rec.get("valid_until")))
    after = edited.get("after_expiry") if edited.get("after_expiry") in ("skip", "warn") else "skip"
    meta = {"title": title, "relates_to": str(edited.get("relates_to", rec.get("relates_to")) or "").strip(),
            "issued": issued, "valid_until": valid, "after_expiry": after,
            "source_file": rec["filename"], "uploaded_by": rec["uploaded_by"], "published_by": user,
            "published_at": datetime.now().isoformat(timespec="seconds")}
    body = "\n\n".join(f"## {s['heading'].replace(chr(10), ' ')}\n{s['text']}" for s in sections)
    base = F._path(notices_dir)
    name = f"{issued or date.today().isoformat()}-{_slug(title)}.md"
    n = 2
    while (base / name).exists():
        name = f"{issued or date.today().isoformat()}-{_slug(title)}-{n}.md"
        n += 1
    (base / name).write_text("---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---\n" + body + "\n",
                             encoding="utf-8")
    _pending_file(notices_dir, pid).unlink()
    return name


def original_path(notices_dir: str, rec: dict) -> Path:
    return _dirs(notices_dir)[1] / Path(rec["original"]).name


def discard(notices_dir: str, pid: str) -> None:
    _pending_file(notices_dir, pid).unlink(missing_ok=True)


def archive(notices_dir: str, file: str) -> None:
    """Stop using a published circular (moved to archived/, never deleted)."""
    base = F._path(notices_dir)
    src = base / Path(file).name
    if src.suffix != ".md" or not src.is_file():
        raise KeyError(file)
    dest = _dirs(notices_dir)[2] / src.name
    src.replace(dest)


def listing(notices_dir: str) -> dict:
    pending_dir = _dirs(notices_dir)[0]
    pending = []
    for f in sorted(pending_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        r = json.loads(f.read_text(encoding="utf-8"))
        pending.append({k: r.get(k) for k in ("id", "filename", "uploaded_by", "uploaded_at", "status", "error", "title")})
    published = []
    for n in F.load_notices(notices_dir):
        state, warn = F.freshness(n)
        published.append({"file": n.file, "title": n.title, "relates_to": n.relates_to,
                          "issued": n.issued.isoformat() if n.issued else None,
                          "valid_until": n.valid_until.isoformat() if n.valid_until else None,
                          "in_use": state != "skip", "note": warn or ("Expired: no longer quoted" if state == "skip" else None),
                          "sections": [h for h, _ in n.sections]})
    return {"pending": pending, "published": published}
