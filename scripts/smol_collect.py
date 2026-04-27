#!/usr/bin/env python3
"""
Collect AI news from smol.ai (news.smol.ai) — community-curated AI news aggregator.

Correct RSS URL: https://news.smol.ai/rss.xml (from reference implementation)
Each RSS entry is a daily issue. Links follow pattern: /issues/YY-MM-DD-slug/

Usage:
  python3 scripts/smol_collect.py --date today
  python3 scripts/smol_collect.py --date yesterday
  python3 scripts/smol_collect.py --date 2026-04-25
  python3 scripts/smol_collect.py --date-range
  python3 scripts/smol_collect.py --debug

If smol.ai has no issue for target date, it auto-tries the last 3 days.
source_level is set to A (aggregator), not S (official primary).
"""
import os
import sys
import json
import re
import argparse
from datetime import datetime, timezone, timedelta

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")

SMOL_RSS_URL = "https://news.smol.ai/rss.xml"

try:
    from fetch_utils import fetch as _fetch_url, set_debug
    HAS_FETCH_UTILS = True
except ImportError:
    HAS_FETCH_UTILS = False
    import urllib.request
    import urllib.error

    def _fetch_url(url, **kwargs):
        req = urllib.request.Request(url, headers={"User-Agent": "ai-daily-brief/0.2"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read().decode("utf-8", errors="replace"), resp.status, None
        except Exception as e:
            return None, 0, str(e)

    def set_debug(enabled):
        pass

try:
    import feedparser
    HAS_FEEDPARSER = True
except ImportError:
    HAS_FEEDPARSER = False


def _parse_date(date_arg: str) -> str:
    """Parse date argument to YYYY-MM-DD."""
    today = datetime.now(timezone.utc)
    date_arg = date_arg.strip().lower()
    if date_arg == "today":
        return today.strftime("%Y-%m-%d")
    elif date_arg == "yesterday":
        return (today - timedelta(days=1)).strftime("%Y-%m-%d")
    elif date_arg in ("before-yesterday", "day-before-yesterday"):
        return (today - timedelta(days=2)).strftime("%Y-%m-%d")
    else:
        try:
            datetime.strptime(date_arg, "%Y-%m-%d")
            return date_arg
        except ValueError:
            print(f"[smol_collect] Invalid date: {date_arg}, using today", file=sys.stderr)
            return today.strftime("%Y-%m-%d")


def _extract_date_from_link(link: str) -> str | None:
    """Extract date from smol.ai issue link (YY-MM-DD or YYYY-MM-DD)."""
    patterns = [
        r'/issues/(\d{2})-(\d{2})-(\d{2})-',   # YY-MM-DD
        r'/issues/(\d{4})-(\d{2})-(\d{2})-',   # YYYY-MM-DD
    ]
    for pattern in patterns:
        match = re.search(pattern, link)
        if match:
            year, month, day = match.groups()
            if len(year) == 2:
                year = "20" + year
            return f"{year}-{month}-{day}"
    return None


def _extract_content(entry) -> dict:
    """Extract structured content from an RSS entry."""
    title = entry.get("title", "")
    link = entry.get("link", "")

    # Get content
    content = ""
    if hasattr(entry, "content") and entry.content:
        content = entry.content[0].get("value", "")
    elif hasattr(entry, "summary_detail") and entry.summary_detail:
        content = entry.summary_detail.get("value", "")
    elif hasattr(entry, "summary"):
        content = entry.summary

    # Clean HTML tags for summary
    clean = content
    if content:
        from html.parser import HTMLParser
        class Stripper(HTMLParser):
            def __init__(self):
                super().__init__()
                self.text = []
            def handle_data(self, d):
                self.text.append(d)
        s = Stripper()
        try:
            s.feed(content)
            clean = " ".join(s.text).strip()
        except Exception:
            clean = re.sub(r'<[^>]+>', '', content)

    # Parse items from content — smol.ai issues contain lists of article links
    items = _parse_issue_items(content, link)

    return {
        "title": title,
        "url": link,
        "content": content,
        "clean_content": clean[:2000] if clean else title,
        "parsed_items": items,
    }


def _parse_issue_items(html_content: str, issue_url: str) -> list[dict]:
    """Parse individual news items from a smol.ai issue HTML content."""
    items = []
    if not html_content:
        return items

    # Look for <a> tags with href attributes
    link_pattern = re.compile(r'<a\s+[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE)
    for match in link_pattern.finditer(html_content):
        url = match.group(1)
        text = re.sub(r'<[^>]+>', '', match.group(2)).strip()
        if text and len(text) > 10:
            items.append({
                "title": text[:200],
                "url": url,
                "source": "smol.ai (via issue link)",
                "source_level": "A",
                "category": "news",
                "tags": ["ai-news", "smol", "aggregator"],
                "published": "",
                "date_source": "smol_issue_link",
                "date_confidence": "low",
                "source_type": "rss",
                "body_quality": "title_only",
                "summary": "",
                "description": "",
            })

    if not items:
        # Try bullet/list items
        for match in re.finditer(r'<li[^>]*>(.*?)</li>', html_content, re.IGNORECASE | re.DOTALL):
            text = re.sub(r'<[^>]+>', '', match.group(1)).strip()
            if text and len(text) > 10:
                items.append({
                    "title": text[:200],
                    "url": issue_url,
                    "source": "smol.ai",
                    "source_level": "A",
                    "category": "news",
                    "tags": ["ai-news", "smol", "aggregator"],
                    "published": "",
                    "date_source": "smol_issue_link",
                    "date_confidence": "low",
                    "source_type": "rss",
                    "body_quality": "title_only",
                    "summary": "",
                    "description": "",
                })

    return items[:30]


def fetch_smol(date_str: str = None) -> list[dict]:
    """
    Fetch AI news from smol.ai for a given date.
    Uses RSS feed and matches issue by date in link.

    If no issue exists for target date, tries previous days.
    Returns empty list gracefully (no crash).
    """
    if date_str is None:
        date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    target_dates = [date_str]

    # Also try previous 3 days
    target_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    for i in range(1, 4):
        target_dates.append((target_dt - timedelta(days=i)).strftime("%Y-%m-%d"))

    # Fetch RSS
    body, code, error = _fetch_url(SMOL_RSS_URL, timeout=30)
    if body is None:
        print(f"[smol_collect] Cannot fetch smol.ai RSS: {error} (code={code})", file=sys.stderr)
        return []

    if not HAS_FEEDPARSER:
        print("[smol_collect] feedparser not installed — install with: pip install feedparser", file=sys.stderr)
        return []

    feed = feedparser.parse(body)
    if feed.bozo and not feed.entries:
        print(f"[smol_collect] RSS parse error: {feed.bozo_exception}", file=sys.stderr)
        return []

    print(f"[smol_collect] smol.ai RSS: {len(feed.entries)} issues available", file=sys.stderr)

    # Try target dates in order
    for target in target_dates:
        for entry in feed.entries:
            link = entry.get("link", "")
            entry_date = _extract_date_from_link(link)

            # Also check published date
            if not entry_date and hasattr(entry, "published_parsed") and entry.published_parsed:
                dt = datetime(*entry.published_parsed[:6], tz=timezone.utc)
                entry_date = dt.strftime("%Y-%m-%d")

            if entry_date and entry_date == target:
                content = _extract_content(entry)
                parsed = content.get("parsed_items", [])

                # If we found items in the issue content, return those as individual items
                if parsed:
                    print(f"[smol_collect] smol.ai issue for {target}: {len(parsed)} news items", file=sys.stderr)
                    return parsed
                else:
                    # Return the issue itself as a single item
                    item = {
                        "title": f"smol.ai: {content.get('title', 'AI News')}",
                        "url": link,
                        "summary": content.get("clean_content", "")[:800],
                        "description": content.get("clean_content", "")[:800],
                        "published": target,
                        "source": "smol.ai",
                        "source_type": "rss",
                        "source_level": "A",
                        "category": "news",
                        "tags": ["ai-news", "smol", "aggregator", "community-curated"],
                        "body_quality": "full" if len(content.get("clean_content", "")) > 400 else "partial",
                        "is_smol_aggregator": True,
                    }
                    print(f"[smol_collect] smol.ai issue for {target} (no parsed items, using full content)", file=sys.stderr)
                    return [item]

    # No issue found for any target date
    print(f"[smol_collect] No smol.ai issue for {date_str} or nearby days", file=sys.stderr)
    # Show available range
    dates = []
    for entry in feed.entries:
        link = entry.get("link", "")
        d = _extract_date_from_link(link)
        if d:
            dates.append(d)
    if dates:
        print(f"[smol_collect] Available range: {min(dates)} to {max(dates)}", file=sys.stderr)

    return []


def get_date_range() -> dict:
    """Get available date range from smol.ai RSS."""
    body, code, error = _fetch_url(SMOL_RSS_URL, timeout=30)
    if body is None:
        return {"error": f"Cannot fetch: {error}", "min_date": None, "max_date": None, "count": 0}

    if not HAS_FEEDPARSER:
        return {"error": "feedparser not installed", "min_date": None, "max_date": None, "count": 0}

    feed = feedparser.parse(body)
    dates = []
    for entry in feed.entries:
        link = entry.get("link", "")
        d = _extract_date_from_link(link)
        if d:
            dates.append(d)

    return {
        "min_date": min(dates) if dates else None,
        "max_date": max(dates) if dates else None,
        "count": len(dates),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="smol.ai AI news collector")
    parser.add_argument("--date", type=str, help="Date: today, yesterday, or YYYY-MM-DD (default: yesterday)")
    parser.add_argument("--date-range", action="store_true", help="Show available date range")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    if args.debug:
        set_debug(True)

    if args.date_range:
        date_range = get_date_range()
        print(json.dumps(date_range, ensure_ascii=False, indent=2))
    else:
        date = _parse_date(args.date or "yesterday")
        results = fetch_smol(date)
        result_count = len(results)
        print(f"\n[smol_collect] Total items: {result_count}", file=sys.stderr)
        print(json.dumps(results, ensure_ascii=False, indent=2))
