#!/usr/bin/env python3
"""
Collect community signals from Hacker News, Reddit, and other public platforms.

Reddit handling:
- Datacenter IPs get 403 from reddit.com JSON API
- Tries: Reddit JSON API → Redlib/libreddit proxy → Reddit RSS (.rss) → RSS-Bridge
- Reddit RSS is public and works without auth; score=0 (not provided by RSS)
- If all methods fail, marks community_source_degraded=true

All items marked as is_community_signal=true and source_level B or C.
Graceful degradation: unreachable platforms are skipped without error.
"""
import os
import sys
import json
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")

try:
    from fetch_utils import fetch as _fetch_url, USER_AGENT, set_debug
    HAS_FETCH_UTILS = True
except ImportError:
    HAS_FETCH_UTILS = False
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


COMMUNITY_SOURCE_DEGRADED = False  # Global flag: set True when Reddit/social sources fail

REDDIT_SUBREDDITS = [
    ("MachineLearning", "r/MachineLearning"),
    ("LocalLLaMA", "r/LocalLLaMA"),
    ("OpenAI", "r/OpenAI"),
    ("ClaudeAI", "r/ClaudeAI"),
    ("singularity", "r/singularity"),
    ("robotics", "r/robotics"),
]

REDDIT_PROXY = os.environ.get("REDDIT_PROXY_BASE_URL", "").rstrip("/")
RSSBRIDGE_URL = os.environ.get("RSSBRIDGE_URL", "").rstrip("/")


def _is_ai_related(text: str) -> bool:
    ai_kw = [
        "AI", "LLM", "GPT", "Claude", "Gemini", "model", "agent", "OpenAI",
        "Anthropic", "robot", "embodied", "VLA", "diffusion", "transformer",
        "language model", "reasoning", "open source", "weights", "benchmark",
        "NVIDIA", "DeepMind", "DeepSeek", "Llama", "Grok", "MCP",
        "HuggingFace", "vLLM", "SGLang", "Ollama", "RLHF", "alignment",
    ]
    text_lower = text.lower()
    return any(k.lower() in text_lower for k in ai_kw)


def fetch_hacker_news(lookback_hours: int = 24) -> list[dict]:
    """Fetch recent top AI-related stories from HN Firebase API."""
    try:
        top_url = "https://hacker-news.firebaseio.com/v0/topstories.json"
        body, code, error = _fetch_url(top_url, timeout=15)
        if body is None:
            print(f"[community] HN top stories: {error}", file=sys.stderr)
            return []
        story_ids = json.loads(body)

        items = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
        max_fetch = min(len(story_ids), 50)

        for sid in story_ids[:max_fetch]:
            try:
                item_url = f"https://hacker-news.firebaseio.com/v0/item/{sid}.json"
                body2, code2, err2 = _fetch_url(item_url, timeout=10)
                if body2 is None:
                    continue
                story = json.loads(body2)
            except Exception:
                continue

            title = story.get("title", "")
            url = story.get("url", f"https://news.ycombinator.com/item?id={sid}")
            score = story.get("score", 0)
            descendants = story.get("descendants", 0)
            unix_time = story.get("time", 0)
            pub_dt = datetime.fromtimestamp(unix_time, tz=timezone.utc)

            if pub_dt < cutoff:
                continue
            if not _is_ai_related(title):
                continue
            if score < 20:
                continue

            # Determine body_quality based on what we have
            story_text = story.get("text", "").strip()
            if story_text and len(story_text) > 300:
                body_quality = "partial"
            elif story_text:
                body_quality = "title_only"
            elif url and url != f"https://news.ycombinator.com/item?id={sid}":
                body_quality = "title_only"  # link to external article, body at URL
            else:
                body_quality = "title_only"  # ask/discussion post without text

            items.append({
                "title": title,
                "url": url,
                "published": pub_dt.isoformat(),
                "score": score,
                "community_score": score,
                "comments": descendants,
                "comments_count": descendants,
                "source": "Hacker News",
                "platform": "Hacker News",
                "source_type": "community",
                "source_level": "B",
                "body_quality": body_quality,
                "is_community_signal": True,
                "tags": ["community", "hackernews"],
            })
        return items
    except Exception as e:
        print(f"[community] HN fetch warning: {e}", file=sys.stderr)
        return []


