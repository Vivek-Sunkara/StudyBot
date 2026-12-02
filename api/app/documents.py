import codecs
import io
import re
import unicodedata

import pymupdf
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

CHUNK_WORDS = 180
CHUNK_OVERLAP = 30
MIN_CHUNK_WORDS = 3

_LIGATURES = str.maketrans({
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    "\u00a0": " ", "\u200b": "", "\u00ad": "",
})
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HYPHEN_BREAK_RE = re.compile(r"(?<=[a-z])-[ \t]*\n[ \t]*(?=[a-z])")
_SENTENCE_RE = re.compile(r"(?<=[.!?\u0964\u0965])\s+")
_PARAGRAPH_RE = re.compile(r"\n\s*\n")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")


def clean(text):
    """Normalise raw extracted text without destroying paragraph structure."""
    text = unicodedata.normalize("NFC", text or "")
    text = text.translate(_LIGATURES)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_RE.sub(" ", text)
    text = _HYPHEN_BREAK_RE.sub("", text)  # "infor-\nmation" -> "information"
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _units(text, size):
    """Split text into sentence-sized word lists (never larger than `size` words)."""
    units = []
    for paragraph in _PARAGRAPH_RE.split(text):
        paragraph = " ".join(paragraph.split())
        if not paragraph:
            continue
        for sentence in _SENTENCE_RE.split(paragraph):
            words = sentence.split()
            for start in range(0, len(words), size):
                units.append(words[start:start + size])
    return units


def chunks(text, page=0, size=CHUNK_WORDS, overlap=CHUNK_OVERLAP, section=""):
    """Sentence-aware chunking with sentence-level overlap.

    Chunks never cut a sentence in half (unless one sentence is longer than
    `size` words) so retrieved passages and fallback answers read naturally.
    """
    size = max(1, int(size))
    overlap = max(0, min(int(overlap), size // 2))
    units = _units(clean(text), size)
    result = []
    i, n = 0, len(units)
    while i < n:
        j, count = i, 0
        while j < n and (count == 0 or count + len(units[j]) <= size):
            count += len(units[j])
            j += 1
        words = [word for unit in units[i:j] for word in unit]
        value = " ".join(words).strip()
        if len(words) >= MIN_CHUNK_WORDS and any(ch.isalpha() for ch in value):
            result.append({"page": page, "section": section, "content": value})
        if j >= n:
            break
        k, back = j, 0
        while k > i + 1 and back + len(units[k - 1]) <= overlap:
            k -= 1
            back += len(units[k])
        i = max(k, i + 1)
    return result


def _sectioned_chunks(blocks, page=0):
    result = []
    for section, texts in blocks:
        body = "\n\n".join(t for t in texts if t and t.strip())
        if body.strip():
            result.extend(chunks(body, page, section=section))
    return result


def _extract_pdf(data):
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ValueError("The PDF could not be opened. It may be corrupted.") from exc
    try:
        if doc.needs_pass:
            raise ValueError("The PDF is password-protected.")
        result = []
        for index, page in enumerate(doc):
            # sort=True restores natural reading order for multi-column layouts
            result.extend(chunks(page.get_text("text", sort=True), index + 1))
        if not result:
            raise ValueError(
                "No extractable text found. The PDF may be a scanned image; run OCR first."
            )
        return result
    finally:
        doc.close()


def _table_text(table):
    lines = []
    for row in table.rows:
        cells = []
        for cell in row.cells:
            value = " ".join(cell.text.split())
            if value and (not cells or cells[-1] != value):  # merged cells repeat
                cells.append(value)
        if cells:
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _extract_docx(data):
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise ValueError("The DOCX file could not be opened. It may be corrupted.") from exc
    blocks = []
    section, texts = "", []
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(child, doc)
            text = paragraph.text.strip()
            if not text:
                continue
            try:
                style = (paragraph.style.name or "").lower() if paragraph.style is not None else ""
            except Exception:
                style = ""
            if style.startswith(("heading", "title")):
                if texts:
                    blocks.append((section, texts))
                section, texts = text[:120], []
            texts.append(text)
        elif tag == "tbl":
            text = _table_text(Table(child, doc))
            if text:
                texts.append(text)
    if texts:
        blocks.append((section, texts))
    return _sectioned_chunks(blocks)


def _decode_text(data):
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def _extract_markdown(text):
    blocks = []
    section, texts = "", []
    for line in text.splitlines():
        match = _MD_HEADING_RE.match(line)
        if match:
            if texts:
                blocks.append((section, texts))
            section, texts = match.group(1).strip()[:120], [match.group(1).strip()]
        else:
            texts.append(line)
    if texts:
        blocks.append((section, ["\n".join(texts)]))
    return _sectioned_chunks(blocks)


def extract_document(data, suffix, filename):
    suffix = (suffix or "").lower()
    if suffix == ".pdf":
        return _extract_pdf(data)
    if suffix == ".docx":
        result = _extract_docx(data)
    elif suffix == ".md":
        result = _extract_markdown(_decode_text(data))
    elif suffix == ".txt":
        result = chunks(_decode_text(data))
    else:
        raise ValueError(f"Unsupported document type: {suffix or 'unknown'}")
    if not result:
        raise ValueError(f"No readable text found in {filename}.")
    return result