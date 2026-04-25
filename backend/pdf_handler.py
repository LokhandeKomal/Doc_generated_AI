from io import BytesIO

from PyPDF2 import PdfReader


class PDFExtractionError(Exception):
    pass


def extract_text_from_pdf(pdf_bytes: bytes, max_chars: int = 120_000) -> str:
    """
    Extracts text from a PDF (best-effort).

    max_chars prevents sending extremely large payloads to the LLM.
    """
    if not pdf_bytes:
        raise PDFExtractionError("Empty PDF file.")

    try:
        reader = PdfReader(BytesIO(pdf_bytes))
    except Exception as e:
        raise PDFExtractionError(f"Failed to read PDF: {e}") from e

    parts = []
    for page in reader.pages:
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        if txt.strip():
            parts.append(txt)

    text = "\n\n".join(parts).strip()
    if not text:
        raise PDFExtractionError("No extractable text found in the PDF.")

    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Truncated due to size]"

    return text

