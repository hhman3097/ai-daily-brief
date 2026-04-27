#!/usr/bin/env python3
"""
Fetch articles from RSS sources — supports three tiers:

Tier 1: Direct RSS from config/sources.yaml (fetch_mode=rss, has rss_url)
Tier 2: FreshRSS API (if FRESHRSS_URL configured)
Tier 3: Miniflux API (if MINIFLUX_URL configured)

For each RSS source, records:
- success_count, fail_reason, latest_entry_time
- Per-item: title, link, published, summary, source_name, source_level, category, tags
- body_quality: full | partial | title_only | none

Individual RSS source failures never block the pipeline.
"""
import os
import sys
import json
import yaml
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")

# Try to use fetch_utils
try:
    from fetch_utils import fetch as _fetch_url, set_debug
    HAS_FETCH_UTILS = True
except ImportError:
    HAS_FETCH_UTILS = False

    def _fetch_url(url, **kwargs):
        req = urllib.request.Request(url, headers={"User-Agent": "ai-daily-brief/0.2"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read().decode("utf-8", errors="replace"), resp.status, None
        except urllib.error.HTTPError as e:
            return None, e.code, f"HTTP {e.code}"
        except Exception as e:
            return None, 0, str(e)

    def set_debug(enabled):
        pass

ALL_CATEGORIES = ["official", "media_en", "media_cn", "papers", "aggregators", "embodied_ai", "community"]


def _env(name: str) -> Optional[str]:
    return os.environ.get(name, "").strip() or None


# ---- Tier 1: Direct RSS from sources.yaml ----

def _load_rss_sources() -> list[dict]:
    """Load all fetch_mode=rss, enabled=true sources from sources.yaml with rss_url."""
    path = os.path.join(CONFIG_DIR, "sources.yaml")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        raw = yaml.safe_load(f) or {}

    sources = []
    for category in ALL_CATEGORIES:
        for s in raw.get(category, []):
            if not s.get("enabled", True):
                continue
            if s.get("fetch_mode") != "rss":
                continue
            rss_url = s.get("rss_url", "").strip()
            if not rss_url:
                continue
            sources.append(s)
    return sources


def _parse_rss(xml_data: str, source: dict, lookback_hours: int) -> list[dict]:
    """Parse RSS/Atom XML and return structured items."""
    import feedparser
    feed = feedparser.parse(xml_data)

    if feed.bozo and not feed.entries:
        print(f"[rss_fetch] Parse warning for {source.get('name')}: {feed.bozo_exception}", file=sys.stderr)
        return []

    items = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    source_name = source.get("name", "")
    source_level = source.get("source_level", "A")
    category = source.get("category", "news")
    tags = source.get("tags", [])
    max_items = 30

    for entry in feed.entries[:max_items]:
        # Parse date
        pub_dt = None
        date_source = "rss_published"
        if hasattr(entry, "published_parsed") and entry.published_parsed:
            pub_dt = datetime(*entry.published_parsed[:6]).replace(tzinfo=timezone.utc)
        elif hasattr(entry, "updated_parsed") and entry.updated_parsed:
            pub_dt = datetime(*entry.updated_parsed[:6]).replace(tzinfo=timezone.utc)
            date_source = "rss_updated"
        else:
            # No date from RSS — let downstream date_utils handle it
            pub_dt = None
            date_source = "rss_no_date"

        if pub_dt and pub_dt < cutoff:
            continue

        title = entry.get("title", "").strip()
        link = entry.get("link", "")

        # Get content: prefer content:encoded, then content, then summary, then description
        summary = ""
        body_quality = "none"

        # Try content:encoded
        if hasattr(entry, "content") and entry.content:
            summary = entry.content[0].get("value", "")
        elif hasattr(entry, "summary_detail") and entry.summary_detail:
            summary = entry.summary_detail.get("value", "")
        elif hasattr(entry, "summary"):
            summary = entry.summary
        elif hasattr(entry, "description"):
            summary = entry.description

        # Clean HTML
        if summary:
            from html.parser import HTMLParser
            class Stripper(HTMLParser):
                def __init__(self):
                    super().__init__()
                    self.text = []
                def handle_data(self, d):
                    self.text.append(d)
            s = Stripper()
            try:
                s.feed(summary)
                summary = " ".join(s.text).strip()
            except Exception:
                pass

        # Determine body quality
        text_len = len(summary)
        if text_len > 400:
            body_quality = "full"
        elif text_len > 100:
            body_quality = "partial"
        elif title:
            body_quality = "title_only"

        if not title:
            continue

        items.append({
            "title": title[:200],
            "url": link,
            "summary": summary[:800] if summary else title,
            "description": summary[:800] if summary else title,
            "published": pub_dt.isoformat() if pub_dt else "",
            "date_source": date_source,
            "source": source_name,
            "source_type": "rss",
            "source_level": source_level,
            "category": category,
            "tags": tags,
            "body_quality": body_quality,
            "is_rss_direct": True,
        })

    return items


def fetch_direct_rss(lookback_hours: int = 24) -> list[dict]:
    """Fetch from all direct RSS sources configured in sources.yaml."""
    sources = _load_rss_sources()
    if not sources:
        print("[rss_fetch] No direct RSS sources configured (need rss_url in sources.yaml)", file=sys.stderr)
        return []

    print(f"[rss_fetch] {len(sources)} direct RSS sources to fetch", file=sys.stderr)
    all_items = []

    for src in sources:
        name = src.get("name", "unknown")
        rss_url = src.get("rss_url", "")
        try:
            body, code, error = _fetch_url(rss_url, timeout=20)
            if body is None:
                print(f"[rss_fetch]   {name}: {error} (code={code})", file=sys.stderr)
                continue

            items = _parse_rss(body, src, lookback_hours)
            print(f"[rss_fetch]   {name}: {len(items)} items", file=sys.stderr)
            all_items.extend(items)
        except Exception as e:
            print(f"[rss_fetch]   {name}: ERROR — {e}", file=sys.stderr)
            continue

    return all_items


# ---- Source matching for FreshRSS/Miniflux ----

def _load_source_registry() -> dict[str, dict]:
    """Build a lookup table of known sources from sources.yaml.
    Keys: feed URL (normalized), feed title (lowercased)."""
    registry = {}
    try:
        path = os.path.join(CONFIG_DIR, "sources.yaml")
        if not os.path.exists(path):
            return registry
        with open(path) as f:
            raw = yaml.safe_load(f) or {}

        for category in raw:
            if not isinstance(raw[category], list):
                continue
            for s in raw[category]:
                if not isinstance(s, dict):
                    continue
                if not s.get("enabled", True):
                    continue
                name = s.get("name", "")
                rss_url = s.get("rss_url", "")
                level = s.get("level", s.get("source_level", ""))
                tags = s.get("tags", [])
                cat = s.get("category", category)

                if rss_url:
                    registry[rss_url] = {
                        "name": name, "level": level, "tags": tags, "category": cat,
                    }
                if name:
                    registry[name.lower()] = {
                        "name": name, "level": level, "tags": tags, "category": cat,
                    }
    except Exception:
        pass
    return registry


def _match_source(feed_url: str, feed_title: str) -> dict:
    """Match a feed URL or title against known sources in sources.yaml.
    Returns dict with name, source_level, category, tags, or defaults.
    """
    registry = _load_source_registry()

    # Try exact URL match first
    if feed_url in registry:
        info = registry[feed_url]
        return {
            "source_name": info["name"] or feed_title,
            "source_level": info["level"] or "B",
            "category": info.get("category", "news"),
            "tags": info.get("tags", []),
            "_matched": True,
        }

    # Try partial URL match (domain + path prefix)
    from urllib.parse import urlparse
    try:
        parsed = urlparse(feed_url)
        feed_domain_path = f"{parsed.netloc}{parsed.path}".lower()
        for url, info in registry.items():
            try:
                r_parsed = urlparse(url)
                r_domain_path = f"{r_parsed.netloc}{r_parsed.path}".lower()
                if feed_domain_path.startswith(r_domain_path.rstrip("/")):
                    return {
                        "source_name": info["name"] or feed_title,
                        "source_level": info["level"] or "B",
                        "category": info.get("category", "news"),
                        "tags": info.get("tags", []),
                        "_matched": True,
                    }
            except Exception:
                continue
    except Exception:
        pass

    # Try feed title match
    title_lower = feed_title.lower().strip()
    if title_lower in registry:
        info = registry[title_lower]
        return {
            "source_name": info["name"] or feed_title,
            "source_level": info["level"] or "B",
            "category": info.get("category", "news"),
            "tags": info.get("tags", []),
            "_matched": True,
        }

    # No match — return defaults
    return {
        "source_name": feed_title,
        "source_level": "B",
        "category": "news",
        "tags": [],
        "_matched": False,
        "_unmatched_feed": True,
    }


_UNMATCHED_FRESHRSS_FEEDS: set[str] = set()
_UNMATCHED_MINIFLUX_FEEDS: set[str] = set()


def get_unmatched_feeds() -> dict:
    """Return unmatched feed info for debug output."""
    return {
        "freshrss": sorted(_UNMATCHED_FRESHRSS_FEEDS),
        "miniflux": sorted(_UNMATCHED_MINIFLUX_FEEDS),
    }


# ---- Tier 2: FreshRSS ----

def fetch_freshrss(lookback_hours: int = 24) -> list[dict]:
    """Fetch from FreshRSS via Google Reader compatible API."""
    base_url = _env("FRESHRSS_URL")
    user = _env("FRESHRSS_USER")
    password = _env("FRESHRSS_API_PASSWORD")

    if not base_url or not user or not password:
        return []

    try:
        import base64
        api_url = f"{base_url.rstrip('/')}/api/greader.php/reader/api/0/stream/contents/reading-list?n=200"
        auth = f"{user}:{password}"
        encoded = base64.b64encode(auth.encode()).decode()

        req = urllib.request.Request(api_url)
        req.add_header("Authorization", f"Basic {encoded}")
        req.add_header("User-Agent", "ai-daily-brief/0.2")

        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())

        items = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

        for entry in data.get("items", []):
            published = datetime.fromtimestamp(entry.get("published", 0), tz=timezone.utc)
            if published < cutoff:
                continue

            summary = entry.get("summary", {}).get("content", "")
            body_quality = "full" if len(summary) > 400 else ("partial" if len(summary) > 100 else "title_only")

            feed_url = entry.get("origin", {}).get("streamId", "")
            feed_title = entry.get("origin", {}).get("title", "")
            matched = _match_source(feed_url, feed_title)
            if matched.get("_unmatched_feed"):
                _UNMATCHED_FRESHRSS_FEEDS.add(f"{feed_title} ({feed_url})")

            items.append({
                "title": entry.get("title", "").strip(),
                "url": entry.get("canonical", [{}])[0].get("href", ""),
                "summary": summary[:800],
                "description": summary[:800],
                "published": published.isoformat(),
                "source": matched["source_name"],
                "source_type": "rss_freshrss",
                "source_level": matched["source_level"],
                "category": matched.get("category", "news"),
                "tags": matched.get("tags", []),
                "body_quality": body_quality,
                "_feed_matched": matched.get("_matched", False),
            })
        return items
    except Exception as e:
        print(f"[rss_fetch] FreshRSS fetch warning: {e}", file=sys.stderr)
        return []


# ---- Tier 3: Miniflux ----

def fetch_miniflux(lookback_hours: int = 24) -> list[dict]:
    """Fetch from Miniflux API."""
    base_url = _env("MINIFLUX_URL")
    api_key = _env("MINIFLUX_API_KEY")

    if not base_url or not api_key:
        return []

    try:
        api_url = f"{base_url.rstrip('/')}/v1/entries?limit=200&direction=desc"
        req = urllib.request.Request(api_url)
        req.add_header("X-Auth-Token", api_key)
        req.add_header("User-Agent", "ai-daily-brief/0.2")

        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())

        items = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

        for entry in data.get("entries", []):
            published_str = entry.get("published_at") or entry.get("created_at", "")
            date_source = "item_published_unvalidated"
            date_confidence = "medium"
            try:
                published = datetime.fromisoformat(published_str.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                published = datetime.now(timezone.utc)
                date_source = "now_fallback"
                date_confidence = "low"
            if published < cutoff:
                continue

            summary = entry.get("content", "")
            body_quality = "full" if len(summary) > 400 else ("partial" if len(summary) > 100 else "title_only")

            feed_url = entry.get("feed", {}).get("feed_url", "")
            feed_title = entry.get("feed", {}).get("title", "")
            matched = _match_source(feed_url, feed_title)
            if matched.get("_unmatched_feed"):
                _UNMATCHED_MINIFLUX_FEEDS.add(f"{feed_title} ({feed_url})")

            items.append({
                "title": entry.get("title", "").strip(),
                "url": entry.get("url", ""),
                "summary": summary[:800],
                "description": summary[:800],
                "published": published.isoformat(),
                "date_source": date_source,
                "date_confidence": date_confidence,
                "source": matched["source_name"],
                "source_type": "rss_miniflux",
                "source_level": matched["source_level"],
                "category": matched.get("category", "news"),
                "tags": matched.get("tags", []),
                "body_quality": body_quality,
                "_feed_matched": matched.get("_matched", False),
            })
        return items
    except Exception as e:
        print(f"[rss_fetch] Miniflux fetch warning: {e}", file=sys.stderr)
        return []


# ---- Main entry ----

def fetch_rss(lookback_hours: int = 24) -> list[dict]:
    """Fetch from all RSS tiers. Returns combined results."""
    items = []

    # Tier 1: Direct RSS (primary — always runs)
    items.extend(fetch_direct_rss(lookback_hours))

    # Tier 2: FreshRSS
    freshrss_items = fetch_freshrss(lookback_hours)
    if freshrss_items:
        print(f"[rss_fetch] FreshRSS: {len(freshrss_items)} items", file=sys.stderr)
    items.extend(freshrss_items)

    # Tier 3: Miniflux
    miniflux_items = fetch_miniflux(lookback_hours)
    if miniflux_items:
        print(f"[rss_fetch] Miniflux: {len(miniflux_items)} items", file=sys.stderr)
    items.extend(miniflux_items)

    return items


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="Fetch from RSS readers and direct feeds")
    p.add_argument("--lookback-hours", type=int, default=24)
    p.add_argument("--debug", action="store_true")
    p.add_argument("--direct-only", action="store_true", help="Only fetch direct RSS, skip FreshRSS/Miniflux")
    p.add_argument("--json", action="store_true", default=True)
    args = p.parse_args()

    if args.debug:
        set_debug(True)

    if args.direct_only:
        results = fetch_direct_rss(args.lookback_hours)
    else:
        results = fetch_rss(args.lookback_hours)

    # Summary
    print(f"\n[rss_fetch] Total: {len(results)} items", file=sys.stderr)
    body_stats = {"full": 0, "partial": 0, "title_only": 0, "none": 0}
    for r in results:
        bq = r.get("body_quality", "none")
        body_stats[bq] = body_stats.get(bq, 0) + 1
    print(f"[rss_fetch] Body quality: {body_stats}", file=sys.stderr)

    print(json.dumps(results, ensure_ascii=False, indent=2))