def fetch_reddit(subreddit: str, display_name: str, lookback_hours: int = 24) -> list[dict]:
    """Fetch recent posts from a subreddit. Tries multiple methods."""
    global COMMUNITY_SOURCE_DEGRADED

    # Method 1: Reddit JSON API directly
    items = _fetch_reddit_json(subreddit, display_name, lookback_hours)
    if items:
        return items

    # Method 2: Redlib/libreddit proxy
    if REDDIT_PROXY:
        items = _fetch_reddit_via_proxy(subreddit, display_name, lookback_hours)
        if items:
            return items

    # Method 3: Reddit RSS (public, no auth needed)
    items = _fetch_reddit_rss(subreddit, display_name, lookback_hours)
    if items:
        return items

    # Method 4: RSS-Bridge
    if RSSBRIDGE_URL:
        items = _fetch_reddit_via_rssbridge(subreddit, display_name, lookback_hours)
        if items:
            return items

    # All methods failed
    COMMUNITY_SOURCE_DEGRADED = True
    print(f"[community] Reddit r/{subreddit}: all methods failed — community source degraded", file=sys.stderr)
    return []


def _fetch_reddit_json(subreddit: str, display_name: str, lookback_hours: int) -> list[dict]:
    """Try Reddit JSON API directly."""
    try:
        url = f"https://www.reddit.com/r/{subreddit}/hot.json?limit=25"
        body, code, error = _fetch_url(url, timeout=15, max_retries=1)
        if body is None:
            if code == 403:
                print(f"[community] Reddit r/{subreddit}: 403 (datacenter IP blocked)", file=sys.stderr)
            return []
        data = json.loads(body)

        items = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

        for child in data.get("data", {}).get("children", []):
            post = child.get("data", {})
            title = post.get("title", "")
            url = post.get("url", "")
            permalink = f"https://www.reddit.com{post.get('permalink', '')}"
            score = post.get("score", 0)
            num_comments = post.get("num_comments", 0)
            created_utc = post.get("created_utc", 0)
            pub_dt = datetime.fromtimestamp(created_utc, tz=timezone.utc)
            selftext = post.get("selftext", "")[:500]

            if pub_dt < cutoff:
                continue
            if score < 5:
                continue

            # Determine body_quality
            selftext_clean = selftext.strip()
            if len(selftext_clean) >= 800:
                body_quality = "full"
            elif len(selftext_clean) >= 100:
                body_quality = "partial"
            elif url and not url.startswith(f"https://www.reddit.com/r/{subreddit}"):
                body_quality = "title_only"  # external link
            else:
                body_quality = "title_only"

            items.append({
                "title": title,
                "url": url or permalink,
                "permalink": permalink,
                "summary": selftext_clean,
                "description": selftext_clean,
                "published": pub_dt.isoformat(),
                "score": score,
                "community_score": score,
                "comments": num_comments,
                "comments_count": num_comments,
                "source": display_name,
                "platform": "Reddit",
                "source_type": "community",
                "source_level": "B",
                "body_quality": body_quality,
                "is_community_signal": True,
                "tags": ["community", "reddit", subreddit.lower()],
            })
        return items
    except Exception as e:
        print(f"[community] Reddit r/{subreddit}: {e}", file=sys.stderr)
        return []


