#!/usr/bin/env python3
"""
Article body extraction using BeautifulSoup (lxml preferred).

Priority extraction order:
  1. JSON-LD schema.org Article / NewsArticle articleBody / description
  2. meta name="description"
  3. og:description
  4. <article> tag content
  5. <main> tag content
  6. Common body selectors (article-content, post-content, etc.)

Strips non-content elements: nav, header, footer, aside, script, style,
  noscript, form, comments, related links, newsletter/signup blocks.

Body quality thresholds:
  - full:       >= 800 chars of meaningful text
  - partial:    300-799 chars
  - title_only: < 300 chars (or only title/description available)
  - none:       No extractable content

Does NOT retry 403/429/404.
"""
import os
import sys
import json
import re
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")

# ---- BeautifulSoup setup ----
try:
    import lxml  # noqa: F401
    from bs4 import BeautifulSoup
    BS_PARSER = "lxml"
except ImportError:
    try:
        from bs4 import BeautifulSoup
        BS_PARSER = "html.parser"
    except ImportError:
        BeautifulSoup = None
        BS_PARSER = None

HAS_BS = BeautifulSoup is not None

# ---- HTTP fetch ----
try:
    from fetch_utils import fetch as _fetch_url, USER_AGENT
    HAS_FETCH_UTILS = True
except ImportError:
    HAS_FETCH_UTILS = False
    import urllib.request
    import urllib.error
    USER_AGENT = "ai-daily-brief/0.3"

    def _fetch_url(url, **kwargs):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8", errors="replace"), resp.status, None
        except Exception as e:
            return None, 0, str(e)


_NO_RETRY_CODES = {403, 404, 410, 429}

# ---- Non-content elements to remove ----
_REMOVE_TAGS = [
    "nav", "header", "footer", "aside", "script", "style", "noscript",
    "form", "iframe", "svg", "canvas", "template",
]

# ---- Non-content class/id patterns to remove ----
_REMOVE_SELECTORS = [
    # Comments
    {"class_": re.compile(r"comment", re.I)},
    {"id": re.compile(r"comment", re.I)},
    # Related links / sidebar
    {"class_": re.compile(r"related|sidebar|recommend|more-like|also-like", re.I)},
    # Newsletter / signup / ads
    {"class_": re.compile(r"newsletter|signup|subscribe|advertisement|ad[- ]|sponsor", re.I)},
    # Social sharing
    {"class_": re.compile(r"social|share|sharing", re.I)},
    # Author bio box
    {"class_": re.compile(r"author[- ]?bio|about[- ]?the[- ]?author", re.I)},
]

# ---- Body selectors in priority order ----
_BODY_SELECTORS = [
    {"class_": re.compile(r"article[-_]?(body|content|text)", re.I)},
    {"class_": re.compile(r"post[-_]?(body|content|text)", re.I)},
    {"class_": re.compile(r"entry[-_]?(content|body)", re.I)},
    {"id": re.compile(r"article[-_]?(body|content)", re.I)},
    {"class_": re.compile(r"content[-_]?(body|main)", re.I)},
    {"class_": re.compile(r"story[-_]?body", re.I)},
    {"class_": re.compile(r"prose", re.I)},
    {"data-testid": re.compile(r"article", re.I)},
    {"role": "article"},
    {"itemprop": "articleBody"},
]

# ---- Whitelist tags for text extraction ----
_CONTENT_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th",
                 "blockquote", "pre", "code", "span", "div", "section", "a",
                 "strong", "em", "b", "i", "br", "hr", "ol", "ul", "table",
                 "thead", "tbody", "tr", "figure", "figcaption", "img"}


