"""
Course material for a subject: reading uploaded files into page-by-page text, and picking
the pages that matter for one lesson so the AI can use them (and cite "p. 42").
"""
import io
import math
import re
from collections import Counter
from typing import List, Optional

MAX_MATERIAL_BYTES = 50 * 1024 * 1024   # 50 MB per file
MAX_PAGES = 2000
TEXT_PART_CHARS = 3000                  # plain-text files are split into "parts" of about this size


class MaterialError(Exception):
    """A problem with an uploaded file, in plain words."""


def _clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def read_pdf(data: bytes) -> List[dict]:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise MaterialError("Reading PDFs needs the pypdf package: in the test_backend folder run 'uv add pypdf', then restart the backend.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise MaterialError("This PDF is password-protected. Remove the password and upload it again.")
        if len(reader.pages) > MAX_PAGES:
            raise MaterialError(f"This PDF has more than {MAX_PAGES} pages. Upload the chapters you need instead.")
        try:
            labels = list(reader.page_labels)  # the page numbers printed in the book, when the PDF has them
        except Exception:
            labels = []
        pages = []
        for i, page in enumerate(reader.pages):
            try:
                text = _clean(page.extract_text() or "")
            except Exception:
                text = ""
            label = labels[i] if i < len(labels) and labels[i] else str(i + 1)
            pages.append({"label": str(label), "text": text})
    except MaterialError:
        raise
    except Exception:
        raise MaterialError("This PDF couldn't be read. It may be damaged.")
    if not any(p["text"] for p in pages):
        raise MaterialError("No text was found in this PDF. It may be scanned images; upload a PDF with selectable text.")
    return pages


def read_text(data: bytes) -> List[dict]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    text = _clean(text)
    if not text:
        raise MaterialError("This file is empty.")
    # Split on paragraph breaks into parts of roughly TEXT_PART_CHARS
    parts, current = [], ""
    for para in text.split("\n\n"):
        if current and len(current) + len(para) > TEXT_PART_CHARS:
            parts.append(current)
            current = ""
        current += ("\n\n" if current else "") + para
    if current:
        parts.append(current)
    return [{"label": f"part {i + 1}", "text": t} for i, t in enumerate(parts)]


def read_material(filename: str, content_type: Optional[str], data: bytes) -> tuple:
    """Returns (kind, pages) for an uploaded file, or raises MaterialError."""
    if not data:
        raise MaterialError("The file is empty.")
    name = (filename or "").lower()
    mime = (content_type or "").split(";")[0].strip().lower()
    if name.endswith(".pdf") or mime == "application/pdf":
        return "pdf", read_pdf(data)
    if name.endswith((".txt", ".md", ".markdown")) or mime in ("text/plain", "text/markdown"):
        return "text", read_text(data)
    raise MaterialError("That file type isn't supported. Upload a PDF, or a .txt / .md text file.")


# ----------------- picking the pages a lesson needs -----------------

# "page 42", "p. 42", "pages 10-12", "pg 7", plus Russian "страница 42" / "стр. 42" and Uzbek "42-sahifa" / "sahifa 42"
PAGE_REF = re.compile(
    r"(?:\b(?:pages?|pp?\.|pg\.?|стр\.?|страниц\w*|sahifa\w*)\s*(\d{1,4})(?:\s*(?:-|–|to|and|до|и)\s*(\d{1,4}))?)"
    r"|(?:\b(\d{1,4})\s*-?\s*(?:sahifa\w*|страниц\w*))",
    re.IGNORECASE,
)
WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)
STOPWORDS = set("""
this that with from have they will what when where which there their about would could should these those
then than them were been being into your just like some more very also only over such here because while
going know want think really right okay well yeah lets thing things look said says page pages
""".split())


def page_references(transcript: str) -> List[str]:
    """Page numbers mentioned in the lesson, in the order they were said (as strings)."""
    found = []
    for m in PAGE_REF.finditer(transcript):
        first, last, alone = m.group(1), m.group(2), m.group(3)
        start = first or alone
        if not start:
            continue
        a = int(start)
        b = int(last) if last else a
        if b < a or b - a > 10:  # "pages 10 to 300" is not a reading; keep only the first
            b = a
        found.extend(str(n) for n in range(a, b + 1))
    return list(dict.fromkeys(found))


def select_excerpts(transcript: str, materials: List[dict], budget_chars: int) -> str:
    """
    Picks the material pages most useful for this lesson, within budget_chars:
    1. pages the lecturer mentioned by number ("open page 42"), first;
    2. then the pages that share the most distinctive words with the lesson.
    materials = [{"filename": ..., "pages": [{"label", "text"}]}]. Returns "" when nothing fits.
    """
    if not materials or budget_chars <= 0:
        return ""
    all_pages = [(m["filename"], p) for m in materials for p in m.get("pages") or [] if p.get("text")]
    if not all_pages:
        return ""

    chosen, used = [], 0

    def take(entry) -> bool:
        nonlocal used
        if entry in chosen:
            return True
        filename, page = entry
        block_len = len(page["text"]) + len(filename) + 24
        if used + block_len > budget_chars:
            text = page["text"][: max(0, budget_chars - used - len(filename) - 40)]
            if len(text) < 300:
                return False
            entry = (filename, {"label": page["label"], "text": text + " …"})
            block_len = len(text) + len(filename) + 28
        chosen.append(entry)
        used += block_len
        return used < budget_chars

    # 1. Pages mentioned by number
    for ref in page_references(transcript):
        for entry in all_pages:
            if entry[1]["label"] == ref and not take(entry):
                return _format(chosen)

    # 2. Pages that share the lesson's distinctive words
    lesson_words = Counter(w.lower() for w in WORD.findall(transcript) if w.lower() not in STOPWORDS)
    if lesson_words:
        page_words = [set(w.lower() for w in WORD.findall(p["text"])) for _, p in all_pages]
        total = len(all_pages)
        df = Counter(w for words in page_words for w in words)
        scores = []
        for index, words in enumerate(page_words):
            score = sum(math.log(1 + count) * math.log(1 + total / df[w]) for w, count in lesson_words.items() if w in words)
            if score > 0:
                scores.append((score, index))
        for _, index in sorted(scores, reverse=True):
            if not take(all_pages[index]):
                break

    return _format(chosen)


def _format(chosen: List[tuple]) -> str:
    return "\n\n".join(f"[{filename}, page {page['label']}]\n{page['text']}" for filename, page in chosen)