def _fetch_reddit_rss(subreddit: str, display_name: str, lookback_hours: int) -> list[dict]:
    """Try fetching via Reddit's public RSS endpoint (.rss). No auth needed."""
    try:
        import feedparser
        import re
        url = f"https://www.reddit.com/r/{subreddit}/.rss"
        body, code, error = _fetch_url(url, timeout=15, max_retries=1)
        if body is None:
            return []

        feed = feedparser.parse(body)
        if not feed.entries:
            return []

        items = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

        for entry in feed.entries[:25]:
            title = entry.get("title", "")
            link = entry.get("link", "")
            published = entry.get("published", "")
            raw_summary = entry.get("summary", "")

            # Reddit RSS wraps content in HTML tables — strip tags for clean text
            clean_summary = re.sub(r'<[^>]+>', ' ', raw_summary)
            clean_summary = re.sub(r'\s+', ' ', clean_summary).strip()
            # Truncate for storage
            clean_summary = clean_summary[:500]

            # Parse publish date
            pub_dt = None
            if published:
                from date_utils import _parse_iso_or_rfc
                pub_dt = _parse_iso_or_rfc(published)
            if pub_dt is None:
                tp = entry.get("updated_parsed") or entry.get("published_parsed")
                if tp:
                    try:
                        pub_dt = datetime(*tp[:6], tzinfo=timezone.utc)
                    except Exception:
                        pass
            if pub_dt is None:
                pub_dt = datetime.now(timezone.utc)

            if pub_dt < cutoff:
                continue

            # Reddit RSS doesn't provide score — filter by AI relevance instead
            if not _is_ai_related(f"{title} {clean_summary}"):
                continue

            # Estimate comment count from link (RSS doesn't provide it)
            # Extract score hint from summary if available (pattern: "X points" or "X upvotes")
            score_hint = 0
            score_match = re.search(r'(\d+)\s*(?:points?|upvotes?)', clean_summary, re.IGNORECASE)
            if score_match:
                score_hint = int(score_match.group(1))

            # Body quality: use clean text length, not raw HTML
            if len(clean_summary) >= 800:
                bq = "full"
            elif len(clean_summary) >= 100:
                bq = "partial"
            elif link and "reddit.com" not in link:
                bq = "title_only"  # external link
            else:
                bq = "title_only"

            items.append({
                "title": title,
                "url": link,
                "summary": clean_summary,
                "description": clean_summary,
                "published": pub_dt.isoformat(),
                "published_date": pub_dt.isoformat(),
                "score": score_hint,
                "community_score": score_hint,
                "comments": 0,
                "comments_count": 0,
                "source": display_name,
                "platform": "Reddit (RSS)",
                "source_type": "community",
                "source_level": "B",
                "body_quality": bq,
                "is_community_signal": True,
                "tags": ["community", "reddit", subreddit.lower(), "rss"],
            })

        print(f"[community] Reddit r/{subreddit}: {len(items)} items via RSS", file=sys.stderr)
        return items
    except Exception as e:
        print(f"[community] Reddit r/{subreddit} RSS: {e}", file=sys.stderr)
        return []


def _fetch_reddit_via_proxy(subreddit: str, display_name: str, lookback_hours: int) -> list[dict]:
    """Try fetching via Redlib/libreddit proxy."""
    try:
        url = f"{REDDIT_PROXY}/r/{subreddit}/hot.json?limit=25"
        body, code, error = _fetch_url(url, timeout=15, max_retries=1)
        if body is None:
            return []
        data = json.loads(body)

        items = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
        for child in data.get("data", {}).get("children", []):
            post = child.get("data", {})
            title = post.get("title", "")
            pub_dt = datetime.fromtimestamp(post.get("created_utc", 0), tz=timezone.utc)
            if pub_dt < cutoff or post.get("score", 0) < 5:
                continue
            selftext = post.get("selftext", "").strip()
            bq = "full" if len(selftext) >= 800 else ("partial" if len(selftext) >= 100 else "title_only")

            items.append({
                "title": title,
                "url": post.get("url", ""),
                "summary": selftext[:500],
                "description": selftext[:500],
                "published": pub_dt.isoformat(),
                "score": post.get("score", 0),
                "community_score": post.get("score", 0),
                "comments": post.get("num_comments", 0),
                "comments_count": post.get("num_comments", 0),
                "source": display_name,
                "platform": "Reddit (via proxy)",
                "source_type": "community",
                "source_level": "B",
                "body_quality": bq,
                "is_community_signal": True,
                "tags": ["community", "reddit", subreddit.lower(), "proxy"],
            })
        return items
    except Exception as e:
        print(f"[community] Reddit proxy r/{subreddit}: {e}", file=sys.stderr)
        return []


