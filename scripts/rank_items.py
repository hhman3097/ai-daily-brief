#!/usr/bin/env python3
"""
Score and rank items based on scoring.yaml configuration.

Two scoring paths:
- top5_score: strict weights (impact-heavy), arXiv penalty, source diversity
- category_score: normal weights for section placement

Outputs top_items, category_items, community_items.
"""
import os
import sys
import re
import json
import yaml
from datetime import datetime, timezone, timedelta

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")


def _load_scoring_config() -> dict:
    path = os.path.join(CONFIG_DIR, "scoring.yaml")
    if os.path.exists(path):
        with open(path) as f:
            return yaml.safe_load(f) or {}
    return {}


_CONFIG = _load_scoring_config()
_TOP5_WEIGHTS = _CONFIG.get("top5_weights", {})
_CAT_WEIGHTS = _CONFIG.get("category_weights", {})
_TOP5_GATES = _CONFIG.get("top5_gates", {})
_FRESH_R = _CONFIG.get("freshness_rubric", {})
_SOURCE_R = _CONFIG.get("source_rubric", {})
_IMPACT_R = _CONFIG.get("impact_rubric", {})
_NOVELTY_R = _CONFIG.get("novelty_rubric", {})
_COMM_R = _CONFIG.get("community_signal_rubric", {})
_THRESHOLDS = _CONFIG.get("thresholds", {})
_FALLBACK_THRESHOLDS = _CONFIG.get("fallback_thresholds", {})
_HARD_NEGATIVE = [k.lower() for k in _CONFIG.get("hard_negative_keywords", [])]
_NAV_EXACT = {s.strip().lower() for s in _CONFIG.get("nav_exact_drop", [])}
_HIGH_PRIORITY = [k.lower() for k in _CONFIG.get("high_priority_keywords", [])]
_PAPER_PRIORITY = [k.lower() for k in _CONFIG.get("paper_priority_keywords", [])]
_EMBODIED_KW = [k.lower() for k in _CONFIG.get("embodied_ai_keywords", [])]
_SOURCE_ORG_MAP = _CONFIG.get("source_org_map", {})
_NON_COMMUNITY_SOURCES = _CONFIG.get("non_community_sources", [])
_REJECT_URL = set(_CONFIG.get("reject_url_paths", []))
_MIN_DESC_LEN = _THRESHOLDS.get("min_description_length", 40)


def _source_org(source_name: str) -> str:
    return _SOURCE_ORG_MAP.get(source_name, source_name)


def _is_embodied_ai(item: dict) -> bool:
    """Strict check: only true embodied AI / robotics passes.
    Only checks title+description, NOT source-level tags (which are pre-assigned)."""
    title = (item.get("title") or "").lower()
    desc = (item.get("description") or item.get("summary") or "").lower()
    full_text = f"{title} {desc}"

    match_count = 0
    for kw in _EMBODIED_KW:
        if kw.lower() in full_text:
            match_count += 1

    strong_kw = {
        "vla", "vision-language-action", "robot foundation model",
        "embodied ai", "humanoid robot", "dexterous manipulation",
        "sim-to-real", "imitation learning", "robot learning",
        "openvla", "groot", "pi0", "pi0.5", "π0",
        "droid", "aloha", "libero", "open x-embodiment",
        "isaac lab", "mujoco", "lerobot", "robot", "world model",
        "physical ai", "autonomous driving", "ads 5", "ads5", "自动驾驶", "智驾",
    }
    has_strong = any(kw in full_text for kw in strong_kw)
    return has_strong or match_count >= 2


def _compute_paper_priority(item: dict) -> float:
    """Score papers for ordering within the paper section (0-1)."""
    title = (item.get("title") or "").lower()
    desc = (item.get("description") or item.get("summary") or "").lower()
    tags = [t.lower() for t in item.get("tags", [])]
    full_text = f"{title} {desc} {' '.join(tags)}"

    score = 0.0
    for kw in _PAPER_PRIORITY:
        if kw.lower() in full_text:
            score += 0.15
    return min(score, 1.0)


# Media sources that need stricter AI relevance checks
# (because they cover broad tech topics, not just AI)
_STRICT_MEDIA_SOURCES = {
    "Ars Technica AI", "The Verge AI", "TechCrunch AI",
}

