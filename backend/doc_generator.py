import os
from pathlib import Path
from typing import Dict, List, Tuple, Optional

import google.generativeai as genai
from dotenv import load_dotenv

from github_fetch import RepoFile
from youtube_fetch import YouTubeVideo


class AIServiceError(Exception):
    pass


# -------------------------------------------------
# Load .env
# -------------------------------------------------
project_root = Path(__file__).resolve().parents[1]
load_dotenv(project_root / ".env", override=True)


# -------------------------------------------------
# Gemini Setup (google-genai)
# -------------------------------------------------
def _configure_gemini() -> str:
    """
    Configure Gemini client using API key from .env.

    We keep this in one place so every module uses the same logic.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise AIServiceError(
            "GEMINI_API_KEY is missing.\n\n"
            f"Expected .env at: {project_root / '.env'}\n"
            "Fix: put `GEMINI_API_KEY=...` in that file, then fully stop and restart the backend."
        )

    genai.configure(api_key=api_key)
    return api_key


def _normalize_model_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return ""
    # google-generativeai often lists models as "models/<name>"
    if name.startswith("models/"):
        return name
    return name


def _gemini_model_candidates() -> List[str]:
    """
    Model preference list.

    Note: Some keys/accounts no longer expose gemini-1.5-flash. We still keep it
    as a preferred candidate for compatibility with the assignment spec, but we
    automatically fall back to models that are actually available for the key.
    """
    env_model = _normalize_model_name(os.getenv("GEMINI_MODEL") or "")
    candidates: List[str] = []
    if env_model:
        candidates.append(env_model)

    # Spec asks for gemini-1.5-flash, but it may not exist for some keys.
    candidates += [
        "models/gemini-1.5-flash",
        "gemini-1.5-flash",
        # Practical free-tier fallbacks (commonly available):
        "models/gemini-2.5-flash",
        "gemini-2.5-flash",
        "models/gemini-2.0-flash",
        "gemini-2.0-flash",
        "models/gemini-flash-latest",
        "gemini-flash-latest",
    ]

    # De-duplicate while preserving order
    seen = set()
    out: List[str] = []
    for m in candidates:
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def _available_generate_models() -> List[str]:
    """
    Query the API once to learn which models support generateContent.
    """
    try:
        models = []
        for m in genai.list_models():
            methods = getattr(m, "supported_generation_methods", []) or []
            if "generateContent" in methods:
                models.append(getattr(m, "name", ""))
        return [m for m in models if m]
    except Exception:
        # If listing fails, we will still try candidates in order.
        return []


def generate_text(prompt: str) -> str:
    """
    Reusable text generation function.

    Keeps output consistent across all modules.
    """
    if not prompt or not prompt.strip():
        raise AIServiceError("Prompt is empty.")

    _configure_gemini()

    available = set(_available_generate_models())
    last_err: Exception | None = None

    for model_name in _gemini_model_candidates():
        # If we could list models, skip ones that are definitely unavailable.
        if available and model_name.startswith("models/") and model_name not in available:
            continue

        try:
            model = genai.GenerativeModel(model_name)
            resp = model.generate_content(prompt)
            text = (getattr(resp, "text", "") or "").strip()
            if text:
                return text
            last_err = AIServiceError(f"Gemini returned empty response for model: {model_name}")
        except Exception as e:
            last_err = e
            continue

    raise AIServiceError(f"Gemini error: {last_err}")


def _safe_slice(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n\n[Truncated due to size]"


def _language_stats(paths: List[str]) -> Tuple[Dict[str, int], List[str]]:
    """
    Basic language detection by file extension.

    Returns:
      - extension->count
      - top extensions as a list (sorted desc)
    """
    counts: Dict[str, int] = {}
    for p in paths:
        ext = ("." + p.split(".")[-1].lower()) if "." in p else ""
        if not ext:
            continue
        counts[ext] = counts.get(ext, 0) + 1

    top = sorted(counts.keys(), key=lambda k: counts[k], reverse=True)
    return counts, top


def _structure_hints(paths: List[str], max_lines: int = 60) -> str:
    """
    Give Gemini a compact "tree-like" view of the project structure.
    """
    # Normalize and sort for stable structure output
    clean = [p.replace("\\", "/").strip("/") for p in paths if p]
    clean.sort()
    if not clean:
        return ""

    if len(clean) > max_lines:
        clean = clean[:max_lines] + ["... (truncated)"]
    return "\n".join(f"- {p}" for p in clean)


# -------------------------------------------------
# MODULE 1: Repo Documentation
# -------------------------------------------------
def _detail_instructions(mode: str) -> str:
    mode = (mode or "").strip().lower()
    if mode == "short":
        return (
            "- Keep the output short (aim ~200-350 words total)\n"
            "- Focus only on the most important points\n"
        )
    return "- Be detailed but avoid repetition\n"


def _output_language_instructions(output_language: str, source_language_hint: Optional[str] = None) -> str:
    """
    output_language:
      - "auto" -> use source language if known, else choose based on text, else English
      - "english" | "hindi" | "marathi"
    """
    ol = (output_language or "").strip().lower() or "auto"
    if ol == "english":
        return "- Write the entire output in English.\n"
    if ol == "hindi":
        return "- Write the entire output in Hindi (हिन्दी).\n"
    if ol == "marathi":
        return "- Write the entire output in Marathi (मराठी).\n"

    hint = (source_language_hint or "").strip()
    if hint:
        return (
            f"- Output language: AUTO.\n"
            f"- The source language hint is: {hint}\n"
            f"- Write the output in the SAME language as the source.\n"
            f"- If the hint is unreliable, infer from the text; if still unsure, default to English.\n"
        )
    return (
        "- Output language: AUTO.\n"
        "- Infer the main language from the input text and write in the same language.\n"
        "- If unsure, default to English.\n"
    )


def generate_repo_documentation(
    repo_url: str,
    files: List[RepoFile],
    mode: str = "detailed",
    output_language: str = "auto",
) -> str:

    if (os.getenv("USE_FAKE_AI") or "").strip().lower() in {"1", "true", "yes"}:
        file_list = "\n".join(f"- {f.path} ({len(f.content)} chars)" for f in files)
        return (
            "DEMO MODE (USE_FAKE_AI enabled)\n\n"
            f"Repository: {repo_url}\n\n"
            "Files scanned:\n"
            f"{file_list}"
        )

    payload_parts = []
    for f in files:
        payload_parts.append(f"FILE: {f.path}\n---\n{f.content}\n")

    code_bundle = _safe_slice("\n".join(payload_parts), 140_000)
    all_paths = [f.path for f in files]
    counts, top_exts = _language_stats(all_paths)
    structure = _structure_hints(all_paths)

    lang_lines = "\n".join([f"- {k}: {counts[k]} files" for k in top_exts]) if counts else "- (unknown)"

    prompt = f"""