def _fetch_reddit_via_rssbridge(subreddit: str, display_name: str, lookback_hours: int) -> list[dict]:
    """Try fetching via RSS-Bridge."""
    try:
        url = f"{RSSBRIDGE_URL}/?action=display&bridge=Reddit&u=%2Fr%2F{subreddit}&format=Json"
        body, code, error = _fetch_url(url, timeout=15, max_retries=1)
        if body is None:
            return []
        data = json.loads(body)

        items = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
        for entry in data.get("items", [])[:25]:
            pub_str = entry.get("date_modified", entry.get("timestamp", ""))
            try:
                pub_dt = datetime.fromtimestamp(int(pub_str), tz=timezone.utc)
            except (ValueError, TypeError):
                pub_dt = datetime.now(timezone.utc)
            if pub_dt < cutoff:
                continue
            content = entry.get("content_text", entry.get("content_html", "")).strip()
            bq = "full" if len(content) >= 800 else ("partial" if len(content) >= 100 else "title_only")

            items.append({
                "title": entry.get("title", ""),
                "url": entry.get("url", ""),
                "summary": content[:500],
                "description": content[:500],
                "published": pub_dt.isoformat(),
                "score": 0,
                "community_score": 0,
                "comments": 0,
                "comments_count": 0,
                "source": display_name,
                "platform": "Reddit (via RSS-Bridge)",
                "source_type": "community",
                "source_level": "B",
                "body_quality": bq,
                "is_community_signal": True,
                "tags": ["community", "reddit", subreddit.lower(), "rssbridge"],
            })
        return items
    except Exception as e:
        print(f"[community] RSS-Bridge r/{subreddit}: {e}", file=sys.stderr)
        return []


def is_community_degraded() -> bool:
    """Return whether community sources are degraded (e.g., Reddit 403)."""
    return COMMUNITY_SOURCE_DEGRADED


def fetch_community(lookback_hours: int = 24) -> list[dict]:
    global COMMUNITY_SOURCE_DEGRADED
    COMMUNITY_SOURCE_DEGRADED = False

    items = []

    # Hacker News
    hn_items = fetch_hacker_news(lookback_hours)
    if hn_items:
        print(f"[community] HN: {len(hn_items)} items", file=sys.stderr)
    items.extend(hn_items)

    # Reddit subreddits
    reddit_count = 0
    for sub, display in REDDIT_SUBREDDITS:
        reddit_items = fetch_reddit(sub, display, lookback_hours)
        if reddit_items:
            reddit_count += len(reddit_items)
        items.extend(reddit_items)

    print(f"[community] Reddit: {reddit_count} items from {len(REDDIT_SUBREDDITS)} subreddits", file=sys.stderr)

    if COMMUNITY_SOURCE_DEGRADED:
        print("[community] WARNING: community_source_degraded=true — Reddit 403, needs proxy config", file=sys.stderr)

    return items


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Community signal collector")
    p.add_argument("--lookback-hours", type=int, default=24)
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    if args.debug:
        set_debug(True)

    results = fetch_community(args.lookback_hours)
    degraded = is_community_degraded()
    print(f"\n[community] Total: {len(results)} items, degraded={degraded}", file=sys.stderr)
    print(json.dumps(results, ensure_ascii=False, indent=2))