# URL path segments that indicate non-AI content from general tech media
_MEDIA_NON_AI_PATHS = [
    "/science/", "/health/", "/space/", "/policy/", "/security/", "/privacy/",
    "/gaming/", "/entertainment/", "/cars/", "/transportation/",
    "/tech/", "/apple/", "/google/", "/microsoft/", "/facebook/",
    "/features/", "/reviews/", "/buying-guide/", "/deals/",
]

# Strong AI keywords — items from strict media sources MUST match at least one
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
    # Chinese AI keywords
    "人工智能", "大模型", "推理", "具身智能", "开源模型",
    "深度学习", "自然语言", "计算机视觉",
]


def _is_strict_media_source(item: dict) -> bool:
    """Check if this item comes from a media source requiring strict AI relevance."""
    source = item.get("source", "")
    return source in _STRICT_MEDIA_SOURCES


def _url_has_non_ai_path(url: str) -> bool:
    """Check if URL path suggests non-AI content from general tech media."""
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
    """Check if text contains strong AI-specific keywords."""
    # Must match at least one strong keyword
    return any(kw in full_text for kw in _STRICT_AI_KEYWORDS)


def _should_drop(item: dict) -> tuple[bool, str]:
    """Return (drop, reason) if item should be excluded entirely."""
    title = (item.get("title") or "").strip().lower()
    desc = (item.get("description") or item.get("summary") or "").strip().lower()
    url = (item.get("url") or "").lower()
    full_text = f"{title} {desc}"

    for kw in _HARD_NEGATIVE:
        if kw.lower() in full_text:
            return True, f"hard_negative:{kw}"

    if title in _NAV_EXACT:
        return True, f"nav_drop:{title}"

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
    if len(desc) < _MIN_DESC_LEN and not item.get("hit_high_priority"):
        return True, "content_too_thin"

    # HF models with zero engagement are noise
    if item.get("source") == "HuggingFace Models":
        if item.get("downloads", 0) == 0 and item.get("likes", 0) == 0:
            return True, "hf_zero_engagement"
        pipeline = (item.get("pipeline") or "").strip()
        if not pipeline and item.get("downloads", 0) < 100:
            return True, "hf_low_quality"

    # GitHub repos with very low stars are noise
    if item.get("source") == "GitHub Trending" and item.get("stars", 0) < _THRESHOLDS.get("github_min_stars", 10):
        return True, "github_low_stars"

    # Media sources should NOT be community signals
    if item.get("is_community_signal") and item.get("source") in _NON_COMMUNITY_SOURCES:
        item["is_community_signal"] = False

    # === Strict media source AI relevance gate ===
    # Ars Technica, The Verge, TechCrunch cover broad tech — not just AI.
    # Must pass BOTH: URL path check AND strong AI keyword match.
    if _is_strict_media_source(item):
        # URL path check: if URL contains /science/, /health/, /space/, etc., drop
        if _url_has_non_ai_path(url):
            return True, "media_non_ai_path"
        # Strong AI keyword check: must have explicit AI signal in title+desc
        if not _has_strong_ai_signal(full_text):
            return True, "media_no_strong_ai"

    # General AI relevance check (weaker — for non-media sources)
    # Note: "ai" and "model" use word-boundary matching to avoid false positives
    # (e.g., "certain"/"obtain" matching bare "ai", or "business model" matching "model")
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

    return False, ""


def _compute_freshness(item: dict) -> float:
    published_str = item.get("published_date") or item.get("published") or ""
    if not published_str:
        return 0.5
    try:
        from datetime import timezone as _tz
        from email.utils import parsedate_to_datetime
        pub_dt = None
        try:
            pub_dt = datetime.fromisoformat(published_str.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            try:
                pub_dt = parsedate_to_datetime(published_str)
            except (ValueError, TypeError):
                pass
        if pub_dt is None:
            return 0.5
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=_tz.utc)
    except Exception:
        return 0.5

    hours_ago = (datetime.now(timezone.utc) - pub_dt).total_seconds() / 3600

    if hours_ago <= 24:
        return _FRESH_R.get("within_24h", 1.0)
    elif hours_ago <= 48:
        return _FRESH_R.get("within_48h", 0.85)
    elif hours_ago <= 72:
        return _FRESH_R.get("within_72h", 0.70)
    elif hours_ago <= 168:
        return _FRESH_R.get("within_7d", 0.40)
    else:
        return _FRESH_R.get("older", 0.10)


