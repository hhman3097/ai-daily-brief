#!/usr/bin/env python3
"""
Unified HTTP fetch utility with caching, rate limiting, and retry logic.

Features:
- Unified User-Agent header
- Configurable timeout
- Intelligent retry (no infinite 403 retries)
- Rate limit sleep between requests to same domain
- Local HTTP cache (.cache/http/) with URL-hash keys and 24h TTL
- Debug mode showing cache hit vs live fetch
"""
import os
import sys
import json
import time
import hashlib
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(SKILL_DIR, ".cache", "http")
os.makedirs(CACHE_DIR, exist_ok=True)

USER_AGENT = "ai-daily-brief/0.2 (+https://github.com/openclaw/ai-daily-brief)"
DEFAULT_TIMEOUT = 20
CACHE_TTL_HOURS = 24

# Rate limiting state: domain -> last_request_timestamp
_rate_state: dict[str, float] = {}
_MIN_INTERVAL = 2.0       # seconds between requests to same domain
_RETRYABLE_CODES = {429, 500, 502, 503, 504}
_NO_RETRY_CODES = {403, 404, 410}
_MAX_RETRIES = 2
_DEBUG = os.environ.get("AI_BRIEF_DEBUG", "").strip().lower() in ("1", "true", "yes")


def set_debug(enabled: bool = True):
    global _DEBUG
    _DEBUG = enabled


def _cache_key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:32]


def _cache_path(url: str) -> str:
    return os.path.join(CACHE_DIR, _cache_key(url) + ".json")


def _cache_get(url: str, max_age_hours: int = CACHE_TTL_HOURS) -> Optional[dict]:
    path = _cache_path(url)
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            entry = json.load(f)
        cached_at = datetime.fromisoformat(entry.get("_cached_at", "2000-01-01"))
        age = (datetime.now(timezone.utc) - cached_at).total_seconds() / 3600
        if age > max_age_hours:
            return None
        if _DEBUG:
            print(f"[fetch_utils] cache hit: {url[:80]} (age={age:.1f}h)", file=sys.stderr)
        return entry.get("_data")
    except Exception:
        return None


def _cache_set(url: str, data):
    path = _cache_path(url)
    entry = {
        "_cached_at": datetime.now(timezone.utc).isoformat(),
        "_url": url,
        "_data": data,
    }
    try:
        with open(path, "w") as f:
            json.dump(entry, f)
    except Exception:
        pass


def _rate_limit(domain: str):
    now = time.monotonic()
    last = _rate_state.get(domain, 0)
    elapsed = now - last
    if elapsed < _MIN_INTERVAL:
        time.sleep(_MIN_INTERVAL - elapsed)
    _rate_state[domain] = time.monotonic()


def fetch(
    url: str,
    headers: Optional[dict] = None,
    timeout: int = DEFAULT_TIMEOUT,
    use_cache: bool = True,
    max_retries: int = _MAX_RETRIES,
    accept_codes: Optional[set] = None,
) -> tuple[Optional[str], int, Optional[str]]:
    """Fetch a URL and return (body, status_code, error_message).

    Returns (None, 0, error_msg) on unrecoverable failure.
    Never raises — all errors are returned as tuples.
    """
    if use_cache:
        cached = _cache_get(url)
        if cached is not None:
            return cached, 200, None

    from urllib.parse import urlparse
    domain = urlparse(url).netloc
    _rate_limit(domain)

    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)

    last_error = None
    for attempt in range(1 + max_retries):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                code = resp.status
                if use_cache and code == 200:
                    _cache_set(url, body)
                if _DEBUG:
                    print(f"[fetch_utils] live fetch: {url[:80]} -> {code}", file=sys.stderr)
                return body, code, None

        except urllib.error.HTTPError as e:
            code = e.code
            last_error = f"HTTP {code}"

            if code in _NO_RETRY_CODES:
                if _DEBUG:
                    print(f"[fetch_utils] no-retry {code}: {url[:80]}", file=sys.stderr)
                return None, code, last_error

            if code in _RETRYABLE_CODES and attempt < max_retries:
                wait = 2 ** attempt
                if _DEBUG:
                    print(f"[fetch_utils] retry {attempt+1}/{max_retries} after {wait}s for {url[:80]}", file=sys.stderr)
                time.sleep(wait)
                continue

            return None, code, last_error

        except urllib.error.URLError as e:
            last_error = f"URL error: {e.reason}"
            if attempt < max_retries:
                time.sleep(2 ** attempt)
                continue
            return None, 0, last_error

        except Exception as e:
            last_error = str(e)[:200]
            if attempt < max_retries:
                time.sleep(2 ** attempt)
                continue
            return None, 0, last_error

    return None, 0, last_error


