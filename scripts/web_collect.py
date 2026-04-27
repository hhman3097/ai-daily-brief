#!/usr/bin/env python3
"""
Discover candidate article links from fetch_mode=html sources.

This module does NOT use anchor text as article body. Instead it:
  1. Visits fetch_mode=html source pages
  2. Discovers candidate article URLs
  3. Extracts title, url, published, source metadata
  4. Only fills body/summary when page explicitly provides:
     - JSON-LD schema.org Article/NewsArticle articleBody/description
     - meta name="description"
     - og:description
  5. Sets body_quality=title_only for all other candidates
  6. Marks React SPA pages with extraction_note

Filtering:
  - Article-like URL paths: /blog/, /news/, /articles/, /posts/, /research/
  - Rejects nav links: /about, /careers, /contact, /pricing, /docs, etc.
  - Rejects hard-negative keywords
  - Filters for AI relevance
"""
import os
import sys
import json
import yaml
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, urlparse
from typing import Optional
_sys_path = os.path.join(os.path.dirname(os.path.abspath(__file__)))
if _sys_path not in sys.path:
    sys.path.insert(0, _sys_path)
from date_utils import _extract_url_date

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")

try:
    from fetch_utils import fetch as _fetch_url, set_debug, USER_AGENT
    HAS_FETCH_UTILS = True
except ImportError:
    HAS_FETCH_UTILS = False
    import urllib.request
    import urllib.error
    USER_AGENT = "ai-daily-brief/0.2"

    def _fetch_url(url, **kwargs):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read().decode("utf-8", errors="replace"), resp.status, None
        except urllib.error.HTTPError as e:
            return None, e.code, f"HTTP {e.code}"
        except Exception as e:
            return None, 0, str(e)

    def set_debug(enabled):
        pass

ALL_CATEGORIES = ["official", "media_en", "media_cn", "embodied_ai"]

# ---- Article-like URL path patterns ----
_ARTICLE_PATH_PATTERNS = [
    r'/(?:blog|news|articles?|posts?|research|press|updates?|releases?|insights?|'
    r'announcements?|tech|science|engineering)(?:/|$)',
    r'/\d{4}/\d{2}(?:/\d{2})?(?:/|$)',           # /2026/04/26/
    r'/\d{4}/\d{2}/[a-z0-9-]+',                   # /2026/04/slug
]

# ---- Navigation links to reject ----
_NAV_PATH_REJECT = [
    '/about', '/careers', '/contact', '/pricing', '/docs', '/api',
    '/login', '/signup', '/privacy', '/terms', '/enterprise', '/products',
    '/solutions', '/services', '/support', '/faq', '/help', '/legal',
    '/cookies', '/security', '/trust', '/events', '/webinars', '/customers',
    '/partners', '/investors', '/press', '/media', '/podcasts',
    '/newsletter', '/subscribe', '/register', '/community', '/forum',
    '/shop', '/store', '/status', '/changelog',
]

# ---- Config loading ----
def _load_scoring() -> dict:
    path = os.path.join(CONFIG_DIR, "scoring.yaml")
    if os.path.exists(path):
        with open(path) as f:
            return yaml.safe_load(f) or {}
    return {}

_scoring = _load_scoring()
_HARD_NEGATIVE = [k.lower() for k in _scoring.get("hard_negative_keywords", [])]
_HIGH_PRIORITY_KW = [k.lower() for k in _scoring.get("high_priority_keywords", [])]


def _load_html_sources() -> list[dict]:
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
            if s.get("fetch_mode") != "html":
                continue
            sources.append(s)
    return sources


def _normalize_url(base: str, href: str) -> Optional[str]:
    if not href:
        return None
    href = href.strip()
    if href.startswith("#") or href.startswith("javascript:"):
        return None
    if href.startswith(("http://", "https://")):
        parsed = urlparse(href)
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    if href.startswith("//"):
        return f"https:{href}"
    return urljoin(base, href)


