#!/usr/bin/env python3
"""
Filter noise items from the AI Daily Brief candidate pool.

This module provides a standalone noise filter that can be used by both the
LLM path and the fallback path. It extracts and extends the filtering logic
originally in rank_items._should_drop().

Returns (kept, dropped) where dropped contains title and reason for each
filtered item.
"""
import os
import re
import yaml

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")


def _load_scoring_config() -> dict:
    path = os.path.join(CONFIG_DIR, "scoring.yaml")
    if os.path.exists(path):
        with open(path) as f:
            return yaml.safe_load(f) or {}
    return {}


_CONFIG = _load_scoring_config()
_THRESHOLDS = _CONFIG.get("thresholds", {})
_HARD_NEGATIVE = [k.lower() for k in _CONFIG.get("hard_negative_keywords", [])]
_NAV_EXACT = {s.strip().lower() for s in _CONFIG.get("nav_exact_drop", [])}
_HIGH_PRIORITY = [k.lower() for k in _CONFIG.get("high_priority_keywords", [])]
_NON_COMMUNITY_SOURCES = _CONFIG.get("non_community_sources", [])
_REJECT_URL = set(_CONFIG.get("reject_url_paths", []))
_MIN_DESC_LEN = _THRESHOLDS.get("min_description_length", 40)

_STRICT_MEDIA_SOURCES = {
    "Ars Technica AI", "The Verge AI", "TechCrunch AI",
}

_MEDIA_NON_AI_PATHS = [
    "/science/", "/health/", "/space/", "/policy/", "/security/", "/privacy/",
    "/gaming/", "/entertainment/", "/cars/", "/transportation/",
    "/tech/", "/apple/", "/google/", "/microsoft/", "/facebook/",
    "/features/", "/reviews/", "/buying-guide/", "/deals/",
]

_STRICT_AI_KEYWORDS = [
    "artificial intelligence", " ai ", "llm", "large language model",
    "gpt", "claude", "gemini", "deepseek", "llama", "grok", "mistral", "qwen",
    "chatbot", "copilot", "openai", "anthropic", "deepmind",
    "machine learning", "neural network", "transformer", "diffusion model",
    "generative ai", "gen ai", "genai",
    "agent", "agentic", "multi-agent",
    "robot", "robotics", "humanoid", "embodied",
    "vla", "vision-language", "world model",
    "multimodal", "reasoning model", "foundation model",
    "fine-tuning", "post-training", "reinforcement learning",
    "inference", "training", "benchmark", "token",
    "rag", "retrieval-augmented", "vector database",
    "mcp", "model context protocol", "tool use",
    "stable diffusion", "midjourney", "dall-e", "sora", "image generation",
    "huggingface", "open source model", "weights",
    "nvidia", "tpu", "gpu", "blackwell", "ai chip",
    "autonomous", "self-driving", "adas",
    "coding assistant", "code generation", "ai coding",
    "prompt", "context window", "chain of thought",
    "deep learning", "computer vision", "nlp",
    "人工智能", "大模型", "推理", "具身智能", "开源模型",
    "深度学习", "自然语言", "计算机视觉",
]

_WEAK_TITLE_PATTERNS = [
    r"not much happened",
    r"slow news",
    r"roundup",
    r"week in review",
    r"this week in",
    r"what you missed",
    r"catch up on",
    r"quick recap",
    r"brief roundup",
    r"news digest",
    r"monthly roundup",
    r"weekly roundup",
    r"\brecap\b",
]


def _is_strict_media_source(item: dict) -> bool:
    source = item.get("source", "")
    return source in _STRICT_MEDIA_SOURCES


def _url_has_non_ai_path(url: str) -> bool:
    from urllib.parse import urlparse
    try:
        path = urlparse(url).path.lower()
        for prefix in _MEDIA_NON_AI_PATHS:
            if prefix in path:
                return True
    except Exception:
        pass
    return False


def _has_strong_ai_signal(full_text: str) -> bool:
    return any(kw in full_text for kw in _STRICT_AI_KEYWORDS)


