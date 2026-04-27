#!/usr/bin/env python3
"""
Event-level merging across sources.

Merges items about the same event from multiple sources into a single
canonical event with supporting evidence. Top 5 is selected from merged
events, not raw items.

Matching criteria (any combination):
  - Company/org name match
  - Model/product name match
  - URL canonical equivalence
  - Title similarity (Jaccard or SequenceMatcher >= 0.65)
  - Shared date + keyword overlap

Each merged event has:
  - event_id, event_title, event_type, company
  - primary_source, supporting_sources, official_source
  - published_date, date_confidence
  - event_confidence, verification_status
  - summary, why_important
  - evidence dict with urls
"""
import os
import sys
import json
import re
import hashlib
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _normalize_title(title: str) -> str:
    t = title.lower().strip()
    t = re.sub(r'[^\w\s]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    # Remove common prefixes
    for prefix in ["breaking ", "exclusive ", "update ", "just in "]:
        if t.startswith(prefix):
            t = t[len(prefix):]
    return t


def _extract_company(title: str, item: dict) -> Optional[str]:
    """Extract most likely company from title (preferred) or source (fallback)."""
    companies = [
        "OpenAI", "Anthropic", "Google DeepMind", "Google", "DeepMind",
        "Meta", "Meta AI", "NVIDIA", "xAI", "DeepSeek", "Qwen", "Alibaba",
        "Mistral", "HuggingFace", "Cohere", "Stability AI", "Figure AI",
        "Physical Intelligence", "Boston Dynamics", "Tesla", "Apple",
        "Microsoft", "Amazon", "Intel", "AMD", "ByteDance", "Moonshot",
        "Zhipu", "Baidu", "Tencent", "Samsung", "OpenAI", "Perplexity",
    ]
    title_lower = _normalize_title(title)
    source_name = item.get("source", "")

    # First: try to find company in title (higher precision)
    for c in sorted(companies, key=len, reverse=True):
        if c.lower() in title_lower:
            return c

    # Second: fallback to source name
    for c in sorted(companies, key=len, reverse=True):
        if c.lower() in source_name.lower():
            return c
    return None


def _extract_model_name(title: str) -> Optional[str]:
    """Extract model name from title."""
    patterns = [
        r'\b(GPT-\d[\w.]*)\b', r'\b(Claude\s*\d[\w.]*)\b',
        r'\b(Gemini\s*\d[\w.]*)\b', r'\b(Llama\s*\d[\w.]*)\b',
        r'\b(DeepSeek[\s-]*V?\d[\w.]*)\b', r'\b(Qwen\d[\w.-]*)\b',
        r'\b(Mistral\s*\w+)\b', r'\b(Grok[\s-]*\d[\w.]*)\b',
        r'\b(Stable\s*Diffusion\s*\d[\w.]*)\b', r'\b(DALL[·E\s]*\d+)\b',
        r'\b(Blackwell\s*\w*)\b', r'\b(MTIA\s*\w*)\b',
    ]
    for pat in patterns:
        m = re.search(pat, title, re.IGNORECASE)
        if m:
            return m.group(1)
    return None


def _same_event_type(item1: dict, item2: dict) -> bool:
    """Check if two items are about the same type of event (both model releases, etc.)."""
    text1 = f"{item1.get('title', '')} {item1.get('description', '')}".lower()
    text2 = f"{item2.get('title', '')} {item2.get('description', '')}".lower()

    _model_release_patterns = [
        "new model", "model release", "preview.*model", "previews.*model",
        "introducing.*model", "launch.*model", "announce.*model",
        "open source.*model", "open weight", "release.*model",
        # Versioned model names as implicit release signals
        r'\b(?:GPT|Claude|Gemini|Llama|DeepSeek|Qwen|Mistral|Grok)[\s-]*(?:V?\d[\w.]*|Pro|Flash|Ultra|Max)\b',
        r'发布', r'开源',  # Chinese release/open-source keywords
    ]
    _chip_patterns = ["chip", "gpu", "tpu", "datacenter", "infrastructure"]
    _funding_patterns = ["funding", "raise", "acquisition", "merge", "valuation"]
    _policy_patterns = ["ban", "regulation", "policy", "lawsuit", "theft", "accuse"]

    type_checks = [
        (_model_release_patterns, "model"),
        (_chip_patterns, "infra"),
        (_funding_patterns, "funding"),
        (_policy_patterns, "policy"),
    ]

    for patterns, _ in type_checks:
        hit1 = any(re.search(p, text1, re.IGNORECASE) for p in patterns)
        hit2 = any(re.search(p, text2, re.IGNORECASE) for p in patterns)
        if hit1 and hit2:
            return True
    return False


def _make_event_key(items: list[dict]) -> str:
    """Generate a stable event key from a group of items."""
    titles = sorted(set(_normalize_title(i.get("title", "")) for i in items))
    combined = " | ".join(titles[:3])
    return hashlib.sha256(combined.encode()).hexdigest()[:16]


def _title_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _normalize_title(a), _normalize_title(b)).ratio()


