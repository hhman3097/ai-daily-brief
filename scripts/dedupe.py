#!/usr/bin/env python3
"""
Deduplicate and merge related items from collected sources.
Rules:
1. Exact URL dedup
2. Title similarity dedup (using simple token overlap)
3. Same-event merging (multiple sources covering same event)
4. Official sources preferred over reposts
"""
import os
import sys
import json
import re
from urllib.parse import urlparse, urldefrag
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _normalize_url(url: str) -> str:
    """Normalize URL for dedup: remove fragments, trailing slash, utm params."""
    try:
        parsed = urlparse(url)
        # Remove utm_* query params
        query = "&".join(
            p for p in parsed.query.split("&") if not p.startswith("utm_")
        )
        normalized = parsed._replace(
            fragment="", query=query, path=parsed.path.rstrip("/") or "/"
        )
        return normalized.geturl()
    except Exception:
        return url


def _tokenize_title(title: str) -> set[str]:
    """Tokenize title into lowercase word tokens."""
    title = title.lower()
    title = re.sub(r"[^\w\s]", " ", title)
    tokens = set(title.split())
    # Remove very short tokens
    return {t for t in tokens if len(t) > 1}


def _title_similarity(t1: str, t2: str) -> float:
    """Compute Jaccard similarity between two titles."""
    tokens1 = _tokenize_title(t1)
    tokens2 = _tokenize_title(t2)
    if not tokens1 or not tokens2:
        return 0.0
    intersection = tokens1 & tokens2
    union = tokens1 | tokens2
    return len(intersection) / len(union) if union else 0.0


def _is_likely_same_event(item1: dict, item2: dict, threshold: float = 0.55) -> bool:
    """Check if two items likely refer to the same event."""
    t1 = item1.get("title", "")
    t2 = item2.get("title", "")
    if not t1 or not t2:
        return False

    # Same-source items: lower threshold (same org, multiple articles about same event)
    same_source = item1.get("source") == item2.get("source")
    effective_threshold = 0.35 if same_source else threshold

    sim = _title_similarity(t1, t2)
    if sim >= effective_threshold:
        return True

    # If title similarity is borderline (≥0.3), also check description overlap
    if sim >= 0.30:
        d1 = (item1.get("description") or item1.get("summary") or "")[:500]
        d2 = (item2.get("description") or item2.get("summary") or "")[:500]
        if d1 and d2:
            desc_sim = _title_similarity(d1, d2)
            if desc_sim >= 0.40:
                return True

    # Cross-source burst detection: check if both items mention the same key entity
    # (e.g., both mention "DeepSeek-V3" or "GPT-5.5" in titles)
    if _shared_key_entity(t1, t2):
        return True

    return False


_KEY_ENTITIES_PATTERN = re.compile(
    r'\b(GPT-\d+(?:\.\d+)?|Claude\s*\d*\.?\d*|Gemini\s*\d*\.?\d*|'
    r'Llama\s*\d*\.?\d*|DeepSeek[-\s]*\w*\d*|Qwen\s*\d*\.?\d*|'
    r'Grok\s*\d*\.?\d*|Mistral\s*\w*|Mythos|Blackwell|'
    r'GR00T|pi0|OpenVLA|Sora|DALL-E|Stable Diffusion\s*\d*|'
    r'RT-\d|Figure\s*\d*|Atlas|Spot\s|Optimus|Digit\s|'
    r'Anthropic\b|OpenAI\b|DeepMind\b|NVIDIA\b|xAI\b|'
    r'Meta\b|Google\b|Amazon\b|Microsoft\b|Apple\b|'
    r'Samsung\b|Tesla\b|Boston Dynamics\b|Cohere\b)',
    re.IGNORECASE
)


