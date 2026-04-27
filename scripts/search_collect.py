#!/usr/bin/env python3
"""
Search for AI company news via SearXNG (self-hosted search engine).

Fills gaps for sources blocked by 403/429 from datacenter IPs.
If SEARCHENGINE_URL is not set, skip gracefully.

Usage:
  python3 scripts/search_collect.py search --company Anthropic --days 7
  python3 scripts/search_collect.py collect --lookback-hours 168
  python3 scripts/search_collect.py query "OpenAI GPT-5.5" --days 7
"""
import os
import sys
import json
import yaml
import re
import hashlib
from urllib.parse import urlparse
from datetime import datetime, timezone, timedelta

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")
_sys_path = SCRIPTS_DIR
if _sys_path not in sys.path:
    sys.path.insert(0, _sys_path)
from date_utils import _extract_url_date

SEARX_URL = os.environ.get("SEARCHENGINE_URL", "").rstrip("/")

try:
    from fetch_utils import fetch as _fetch_url, USER_AGENT, set_debug
    HAS_FETCH_UTILS = True
except ImportError:
    HAS_FETCH_UTILS = False
    import urllib.request
    import urllib.parse

    USER_AGENT = "ai-daily-brief/0.2"
    def _fetch_url(url, **kwargs):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8", errors="replace"), resp.status, None
        except Exception as e:
            return None, 0, str(e)
    def set_debug(enabled):
        pass


def _load_tracked_companies() -> list[str]:
    """Load tracked companies from keywords.yaml."""
    path = os.path.join(CONFIG_DIR, "keywords.yaml")
    if not os.path.exists(path):
        return _DEFAULT_COMPANIES
    try:
        with open(path) as f:
            data = yaml.safe_load(f) or {}
        return data.get("tracked_companies", _DEFAULT_COMPANIES)
    except Exception:
        return _DEFAULT_COMPANIES


def _load_trusted_domains() -> set[str]:
    """Load trusted domains from keywords.yaml."""
    path = os.path.join(CONFIG_DIR, "keywords.yaml")
    if not os.path.exists(path):
        return set()
    try:
        with open(path) as f:
            data = yaml.safe_load(f) or {}
        return set(d.lower() for d in data.get("trusted_domains", []))
    except Exception:
        return set()


_DEFAULT_COMPANIES = [
    "Anthropic", "OpenAI", "Google DeepMind", "Meta AI",
    "NVIDIA AI", "ByteDance AI", "Alibaba Qwen", "Zhipu AI",
    "DeepSeek", "xAI", "Mistral AI", "Cohere", "Stability AI",
    "HuggingFace",
]

_TRUSTED_DOMAINS = _load_trusted_domains()


def _domain_of(url_str: str) -> str:
    try:
        return urlparse(url_str).netloc.lower().replace("www.", "")
    except Exception:
        return ""


def _site_is_trusted(url_str: str) -> bool:
    domain = _domain_of(url_str)
    if not domain:
        return False
    for td in _TRUSTED_DOMAINS:
        if domain == td or domain.endswith("." + td):
            return True
    return False


def _searx_search(query: str, days: int = 7, max_results: int = 8) -> list[dict]:
    """Perform a SearXNG search."""
    if not SEARX_URL:
        return []

    import urllib.parse
    import urllib.request

    params = urllib.parse.urlencode({
        "q": query,
        "format": "json",
        "categories": "news",
        "time_range": f"{days}d",
        "language": "en",
    })

    try:
        url = f"{SEARX_URL}/search?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
    except Exception as e:
        print(f"[search_collect] SearXNG error for '{query}': {e}", file=sys.stderr)
        return []

    results = data.get("results", [])
    items = []
    seen_urls = set()

    for r in results[:max_results]:
        url = r.get("url", "")
        # Dedup
        url_hash = hashlib.md5(url.encode()).hexdigest()
        if url_hash in seen_urls:
            continue
        seen_urls.add(url_hash)

        domain = _domain_of(url)
        is_trusted = _site_is_trusted(url)
        source_level = "B" if is_trusted else "C"

        published_raw = r.get("publishedDate", "")
        if not published_raw:
            # Try URL date extraction as fallback
            url_dt = _extract_url_date(url) if url else None
            published_raw = url_dt.isoformat() if url_dt else ""

        items.append({
            "title": r.get("title", "")[:200],
            "description": (r.get("content") or r.get("snippet", ""))[:300],
            "summary": (r.get("content") or r.get("snippet", ""))[:300],
            "url": url,
            "published": published_raw,
            "source": f"SearXNG: {query[:40]}",
            "source_type": "search",
            "source_level": source_level,
            "category": "news",
            "tags": ["search", "company-news", f"domain:{domain}"],
            "body_quality": "partial" if r.get("content") else "title_only",
            "is_search_result": True,
            "source_domain": domain,
            "is_trusted_domain": is_trusted,
        })

    return items


def search_company(company: str, days: int = 7) -> list[dict]:
    """Search for news about a specific AI company."""
    query = f"{company} AI news"
    return _searx_search(query, days)


def search_query(query: str, days: int = 7) -> list[dict]:
    """Search for a custom query."""
    return _searx_search(query, days)


def search_companies(lookback_hours: int = 24) -> list[dict]:
    """Search for news about all tracked companies."""
    if not SEARX_URL:
        print("[search_collect] SEARCHENGINE_URL not set — skipping search", file=sys.stderr)
        return []

    days = max(1, lookback_hours // 24)
    companies = _load_tracked_companies()
    print(f"[search_collect] Searching {len(companies)} companies (days={days})", file=sys.stderr)

    all_items = []
    for company in companies:
        try:
            items = search_company(company, days)
            if items:
                print(f"[search_collect]   {company}: {len(items)} results", file=sys.stderr)
            all_items.extend(items)
        except Exception as e:
            print(f"[search_collect]   {company}: failed — {e}", file=sys.stderr)
            continue

    # Dedup by URL
    seen = set()
    unique = []
    for item in all_items:
        key = hashlib.md5(item.get("url", "").encode()).hexdigest()
        if key not in seen:
            seen.add(key)
            unique.append(item)

    trusted = sum(1 for i in unique if i.get("is_trusted_domain"))
    print(f"[search_collect] Total: {len(unique)} results ({trusted} from trusted domains)", file=sys.stderr)
    return unique


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="SearXNG company news search")
    subparsers = parser.add_subparsers(dest="cmd")

    search_p = subparsers.add_parser("search", help="Search specific company")
    search_p.add_argument("--company", type=str, required=True)
    search_p.add_argument("--days", type=int, default=7)

    query_p = subparsers.add_parser("query", help="Custom search query")
    query_p.add_argument("query", type=str)
    query_p.add_argument("--days", type=int, default=7)

    collect_p = subparsers.add_parser("collect", help="Search all tracked companies")
    collect_p.add_argument("--lookback-hours", type=int, default=24)

    args = parser.parse_args()

    if args.cmd == "search":
        results = search_company(args.company, args.days)
    elif args.cmd == "query":
        results = search_query(args.query, args.days)
    elif args.cmd == "collect":
        results = search_companies(args.lookback_hours)
    else:
        # Default: show help
        parser.print_help()
        results = []

    print(json.dumps(results, ensure_ascii=False, indent=2))