def _is_hard_negative(text: str) -> bool:
    t = text.lower()
    for kw in _HARD_NEGATIVE:
        if kw.lower() in t:
            return True
    return False


def _is_nav_link(url: str) -> bool:
    """Check if URL path looks like a navigation/utility link."""
    try:
        path = urlparse(url).path.lower().rstrip("/")
        if not path:
            return True
        for reject in _NAV_PATH_REJECT:
            if path == reject or path.startswith(reject + "/"):
                return True
    except Exception:
        pass
    return False


def _is_article_like(url: str) -> bool:
    """Check if URL path looks like an article/blog post."""
    try:
        path = urlparse(url).path.lower().rstrip("/")
        if not path or path == "/":
            return False
        for pattern in _ARTICLE_PATH_PATTERNS:
            if re.search(pattern, path):
                return True
        return False
    except Exception:
        return False


def _is_ai_relevant(text: str) -> bool:
    keywords = [
        "AI", "LLM", "GPT", "Claude", "Gemini", "model", "agent", "Robot",
        "embodied", "VLA", "diffusion", "transformer", "language model",
        "reasoning", "multimodal", "large model", "foundation model",
        "NVIDIA", "DeepSeek", "Llama", "Grok", "OpenAI", "Anthropic",
        "DeepMind", "MCP", "RAG", "inference", "benchmark", "coding",
        "Copilot", "Cursor", "RLHF", "alignment", "quantization",
        "HuggingFace", "vision model", "image generation", "video generation",
        "machine learning", "world model", "Blackwell", "CUDA", "GPU",
        "agentic", "open source model", "open weight",
        # Chinese keywords
        "人工智能", "大模型", "推理", "具身智能", "机器人", "开源模型",
        "多模态", "大语言模型", "深度学习", "神经网络", "芯片",
        "智能体", "人形机器人", "自动驾驶", "AI", "模型",
    ]
    text_lower = text.lower()
    return any(kw.lower() in text_lower for kw in keywords)


def _hit_high_priority(text: str) -> bool:
    t = text.lower()
    for kw in _HIGH_PRIORITY_KW:
        if kw.lower() in t:
            return True
    return False


def _is_likely_article_title(text: str) -> bool:
    """Check if text looks like a real article title (not nav boilerplate)."""
    if len(text) < 25:
        return False
    # Must have at least one sentence structure indicator
    has_punct = bool(re.search(r'[.!?,:;"\'—–-]', text))
    words = text.lower().split()
    has_structure = len(words) >= 5
    # Reject all-lowercase one-liners
    if text == text.lower() and not has_punct:
        return False
    return has_punct or has_structure


def _extract_meta_description(html: str) -> Optional[str]:
    """Extract meta description or og:description from page head."""
    patterns = [
        (r'<meta\s+[^>]*name="description"\s+content="([^"]*)"', False),
        (r"<meta\s+[^>]*name='description'\s+content='([^']*)'", False),
        (r'<meta\s+[^>]*property="og:description"\s+content="([^"]*)"', False),
        (r"<meta\s+[^>]*property='og:description'\s+content='([^']*)'", False),
        (r'<meta\s+[^>]*name="twitter:description"\s+content="([^"]*)"', False),
        (r'<meta\s+[^>]*property="description"\s+content="([^"]*)"', False),
    ]
    for pattern, _ in patterns:
        m = re.search(pattern, html, re.IGNORECASE)
        if m:
            text = m.group(1).strip()
            if len(text) > 30:
                return text
    return None


def _extract_jsonld_description(html: str) -> Optional[str]:
    """Extract articleBody or description from JSON-LD schema.org markup."""
    pattern = re.compile(
        r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
        re.IGNORECASE | re.DOTALL
    )
    for match in pattern.finditer(html):
        try:
            data = json.loads(match.group(1))
            if isinstance(data, dict):
                if '@graph' in data:
                    for item in data['@graph']:
                        if isinstance(item, dict):
                            body = item.get('articleBody', '')
                            if body and len(str(body)) > 100:
                                return str(body)[:2000]
            if isinstance(data, dict):
                body = data.get('articleBody', '')
                if body and len(str(body)) > 100:
                    return str(body)[:2000]
                desc = data.get('description', '')
                if desc and len(desc) > 50:
                    return str(desc)[:800]
        except (json.JSONDecodeError, TypeError, AttributeError):
            continue
    return None


