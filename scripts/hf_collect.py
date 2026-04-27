#!/usr/bin/env python3
"""
Collect trending/recent models and daily papers from HuggingFace.
- Daily papers (trending)
- Recently updated models (not old historical top-downloads)
- Filters out models older than 30 days unless recently updated
"""
import os
import sys
import json
import yaml
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from typing import Optional


SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")


def _load_keywords() -> list[str]:
    path = os.path.join(CONFIG_DIR, "keywords.yaml")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        raw = yaml.safe_load(f) or {}
    keywords = []
    for kws in raw.values():
        if isinstance(kws, list):
            keywords.extend(kws)
    return list(set(keywords))


def _hf_api(path: str) -> Optional[list | dict]:
    try:
        url = f"https://huggingface.co/api{path}"
        req = urllib.request.Request(url, headers={"User-Agent": "ai-daily-brief/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read())
    except Exception as e:
        print(f"[hf_collect] API error for {path}: {e}", file=sys.stderr)
        return None


def _within_days(date_str: str, max_days: int = 30) -> bool:
    """Check if a date string is within max_days from now."""
    if not date_str:
        return False
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - dt).days
        return age <= max_days
    except (ValueError, AttributeError):
        return False


def fetch_daily_papers(limit: int = 20) -> list[dict]:
    """Fetch trending daily papers from HF."""
    data = _hf_api(f"/papers?limit={limit}")
    if not isinstance(data, list):
        return []

    items = []
    for paper in data:
        paper_id = paper.get("id", "")
        title = paper.get("title", "")
        summary = paper.get("summary", paper.get("abstract", ""))[:500]
        body_quality = "full" if len(summary) > 400 else ("partial" if len(summary) > 100 else "title_only")
        items.append({
            "title": title,
            "summary": summary,
            "description": summary,
            "url": f"https://huggingface.co/papers/{paper_id}",
            "paper_id": paper_id,
            "upvotes": paper.get("upvotes", 0),
            "published": paper.get("publishedAt", ""),
            "source": "HuggingFace Papers",
            "source_type": "paper",
            "source_level": "A",
            "body_quality": body_quality,
            "is_hf_trending": True,
            "tags": ["paper", "huggingface", "trending"],
        })
    return items


def fetch_recent_models(limit: int = 15) -> list[dict]:
    """Fetch recently updated AI models from HF (NOT historical top downloads)."""
    # Use models sorted by lastModified descending
    data = _hf_api(f"/models?sort=lastModified&direction=-1&limit={limit}")
    if not isinstance(data, list):
        return []

    keywords = _load_keywords()
    items = []
    for model in data:
        tags = model.get("tags", []) or []
        pipeline = model.get("pipeline_tag", "") or ""
        model_id = model.get("modelId", model.get("id", ""))
        last_modified = model.get("lastModified", "")
        created_at = model.get("createdAt", "")

        # Must be recently modified (30 days)
        if not _within_days(last_modified, 30) and not _within_days(created_at, 30):
            continue

        # Relevance check
        text = f"{model_id} {pipeline} {' '.join(tags)}".lower()
        if keywords and not any(kw.lower() in text for kw in keywords):
            continue

        downloads = model.get("downloads", 0) or 0
        likes = model.get("likes", 0) or 0

        summary = f"Pipeline: {pipeline}. Downloads: {downloads}. Likes: {likes}. Updated: {last_modified[:10]}"
        body_quality = "partial"  # model entries are always partial (short description)
        items.append({
            "title": f"HF: {model_id}",
            "summary": summary,
            "description": summary,
            "url": f"https://huggingface.co/{model_id}",
            "model_id": model_id,
            "downloads": downloads,
            "likes": likes,
            "pipeline": pipeline,
            "published": last_modified or created_at,
            "updated_at": last_modified,
            "created_at": created_at,
            "source": "HuggingFace Models",
            "source_type": "community",
            "source_level": "B",
            "body_quality": body_quality,
            "tags": ["huggingface", "model", "recent"],
        })
    return items


def fetch_hf(lookback_hours: int = 48) -> list[dict]:
    items = []
    items.extend(fetch_daily_papers())
    items.extend(fetch_recent_models())
    return items


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="HuggingFace collector")
    p.add_argument("--lookback-hours", type=int, default=48)
    args = p.parse_args()
    results = fetch_hf(args.lookback_hours)
    print(json.dumps(results, ensure_ascii=False, indent=2))
