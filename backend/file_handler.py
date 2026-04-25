from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from typing import Optional


class DocumentExtractionError(Exception):
    pass


@dataclass
class ExtractedDocument:
    filename: str
    filetype: str
    text: str


def _ext(filename: str) -> str:
    name = (filename or "").lower().strip()
    if "." not in name:
        return ""
    return "." + name.split(".")[-1]


def extract_text_from_txt(data: bytes, max_chars: int = 200_000) -> str:
    if not data:
        raise DocumentExtractionError("Empty text file.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1", errors="replace")
    text = text.strip()
    if not text:
        raise DocumentExtractionError("No text found in file.")
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Truncated due to size]"
    return text


def extract_text_from_docx(data: bytes, max_chars: int = 200_000) -> str:
    if not data:
        raise DocumentExtractionError("Empty DOCX file.")
    try:
        from docx import Document  # type: ignore
    except Exception as e:
        raise DocumentExtractionError("Missing dependency: python-docx") from e

    try:
        doc = Document(BytesIO(data))
    except Exception as e:
        raise DocumentExtractionError(f"Failed to read DOCX: {e}") from e

    parts = []
    for p in getattr(doc, "paragraphs", []) or []:
        t = (p.text or "").strip()
        if t:
            parts.append(t)
    text = "\n".join(parts).strip()
    if not text:
        raise DocumentExtractionError("No extractable text found in the DOCX.")
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Truncated due to size]"
    return text


def extract_text_from_pptx(data: bytes, max_chars: int = 200_000) -> str:
    if not data:
        raise DocumentExtractionError("Empty PPTX file.")
    try:
        from pptx import Presentation  # type: ignore
    except Exception as e:
        raise DocumentExtractionError("Missing dependency: python-pptx") from e

    try:
        prs = Presentation(BytesIO(data))
    except Exception as e:
        raise DocumentExtractionError(f"Failed to read PPTX: {e}") from e

    parts = []
    for slide in prs.slides:
        for shape in slide.shapes:
            txt = getattr(shape, "text", None)
            if isinstance(txt, str) and txt.strip():
                parts.append(txt.strip())
    text = "\n\n".join(parts).strip()
    if not text:
        raise DocumentExtractionError("No extractable text found in the PPTX.")
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Truncated due to size]"
    return text


def extract_document_text(data: bytes, filename: str) -> ExtractedDocument:
    ext = _ext(filename)

    if ext in {".txt", ".md", ".csv", ".log"}:
        return ExtractedDocument(filename=filename, filetype=ext, text=extract_text_from_txt(data))
    if ext == ".docx":
        return ExtractedDocument(filename=filename, filetype=ext, text=extract_text_from_docx(data))
    if ext == ".pptx":
        return ExtractedDocument(filename=filename, filetype=ext, text=extract_text_from_pptx(data))

    raise DocumentExtractionError(
        f"Unsupported file type: {ext or '(no extension)'}. "
        "Supported: .pdf, .py, .java, .txt, .md, .docx, .pptx"
    )

