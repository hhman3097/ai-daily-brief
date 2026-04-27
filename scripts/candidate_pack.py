#!/usr/bin/env python3
import json
import os
from typing import Any

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTERMEDIATE_DIR = os.path.join(SKILL_DIR, "reports", "intermediate")


def _clip(text: str, limit: int) -> str:
    text = (text or "").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[:limit]


def _script_score(event: dict) -> dict[str, float]:
    merged = event.get("merged_items", []) or []
    scores = {"impact": 0.0, "freshness": 0.0, "source": 0.0, "novelty": 0.0}
    if not merged:
        return scores
    totals = {k: 0.0 for k in scores}
    counted = 0
    for item in merged:
        item_scores = item.get("_scores") or {}
        if not item_scores:
            continue
        counted += 1
        for key in totals:
            totals[key] += float(item_scores.get(key, 0.0) or 0.0)
    if not counted:
        return scores
    return {k: round(v / counted, 4) for k, v in totals.items()}


def _supporting_sources(event: dict) -> list[dict[str, str]]:
    out = []
    for item in (event.get("merged_items", []) or [])[:5]:
        out.append({
            "title": _clip(item.get("title", ""), 180),
            "source": item.get("source", ""),
            "url": item.get("url", ""),
            "published_date": item.get("published_date") or item.get("published", "")[:10],
        })
    return out


def _body_excerpt(event: dict) -> str:
    merged = event.get("merged_items", []) or []
    primary = merged[0] if merged else {}
    parts = []
    if event.get("summary"):
        parts.append(event["summary"])
    etf = event.get("extracted_text_full") or primary.get("extracted_text_full") or ""
    if etf:
        parts.append(etf)
    for item in merged[:3]:
        desc = item.get("description") or item.get("summary") or ""
        if desc and not any(desc[:50] in p for p in parts if p):
            parts.append(desc)
    if primary.get("title") and primary["title"] not in parts:
        parts.insert(0, primary["title"])
    text = "\n\n".join(_clip(p, 800) for p in parts if p)
    return _clip(text, 3000)


def _event_priority(event: dict) -> tuple[int, int, int]:
    source_count = int(event.get("source_count", 1) or 1)
    confidence = {"high": 3, "medium": 2, "low": 1}.get(event.get("event_confidence", "low"), 1)
    source_level = 0
    for item in event.get("merged_items", []) or []:
        source_level = max(source_level, {"S": 4, "A": 3, "B": 2, "C": 1}.get(item.get("source_level", "C"), 1))
    return (1 if event.get("major_event") else 0, confidence * 10 + source_level, source_count)


def build_candidate_pack(events: list[dict], date_prefix: str, max_candidates: int = 50) -> dict[str, Any]:
    os.makedirs(INTERMEDIATE_DIR, exist_ok=True)

    sorted_events = sorted(events, key=_event_priority, reverse=True)
    candidates = []
    for event in sorted_events[:max_candidates]:
        merged = event.get("merged_items", []) or []
        primary = merged[0] if merged else {}
        excerpt = _body_excerpt(event)
        candidates.append({
            "event_id": event.get("event_id", ""),
            "title": event.get("event_title", primary.get("title", "")),
            "original_title": primary.get("title", ""),
            "source_name": event.get("primary_source", primary.get("source", "")),
            "published_date": event.get("published_date", primary.get("published_date", "")),
            "url": event.get("evidence", {}).get("primary_source_url", "") or primary.get("url", ""),
            "category_hint": primary.get("category", ""),
            "event_type_hint": event.get("event_type", "other"),
            "summary_hint": _clip(event.get("summary", ""), 150),
            "body_excerpt": excerpt,
            "supporting_sources": _supporting_sources(event),
            "major_event": bool(event.get("major_event")),
            "event_confidence": event.get("event_confidence", "low"),
        })

    result = {
        "date": date_prefix,
        "candidate_count": len(candidates),
        "max_candidates": max_candidates,
        "candidates": candidates,
    }
    path = os.path.join(INTERMEDIATE_DIR, f"{date_prefix}-candidate-pack.json")
    with open(path, "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    result["_path"] = path
    return result