def merge_items_to_events(items: list[dict], debug: bool = False) -> list[dict]:
    """Merge raw items into canonical events.

    Returns list of event dicts with merged evidence.
    """
    if not items:
        return []

    # Sort by source priority
    source_rank = {"official": 4, "rss": 3, "rss_freshrss": 3, "rss_miniflux": 3,
                   "paper": 2, "api": 2, "search": 1, "html": 1, "community": 1,
                   "web": 1}

    sorted_items = sorted(items, key=lambda x: (
        source_rank.get(x.get("source_type", "web"), 1),
        len(x.get("supporting_sources", [])),
        x.get("body_quality") == "full",
    ), reverse=True)

    # Group items into events
    events = []
    assigned = set()

    for i, item in enumerate(sorted_items):
        if i in assigned:
            continue

        event_items = [item]
        assigned.add(i)

        # Find similar items
        for j, other in enumerate(sorted_items[i+1:], i+1):
            if j in assigned:
                continue

            # Check company match
            comp_a = _extract_company(item.get("title", ""), item)
            comp_b = _extract_company(other.get("title", ""), other)
            company_match = comp_a and comp_b and comp_a.lower() == comp_b.lower()

            # Check model match
            model_a = _extract_model_name(item.get("title", ""))
            model_b = _extract_model_name(other.get("title", ""))
            model_match = model_a and model_b and model_a.lower() == model_b.lower()

            # Check title similarity
            title_sim = _title_similarity(
                item.get("title", ""), other.get("title", "")
            )

            # Merge if any combination is strong enough
            should_merge = False
            if company_match and model_match:
                should_merge = True
            elif company_match and title_sim >= 0.50:
                should_merge = True
            elif model_match and title_sim >= 0.50:
                should_merge = True
            elif title_sim >= 0.75:
                should_merge = True
            elif company_match and _same_event_type(item, other):
                # Same company + both about model releases → merge
                should_merge = True

            if should_merge:
                event_items.append(other)
                assigned.add(j)

        events.append(_build_event(event_items, debug=debug))

    if debug:
        print(f"[event_merge] Merged {len(items)} items into {len(events)} events", file=sys.stderr)
        for ev in events:
            src_count = len(ev.get("supporting_sources", [])) + 1
            print(f"[event_merge]   [{ev.get('event_confidence','?')}] {ev.get('event_title','')[:80]} "
                  f"({src_count} sources)", file=sys.stderr)

    return events