def _shared_key_entity(t1: str, t2: str) -> bool:
    """Check if two titles share a key named entity (model/product/company name)."""
    entities1 = set(m.group(0).lower() for m in _KEY_ENTITIES_PATTERN.finditer(t1))
    entities2 = set(m.group(0).lower() for m in _KEY_ENTITIES_PATTERN.finditer(t2))
    if not entities1 or not entities2:
        return False
    return bool(entities1 & entities2)


def _source_priority(item: dict) -> int:
    """Higher number = higher priority source."""
    level = item.get("source_level", "B")
    stype = item.get("source_type", "web")
    priority = {"S": 4, "A": 3, "B": 2, "C": 1}.get(level, 1)
    if stype in ("rss",):
        priority += 2  # RSS has full publisher content, prefer over web/html
    elif stype in ("official", "paper"):
        priority += 1
    return priority


def _body_quality_score(item: dict) -> int:
    """Tiebreaker: prefer items with better body quality."""
    bq = item.get("body_quality", "none")
    return {"full": 3, "partial": 2, "title_only": 1}.get(bq, 0)


def _is_better_than(a: dict, b: dict) -> bool:
    """Return True if item 'a' should replace item 'b' as primary.
    Higher source priority wins; equal priority → better body wins."""
    pa = _source_priority(a)
    pb = _source_priority(b)
    if pa != pb:
        return pa > pb
    return _body_quality_score(a) > _body_quality_score(b)


def _merge_items(primary: dict, secondary: dict) -> dict:
    """Merge secondary item into primary as supporting source."""
    merged = dict(primary)
    supporting = merged.get("supporting_sources", [])
    supporting.append(
        {
            "title": secondary.get("title", ""),
            "url": secondary.get("url", ""),
            "source": secondary.get("source", ""),
            "source_level": secondary.get("source_level", "B"),
        }
    )
    merged["supporting_sources"] = supporting
    # If any source is community signal, mark it
    if secondary.get("is_community_signal"):
        merged["is_community_signal"] = True
    return merged


def deduplicate(items: list[dict]) -> list[dict]:
    """Deduplicate and merge items."""
    if not items:
        return []

    # Stage 1: Exact URL dedup
    seen_urls: dict[str, dict] = {}
    for item in items:
        url = _normalize_url(item.get("url", ""))
        if not url:
            continue
        if url in seen_urls:
            existing = seen_urls[url]
            if _is_better_than(item, existing):
                seen_urls[url] = _merge_items(item, existing)
            else:
                seen_urls[url] = _merge_items(existing, item)
        else:
            seen_urls[url] = dict(item)

    stage1 = list(seen_urls.values())

    # Stage 2: Title similarity dedup and event merging
    merged: list[dict] = []
    used = set()

    for i, item in enumerate(stage1):
        if i in used:
            continue
        best = dict(item)
        best_idx = i
        used.add(i)

        for j, other in enumerate(stage1):
            if j in used:
                continue
            if _is_likely_same_event(item, other):
                used.add(j)
                if _is_better_than(other, best):
                    best = _merge_items(other, best)
                else:
                    best = _merge_items(best, other)

        merged.append(best)

    # Sort by source priority (S first) then by date
    merged.sort(
        key=lambda x: (-_source_priority(x), x.get("published_date") or x.get("published") or "")
    )

    return merged


def deduplicate_file(input_path: str, output_path: Optional[str] = None) -> list[dict]:
    """Load from file, dedup, optionally save."""
    with open(input_path) as f:
        items = json.load(f)

    result = deduplicate(items)

    if output_path:
        with open(output_path, "w") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"[dedupe] Saved {len(result)} items to {output_path}", file=sys.stderr)

    return result


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="Deduplicate collected items")
    p.add_argument("input", nargs="?", help="Input JSON file (or stdin if omitted)")
    p.add_argument("--output", "-o", type=str, help="Output JSON file")
    args = p.parse_args()

    if args.input:
        result = deduplicate_file(args.input, args.output)
    else:
        data = json.load(sys.stdin)
        result = deduplicate(data)

    print(json.dumps(result, ensure_ascii=False, indent=2))
