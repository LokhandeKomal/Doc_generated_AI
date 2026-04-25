import os
import socket
import sys
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_cors import CORS

from github_fetch import GitHubFetchError, fetch_repo_code_files
from doc_generator import (
    AIServiceError,
    explain_code,
    generate_repo_documentation,
    summarize_pdf,
    summarize_youtube_video,
)
from pdf_handler import PDFExtractionError, extract_text_from_pdf
from file_handler import DocumentExtractionError, extract_document_text
from youtube_fetch import YouTubeFetchError, fetch_video_metadata, try_fetch_transcript


# -------------------------------------------------
# Load .env from project root
# -------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(_PROJECT_ROOT / ".env", override=True)


# -------------------------------------------------
# Flask setup
# -------------------------------------------------
app = Flask(__name__)
CORS(app)


def _json_error(message: str, status: int = 400):
    return jsonify({"error": message}), status


def _is_youtube_url(url: str) -> bool:
    low = (url or "").strip().lower()
    return "youtube.com" in low or "youtu.be" in low


def _detect_action(repo_url: str, youtube_url: str, uploaded_filename: str) -> str:
    """
    Agent decision logic:
      - GitHub URL → Repo documentation
      - YouTube URL → Video summary
      - .py/.java → Code explanation
      - .pdf → PDF summary
      - .txt/.md/.docx/.pptx → Document summary
    """
    if repo_url:
        return "github"

    if youtube_url:
        return "youtube"

    if uploaded_filename:
        low = uploaded_filename.lower()
        if low.endswith(".pdf"):
            return "pdf"
        if low.endswith(".py") or low.endswith(".java"):
            return "code"
        if low.endswith(".txt") or low.endswith(".md") or low.endswith(".docx") or low.endswith(".pptx"):
            return "document"

    return "unknown"


# -------------------------------------------------
# Routes
# -------------------------------------------------
@app.post("/generate")
def generate():
    repo_url = (request.form.get("repo_url") or "").strip()
    youtube_url = (request.form.get("youtube_url") or "").strip()
    mode = (request.form.get("mode") or "").strip().lower() or "detailed"
    output_language = (request.form.get("output_language") or "").strip().lower() or "auto"
    file = request.files.get("file")
    filename = (file.filename if file else "") or ""

    # Allow user to paste a YouTube link into the repo field by mistake
    if repo_url and _is_youtube_url(repo_url) and not youtube_url:
        youtube_url, repo_url = repo_url, ""

    action = _detect_action(repo_url, youtube_url, filename)
    if action == "unknown":
        return _json_error(
            "Provide a GitHub repo URL, a YouTube URL, or upload a .py/.java/.pdf file.", 400
        )

    try:
        if action == "github":
            files = fetch_repo_code_files(repo_url)
            result = generate_repo_documentation(repo_url, files, mode=mode, output_language=output_language)
            return jsonify({"result": result})

        if action == "youtube":
            meta = fetch_video_metadata(youtube_url)
            transcript, lang_code = try_fetch_transcript(meta.video_id)
            source_hint = f"YouTube transcript language_code: {lang_code}" if lang_code else None
            result = summarize_youtube_video(
                meta,
                transcript_text=transcript,
                mode=mode,
                output_language=output_language,
                source_language_hint=source_hint,
            )
            return jsonify({"result": result})

        if action == "code":
            if not file:
                return _json_error("No file uploaded.", 400)

            content = file.read()
            if not content:
                return _json_error("Uploaded file is empty.", 400)

            try:
                code_text = content.decode("utf-8")
            except UnicodeDecodeError:
                code_text = content.decode("latin-1", errors="replace")

            result = explain_code(code_text, filename=filename, mode=mode, output_language=output_language)
            return jsonify({"result": result})

        if action == "pdf":
            if not file:
                return _json_error("No file uploaded.", 400)

            pdf_bytes = file.read()
            text = extract_text_from_pdf(pdf_bytes)
            result = summarize_pdf(text, filename=filename, mode=mode, output_language=output_language)
            return jsonify({"result": result})

        if action == "document":
            if not file:
                return _json_error("No file uploaded.", 400)

            data = file.read()
            doc = extract_document_text(data, filename=filename)
            from doc_generator import summarize_document

            result = summarize_document(
                doc.text, filename=doc.filename, mode=mode, output_language=output_language
            )
            return jsonify({"result": result})

        return _json_error("Unhandled action.", 500)

    except GitHubFetchError as e:
        return _json_error(str(e), 400)
    except PDFExtractionError as e:
        return _json_error(str(e), 400)
    except DocumentExtractionError as e:
        return _json_error(str(e), 400)
    except YouTubeFetchError as e:
        return _json_error(str(e), 400)
    except AIServiceError as e:
        return _json_error(str(e), 502)
    except Exception as e:
        return _json_error(f"Server error: {e}", 500)


@app.get("/health")
def health():
    # Reload .env so changes show up without restart
    load_dotenv(_PROJECT_ROOT / ".env", override=True)
    key_present = bool((os.getenv("GEMINI_API_KEY") or "").strip())
    yt_key_present = bool((os.getenv("YOUTUBE_API_KEY") or "").strip())
    fake_mode = (os.getenv("USE_FAKE_AI") or "").strip() in {"1", "true", "yes"}
    return jsonify(
        {
            "ok": True,
            "gemini_key_present": key_present,
            "youtube_key_present": yt_key_present,
            "fake_mode": fake_mode,
        }
    )


# -------------------------------------------------
# Run server
# -------------------------------------------------
if __name__ == "__main__":
    host = "127.0.0.1"
    preferred_port = int(os.getenv("PORT", "5000"))

    def _port_available(h: str, p: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((h, p))
            except OSError:
                return False
            return True

    if not _port_available(host, preferred_port):
        print(
            f"Port {preferred_port} is already in use.\n"
            f"Stop the other process or set PORT to a free port.\n"
            f"Example: set PORT=5001"
        )
        sys.exit(1)

    app.run(host=host, port=preferred_port, debug=True)