def _compute_source_score(item: dict) -> float:
    level = item.get("source_level", "B")
    stype = item.get("source_type", "web")
    key = {"S": "S_official", "A": "A_media_research", "B": "B_community", "C": "C_rumor_leak"}.get(level, "B_community")
    score = _SOURCE_R.get(key, 0.5)

    desc = (item.get("description") or item.get("summary") or "")
    if len(desc) < _MIN_DESC_LEN:
        score += _SOURCE_R.get("thin_content_penalty", -0.15)

    # Body quality penalty — scale by source level to avoid double-penalizing community sources
    bq = item.get("body_quality", "none")
    if level == "B" or stype == "community":
        bq_penalty = {"full": 0.0, "partial": -0.03, "title_only": -0.08, "none": -0.15}
    elif level == "A":
        bq_penalty = {"full": 0.0, "partial": -0.04, "title_only": -0.15, "none": -0.30}
    else:
        bq_penalty = {"full": 0.0, "partial": -0.05, "title_only": -0.20, "none": -0.35}
    score += bq_penalty.get(bq, -0.20)

    return max(0.0, min(1.0, score))


def _compute_impact(item: dict) -> float:
    stype = item.get("source_type", "web")
    tags = item.get("tags", [])
    title = (item.get("title") or "").lower()
    desc = (item.get("description") or item.get("summary") or "").lower()
    full_text = f"{title} {desc}"

    if item.get("is_arxiv_only"):
        score = _IMPACT_R.get("arxiv_default_impact", 0.45)
        if item.get("hit_high_priority") or item.get("arxiv_high_priority"):
            score = 0.65
    elif stype == "paper":
        score = _IMPACT_R.get("arxiv_default_impact", 0.45)
    elif stype == "official":
        score = _IMPACT_R.get("top_lab_or_company", 0.75)
    elif stype == "community":
        score = _IMPACT_R.get("community_discussion", 0.35)
    else:
        score = 0.40

    if any(kw.lower() in title for kw in _HIGH_PRIORITY):
        score = max(score, 0.75)
    elif any(kw.lower() in full_text for kw in _HIGH_PRIORITY):
        score = max(score, 0.65)

    if any(t in tags for t in ["llm", "model"]):
        score = max(score, 0.70)
    if any(t in tags for t in ["open-source", "github", "release"]):
        score = max(score, _IMPACT_R.get("open_source_weights_code", 0.80))
    if "paper" in tags and item.get("upvotes", 0) > 10:
        score = max(score, 0.70)
    if _is_embodied_ai(item):
        score = max(score, _IMPACT_R.get("embodied_ai_significant", 0.80))

    # smol.ai curation boost: community-vetted aggregator adds signal
    if item.get("is_smol_aggregator"):
        score = min(score + _TOP5_GATES.get("smol_curation_boost", 0.05), 1.0)

    if item.get("score", 0) > 100 or item.get("comments", 0) > 50:
        score = min(score + 0.05, 1.0)

    # Model release boost — prioritize new model/API announcements
    _model_release_kw = [
        "new model", "model release", "release.*model", "preview.*model",
        "introducing", "now available", "open source.*model", "open weight",
        "launch.*gpt", "launch.*claude", "launch.*gemini", "launch.*llama",
        "announce.*gpt", "announce.*claude", "announce.*gemini",
        "deepseek.*v4", "deepseek-v4", "qwen3", "gpt-5",
    ]
    if any(re.search(kw, full_text, re.IGNORECASE) for kw in _model_release_kw):
        score = min(score + 0.10, 1.0)

    # Demote pure-infra and non-AI event announcements
    _infra_only_kw = ["data center", "datacenter", "invests in its first data center"]
    _event_kw = ["tech destination", "most important.*destination", "conference.*2026",
                 "summit.*2026", "startup battlefield"]
    if any(re.search(kw, full_text, re.IGNORECASE) for kw in _infra_only_kw):
        if not any(kw in full_text for kw in ["model", "gpt", "claude", "gemini", "llama", "release"]):
            score = min(score - 0.10, 1.0)
    if any(re.search(kw, full_text, re.IGNORECASE) for kw in _event_kw):
        if not any(kw in full_text for kw in ["model", "gpt", "claude", "gemini", "llama", "release", "agent"]):
            score = min(score - 0.15, 1.0)

    return max(0.0, min(1.0, score))