You are an Agentic AI that analyzes a GitHub repository and writes clean structured documentation.

Repository: {repo_url}

## Task
1) Summarize what the project does (high level).
2) List languages used and where (by file paths / folders).
3) Explain the project structure (key folders/files and their roles).
4) List key features / capabilities.
5) If this repository is reused/extended, suggest improvements and updates (tests, docs, security, performance, refactors).
6) Add a final section: `## Summary` with 3-6 bullets (most important takeaways).

## Observed file extensions (from scanned files)
{lang_lines}

## Partial structure (from scanned files)
{structure}

## Output format (STRICT)
- Use headings starting with `##`
- Use bullet points with `- `
- Keep it beginner friendly and practical
{_detail_instructions(mode)}
{_output_language_instructions(output_language)}

CODE:
{code_bundle}
"""

    return generate_text(prompt)


# -------------------------------------------------
# MODULE 2: Code Explanation
# -------------------------------------------------
def explain_code(
    code_text: str,
    filename: str,
    mode: str = "detailed",
    output_language: str = "auto",
) -> str:

    if not code_text.strip():
        raise AIServiceError("Uploaded file is empty.")

    if (os.getenv("USE_FAKE_AI") or "").strip().lower() in {"1", "true", "yes"}:
        return f"DEMO MODE\n\nFile: {filename}\n\n{code_text[:1000]}"

    code_text = _safe_slice(code_text, 90_000)

    prompt = f"""
