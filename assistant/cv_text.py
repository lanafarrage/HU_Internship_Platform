"""Pull plain text out of an uploaded CV so the AI can read it.

DOCX is read with the standard library. PDF needs the optional `pypdf`
package; without it, PDFs are skipped and the AI works from the profile only.
"""
import logging
import re
import zipfile
from xml.etree import ElementTree

logger = logging.getLogger(__name__)

MAX_CHARS = 2500
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_text(file):
    with zipfile.ZipFile(file) as archive:
        xml = archive.read("word/document.xml")
    root = ElementTree.fromstring(xml)
    paragraphs = []
    for paragraph in root.iter(f"{WORD_NS}p"):
        text = "".join(node.text or "" for node in paragraph.iter(f"{WORD_NS}t"))
        if text.strip():
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _pdf_text(file):
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    reader = PdfReader(file)
    parts = []
    for page in reader.pages[:4]:
        parts.append(page.extract_text() or "")
        if sum(len(p) for p in parts) > MAX_CHARS:
            break
    return "\n".join(parts)


def extract_cv_text(field_file):
    """Text of a StudentProfile.cv file, shortened, or "" if unavailable."""
    if not field_file:
        return ""
    name = field_file.name.lower()
    try:
        with field_file.open("rb") as handle:
            if name.endswith(".docx"):
                text = _docx_text(handle)
            elif name.endswith(".pdf"):
                text = _pdf_text(handle)
            else:
                return ""
    except Exception:              # a broken or missing file must never break the page
        logger.warning("Could not read CV %s", field_file.name, exc_info=True)
        return ""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:MAX_CHARS]
