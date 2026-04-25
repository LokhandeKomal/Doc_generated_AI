import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import requests


GITHUB_API_BASE = "https://api.github.com"


class GitHubFetchError(Exception):
    pass


def _parse_github_repo_url(url: str) -> Tuple[str, str]:
    """
    Accepts URLs like:
      - https://github.com/owner/repo
      - https://github.com/owner/repo/
      - https://github.com/owner/repo.git
    """
    if not url or not isinstance(url, str):
        raise GitHubFetchError("GitHub URL is empty.")

    url = url.strip()
    m = re.match(r"^https?://github\.com/([^/]+)/([^/#?]+)", url, re.IGNORECASE)
    if not m:
        raise GitHubFetchError("Invalid GitHub repository URL.")

    owner = m.group(1).strip()
    repo = m.group(2).strip()
    if repo.endswith(".git"):
        repo = repo[:-4]

    if not owner or not repo:
        raise GitHubFetchError("Invalid GitHub repository URL.")

    return owner, repo


def _github_headers(include_auth: bool = True) -> Dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "doc-agent-project",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if include_auth and token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _get_json(url: str, params: Optional[dict] = None) -> dict:
    try:
        r = requests.get(url, headers=_github_headers(include_auth=True), params=params, timeout=30)
    except requests.RequestException as e:
        raise GitHubFetchError(f"GitHub request failed: {e}") from e

    # If token is invalid/expired, retry once without auth so public repos still work.
    if r.status_code == 401 and os.getenv("GITHUB_TOKEN", "").strip():
        try:
            r = requests.get(url, headers=_github_headers(include_auth=False), params=params, timeout=30)
        except requests.RequestException as e:
            raise GitHubFetchError(f"GitHub request failed: {e}") from e

    if r.status_code == 404:
        raise GitHubFetchError("Repository not found (404).")
    if r.status_code == 401:
        raise GitHubFetchError(
            "GitHub API error (401 Unauthorized). "
            "Your `GITHUB_TOKEN` is missing/invalid/expired. "
            "Fix: remove `GITHUB_TOKEN` from `.env` for public repos, or create a new GitHub token and paste it into `.env`."
        )
    if r.status_code == 403:
        # Could be rate limit or forbidden
        msg = r.json().get("message") if r.headers.get("content-type", "").startswith("application/json") else None
        raise GitHubFetchError(msg or "GitHub API access forbidden (403). Possibly rate limited.")
    if not r.ok:
        raise GitHubFetchError(f"GitHub API error ({r.status_code}).")

    try:
        return r.json()
    except ValueError as e:
        raise GitHubFetchError("GitHub API returned invalid JSON.") from e


def _get_text(url: str) -> str:
    try:
        r = requests.get(url, headers=_github_headers(include_auth=True), timeout=30)
    except requests.RequestException as e:
        raise GitHubFetchError(f"GitHub download failed: {e}") from e

    if r.status_code == 401 and os.getenv("GITHUB_TOKEN", "").strip():
        try:
            r = requests.get(url, headers=_github_headers(include_auth=False), timeout=30)
        except requests.RequestException as e:
            raise GitHubFetchError(f"GitHub download failed: {e}") from e

    if not r.ok:
        raise GitHubFetchError(f"GitHub download failed ({r.status_code}).")
    return r.text


@dataclass
class RepoFile:
    path: str
    content: str


def fetch_repo_code_files(
    repo_url: str,
    exts: Tuple[str, ...] = (
        ".py",
        ".java",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".json",
        ".md",
        ".yml",
        ".yaml",
        ".toml",
        ".ini",
        ".txt",
        ".html",
        ".css",
    ),
    max_files: int = 40,
    max_tree_entries: int = 8000,
    max_file_chars: int = 40_000,
) -> List[RepoFile]:
    """
    Fetches a repo's tree via GitHub API and downloads matching text files.

    Safety limits:
      - max_files limits how many files are downloaded and sent to the LLM
      - max_file_chars truncates large files to keep payload reasonable
    """
    owner, repo = _parse_github_repo_url(repo_url)

    repo_meta = _get_json(f"{GITHUB_API_BASE}/repos/{owner}/{repo}")
    default_branch = repo_meta.get("default_branch") or "main"

    # Resolve the branch to a commit -> tree sha (more reliable than passing branch name as tree id).
    ref = _get_json(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/ref/heads/{default_branch}")
    commit_sha = (ref.get("object") or {}).get("sha")
    if not commit_sha:
        raise GitHubFetchError("Could not resolve the default branch SHA.")

    commit = _get_json(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/commits/{commit_sha}")
    tree_sha = (commit.get("tree") or {}).get("sha")
    if not tree_sha:
        raise GitHubFetchError("Could not resolve the repository tree SHA.")

    tree = _get_json(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{tree_sha}", params={"recursive": "1"})
    entries = tree.get("tree", [])
    if not isinstance(entries, list) or not entries:
        raise GitHubFetchError("Could not read repository file tree.")
    if len(entries) > max_tree_entries:
        raise GitHubFetchError(
            f"Repository is too large to scan safely ({len(entries)} entries). "
            f"Try a smaller repo or fork a smaller subset."
        )

    matches: List[str] = []
    for e in entries:
        if e.get("type") != "blob":
            continue
        path = e.get("path", "")
        if not path:
            continue
        low = path.lower()
        if any(low.endswith(ext) for ext in exts):
            matches.append(path)

    if not matches:
        raise GitHubFetchError(
            "No supported files found in this repository. "
            "Try a repo that contains common source files (.py, .java, .js, .ts, etc.)."
        )

    matches = matches[:max_files]

    files: List[RepoFile] = []
    for path in matches:
        content_meta = _get_json(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{path}",
            params={"ref": default_branch},
        )
        download_url = content_meta.get("download_url")
        if not download_url:
            continue
        content = _get_text(download_url)
        if len(content) > max_file_chars:
            content = content[:max_file_chars] + "\n\n[Truncated due to size]"
        files.append(RepoFile(path=path, content=content))

    if not files:
        raise GitHubFetchError("Matched files but could not download any content.")

    return files