def _clean_text(text: str) -> str:
    """Normalize whitespace in extracted text."""
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def _extract_jsonld(soup: BeautifulSoup) -> Optional[str]:
    """Extract article body from JSON-LD schema.org Article or NewsArticle."""
    scripts = soup.find_all("script", type="application/ld+json")
    for script in scripts:
        try:
            data = json.loads(script.string or "")
            items = [data]
            if isinstance(data, dict) and '@graph' in data:
                items = data['@graph']
            for item in items:
                if not isinstance(item, dict):
                    continue
                article_body = item.get('articleBody', '')
                if article_body and len(str(article_body)) > 100:
                    return _clean_text(str(article_body))
                description = item.get('description', '')
                if description and len(str(description)) > 50:
                    return _clean_text(str(description))
        except (json.JSONDecodeError, TypeError, AttributeError):
            continue
    return None


def _extract_meta_description(soup: BeautifulSoup) -> Optional[str]:
    """Extract meta description or og:description."""
    for prop in ["og:description", "twitter:description", "description"]:
        meta = soup.find("meta", attrs={"property": prop}) or \
               soup.find("meta", attrs={"name": prop})
        if meta and meta.get("content"):
            text = meta["content"].strip()
            if len(text) > 30:
                return text
    return None


def _extract_article_tag(soup: BeautifulSoup) -> Optional[str]:
    """Extract text from <article> tag, stripping non-content children."""
    article = soup.find("article")
    if not article:
        return None
    _remove_non_content(article)
    return _clean_text(article.get_text())


def _extract_main_tag(soup: BeautifulSoup) -> Optional[str]:
    """Extract text from <main> tag, stripping non-content children."""
    main = soup.find("main")
    if not main:
        return None
    _remove_non_content(main)
    return _clean_text(main.get_text())


def _extract_body_selectors(soup: BeautifulSoup) -> Optional[str]:
    """Try common article body selectors."""
    for selector in _BODY_SELECTORS:
        elem = soup.find(attrs=selector)
        if elem:
            _remove_non_content(elem)
            text = _clean_text(elem.get_text())
            if len(text) > 200:
                return text
    return None


def _remove_non_content(elem) -> None:
    """Remove non-content elements from a BeautifulSoup element tree."""
    # Remove known non-content tags
    for tag_name in _REMOVE_TAGS:
        for tag in elem.find_all(tag_name):
            tag.decompose()

    # Remove elements matching non-content selectors
    for selector in _REMOVE_SELECTORS:
        for tag in elem.find_all(attrs=selector):
            tag.decompose()


def _classify_quality(text: str) -> str:
    """Classify body quality based on extracted text length."""
    if not text:
        return "none"
    length = len(text)
    if length >= 800:
        return "full"
    elif length >= 300:
        return "partial"
    return "title_only"


def extract_article(url: str, timeout: int = 15) -> dict:
    """Extract article body from a URL using BeautifulSoup.

    Returns dict with:
      - body: extracted text
      - quality: full/partial/title_only/none
      - method: which extraction method succeeded
      - extraction_note: additional context
      - char_count: length of extracted text
    """
    if not HAS_BS:
        return {
            "body": "", "quality": "none", "method": "none",
            "error": "BeautifulSoup not installed", "extraction_note": "bs4_unavailable",
            "char_count": 0,
        }

    if not url:
        return {
            "body": "", "quality": "none", "method": "none",
            "error": "No URL", "extraction_note": "no_url",
            "char_count": 0,
        }

    body, code, error = _fetch_url(url, timeout=timeout, max_retries=0)

    if body is None:
        if code in _NO_RETRY_CODES:
            note = "blocked_403" if code == 403 else \
                   "rate_limited_429" if code == 429 else \
                   f"http_{code}_no_retry"
            return {
                "body": "", "quality": "none", "method": "none",
                "error": f"HTTP {code}", "extraction_note": note,
                "char_count": 0,
            }
        return {
            "body": "", "quality": "none", "method": "none",
            "error": error or f"HTTP {code}", "extraction_note": "fetch_failed",
            "char_count": 0,
        }

    soup = BeautifulSoup(body, BS_PARSER)

    # Try extraction methods in priority order
    methods = [
        ("jsonld", _extract_jsonld(soup)),
        ("meta_description", _extract_meta_description(soup)),
        ("article_tag", _extract_article_tag(soup)),
        ("main_tag", _extract_main_tag(soup)),
        ("body_selectors", _extract_body_selectors(soup)),
    ]

    best_text = ""
    best_method = "none"
    for method, text in methods:
        if text and len(text) > len(best_text):
            best_text = text
            best_method = method

    # If all methods failed but we have HTML, try extracting from body as last resort
    if not best_text:
        body_tag = soup.find("body")
        if body_tag:
            _remove_non_content(body_tag)
            fallback = _clean_text(body_tag.get_text())
            if len(fallback) > 300:
                best_text = fallback
                best_method = "body_fallback"

    quality = _classify_quality(best_text)
    char_count = len(best_text)

    extracted_date = _extract_published_date(soup)

    result = {
        "body": best_text,
        "extracted_text_full": best_text[:8000],
        "summary_source_text": best_text[:3000],
        "quality": quality,
        "method": best_method,
        "error": None,
        "extraction_note": f"extracted_via_{best_method}",
        "char_count": char_count,
    }
    if extracted_date:
        result["extracted_published_date"] = extracted_date
    return result