def _compute_novelty(item: dict) -> float:
    stype = item.get("source_type", "web")
    tags = item.get("tags", [])
    is_arxiv = item.get("is_arxiv_only", False)

    if stype == "paper":
        if is_arxiv and not item.get("hit_high_priority"):
            return _NOVELTY_R.get("arxiv_default", 0.40)
        return _NOVELTY_R.get("new_paper_method", 0.65)
    if "model" in tags:
        return _NOVELTY_R.get("new_model", 1.0)
    # Only count "release" as high novelty for non-community items
    if "release" in tags and stype != "community":
        return _NOVELTY_R.get("new_product_capability", 0.90)
    if "dataset" in tags:
        return _NOVELTY_R.get("new_dataset_or_benchmark", 0.70)
    if item.get("is_community_signal"):
        return _NOVELTY_R.get("community_new_trend", 0.60)
    if stype == "official":
        return 0.55

    return 0.40


def _compute_community_signal(item: dict) -> float:
    if not item.get("is_community_signal"):
        return 0.0
    score = _COMM_R.get("single_account_leak", 0.25)
    source_count = len(item.get("supporting_sources", []))
    if source_count >= 3:
        score = _COMM_R.get("multi_platform_discussion", 1.0)
    elif source_count >= 1:
        score = _COMM_R.get("single_platform_large", 0.70)
    if item.get("score", 0) > 50 or item.get("comments", 0) > 30:
        score = min(score + _COMM_R.get("developer_reproduced", 0.20), 1.0)
    return score


def _compute_total(item: dict, weights: dict) -> float:
    f = _compute_freshness(item)
    s = _compute_source_score(item)
    i = _compute_impact(item)
    n = _compute_novelty(item)
    c = _compute_community_signal(item)

    total = (
        weights.get("impact", 0.25) * i
        + weights.get("source", 0.25) * s
        + weights.get("freshness", 0.25) * f
        + weights.get("novelty", 0.15) * n
        + weights.get("community_signal", 0.10) * c
    )

    return round(total, 3)


def _top5_eligible(item: dict, top5_score: float) -> bool:
    gates = _TOP5_GATES
    scores = item.get("_scores", {})

    if scores.get("impact", 0) < gates.get("min_impact", 0.65):
        return False
    if scores.get("source", 0) < gates.get("min_source", 0.60):
        return False
    if item.get("is_arxiv_only") and not item.get("hit_high_priority"):
        if not item.get("is_hf_trending"):
            return False
    if item.get("is_community_signal"):
        return False
    if item.get("content_quality", {}).get("is_thin", False):
        return False

    # Body quality gate: must have full/partial body, or multi-source confirmed
    bq = item.get("body_quality", "none")
    if bq in ("title_only", "none"):
        supporting = len(item.get("supporting_sources", []))
        # Allow if confirmed by >= 2 sources or from high-quality aggregator (RSS/smol.ai)
        is_high_quality_aggregator = (
            item.get("is_smol_aggregator") or
            item.get("source_type") in ("rss", "rss_freshrss", "rss_miniflux")
        )
        if supporting < 2 and not is_high_quality_aggregator:
            return False

    return True


def _merge_items(items: list[dict]) -> dict:
    """Merge multiple items covering same event into a synthesized entry."""
    primary = max(items, key=lambda x: x.get("_top5_total", 0))
    titles = list(set(i.get("title", "") for i in items))
    sources = list(set(i.get("source", "") for i in items))
    urls = list(set(i.get("url", "") for i in items))

    merged = dict(primary)
    merged["_merged_titles"] = titles
    merged["_merged_sources"] = sources
    merged["_merged_urls"] = urls
    merged["title"] = _synthesize_merged_title(titles, sources)
    merged["url"] = urls[0] if urls else primary.get("url", "")
    merged["_is_merged"] = True
    return merged