def _build_event(items: list[dict], debug: bool = False) -> dict:
    """Build a canonical event from merged items."""
    primary = items[0]
    titles = list(dict.fromkeys(i.get("title", "") for i in items))
    sources = list(dict.fromkeys(i.get("source", "") for i in items))
    urls = list(dict.fromkeys(i.get("url", "") for i in items if i.get("url")))
    source_types = list(dict.fromkeys(i.get("source_type", "") for i in items))

    # Classify sources
    official_sources = list(dict.fromkeys(
        i.get("source", "") for i in items
        if i.get("source_type") in ("official", "rss", "rss_freshrss", "rss_miniflux")
    ))
    media_sources = list(dict.fromkeys(
        i.get("source", "") for i in items
        if i.get("source_type") in ("web", "html", "search")
    ))
    community_sources = list(dict.fromkeys(
        i.get("source", "") for i in items
        if i.get("source_type") in ("community",)
    ))

    # Determine event confidence
    source_count = len(sources)
    has_official = bool(official_sources)
    has_trusted_media = bool(media_sources)
    has_community = bool(community_sources)

    if has_official and source_count >= 2:
        event_confidence = "high"
    elif has_official or (has_trusted_media and source_count >= 2):
        event_confidence = "medium"
    elif source_count >= 2:
        event_confidence = "medium"
    else:
        event_confidence = "low"

    # Verification status
    if has_official and source_count >= 2:
        verification = "verified"
    elif source_count >= 2:
        verification = "partially_verified"
    elif has_official:
        verification = "partially_verified"
    else:
        verification = "unverified"

    # Date — prefer cross-validated or article-page dates over unvalidated RSS dates
    # Priority: article_page_meta > cross-validated > url_date > text_date > unvalidated RSS
    _date_priority = {
        "article_page_meta": 10,
        "article_page_meta_override": 10,
        "item_published_cross_validated": 8,
        "title_or_description_text": 6,
        "url_date": 4,
        "item_published_unvalidated": 3,
        "item_published": 3,
        "rss_published": 3,
        "rss_updated": 2,
        "collected_at_fallback": 1,
        "now_fallback": 0,
    }
    best_date = primary.get("published_date", "")
    best_conf = primary.get("date_confidence", "low")
    best_priority = _date_priority.get(primary.get("date_source", ""), 0)
    for item in items:
        item_conf = item.get("date_confidence", "low")
        item_priority = _date_priority.get(item.get("date_source", ""), 0)
        item_date = item.get("published_date", "")
        if not item_date:
            continue
        # Higher source priority wins; same priority → higher confidence wins
        if item_priority > best_priority or (
            item_priority == best_priority and item_conf == "high" and best_conf != "high"
        ):
            best_date = item_date
            best_conf = item_conf
            best_priority = item_priority
    pub_date = best_date
    date_conf = best_conf

    # Body quality — use best
    bq_rank = {"full": 3, "partial": 2, "title_only": 1, "none": 0}
    best_bq = max(items, key=lambda x: bq_rank.get(x.get("body_quality", "none"), 0))
    body_quality = best_bq.get("body_quality", "title_only")

    # Best extracted_text_full — keep the longest (most informative) version
    best_etf = ""
    for item in items:
        etf = item.get("extracted_text_full") or ""
        if len(etf) > len(best_etf):
            best_etf = etf
    if not best_etf:
        best_etf = primary.get("extracted_text_full") or ""

    # Best summary — prefer official source's summary
    best_summary = ""
    for item in items:
        if item.get("source_type") in ("official", "rss", "rss_freshrss", "rss_miniflux"):
            desc = item.get("description") or item.get("summary", "")
            if len(desc) > len(best_summary):
                best_summary = desc
    if not best_summary:
        best_summary = primary.get("description", "") or primary.get("summary", "")

    # Title — prefer official source
    event_title = primary.get("title", "")
    for item in items:
        if item.get("source_type") in ("official", "rss", "rss_freshrss", "rss_miniflux"):
            event_title = item.get("title", "")
            break

    # Company
    company = _extract_company(event_title, primary)

    # Event type
    event_type = _classify_event_type(event_title, best_summary)

    return {
        "event_id": _make_event_key(items),
        "event_title": event_title,
        "event_type": event_type,
        "major_event": _is_major_event(event_type, event_title, best_summary),
        "company": company,
        "primary_source": sources[0] if sources else "unknown",
        "supporting_sources": sources[1:] if len(sources) > 1 else [],
        "official_source": official_sources[0] if official_sources else None,
        "all_titles": titles,
        "all_urls": urls,
        "published_date": pub_date,
        "date_confidence": date_conf,
        "event_confidence": event_confidence,
        "verification_status": verification,
        "body_quality": body_quality,
        "summary": best_summary[:1500],
        "extracted_text_full": best_etf[:6000],
        "merged_items": items,
        "source_count": source_count,
        "source_type": source_types[0] if source_types and source_types[0] else "web",
        "is_community_signal": any(i.get("is_community_signal") for i in items),
        "tags": list(dict.fromkeys(tag for item in items for tag in (item.get("tags") or []))),
        "evidence": {
            "primary_source_url": urls[0] if urls else "",
            "supporting_source_urls": urls[1:] if len(urls) > 1 else [],
            "official_source_url": urls[0] if official_sources else None,
            "media_source_urls": [u for i, u in zip(items, urls) if i.get("source_type") in ("web", "html", "search")],
            "community_source_urls": [u for i, u in zip(items, urls) if i.get("source_type") == "community"],
        },
        "uncertainty_notes": [],
    }


