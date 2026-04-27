#!/usr/bin/env python3
"""
Active major event recall — checks must_check_companies for significant news.

Does NOT require SEARCHENGINE_URL. Works in two phases:
  Phase 1: Scan already-collected items for major event signals.
  Phase 2: If SEARCHENGINE_URL is available, do supplemental search.

Outputs:
  - major_events: list of detected major events
  - coverage_gaps: per-company coverage status
  - missed_major_event_warnings: high-priority events that might be missing
"""
import os
import sys
import json
import yaml
import re
from datetime import datetime, timezone, timedelta
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")


def _load_config() -> dict:
    path = os.path.join(CONFIG_DIR, "major_events.yaml")
    if os.path.exists(path):
        with open(path) as f:
            return yaml.safe_load(f) or {}
    return {}


def _get_company_names() -> list[str]:
    """Return all company names (and common aliases)."""
    cfg = _load_config()
    names = []
    for c in cfg.get("must_check_companies", []):
        names.append(c.get("name", ""))
        # Add aliases for matching
        name_lower = c.get("name", "").lower()
        if "deepseek" in name_lower:
            names.append("DeepSeek-V")
            names.append("DeepSeek V")
        if "qwen" in name_lower:
            names.append("Qwen2")
            names.append("Qwen3")
        if "openai" in name_lower:
            names.append("GPT-")
            names.append("ChatGPT")
        if "anthropic" in name_lower:
            names.append("Claude")
        if "google" in name_lower:
            names.append("Gemini")
        if "meta" in name_lower:
            names.append("Llama")
        if "nvidia" in name_lower:
            names.append("Blackwell")
    return names


def detect_major_events(items: list[dict], debug: bool = False) -> dict:
    """Phase 1: Scan collected items for major event signals.

    Returns dict with:
      - major_events: detected events
      - coverage_gaps: per-company coverage status
      - missed_major_event_warnings: companies with zero coverage
    """
    cfg = _load_config()
    companies = cfg.get("must_check_companies", [])
    event_types = cfg.get("major_event_types", [])
    event_keywords = cfg.get("event_type_keywords", {})
    trusted_media = cfg.get("trusted_media_sources", [])
    all_names = _get_company_names()

    # Per-company tracking
    company_coverage = {}
    for c in companies:
        name = c.get("name", "")
        company_coverage[name] = {
            "company": name,
            "priority": c.get("priority", "medium"),
            "official_source_status": "unknown",
            "rss_or_api_items_count": 0,
            "trusted_media_mentions_count": 0,
            "smol_ai_mentions_count": 0,
            "hf_github_mentions_count": 0,
            "major_event_candidates_count": 0,
            "coverage_status": "poor",
            "notes": [],
            "sample_items": [],
        }

    major_events = []

    # Scan items for company mentions with event signals
    for item in items:
        title = item.get("title", "")
        desc = item.get("description", "") or item.get("summary", "")
        source = item.get("source", "")
        source_type = item.get("source_type", "")
        full_text = f"{title} {desc}"

        # Check which companies are mentioned
        for c in companies:
            name = c.get("name", "")
            if name not in company_coverage:
                continue
            cc = company_coverage[name]

            # Detect mention
            name_lower = name.lower()
            if name_lower not in full_text.lower():
                # Check aliases
                found = False
                for alias in all_names:
                    if alias.lower() in full_text.lower():
                        found = True
                        break
                if not found:
                    continue

            # Classify the mention type
            if source_type in ("rss", "rss_freshrss", "rss_miniflux", "official", "api"):
                cc["rss_or_api_items_count"] += 1
            if source in trusted_media:
                cc["trusted_media_mentions_count"] += 1
            if item.get("is_smol_aggregator") or source == "smol.ai":
                cc["smol_ai_mentions_count"] += 1
            if source_type in ("paper",) or "github" in source.lower() or "huggingface" in source.lower():
                cc["hf_github_mentions_count"] += 1

            cc["sample_items"].append({
                "title": title[:100],
                "source": source,
                "source_type": source_type,
            })

            # Check for major event signal (only count once per item per company)
            has_event_signal = False
            for event_type in event_types:
                if has_event_signal:
                    break
                keywords = event_keywords.get(event_type, [])
                for kw in keywords:
                    if re.search(kw, full_text, re.IGNORECASE):
                        major_events.append({
                            "company": name,
                            "event_type": event_type,
                            "title": title[:200],
                            "source": source,
                            "source_type": source_type,
                            "url": item.get("url", ""),
                            "published_date": item.get("published_date", ""),
                            "matched_keyword": kw,
                        })
                        cc["major_event_candidates_count"] += 1
                        has_event_signal = True
                        break

    # Determine coverage status per company
    for c in companies:
        name = c.get("name", "")
        if name not in company_coverage:
            continue
        cc = company_coverage[name]
        total_mentions = (cc["rss_or_api_items_count"] + cc["trusted_media_mentions_count"] +
                          cc["smol_ai_mentions_count"] + cc["hf_github_mentions_count"])

        if total_mentions >= 3 and cc["rss_or_api_items_count"] >= 1:
            cc["coverage_status"] = "good"
        elif total_mentions >= 1:
            cc["coverage_status"] = "partial"
        elif c.get("rss_feeds") or c.get("official_blog"):
            cc["coverage_status"] = "poor"
            cc["notes"].append("has configured feeds but no items captured")
        else:
            cc["coverage_status"] = "unavailable"
            cc["notes"].append("no configured feeds or API sources")

    # Build missed major event warnings
    missed_warnings = []
    for c in companies:
        name = c.get("name", "")
        if name not in company_coverage:
            continue
        cc = company_coverage[name]
        priority = c.get("priority", "medium")
        if priority in ("critical", "high") and cc["coverage_status"] in ("poor", "unavailable"):
            severity = "high" if priority == "critical" else "medium"
            missed_warnings.append({
                "company": name,
                "severity": severity,
                "coverage_status": cc["coverage_status"],
                "reason": f"No items captured for {name} — possible coverage gap",
            })

    if debug:
        for name, cc in sorted(company_coverage.items()):
            status = cc["coverage_status"]
            flag = "⚠ " if status in ("poor", "unavailable") else "  "
            print(f"[major_events] {flag}{name}: {status} "
                  f"(rss={cc['rss_or_api_items_count']} media={cc['trusted_media_mentions_count']} "
                  f"smol={cc['smol_ai_mentions_count']} hfgh={cc['hf_github_mentions_count']})",
                  file=sys.stderr)

    return {
        "major_events": major_events,
        "company_coverage": company_coverage,
        "missed_warnings": missed_warnings,
        "warnings_count": len(missed_warnings),
    }


def collect_all(items: list[dict], debug: bool = False) -> dict:
    """Main entry point — detect major events from collected items."""
    return detect_major_events(items, debug=debug)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Major event active recall")
    p.add_argument("--input", "-i", help="JSON file with collected items")
    p.add_argument("--lookback-hours", type=int, default=168)
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    items = []
    if args.input:
        with open(args.input) as f:
            items = json.load(f)

    result = detect_major_events(items, debug=args.debug)
    if args.debug:
        print(json.dumps({
            "events_count": len(result["major_events"]),
            "warnings": [w["company"] for w in result["missed_warnings"]],
        }, ensure_ascii=False, indent=2))