def _extract_page_title(html: str) -> Optional[str]:
    """Extract page title from <title> tag."""
    m = re.search(r'<title[^>]*>(.*?)</title>', html, re.IGNORECASE | re.DOTALL)
    if m:
        title = re.sub(r'<[^>]+>', '', m.group(1)).strip()
        # Strip common site suffixes
        for sep in [' | ', ' - ', ' — ', ' :: ']:
            if sep in title:
                parts = title.split(sep)
                if len(parts) > 1 and len(parts[0]) > 20:
                    title = parts[0].strip()
        if len(title) > 10:
            return title
    return None


def _extract_published_time(html: str) -> Optional[str]:
    """Extract published time from meta tags or time elements."""
    patterns = [
        r'<meta\s+[^>]*property="article:published_time"\s+content="([^"]*)"',
        r"<meta\s+[^>]*property='article:published_time'\s+content='([^']*)'",
        r'<time[^>]*datetime="([^"]*)"[^>]*>',
        r"<time[^>]*datetime='([^']*)'[^>]*>",
    ]
    for pattern in patterns:
        m = re.search(pattern, html, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return None


def _is_react_spa(html: str) -> bool:
    """Detect if page is likely a React/JS SPA (no meaningful static content)."""
    indicators = [
        '<div id="root"', '<div id="app"', '<div id="__next"',
        'createRoot(', 'ReactDOM.render',
    ]
    score = sum(1 for kw in indicators if kw in html)
    # If page has React markers and very little text in <body>, it's likely SPA
    if score >= 1:
        # Count actual text content in body
        body_match = re.search(r'<body[^>]*>(.*?)</body>', html, re.IGNORECASE | re.DOTALL)
        if body_match:
            body_text = re.sub(r'<[^>]+>', ' ', body_match.group(1))
            body_text = re.sub(r'\s+', ' ', body_text).strip()
            if len(body_text) < 500:
                return True
    return False


def _discover_article_links(html: str, base_url: str) -> list[dict]:
    """Discover candidate article links from an HTML page.

    Looks for <a> tags with article-like hrefs and meaningful text.
    Does NOT use the anchor text as article body — only as a candidate title.
    """
    candidates = []
    seen_urls = set()

    # Find all <a> tags with href that have structured parent contexts
    # Match patterns: <a> inside article/card/list-item structures
    link_pattern = re.compile(
        r'<(?:a|h\d)[^>]*href="([^"]*)"[^>]*>(.*?)</(?:a|h\d)>',
        re.IGNORECASE | re.DOTALL
    )

    # Also look for links within article-card, list-item, or heading wrappers
    card_blocks = re.findall(
        r'<(?:article|li|div)[^>]*class="[^"]*(?:article|post|card|item|entry|story|headline|title)[^"]*"[^>]*>(.*?)</(?:article|li|div)>',
        html, re.IGNORECASE | re.DOTALL
    )

    for match in link_pattern.finditer(html):
        href = match.group(1)
        raw_text = match.group(2)
        # Strip nested tags
        text = re.sub(r'<[^>]+>', '', raw_text).strip()
        if not text or len(text) < 25:
            continue

        url = _normalize_url(base_url, href)
        if not url:
            continue
        if url in seen_urls:
            continue

        seen_urls.add(url)

        if _is_nav_link(url):
            continue
        if not _is_article_like(url):
            continue
        if _is_hard_negative(text):
            continue
        if not _is_ai_relevant(text):
            continue
        if not _is_likely_article_title(text):
            continue

        candidates.append({
            "title": text[:200],
            "url": url,
        })

    return candidates[:20]


def fetch_single_source(source: dict, lookback_hours: int = 24) -> list[dict]:
    """Discover article candidates from a single HTML web source.

    Extracts only metadata (title, url, published, source info).
    Does NOT use anchor text as article body.
    Only fills body/summary from explicit page meta descriptions.
    """
    base_url = source.get("url", "")
    if not base_url:
        return []

    requires_proxy = source.get("requires_proxy", False)
    body, code, error = _fetch_url(base_url, timeout=20, max_retries=1)

    if body is None:
        error_cls = "warn" if code in (403, 429) else "info"
        print(f"[web_collect] {source.get('name', base_url)}: {error or code} ({error_cls})", file=sys.stderr)
        if code in (403, 429) and requires_proxy:
            print(f"[web_collect]   -> source requires proxy, not available", file=sys.stderr)
        return []

    # Check if this is a React SPA (will need later enrichment)
    is_spa = _is_react_spa(body)

    # Extract page-level metadata
    page_description = _extract_meta_description(body)
    jsonld_desc = _extract_jsonld_description(body)

    # Discover candidate article links
    candidates = _discover_article_links(body, base_url)

    source_name = source.get("name", "")
    source_level = source.get("level", source.get("source_level", "A"))
    source_category = source.get("category", "news")
    source_tags = source.get("tags", [])

    items = []
    seen_titles = set()

    for candidate in candidates:
        title = candidate["title"]
        url = candidate["url"]

        title_lower = title.lower().strip()
        if title_lower in seen_titles:
            continue
        seen_titles.add(title_lower)

        # Determine body quality: only use explicit description from page metadata
        # Never use anchor text as body
        description = None
        body_quality = "title_only"
        extraction_note = "discovered_from_html_listing"

        # If we can extract article-specific description from a full page fetch,
        # it happens in article_extract.py. Here we only have the listing page.
        if page_description and len(page_description) > 100:
            description = page_description[:800]
            body_quality = "partial"
            extraction_note = "meta_description_from_listing_page"

        if jsonld_desc and len(jsonld_desc) > 100:
            description = jsonld_desc[:800]
            body_quality = "partial"
            extraction_note = "jsonld_from_listing_page"

        if is_spa:
            body_quality = "title_only"
            extraction_note = "react_spa_listing_page_body_unavailable"

        # Try to extract date from URL path (e.g., /2026/04/25/slug)
        url_date = _extract_url_date(url) if url else None

        item = {
            "title": title,
            "url": url,
            "published": url_date.isoformat() if url_date else datetime.now(timezone.utc).isoformat(),
            "date_source": "url_date" if url_date else "now_fallback",
            "date_confidence": "medium" if url_date else "low",
            "source": source_name,
            "source_type": "html",
            "source_level": source_level,
            "category": source_category,
            "tags": source_tags,
            "hit_high_priority": _hit_high_priority(title),
            "body_quality": body_quality,
            "discovered_by": "html",
            "extraction_note": extraction_note,
        }

        if description:
            item["description"] = description
            item["summary"] = description
        else:
            # No body content — leave for article_extract to fill later
            item["description"] = ""
            item["summary"] = ""

        items.append(item)

    print(f"[web_collect] {source_name}: {len(items)} candidate links found"
          f"{' (React SPA — body unavailable)' if is_spa else ''}",
          file=sys.stderr)
    return items[:20]


def fetch_all_web(lookback_hours: int = 24) -> list[dict]:
    sources = _load_html_sources()
    print(f"[web_collect] {len(sources)} enabled html sources", file=sys.stderr)
    all_items = []
    for src in sources:
        try:
            items = fetch_single_source(src, lookback_hours)
            all_items.extend(items)
        except Exception as e:
            print(f"[web_collect]   {src.get('name')}: ERROR — {e}", file=sys.stderr)
    return all_items


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Web source article discovery (HTML only)")
    p.add_argument("--lookback-hours", type=int, default=24)
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    if args.debug:
        set_debug(True)

    results = fetch_all_web(args.lookback_hours)
    print(json.dumps(results, ensure_ascii=False, indent=2))