def _classify_event_type(title: str, summary: str) -> str:
    """Classify event type from title/summary text."""
    text = f"{title} {summary}".lower()

    weak_type_rules = [
        ("smart_home_pr", [
            "smart home", "whole-home", "全屋智能", "hey tuya", "tuya",
            "pet health", "宠物健康", "aiot", "smart appliance",
        ]),
        ("generic_aiot", [
            "iot", "aiot", "smart device", "smart speaker", "home hub",
        ]),
        ("generic_conference", [
            "conference", "summit", "tech destination", "strictlyvc",
            "lineup", "battlefield", "expo", "sushi tech",
        ]),
        ("generic_event", [
            "event", "register now", "tickets are limited", "remote participation",
        ]),
        ("generic_gadget", [
            "mac mini", "ebay", "shortage", "resale", "marked-up", "gadget",
        ]),
        ("generic_photo_media", [
            "photo contest", "photography", "camera", "what is a photo",
            "news photography",
        ]),
        ("auto_show_marketing", [
            "auto show", "车展", "showroom", "marketing campaign",
        ]),
        ("weak_company_pr", [
            "collaborate to build", "partnership", "partner with",
            "joins stacked", "official media partner", "case study",
        ]),
    ]
    for weak_type, keywords in weak_type_rules:
        if any(kw in text for kw in keywords):
            return weak_type

    # Model release patterns (use regex for flexibility)
    _model_release_re = re.compile(
        r'new\s+(ai\s+)?model|model\s+release|preview\w*\s+(new\s+)?(ai\s+)?model|'
        r'introduc\w+\s+\w+\s+model|launch\w*\s+\w+\s+model|announc\w+\s+\w+\s+model|'
        r'releas\w+\s+\w+\s+model|open\s+(source\s+)?model|open\s+weight',
        re.IGNORECASE
    )
    if _model_release_re.search(text):
        if "open source" in text or "open weight" in text or "open model" in text:
            return "open_weight_model_release"
        return "major_model_release"

    # Versioned model name as model release signal (e.g., "V4", "3.6", "4.7")
    if re.search(r'\b(?:GPT|Claude|Gemini|Llama|DeepSeek|Qwen|Mistral|Grok)[\s-]*(?:V?\d[\w.]*|Pro|Flash|Ultra|Max)\b',
                 text, re.IGNORECASE):
        if "open source" in text or "open weight" in text or "open model" in text:
            return "open_weight_model_release"
        return "major_model_release"
    if any(kw in text for kw in ["api", "now available", "endpoint", "model card"]):
        return "api_model_update"
    if any(kw in text for kw in ["codex", "claude code", "cursor", "copilot", "swe-bench", "coding benchmark", "coding agent"]):
        return "major_agent_or_coding_update"
    if any(kw in text for kw in ["price", "pricing", "cheaper", "free tier"]):
        return "pricing_change"
    if any(kw in text for kw in ["benchmark", "state-of-the-art", "outperform", "record"]):
        return "benchmark_breakthrough"
    if any(kw in text for kw in ["chip", "gpu", "tpu", "infrastructure", "datacenter"]):
        return "major_infra_chip_update"
    if any(kw in text for kw in ["funding", "raise", "acquisition", "merge", "valuation"]):
        return "major_funding_or_acquisition"
    if any(kw in text for kw in ["regulation", "ban", "policy", "executive order"]):
        return "major_policy_regulation"
    if any(kw in text for kw in ["safety", "jailbreak", "misuse", "recall", "security breach"]):
        return "major_safety_incident"
    if any(kw in text for kw in ["robot", "humanoid", "embodied", "vla"]):
        return "major_robotics_release"
    if any(kw in text for kw in [
        "github release", "huggingface release", "open source release", "weights released",
        "llama.cpp", "transformers", "vllm", "ollama", "lerobot",
    ]):
        return "major_open_source_release"
    if any(kw in text for kw in ["dataset", "leaderboard", "evaluation"]):
        return "major_dataset_benchmark"
    return "other"


def _is_major_event(event_type: str, title: str, summary: str) -> bool:
    allowed = {
        "major_model_release",
        "open_weight_model_release",
        "api_model_update",
        "major_agent_or_coding_update",
        "major_infra_chip_update",
        "major_funding_or_acquisition",
        "major_policy_regulation",
        "major_robotics_release",
        "major_open_source_release",
        "benchmark_breakthrough",
        "major_safety_incident",
    }
    if event_type not in allowed:
        return False
    text = f"{title} {summary}".lower()
    weak_kw = [
        "smart home", "whole-home", "宠物健康", "tuya", "conference", "summit",
        "photo contest", "photography", "mac mini", "ebay", "register now",
        "not much happened", "slow news", "quiet day", "nothing to report",
        "daily roundup", "daily digest", "week in review", "this week in",
    ]
    return not any(kw in text for kw in weak_kw)