def _synthesize_merged_title(titles: list[str], sources: list[str]) -> str:
    """Create a synthesized title for merged items."""
    org = sources[0] if sources else ""
    # Try to extract common theme
    org_clean = org.replace(" Blog", "").replace(" AI", "")
    return f"{org_clean} 集中发布多项更新"


def _is_stale_date(item: dict, lookback_hours: int, report_end) -> tuple[bool, str]:
    """Check if item's published_date is outside the report window."""
    from datetime import timedelta
    from date_utils import _parse_iso_or_rfc

    pub_str = item.get("published_date", "")
    dt = _parse_iso_or_rfc(pub_str)
    if dt is None:
        return False, ""
    cutoff = report_end - timedelta(hours=lookback_hours)
    if dt < cutoff:
        days_stale = (report_end - dt).days
        return True, f"stale_published_date:{pub_str[:10]}({days_stale}d old)"
    return False, ""


def rank_items(items: list[dict], lookback_hours: int = 0,
               report_end=None) -> dict:
    """Score and rank items. Filters out noise first.

    Args:
        items: List of candidate item dicts.
        lookback_hours: If > 0, filter items with published_date outside
            the lookback window (safety net for enrichment-updated dates).
        report_end: Reference datetime for lookback (defaults to UTC now).
    """
    from datetime import datetime, timezone, timedelta
    if report_end is None:
        report_end = datetime.now(timezone.utc)
    kept = []
    dropped = []

    # Phase 1: Drop obvious noise
    for item in items:
        drop, reason = _should_drop(item)
        if not drop and lookback_hours > 0:
            stale, stale_reason = _is_stale_date(item, lookback_hours, report_end)
            if stale:
                drop = True
                reason = stale_reason
        if drop:
            dropped.append({"title": item.get("title", "")[:80], "reason": reason})
            continue
        kept.append(item)

    print(f"[rank_items] Dropped {len(dropped)} noise items", file=sys.stderr)
    for d in dropped[:15]:
        print(f"[rank_items]   DROP [{d['reason']}]: {d['title'][:80]}", file=sys.stderr)

    # Phase 2: Score with BOTH paths
    for item in kept:
        cat_scores = {
            "freshness": round(_compute_freshness(item), 3),
            "source": round(_compute_source_score(item), 3),
            "impact": round(_compute_impact(item), 3),
            "novelty": round(_compute_novelty(item), 3),
            "community_signal": round(_compute_community_signal(item), 3),
        }
        cat_total = round(sum(
            _CAT_WEIGHTS.get(k, 0.25) * v
            for k, v in cat_scores.items()
        ), 3)

        top5_total = round(sum(
            _TOP5_WEIGHTS.get(k, 0.25) * v
            for k, v in cat_scores.items()
        ), 3)

        if item.get("is_arxiv_only") and not item.get("hit_high_priority"):
            top5_total += _TOP5_GATES.get("arxiv_only_penalty", -0.20)
            top5_total = round(top5_total, 3)

        item["_scores"] = cat_scores
        item["_cat_total"] = cat_total
        item["_top5_total"] = top5_total
        item["_top5_eligible"] = _top5_eligible(item, top5_total)
        item["_paper_priority"] = _compute_paper_priority(item)
        item["_is_embodied"] = _is_embodied_ai(item)

    # Phase 3: Select Top 5 with source diversity and arxiv cap
    threshold = _THRESHOLDS.get("top_news", 0.73)
    max_same_source = _TOP5_GATES.get("max_same_source_in_top5", 2)
    max_same_org = _TOP5_GATES.get("max_same_org_in_top5", 2)
    max_arxiv = _TOP5_GATES.get("max_arxiv_in_top5", 1)
    max_smol = _TOP5_GATES.get("max_smol_in_top5", 2)

    # Split candidates into arxiv and non-arxiv groups
    arxiv_candidates = [
        i for i in kept
        if i["_top5_eligible"] and i["_top5_total"] >= threshold and i.get("is_arxiv_only")
    ]
    non_arxiv_candidates = [
        i for i in kept
        if i["_top5_eligible"] and i["_top5_total"] >= threshold and not i.get("is_arxiv_only")
    ]
    arxiv_candidates.sort(key=lambda x: x["_top5_total"], reverse=True)
    non_arxiv_candidates.sort(key=lambda x: x["_top5_total"], reverse=True)

    top_items = []
    source_counts: dict[str, int] = {}
    org_counts: dict[str, int] = {}
    arxiv_count = 0
    smol_count = 0

    def _try_add(item: dict) -> bool:
        """Try to add an item to Top 5, respecting all limits. Returns True if added."""
        nonlocal arxiv_count, smol_count
        if len(top_items) >= 5:
            return False
        if item.get("is_arxiv_only") and arxiv_count >= max_arxiv:
            return False
        if item.get("is_smol_aggregator") and smol_count >= max_smol:
            return False
        src = item.get("source", "")
        org = _source_org(src)
        if source_counts.get(src, 0) >= max_same_source:
            return False
        if org_counts.get(org, 0) >= max_same_org:
            return False
        top_items.append(item)
        source_counts[src] = source_counts.get(src, 0) + 1
        org_counts[org] = org_counts.get(org, 0) + 1
        if item.get("is_arxiv_only"):
            arxiv_count += 1
        if item.get("is_smol_aggregator"):
            smol_count += 1
        return True

    # Pass 1: Fill with non-arxiv items first (up to 4 slots)
    for item in non_arxiv_candidates:
        if len(top_items) >= 4:
            break
        _try_add(item)

    # Pass 2: Add top arxiv item (up to max_arxiv, which is 1)
    for item in arxiv_candidates:
        if arxiv_count >= max_arxiv:
            break
        _try_add(item)

    # Pass 3: Fill remaining slots with any candidate (mix of arxiv/non-arxiv)
    remaining = non_arxiv_candidates + arxiv_candidates
    remaining.sort(key=lambda x: x["_top5_total"], reverse=True)
    for item in remaining:
        if len(top_items) >= 5:
            break
        if item in top_items:
            continue
        _try_add(item)

    # Fallback: if still < 3, lower threshold
    if len(top_items) < 3:
        extra = [
            i for i in kept
            if i["_top5_eligible"]
            and i["_top5_total"] >= threshold - 0.10
            and i not in top_items
        ]
        extra.sort(key=lambda x: x["_top5_total"], reverse=True)
        for item in extra:
            if len(top_items) >= 5:
                break
            _try_add(item)

    # Phase 4: Category items
    category_items = [
        i for i in kept
        if i["_cat_total"] >= _THRESHOLDS.get("normal_include", 0.55)
        and not i.get("is_community_signal")
    ]
    category_items.sort(key=lambda x: x["_cat_total"], reverse=True)

    # Phase 5: Community items — must be TRUE community sources
    community_items = [
        i for i in kept
        if i.get("is_community_signal")
        and i.get("source") not in _NON_COMMUNITY_SOURCES
        and i["_cat_total"] >= _THRESHOLDS.get("community_include", 0.50)
    ]
    community_items.sort(key=lambda x: x["_cat_total"], reverse=True)

    total_candidates = len(arxiv_candidates) + len(non_arxiv_candidates)
    print(f"[rank_items] Top 5 candidates: {total_candidates} (non-arxiv={len(non_arxiv_candidates)}, arxiv={len(arxiv_candidates)}), selected: {len(top_items)}", file=sys.stderr)
    print(f"[rank_items] Category: {len(category_items)}, Community: {len(community_items)}", file=sys.stderr)
    print(f"[rank_items] Top 5 sources: {[i.get('source','')[:20] for i in top_items]}", file=sys.stderr)
    arxiv_in_top5 = sum(1 for i in top_items if i.get("is_arxiv_only"))
    print(f"[rank_items] Top 5 arxiv count (limit={max_arxiv}): {arxiv_in_top5}", file=sys.stderr)

    # Per-reason drop counts for diagnostics
    drop_reasons: dict[str, int] = {}
    for d in dropped:
        reason = d.get("reason", "unknown")
        drop_reasons[reason] = drop_reasons.get(reason, 0) + 1
    print(f"[rank_items] Drop reasons: {dict(sorted(drop_reasons.items(), key=lambda x: -x[1]))}", file=sys.stderr)

    # Body quality distribution
    bq_counts: dict[str, int] = {}
    for i in kept:
        bq = i.get("body_quality", "unknown")
        bq_counts[bq] = bq_counts.get(bq, 0) + 1
    print(f"[rank_items] Body quality (kept): {bq_counts}", file=sys.stderr)

    return {
        "top_items": top_items,
        "category_items": category_items,
        "community_items": community_items,
        "all_scored": kept,
        "dropped": dropped,
    }


