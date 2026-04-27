#!/usr/bin/env python3
"""
Orchestrate all source collectors and merge results.

Collector routing based on fetch_mode:
- rss      -> rss_fetch.fetch_direct_rss() (direct RSS) + FreshRSS/Miniflux
- api      -> arxiv_collect, github_collect, hf_collect (API-based)
- html     -> web_collect.fetch_all_web()
- search   -> search_collect.search_companies() (if SEARCHENGINE_URL set)
- smol.ai  -> smol_collect.fetch_smol() (always attempted, high-quality aggregator)
- community -> community_collect.fetch_community() (HN, Reddit with proxy)

Each collector is wrapped in try/except — single source failure never kills pipeline.
"""
import os
import sys
import json
import importlib.util

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")


def _import_module(name: str):
    path = os.path.join(SCRIPTS_DIR, f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def collect_all(lookback_hours: int = 24) -> list[dict]:
    """Run all collectors and return merged results."""
    all_items: list[dict] = []

    collectors = [
        # Tier 1: RSS (direct RSS from sources.yaml + FreshRSS/Miniflux)
        ("rss_fetch", "fetch_rss", "RSS feeds"),
        # Tier 2: API-based (arXiv, GitHub, HuggingFace)
        ("arxiv_collect", "collect_arxiv", "arXiv papers"),
        ("github_collect", "fetch_github", "GitHub"),
        ("hf_collect", "fetch_hf", "HuggingFace"),
        # Tier 3: HTML scraping (only sources with fetch_mode=html)
        ("web_collect", "fetch_all_web", "Web (HTML)"),
        # Tier 4: Community (HN, Reddit with proxy support)
        ("community_collect", "fetch_community", "Community"),
        # Tier 5: Search (SearXNG for company-specific news)
        ("search_collect", "search_companies", "Search (SearXNG)"),
        # Tier 6: smol.ai (high-quality AI news aggregator)
        ("smol_collect", None, "smol.ai"),  # Special: takes date_str not lookback_hours
    ]

    for module_name, func_name, label in collectors:
        try:
            mod = _import_module(module_name)
            if module_name == "smol_collect":
                from datetime import datetime as _dt, timezone as _tz, timedelta as _td
                date_str = (_dt.now(_tz.utc) - timedelta(hours=lookback_hours)).strftime("%Y-%m-%d")
                func = getattr(mod, "fetch_smol")
                items = func(date_str)
            else:
                func = getattr(mod, func_name)
                items = func(lookback_hours)
            print(f"[collect_sources] {label}: {len(items)} items", file=sys.stderr)
            all_items.extend(items)
        except Exception as e:
            print(f"[collect_sources] ERROR in {module_name}: {e}", file=sys.stderr)
            continue

    return all_items


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Run all source collectors")
    p.add_argument("--lookback-hours", type=int, default=24)
    p.add_argument("--output", type=str, default=None)
    args = p.parse_args()

    results = collect_all(args.lookback_hours)

    if args.output:
        with open(args.output, "w") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(f"[collect_sources] Saved {len(results)} items to {args.output}")

    print(json.dumps(results, ensure_ascii=False, indent=2))