def select_top_events(events: list[dict], max_events: int = 5,
                       allowed_date_confidence: set = None,
                       allowed_event_confidence: set = None) -> list[dict]:
    """Select top events with hard gates applied.

    Hard gates:
      - date_confidence must not be 'low'
      - event_confidence must be 'high' or 'medium'
      - verification_status must not be 'unverified'
      - body_quality must not be 'none'
    """
    if allowed_date_confidence is None:
        allowed_date_confidence = {"high", "medium"}
    if allowed_event_confidence is None:
        allowed_event_confidence = {"high", "medium"}

    # Weak-title keywords that indicate meta-commentary, not real events
    _weak_title_kw = [
        "not much happened", "slow news", "quiet day", "nothing to report",
        "no major", "week in review", "daily roundup", "daily digest",
        "this week in ai", "nothing new", "recap", "roundup",
    ]

    # Priority scoring
    event_priority = {
        "major_model_release": 100,
        "open_weight_model_release": 95,
        "major_robotics_release": 90,
        "major_infra_chip_update": 85,
        "major_funding_or_acquisition": 80,
        "major_policy_regulation": 75,
        "major_open_source_release": 72,
        "major_agent_or_coding_update": 70,
        "benchmark_breakthrough": 65,
        "api_model_update": 60,
        "pricing_change": 55,
        "major_safety_incident": 50,
        "major_dataset_benchmark": 40,
        "other": 10,
    }
    allowed_top5_types = {
        "major_model_release",
        "open_weight_model_release",
        "api_model_update",
        "major_agent_or_coding_update",
        "major_infra_chip_update",
        "major_funding_or_acquisition",
        "major_policy_regulation",
        "major_robotics_release",
        "major_open_source_release",
        "benchmark_breakthrough",
        "major_safety_incident",
    }

    scored = []
    for ev in events:
        # Hard gates
        if ev.get("date_confidence", "low") not in allowed_date_confidence:
            continue
        if ev.get("event_confidence", "low") not in allowed_event_confidence:
            continue
        if ev.get("verification_status") == "unverified":
            continue
        if ev.get("body_quality") == "none":
            continue
        if not ev.get("major_event", False):
            continue
        if ev.get("event_type") not in allowed_top5_types:
            continue
        # Reject weak-summary events or junk titles
        summary = (ev.get("summary") or "").strip()
        if not summary or len(summary) < 15:
            continue
        if summary in ("无新内容，略。", "同第1条。", "无新内容，略"):
            continue
        # Reject meta-commentary titles that aren't real events
        title_lower = ev.get("event_title", "").lower()
        if any(kw in title_lower for kw in _weak_title_kw):
            continue
        if any(kw in title_lower for kw in ["photo contest", "photography award",
                                              "making sense of the early universe"]):
            continue

        base = event_priority.get(ev.get("event_type", "other"), 10)
        multiplier = 1.0
        if ev.get("event_confidence") == "high":
            multiplier *= 1.3
        if ev.get("verification_status") == "verified":
            multiplier *= 1.2
        if ev.get("source_count", 1) >= 3:
            multiplier *= 1.2
        if ev.get("body_quality") == "full":
            multiplier *= 1.1

        score = base * multiplier
        scored.append((score, ev))

    scored.sort(key=lambda x: -x[0])

    # Apply diversity limits
    selected = []
    company_counts = {}
    source_counts = {}
    arxiv_count = 0

    for score, ev in scored:
        if len(selected) >= max_events:
            break

        company = ev.get("company", "")
        primary_source = ev.get("primary_source", "")

        # Same company max 2
        if company_counts.get(company, 0) >= 2:
            continue
        # Same source max 2
        if source_counts.get(primary_source, 0) >= 2:
            continue
        # arXiv max 1
        if ev.get("all_titles") and any("arxiv" in t.lower() for t in ev["all_titles"]):
            if arxiv_count >= 1:
                continue
            arxiv_count += 1

        selected.append(ev)
        company_counts[company] = company_counts.get(company, 0) + 1
        source_counts[primary_source] = source_counts.get(primary_source, 0) + 1

    # Fallback: if < 3 events, relax gates progressively
    if len(selected) < 3:
        for ev in events:
            if len(selected) >= max_events:
                break
            company = ev.get("company", "")
            primary_source = ev.get("primary_source", "")
            if company_counts.get(company, 0) >= 2:
                continue
            if source_counts.get(primary_source, 0) >= 2:
                continue
            # Pass 2: allow unverified but still require major_event + summary
            if not ev.get("major_event", False):
                continue
            summary = (ev.get("summary") or "").strip()
            if not summary or len(summary) < 15:
                continue
            title_lower = ev.get("event_title", "").lower()
            if any(kw in title_lower for kw in _weak_title_kw):
                continue
            if ev in selected:
                continue
            selected.append(ev)
            company_counts[company] = company_counts.get(company, 0) + 1
            source_counts[primary_source] = source_counts.get(primary_source, 0) + 1

    if len(selected) < 3:
        # Pass 3: allow non-major events with sufficient summary length
        for ev in sorted(events, key=lambda e: -event_priority.get(e.get("event_type", "other"), 10)):
            if len(selected) >= max_events:
                break
            company = ev.get("company", "")
            primary_source = ev.get("primary_source", "")
            if company_counts.get(company, 0) >= 2:
                continue
            if source_counts.get(primary_source, 0) >= 2:
                continue
            summary = (ev.get("summary") or "").strip()
            if not summary or len(summary) < 30:
                continue
            title_lower = ev.get("event_title", "").lower()
            if any(kw in title_lower for kw in _weak_title_kw):
                continue
            if ev in selected:
                continue
            selected.append(ev)
            company_counts[company] = company_counts.get(company, 0) + 1
            source_counts[primary_source] = source_counts.get(primary_source, 0) + 1

    return selected