def score_items(items: list[dict]) -> list[dict]:
    scored = list(items)
    for item in scored:
        cat_scores = {
            "freshness": round(_compute_freshness(item), 3),
            "source": round(_compute_source_score(item), 3),
            "impact": round(_compute_impact(item), 3),
            "novelty": round(_compute_novelty(item), 3),
            "community_signal": round(_compute_community_signal(item), 3),
        }
        cat_total = round(sum(
            _CAT_WEIGHTS.get(k, 0.25) * v
            for k, v in cat_scores.items()
        ), 3)

        top5_total = round(sum(
            _TOP5_WEIGHTS.get(k, 0.25) * v
            for k, v in cat_scores.items()
        ), 3)

        if item.get("is_arxiv_only") and not item.get("hit_high_priority"):
            top5_total += _TOP5_GATES.get("arxiv_only_penalty", -0.20)
            top5_total = round(top5_total, 3)

        item["_scores"] = cat_scores
        item["_cat_total"] = cat_total
        item["_top5_total"] = top5_total
        item["_paper_priority"] = _compute_paper_priority(item)
        item["_is_embodied"] = _is_embodied_ai(item)

    return scored


def rank_items_fallback(items: list[dict], threshold: float = 0.55) -> dict:
    scored = score_items(items)

    top_news_threshold = _FALLBACK_THRESHOLDS.get("top_news", threshold)
    min_impact = _FALLBACK_THRESHOLDS.get("min_impact", 0.50)
    min_source = _FALLBACK_THRESHOLDS.get("min_source", 0.45)
    normal_include = _FALLBACK_THRESHOLDS.get("normal_include", 0.40)
    community_include = _FALLBACK_THRESHOLDS.get("community_include", 0.35)

    max_same_source = _TOP5_GATES.get("max_same_source_in_top5", 2)
    max_same_org = _TOP5_GATES.get("max_same_org_in_top5", 2)

    candidates = [
        i for i in scored
        if i["_top5_total"] >= top_news_threshold
        and i.get("_scores", {}).get("impact", 0) >= min_impact
        and i.get("_scores", {}).get("source", 0) >= min_source
        and not i.get("is_community_signal")
    ]
    candidates.sort(key=lambda x: x["_top5_total"], reverse=True)

    top_items = []
    source_counts: dict[str, int] = {}
    org_counts: dict[str, int] = {}

    for item in candidates:
        if len(top_items) >= 5:
            break
        src = item.get("source", "")
        org = _source_org(src)
        if source_counts.get(src, 0) >= max_same_source:
            continue
        if org_counts.get(org, 0) >= max_same_org:
            continue
        top_items.append(item)
        source_counts[src] = source_counts.get(src, 0) + 1
        org_counts[org] = org_counts.get(org, 0) + 1

    category_items = [
        i for i in scored
        if i["_cat_total"] >= normal_include
        and not i.get("is_community_signal")
    ]
    category_items.sort(key=lambda x: x["_cat_total"], reverse=True)

    community_items = [
        i for i in scored
        if i.get("is_community_signal")
        and i.get("source") not in _NON_COMMUNITY_SOURCES
        and i["_cat_total"] >= community_include
    ]
    community_items.sort(key=lambda x: x["_cat_total"], reverse=True)

    return {
        "top_items": top_items,
        "category_items": category_items,
        "community_items": community_items,
        "all_scored": scored,
        "dropped": [],
    }


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Score and rank collected items")
    p.add_argument("input", nargs="?", help="Input JSON file (or stdin if omitted)")
    p.add_argument("--output", "-o", type=str, help="Output JSON file")
    args = p.parse_args()

    if args.input:
        with open(args.input) as f:
            data = json.load(f)
    else:
        data = json.load(sys.stdin)

    result = rank_items(data)

    if args.output:
        with open(args.output, "w") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