You are a beginner-friendly programming tutor.

File: {filename}

## Output format (STRICT)
- Use headings starting with `##`
- Use bullet points with `- `
{_detail_instructions(mode)}
{_output_language_instructions(output_language)}

## Include
- Simple explanation of what the code does
- Functions/methods used (name + purpose + inputs/outputs)
- Collections used (List/Map/Dict/Set/Array, etc.) and how they are used
- Logic explanation + algorithm steps (if any)
- Beginner-friendly summary
- Possible improvements (readability, edge cases, performance)
 - Add a final section: `## Summary` with 3-6 bullets

CODE:
{code_text}
"""

    return generate_text(prompt)


# -------------------------------------------------
# MODULE 3: PDF Summary
# -------------------------------------------------
def summarize_pdf(
    text: str,
    filename: str,
    mode: str = "detailed",
    output_language: str = "auto",
) -> str:

    if not text.strip():
        raise AIServiceError("No text extracted from PDF.")

    if (os.getenv("USE_FAKE_AI") or "").strip().lower() in {"1", "true", "yes"}:
        return f"DEMO MODE\n\n{text[:1000]}"

    text = _safe_slice(text, 120_000)

    prompt = f"""
You are an assistant that summarizes PDFs for beginners.

File: {filename}

## Output format (STRICT)
- Use headings starting with `##`
- Use bullet points with `- `
{_detail_instructions(mode)}
{_output_language_instructions(output_language)}

## Provide
- Short summary
- Key points
- Easy explanation of the content
 - Add a final section: `## Summary` with 3-6 bullets

TEXT:
{text}
"""

    return generate_text(prompt)


def summarize_document(
    text: str,
    filename: str,
    mode: str = "detailed",
    output_language: str = "auto",
) -> str:
    text = _safe_slice(text or "", 140_000)
    if not text.strip():
        raise AIServiceError("No text extracted from document.")

    prompt = f"""
You are an assistant that creates beginner-friendly documentation from documents (txt/docx/pptx/etc).

File: {filename}

## Output format (STRICT)
- Use headings starting with `##`
- Use bullet points with `- `
{_detail_instructions(mode)}
{_output_language_instructions(output_language)}

## Provide
- What this document is about
- Important points
- If it looks like slides, summarize slide-by-slide topics
- Add a final section: `## Summary` with 3-6 bullets

TEXT:
{text}
"""
    return generate_text(prompt)


# -------------------------------------------------
# MODULE 4: YouTube Video Summary
# -------------------------------------------------
def summarize_youtube_video(
    video: YouTubeVideo,
    transcript_text: str | None,
    mode: str = "detailed",
    output_language: str = "auto",
    source_language_hint: Optional[str] = None,
) -> str:
    transcript = transcript_text or ""
    transcript = _safe_slice(transcript, 90_000) if transcript else ""

    transcript_note = (
        "Transcript: available (best quality summary)\n"
        if transcript
        else "Transcript: NOT available. Summarize using only title/description (may be less accurate).\n"
    )

    prompt = f"""
You are an assistant that summarizes YouTube videos for learners.

Video URL: {video.url}
Title: {video.title}
Channel: {video.channel_title}
Published: {video.published_at}

## Input notes
{transcript_note}

## Output format (STRICT)
- Use headings starting with `##`
- Use bullet points with `- `
{_detail_instructions(mode)}
{_output_language_instructions(output_language, source_language_hint=source_language_hint)}

## Include
- Short summary of the whole video
- Key topics covered (ordered)
- Key takeaways / lessons
- If transcript is present, include a simple "video outline" (sections)
- Add a final section: `## Summary` with 3-6 bullets

## Description (may include links)
{_safe_slice(video.description, 12_000)}

## Transcript (if available)
{transcript}
"""

    return generate_text(prompt)