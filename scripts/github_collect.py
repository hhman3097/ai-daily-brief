#!/usr/bin/env python3
"""
Collect trending repositories from GitHub and check key repos.
Uses GitHub API with optional GITHUB_TOKEN for higher rate limits.

Authenticated mode: full coverage (all topics + all key repos).
Unauthenticated mode: reduced coverage (top 5 topics + top 5 repos).
Rate limit: 60 req/hr unauthenticated vs 5000 req/hr authenticated.
"""
import os
import sys
import json
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from typing import Optional


SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Key repositories to monitor for releases (priority order)
KEY_REPOS = [
    "vllm-project/vllm",
    "sgl-project/sglang",
    "ggerganov/llama.cpp",
    "ollama/ollama",
    "huggingface/transformers",
    "huggingface/diffusers",
    "huggingface/lerobot",
    "openvla/openvla",
    "openpi-models/openpi",
    "comfyanonymous/ComfyUI",
    "langchain-ai/langchain",
    "run-llama/llama_index",
    "microsoft/autogen",
    "crewAIInc/crewAI",
    "open-webui/open-webui",
    "BerriAI/litellm",
    "NVIDIA-Omniverse/IsaacLab",
    "google-deepmind/mujoco",
]

GITHUB_TRENDING_TOPICS = [
    "llm", "ai-agent", "mcp", "rag", "multimodal",
    "vllm", "inference", "diffusion", "robotics",
    "embodied-ai", "vision-language-action", "imitation-learning",
]


def _get_token() -> Optional[str]:
    t = os.environ.get("GITHUB_TOKEN", "").strip()
    return t or None


def is_authenticated() -> bool:
    """Check if GitHub API is running in authenticated mode."""
    return bool(_get_token())


def _api_headers() -> dict:
    headers = {
        "User-Agent": "ai-daily-brief/1.0",
        "Accept": "application/vnd.github+json",
    }
    token = _get_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _github_api(path: str) -> Optional[dict | list]:
    """Make a GitHub API request."""
    try:
        url = f"https://api.github.com{path}"
        req = urllib.request.Request(url, headers=_api_headers())
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        if e.code == 403 and "rate limit" in str(e).lower():
            print("[github_collect] GitHub API rate limit exceeded", file=sys.stderr)
        return None
    except Exception as e:
        print(f"[github_collect] API error: {e}", file=sys.stderr)
        return None


def fetch_trending() -> list[dict]:
    """Fetch trending repos from GitHub. Uses search API as proxy."""
    items = []
    date_limit = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%d")

    # Authenticated: scan all topics. Unauthenticated: limit to top 5.
    topic_limit = len(GITHUB_TRENDING_TOPICS) if is_authenticated() else 5
    if not is_authenticated():
        print("[github_collect] GITHUB_TOKEN not set — using reduced topic coverage (5 topics)",
              file=sys.stderr)

    for topic in GITHUB_TRENDING_TOPICS[:topic_limit]:
        data = _github_api(
            f"/search/repositories?q=topic:{topic}+pushed:>={date_limit}"
            "&sort=updated&order=desc&per_page=5"
        )
        if not data or "items" not in data:
            continue
        for repo in data["items"]:
            desc = repo.get("description", "")
            body_quality = "full" if len(desc) >= 800 else ("partial" if len(desc) >= 300 else "title_only")
            items.append(
                {
                    "title": repo.get("full_name", ""),
                    "name": repo.get("full_name", ""),
                    "description": desc,
                    "summary": desc,
                    "url": repo.get("html_url", ""),
                    "stars": repo.get("stargazers_count", 0),
                    "language": repo.get("language", ""),
                    "topics": repo.get("topics", []),
                    "published": repo.get("pushed_at") or repo.get("updated_at", ""),
                    "date_source": "github_repo_updated",
                    "date_confidence": "medium",
                    "source": "GitHub Trending",
                    "source_type": "community",
                    "source_level": "B",
                    "body_quality": body_quality,
                    "tags": ["github", "trending"],
                }
            )
    return items


def fetch_key_repo_releases(lookback_hours: int = 72) -> list[dict]:
    """Check key repos for recent releases."""
    items = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

    # Authenticated: check all key repos. Unauthenticated: top 5 only.
    repo_limit = len(KEY_REPOS) if is_authenticated() else 5

    for repo_full in KEY_REPOS[:repo_limit]:
        data = _github_api(f"/repos/{repo_full}/releases?per_page=3")
        if not data or not isinstance(data, list):
            continue
        for release in data:
            published = release.get("published_at") or release.get("created_at", "")
            try:
                pub_dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                continue
            if pub_dt < cutoff:
                continue
            release_body = release.get("body", "")[:800]
            body_quality = "full" if len(release_body) >= 800 else ("partial" if len(release_body) >= 300 else "title_only")
            items.append(
                {
                    "title": f"{repo_full} {release.get('name', release.get('tag_name', ''))}",
                    "name": f"{repo_full} — {release.get('name', release.get('tag_name', ''))}",
                    "description": release_body,
                    "summary": release_body,
                    "url": release.get("html_url", ""),
                    "tag": release.get("tag_name", ""),
                    "published": published,
                    "date_source": "github_release_published",
                    "date_confidence": "high",
                    "source": f"GitHub Release — {repo_full}",
                    "source_type": "community",
                    "source_level": "B",
                    "body_quality": body_quality,
                    "tags": ["github", "release", "open-source", "model"],
                }
            )
    return items


def fetch_github(lookback_hours: int = 72) -> list[dict]:
    items = []
    items.extend(fetch_trending())
    items.extend(fetch_key_repo_releases(lookback_hours))
    return items


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="GitHub collector")
    p.add_argument("--lookback-hours", type=int, default=72)
    args = p.parse_args()

    results = fetch_github(args.lookback_hours)
    print(json.dumps(results, ensure_ascii=False, indent=2))