def _should_filter(item: dict) -> tuple[bool, str]:
    """Return (filter_out, reason) if item should be excluded."""
    title = (item.get("title") or "").strip()
    title_lower = title.lower()
    desc = (item.get("description") or item.get("summary") or "").strip()
    desc_lower = desc.lower()
    url = (item.get("url") or "").lower()
    full_text = f"{title_lower} {desc_lower}"
    hit_high = item.get("hit_high_priority")

    for kw in _HARD_NEGATIVE:
        if kw in full_text:
            return True, f"hard_negative:{kw}"

    if title_lower in _NAV_EXACT:
        return True, f"nav_drop:{title_lower}"

    from urllib.parse import urlparse
    try:
        path = urlparse(url).path.lower()
        for rp in _REJECT_URL:
            if path.startswith(rp):
                return True, f"reject_url:{rp}"
    except Exception:
        pass

    if len(title) < 15:
        return True, "title_too_short"

    if len(desc) < _MIN_DESC_LEN and not hit_high:
        return True, "content_too_thin"

    bq = item.get("body_quality", "none")
    if bq == "none":
        return True, "body_quality_none"

    if bq == "title_only":
        content_len = len(desc)
        if content_len < 50 and not hit_high:
            return True, "body_quality_title_only_thin"

    source_level = item.get("source_level", "B")
    source_type = item.get("source_type", "web")
    supporting = len(item.get("supporting_sources", []))
    is_official = source_type in ("official", "rss", "rss_freshrss", "rss_miniflux")
    if source_level in ("B", "C") and supporting == 0 and not hit_high and not is_official:
        return True, "low_source_no_corroboration"

    if item.get("source") == "HuggingFace Models":
        if item.get("downloads", 0) == 0 and item.get("likes", 0) == 0:
            return True, "hf_zero_engagement"
        pipeline = (item.get("pipeline") or "").strip()
        if not pipeline and item.get("downloads", 0) < 100:
            return True, "hf_low_quality"

    if item.get("source") == "GitHub Trending" and item.get("stars", 0) < _THRESHOLDS.get("github_min_stars", 10):
        return True, "github_low_stars"

    if item.get("is_community_signal") and item.get("source") in _NON_COMMUNITY_SOURCES:
        item["is_community_signal"] = False

    if _is_strict_media_source(item):
        if _url_has_non_ai_path(url):
            return True, "media_non_ai_path"
        if not _has_strong_ai_signal(full_text):
            return True, "media_no_strong_ai"

    ai_signals = [
        "llm", "gpt", "claude", "gemini", "agent", "robot",
        "embodied", "vla", "diffusion", "transformer", "reasoning",
        "大模型", "推理", "具身智能", "开源模型",
        "nvidia", "deepseek", "llama", "grok", "openai", "anthropic",
        "deepmind", "mcp", "rag", "inference", "benchmark", "coding",
        "multimodal", "foundation model", "world model",
        "machine learning", "reinforcement learning", "neural network",
        "comfyui", "stable diffusion", "midjourney", "huggingface",
    ]
    if not any(s in full_text for s in ai_signals) and not re.search(r'\b(?:ai|model)s?\b', full_text, re.IGNORECASE):
        return True, "no_ai_relevance"

    for pattern in _WEAK_TITLE_PATTERNS:
        if re.search(pattern, title_lower):
            return True, "weak_title_meta_commentary"

    return False, ""


def _is_stale_date(item: dict, lookback_hours: int, now) -> tuple[bool, str]:
    """Check if an item's published_date is outside the lookback window.

    This is a safety net for items whose published_date was updated by
    article extraction enrichment after the initial date filter.
    """
    from datetime import timedelta
    from date_utils import _parse_iso_or_rfc

    pub_str = item.get("published_date", "")
    dt = _parse_iso_or_rfc(pub_str)
    if dt is None:
        return False, ""
    cutoff = now - timedelta(hours=lookback_hours)
    if dt < cutoff:
        days_stale = (now - dt).days
        return True, f"stale_published_date:{pub_str[:10]}({days_stale}d old)"
    return False, ""


def filter_items(items: list[dict], lookback_hours: int = 0,
                 now=None) -> tuple[list[dict], list[dict]]:
    """Filter noise items from the candidate pool.

    Args:
        items: List of candidate item dicts.
        lookback_hours: If > 0, also filter items whose published_date is
            outside the lookback window (safety net for enrichment-updated dates).
        now: Reference datetime for lookback check (defaults to UTC now).

    Returns:
        (kept, dropped) where:
          - kept: list of items that passed filtering
          - dropped: list of dicts with "title" and "reason" keys
    """
    from datetime import datetime, timezone, timedelta
    if now is None:
        now = datetime.now(timezone.utc)

    kept = []
    dropped = []

    for item in items:
        filter_out, reason = _should_filter(item)
        if not filter_out and lookback_hours > 0:
            stale, stale_reason = _is_stale_date(item, lookback_hours, now)
            if stale:
                filter_out = True
                reason = stale_reason
        if filter_out:
            dropped.append({
                "title": item.get("title", "")[:80],
                "reason": reason,
            })
        else:
            kept.append(item)

    return kept, dropped