def rank_events_for_llm(events: list[dict], max_candidates: int = 50, debug: bool = False) -> list[dict]:
    """Rank events by priority for LLM candidate selection.
    
    Unlike select_top_events(), this does NOT apply hard gates.
    It sorts by priority and returns up to max_candidates events,
    excluding only obvious junk (weak titles, empty summaries).
    
    Used by the LLM path: all candidates go to LLM for selection.
    """
    _weak_title_kw = [
        "not much happened", "slow news", "quiet day", "nothing to report",
        "no major", "week in review", "daily roundup", "daily digest",
        "this week in ai", "nothing new", "recap", "roundup",
    ]
    
    event_priority = {
        "major_model_release": 100,
        "open_weight_model_release": 95,
        "major_robotics_release": 90,
        "major_infra_chip_update": 85,
        "major_funding_or_acquisition": 80,
        "major_policy_regulation": 75,
        "major_open_source_release": 72,
        "major_agent_or_coding_update": 70,
        "benchmark_breakthrough": 65,
        "api_model_update": 60,
        "pricing_change": 55,
        "major_safety_incident": 50,
        "major_dataset_benchmark": 40,
        "other": 10,
    }
    
    filtered = []
    for ev in events:
        summary = (ev.get("summary") or "").strip()
        if not summary or len(summary) < 10:
            continue
        if summary in ("无新内容，略。", "同第1条。", "无新内容，略"):
            continue
        title_lower = ev.get("event_title", "").lower()
        if any(kw in title_lower for kw in _weak_title_kw):
            continue
        
        base = event_priority.get(ev.get("event_type", "other"), 10)
        multiplier = 1.0
        if ev.get("event_confidence") == "high":
            multiplier *= 1.3
        if ev.get("verification_status") == "verified":
            multiplier *= 1.2
        if ev.get("source_count", 1) >= 3:
            multiplier *= 1.2
        if ev.get("body_quality") == "full":
            multiplier *= 1.1
        ev["_rank_score"] = round(base * multiplier, 1)
        filtered.append(ev)
    
    filtered.sort(key=lambda x: -x.get("_rank_score", 0))
    
    if debug:
        print(f"[event_merge] rank_events_for_llm: {len(events)} events -> {len(filtered)} after filtering, returning top {min(len(filtered), max_candidates)}", file=sys.stderr)
    
    return filtered[:max_candidates]


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Event-level merger")
    p.add_argument("--input", "-i", help="JSON file with ranked items")
    p.add_argument("--output", "-o", help="Output JSON file")
    p.add_argument("--max-events", type=int, default=5)
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    if args.input:
        with open(args.input) as f:
            data = json.load(f)
        items = data if isinstance(data, list) else (
            data.get("top_items", []) + data.get("category_items", [])
        )
        events = merge_items_to_events(items, debug=args.debug)
        top = select_top_events(events, max_events=args.max_events)
        if args.output:
            with open(args.output, "w") as f:
                json.dump({"events": events, "top_events": top}, f, ensure_ascii=False, indent=2)
        else:
            print(json.dumps({"events_count": len(events), "top_events_count": len(top),
                              "top_events": top}, ensure_ascii=False, indent=2))
    else:
        p.print_help()