def _extract_published_date(soup) -> Optional[str]:
    """Extract the real publication date from an article page.

    Priority order:
      1. JSON-LD datePublished / dateModified
      2. meta article:published_time
      3. meta dc.date / date
      4. <time> tag datetime attribute
      5. <time> tag text content
    """
    # 1. JSON-LD datePublished
    scripts = soup.find_all("script", type="application/ld+json")
    for script in scripts:
        try:
            data = json.loads(script.string or "")
            items = [data]
            if isinstance(data, dict) and '@graph' in data:
                items = data['@graph']
            for item in items:
                if not isinstance(item, dict):
                    continue
                for key in ("datePublished", "dateModified", "dateCreated"):
                    val = item.get(key, "")
                    if val:
                        return str(val)
        except (json.JSONDecodeError, TypeError, AttributeError):
            continue

    # 2. meta article:published_time
    from datetime import timezone as _tz
    from datetime import datetime as _dt
    for prop in ("article:published_time", "datePublished"):
        meta = soup.find("meta", attrs={"property": prop})
        if not meta:
            meta = soup.find("meta", attrs={"name": prop})
        if not meta:
            meta = soup.find("meta", attrs={"itemprop": prop})
        if meta and meta.get("content"):
            return meta["content"].strip()

    # 3. meta dc.date / date
    for name in ("dc.date", "date", "pubdate"):
        meta = soup.find("meta", attrs={"name": name})
        if meta and meta.get("content"):
            return meta["content"].strip()

    # 4. <time> tag datetime attribute
    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag:
        dt_str = time_tag.get("datetime", "").strip()
        if dt_str:
            return dt_str

    # 5. <time> tag text content
    time_tag = soup.find("time")
    if time_tag:
        text = time_tag.get_text(strip=True)
        if text and len(text) >= 8:
            return text

    # 6. Text-based date extraction from page content (fallback for pages without meta dates)
    # This catches patterns like "March 27, 2026" or "Apr 25, 2026" in the body text
    body_text = soup.get_text(separator=" ", strip=True)[:3000]
    if body_text:
        try:
            sys_path = [os.path.join(os.path.dirname(os.path.abspath(__file__)))]
            if sys_path[0] not in sys.path:
                sys.path.insert(0, sys_path[0])
            from date_utils import _extract_text_date
            text_dt = _extract_text_date(body_text)
            if text_dt:
                return text_dt.isoformat()
        except Exception:
            pass

    return None