def fetch_json(
    url: str,
    headers: Optional[dict] = None,
    timeout: int = DEFAULT_TIMEOUT,
    use_cache: bool = True,
    max_retries: int = _MAX_RETRIES,
) -> tuple[Optional[dict | list], int, Optional[str]]:
    """Fetch JSON from a URL."""
    body, code, error = fetch(url, headers=headers, timeout=timeout,
                               use_cache=use_cache, max_retries=max_retries)
    if body is None:
        return None, code, error
    try:
        return json.loads(body), code, None
    except json.JSONDecodeError as e:
        return None, code, f"JSON parse error: {e}"


def fetch_xml(
    url: str,
    headers: Optional[dict] = None,
    timeout: int = DEFAULT_TIMEOUT,
    use_cache: bool = True,
    max_retries: int = _MAX_RETRIES,
) -> tuple[Optional[str], int, Optional[str]]:
    """Fetch XML from a URL. Returns (body_str, code, error)."""
    return fetch(url, headers=headers, timeout=timeout,
                 use_cache=use_cache, max_retries=max_retries)


def detect_rss_feeds(html: str, base_url: str) -> list[dict]:
    """Auto-detect RSS/Atom feeds from HTML <link> tags."""
    import re
    feeds = []
    patterns = [
        r'<link\s+[^>]*rel\s*=\s*["\']?\s*alternate\s*["\']?\s+[^>]*type\s*=\s*["\']?\s*application/rss\+xml[^>]*href\s*=\s*["\']([^"\']+)',
        r'<link\s+[^>]*rel\s*=\s*["\']?\s*alternate\s*["\']?\s+[^>]*type\s*=\s*["\']?\s*application/atom\+xml[^>]*href\s*=\s*["\']([^"\']+)',
        r'<link\s+[^>]*type\s*=\s*["\']?\s*application/rss\+xml[^>]*rel\s*=\s*["\']?\s*alternate[^>]*href\s*=\s*["\']([^"\']+)',
        r'<link\s+[^>]*type\s*=\s*["\']?\s*application/atom\+xml[^>]*rel\s*=\s*["\']?\s*alternate[^>]*href\s*=\s*["\']([^"\']+)',
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, html, re.IGNORECASE):
            href = match.group(1)
            if href.startswith("/"):
                from urllib.parse import urljoin
                href = urljoin(base_url, href)
            feed_type = "atom" if "atom" in pattern else "rss"
            feeds.append({"url": href, "type": feed_type})
    return feeds


def cache_clear():
    """Clear all cached HTTP responses."""
    count = 0
    for f in os.listdir(CACHE_DIR):
        if f.endswith(".json"):
            os.remove(os.path.join(CACHE_DIR, f))
            count += 1
    if _DEBUG:
        print(f"[fetch_utils] cleared {count} cache entries", file=sys.stderr)


def cache_stats() -> dict:
    """Return cache statistics."""
    entries = [f for f in os.listdir(CACHE_DIR) if f.endswith(".json")]
    total = len(entries)
    fresh = 0
    for f in entries:
        path = os.path.join(CACHE_DIR, f)
        try:
            with open(path) as fh:
                entry = json.load(fh)
            cached_at = datetime.fromisoformat(entry.get("_cached_at", "2000-01-01"))
            age = (datetime.now(timezone.utc) - cached_at).total_seconds() / 3600
            if age <= CACHE_TTL_HOURS:
                fresh += 1
        except Exception:
            pass
    return {"total": total, "fresh": fresh, "stale": total - fresh}


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Fetch utility test")
    p.add_argument("url", help="URL to fetch")
    p.add_argument("--debug", action="store_true")
    p.add_argument("--clear-cache", action="store_true")
    args = p.parse_args()

    if args.clear_cache:
        cache_clear()

    if args.debug:
        set_debug(True)

    body, code, error = fetch(args.url)
    print(f"Status: {code}")
    print(f"Error: {error}")
    if body:
        print(f"Body length: {len(body)}")
        print(body[:500])
