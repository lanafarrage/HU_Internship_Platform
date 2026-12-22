"""File-format checks shared by the portal and upload APIs."""
import re
import zipfile

from django.core.exceptions import ValidationError

PDF_HEADER = re.compile(rb"%PDF-(?:1\.[0-7]|2\.0)(?:\r\n?|\n)")
DOCX_MAX_UNCOMPRESSED = 32 * 1024 * 1024
MAX_CV_SIZE = 5 * 1024 * 1024


def _is_pdf(file):
    if not PDF_HEADER.match(file.read(12)):
        return False
    file.seek(max(0, file.size - 1024))
    return file.read(1024).rstrip().endswith(b"%%EOF")


def _is_docx(file):
    with zipfile.ZipFile(file) as archive:
        members = archive.infolist()
        return (
            {"[Content_Types].xml", "word/document.xml"}.issubset(archive.namelist())
            and sum(member.file_size for member in members) <= DOCX_MAX_UNCOMPRESSED
            and not any(member.flag_bits & 1 for member in members)
        )


def validate_upload(file, *, max_bytes, allow_docx=False):
    if not file or not hasattr(file, "content_type"):
        return file
    label = "PDF or DOCX" if allow_docx else "PDF"
    filename = file.name.lower()
    if not filename.endswith((".pdf", ".docx") if allow_docx else (".pdf",)):
        raise ValidationError("CV must be a PDF or DOCX file." if allow_docx else "Upload a PDF file.")
    if file.size > max_bytes:
        raise ValidationError(f"The file must be {max_bytes // 1024**2} MB or smaller.")
    try:
        file.seek(0)
        valid = _is_pdf(file) if filename.endswith(".pdf") else _is_docx(file)
    except (OSError, ValueError, zipfile.BadZipFile):
        valid = False
    finally:
        file.seek(0)
    if not valid:
        raise ValidationError(f"The file is unreadable or does not contain a valid {label} document.")
    return file