def enrich_item(item: dict, extract_timeout: int = 15) -> dict:
    """Enrich an item with body extraction if quality is insufficient.

    Modifies item in-place and returns it. Adds extraction metadata fields.
    """
    current_quality = item.get("body_quality", "none")

    # Already full quality — skip
    if current_quality == "full":
        item.setdefault("extraction_note", "already_full")
        item.setdefault("extracted_char_count", len(item.get("description", "") or ""))
        return item

    url = item.get("url", "")
    if not url:
        item["body_quality"] = current_quality or "none"
        item["extraction_note"] = "no_url"
        item["extracted_char_count"] = 0
        return item

    extraction = extract_article(url, timeout=extract_timeout)
    new_quality = extraction["quality"]

    # Rank qualities
    _quality_rank = {"full": 3, "partial": 2, "title_only": 1, "none": 0}
    if _quality_rank.get(new_quality, 0) > _quality_rank.get(current_quality, 0):
        # Update with better extracted content
        if extraction["summary_source_text"]:
            item["summary"] = extraction["summary_source_text"]
            item["description"] = extraction["summary_source_text"]
        item["body_quality"] = new_quality
        item["extraction_method"] = extraction["method"]
        item["extraction_note"] = extraction["extraction_note"]
        item["extracted_char_count"] = extraction["char_count"]
        item["extracted_text_full"] = extraction.get("extracted_text_full", "")
    elif extraction["error"]:
        # Extraction failed, but record why
        item.setdefault("extraction_note", extraction["extraction_note"])
        item.setdefault("extracted_char_count", 0)
        item.setdefault("extraction_method", "failed")
    else:
        # No improvement
        item.setdefault("extraction_note", f"extraction_no_better_than_{current_quality}")
        item.setdefault("extracted_char_count", extraction["char_count"])
        item.setdefault("extraction_method", extraction["method"])

    # If we extracted a published date from the article page, use it to correct the item date
    extracted_date_str = extraction.get("extracted_published_date")
    if extracted_date_str:
        item["extracted_article_published_date"] = extracted_date_str
        # Update published_date if the extracted date is more authoritative
        current_conf = item.get("date_confidence", "low")
        if current_conf in ("low", "medium"):
            item["published_date"] = extracted_date_str
            item["date_source"] = "article_page_meta"
            item["date_confidence"] = "high"
            item["_date_note"] = f"date corrected from {item.get('published', 'unknown')} to article page date {extracted_date_str}"
        elif current_conf == "high":
            # Cross-validate: if extracted date differs significantly, the article page wins
            from datetime import timezone as _tz
            from datetime import datetime as _dt
            try:
                import date_utils as _du
                current_dt = _du._parse_iso_or_rfc(item.get("published_date", ""))
                article_dt = _du._parse_iso_or_rfc(extracted_date_str)
                if current_dt and article_dt:
                    days_diff = abs((current_dt - article_dt).days)
                    if days_diff > 2:
                        item["published_date"] = extracted_date_str
                        item["date_source"] = "article_page_meta_override"
                        item["date_confidence"] = "high"
                        item["_date_note"] = f"RSS date {current_dt.date()} overridden by article page date {article_dt.date()} (diff={days_diff}d)"
            except Exception:
                pass

    return item


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Article body extractor (BeautifulSoup)")
    p.add_argument("url", nargs="?", help="URL to extract body from")
    p.add_argument("--input", "-i", help="JSON file with items to enrich")
    p.add_argument("--output", "-o", help="Output JSON file")
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    if not HAS_BS:
        print("[article_extract] WARNING: BeautifulSoup not installed. Install: pip install beautifulsoup4 lxml",
              file=sys.stderr)

    if args.input:
        with open(args.input) as f:
            items = json.load(f)
        enriched = [enrich_item(item) for item in items]
        if args.output:
            with open(args.output, "w") as f:
                json.dump(enriched, f, ensure_ascii=False, indent=2)
        else:
            print(json.dumps(enriched, ensure_ascii=False, indent=2))
    elif args.url:
        result = extract_article(args.url)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        p.print_help()
