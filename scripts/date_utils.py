#!/usr/bin/env python3
"""
Unified date parsing with confidence levels.

Priority-based date extraction:
  1. RSS <pubDate> / atom:published / atom:updated
  2. JSON-LD schema.org datePublished / dateModified
  3. meta article:published_time / date
  4. time tag datetime attribute
  5. Date in URL path (e.g. /2026/04/26/)
  6. Date string in body/title text
  7. collected_at — LAST RESORT, always date_confidence=low

Each call returns (datetime, date_source, date_confidence).
Never uses collected_at as published_date without explicit marking.
"""
import re
import json
from datetime import datetime, timezone, timedelta
from typing import Optional, Tuple
from urllib.parse import urlparse


def parse_date(
    html: str = "",
    url: str = "",
    rss_published: Optional[str] = None,
    rss_updated: Optional[str] = None,
    jsonld_data: Optional[dict] = None,
    collected_at: Optional[datetime] = None,
) -> Tuple[Optional[datetime], str, str]:
    """Parse publication date with confidence level.

    Returns (datetime_or_None, date_source_label, date_confidence).
    Confidence: high / medium / low
    """
    dt, source, conf = None, "none", "low"

    # ---- Tier 1: RSS/Atom (highest confidence) ----
    if rss_published:
        dt = _parse_iso_or_rfc(rss_published)
        if dt:
            return dt, "rss_published", "high"
    if rss_updated:
        dt = _parse_iso_or_rfc(rss_updated)
        if dt:
            return dt, "rss_updated", "high"

    # ---- Tier 2: JSON-LD ----
    if jsonld_data:
        dt = _extract_jsonld_date(jsonld_data)
        if dt:
            return dt, "jsonld_datePublished", "high"

    # ---- Tier 3: meta tags in HTML ----
    if html:
        dt = _extract_meta_date(html)
        if dt:
            return dt, "meta_article_published_time", "high"

    # ---- Tier 4: time tag ----
    if html:
        dt = _extract_time_tag(html)
        if dt:
            return dt, "time_tag_datetime", "medium"

    # ---- Tier 5: URL date ----
    if url:
        dt = _extract_url_date(url)
        if dt:
            return dt, "url_date", "medium"

    # ---- Tier 6: Date in text ----
    if html:
        dt = _extract_text_date(html)
        if dt:
            return dt, "text_date_string", "medium"

    # ---- Tier 7: collected_at — LAST RESORT ----
    if collected_at:
        return collected_at, "collected_at_fallback", "low"

    return None, "none", "low"


def parse_date_from_item(item: dict, html: str = "", collected_at: Optional[datetime] = None) -> dict:
    """Parse date from an item dict, returning enriched item fields.

    Reads from: published, pubDate, published_date, date, created_at fields.
    Writes to: published_date, date_source, date_confidence.
    """
    now = datetime.now(timezone.utc)

    # Try RSS fields first, but track whether we found one
    rss_date_found = None
    for field in ["published", "pubDate", "published_date", "date", "created_at", "updated_at"]:
        val = item.get(field, "")
        if val:
            dt = _parse_iso_or_rfc(str(val))
            if dt:
                rss_date_found = dt
                break

    # Try from description/title text — always check, title date may override RSS
    title = item.get("title", "")
    desc = item.get("description", "") or item.get("summary", "")
    summary_hint = item.get("summary_hint", "")
    body_excerpt = item.get("body_excerpt", "")
    # Combine all textual fields for date extraction
    text = f"{title} {desc} {summary_hint} {body_excerpt}"
    text_date = _extract_text_date(text)

    # Also try from item fields that may carry article-page dates
    extracted_article_date = None
    for field in ("extracted_article_published_date",):
        val = item.get(field, "")
        if val:
            dt = _parse_iso_or_rfc(str(val))
            if dt:
                extracted_article_date = dt
                break

    # Decision logic for which date to use
    # Priority: article page date > text date (cross-validated) > RSS date > URL date > collected_at
    if extracted_article_date:
        item["published_date"] = extracted_article_date.isoformat()
        item["date_source"] = "article_page_meta"
        item["date_confidence"] = "high"
        if rss_date_found:
            days_diff = abs((extracted_article_date - rss_date_found).days)
            if days_diff > 2:
                item["_rss_date"] = rss_date_found.isoformat()
                item["_date_note"] = f"RSS date {rss_date_found.date()} overridden by article page date {extracted_article_date.date()} (diff={days_diff}d)"
    elif rss_date_found and text_date:
        # Both available — if text date is significantly different, use it
        # (RSS often uses fetch time; title date is the real publication date)
        days_diff = abs((rss_date_found - text_date).days)
        if days_diff <= 2:
            # RSS date is close to text date, keep RSS (cross-validated)
            item["published_date"] = rss_date_found.isoformat()
            item["date_source"] = "item_published_cross_validated"
            item["date_confidence"] = "high"
        else:
            # Text date differs from RSS — article page date or text date is more accurate
            item["published_date"] = text_date.isoformat()
            item["date_source"] = "title_or_description_text"
            item["date_confidence"] = "high"
            item["_rss_date"] = rss_date_found.isoformat()
            item["_date_note"] = f"RSS date {rss_date_found.date()} overridden by title date {text_date.date()}"
    elif text_date:
        # No RSS date, but text date available
        item["published_date"] = text_date.isoformat()
        item["date_source"] = "title_or_description_text"
        item["date_confidence"] = "medium"
    elif rss_date_found:
        # RSS date without cross-validation — may be feed update time, not publication date
        item["published_date"] = rss_date_found.isoformat()
        item["date_source"] = "item_published_unvalidated"
        item["date_confidence"] = "medium"
        item["_date_note"] = "RSS date not cross-validated by text, may be feed update time"
    else:
        # Try URL date
        url = item.get("url", "")
        url_date = _extract_url_date(url) if url else None
        if url_date:
            item["published_date"] = url_date.isoformat()
            item["date_source"] = "url_date"
            item["date_confidence"] = "medium"
        elif collected_at:
            item["published_date"] = collected_at.isoformat()
            item["date_source"] = "collected_at_fallback"
            item["date_confidence"] = "low"
        else:
            item["published_date"] = now.isoformat()
            item["date_source"] = "now_fallback"
            item["date_confidence"] = "low"

    return item


def is_in_lookback(item: dict, lookback_hours: int = 24, now: Optional[datetime] = None) -> bool:
    """Check if item's published_date falls within the lookback window."""
    if now is None:
        now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=lookback_hours)

    pub_str = item.get("published_date", "")
    dt = _parse_iso_or_rfc(pub_str)
    if dt is None:
        # If we can't parse the date, don't filter — let it through with low confidence
        return True
    return dt >= cutoff


def is_future_date(item: dict, now: Optional[datetime] = None) -> bool:
    """Check if item's published_date is in the future (likely parse error)."""
    if now is None:
        now = datetime.now(timezone.utc)
    pub_str = item.get("published_date", "")
    dt = _parse_iso_or_rfc(pub_str)
    if dt is None:
        return False
    # Allow up to 1 day in future (timezone differences)
    return dt > now + timedelta(days=1)


# ---- Internal helpers ----

def _parse_iso_or_rfc(val: str) -> Optional[datetime]:
    """Parse ISO 8601 or RFC 2822 datetime string."""
    if not val or not isinstance(val, str):
        return None
    val = val.strip()
    if not val:
        return None

    # Try ISO 8601 formats
    iso_formats = [
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ]
    for fmt in iso_formats:
        try:
            if fmt.endswith("Z"):
                s = val.replace("Z", "+00:00")
                parse_fmt = fmt.replace("Z", "%z") if ".%f" not in fmt else "%Y-%m-%dT%H:%M:%S.%f%z"
                return datetime.strptime(s, parse_fmt)
            return datetime.strptime(val, fmt).replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue

    # Try RFC 2822 (RSS pubDate format)
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(val)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        pass

    # Try "Month DD, YYYY" format (e.g. "April 25, 2026")
    text_date = _extract_text_date(val)
    if text_date:
        return text_date

    return None


def _extract_jsonld_date(data: dict) -> Optional[datetime]:
    """Extract datePublished from JSON-LD data."""
    items = [data]
    if isinstance(data, dict) and '@graph' in data:
        items = data['@graph']

    for item in items:
        if not isinstance(item, dict):
            continue
        for key in ["datePublished", "dateModified", "dateCreated"]:
            val = item.get(key, "")
            if val:
                dt = _parse_iso_or_rfc(str(val))
                if dt:
                    return dt
    return None


def _extract_meta_date(html: str) -> Optional[datetime]:
    """Extract date from meta tags."""
    patterns = [
        r'<meta\s+[^>]*property="article:published_time"\s+content="([^"]*)"',
        r"<meta\s+[^>]*property='article:published_time'\s+content='([^']*)'",
        r'<meta\s+[^>]*name="date"\s+content="([^"]*)"',
        r"<meta\s+[^>]*name='date'\s+content='([^']*)'",
        r'<meta\s+[^>]*name="dc.date"\s+content="([^"]*)"',
        r'<meta\s+[^>]*itemprop="datePublished"\s+content="([^"]*)"',
    ]
    for pattern in patterns:
        m = re.search(pattern, html, re.IGNORECASE)
        if m:
            dt = _parse_iso_or_rfc(m.group(1))
            if dt:
                return dt
    return None


def _extract_time_tag(html: str) -> Optional[datetime]:
    """Extract date from <time> tag."""
    m = re.search(r'<time[^>]*datetime="([^"]*)"[^>]*>', html, re.IGNORECASE)
    if m:
        return _parse_iso_or_rfc(m.group(1))
    m = re.search(r"<time[^>]*datetime='([^']*)'[^>]*>", html, re.IGNORECASE)
    if m:
        return _parse_iso_or_rfc(m.group(1))
    return None


def _extract_url_date(url: str) -> Optional[datetime]:
    """Extract date from URL path (e.g., /2026/04/26/article-slug)."""
    try:
        path = urlparse(url).path
        # Match /YYYY/MM/DD/ or /YYYY/MM/DD- or /2026/04/26
        m = re.search(r'/(\d{4})/(\d{1,2})/(\d{1,2})(?:/|$|-)', path)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 2020 <= y <= 2030 and 1 <= mo <= 12 and 1 <= d <= 31:
                return datetime(y, mo, d, tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        pass
    return None


def _extract_text_date(text: str) -> Optional[datetime]:
    """Extract date from text patterns like 'Feb 4, 2026' or '2026-04-26'."""
    if not text:
        return None

    # ISO date: 2026-04-26
    m = re.search(r'\b(\d{4})-(\d{2})-(\d{2})\b', text)
    if m:
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 2020 <= y <= 2030 and 1 <= mo <= 12 and 1 <= d <= 31:
                return datetime(y, mo, d, tzinfo=timezone.utc)
        except ValueError:
            pass

    # Month Day, Year patterns
    month_map = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12,
    }
    _MONTH_RE = (
        r'(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|'
        r'July?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
    )

    # Standard: "Feb 4, 2026" — month preceded by word boundary
    # No trailing \b because year is often concatenated: "2026We extract..."
    m = re.search(r'\b' + _MONTH_RE + r'\s+(\d{1,2}),?\s+(\d{4})', text, re.IGNORECASE)
    if m:
        dt = _try_month_day_year(m, month_map)
        if dt:
            return dt

    # Concatenated: "ExperienceNovember 17, 2025" or "RLMarch 19, 2026"
    # Month starts with uppercase after a letter (no word boundary)
    m = re.search(r'[a-zA-Z]' + _MONTH_RE + r'\s+(\d{1,2}),?\s+(\d{4})', text, re.IGNORECASE)
    if m:
        dt = _try_month_day_year(m, month_map)
        if dt:
            return dt

    # "Published: April 26, 2026"
    m = re.search(
        r'(?:published|posted|dated|更新|发表于)\s*:?\s*'
        + _MONTH_RE + r'\s+(\d{1,2}),?\s+(\d{4})',
        text, re.IGNORECASE
    )
    if m:
        dt = _try_month_day_year(m, month_map)
        if dt:
            return dt

    return None


def _try_month_day_year(m: re.Match, month_map: dict,
                        month_group: int = 1, day_group: int = 2,
                        year_group: int = 3) -> Optional[datetime]:
    """Try to parse a month-day-year match."""
    try:
        month_name = m.group(month_group).lower()
        day = int(m.group(day_group))
        year = int(m.group(year_group))
        month = month_map.get(month_name)
        if month and 2020 <= year <= 2030 and 1 <= day <= 31:
            return datetime(year, month, day, tzinfo=timezone.utc)
    except (ValueError, KeyError, IndexError):
        pass
    return None


def is_old_item(item: dict, lookback_hours: int = 24, now: Optional[datetime] = None) -> bool:
    """Check if item is too old for today's brief."""
    return not is_in_lookback(item, lookback_hours, now)


def get_date_stats(items: list[dict]) -> dict:
    """Get date quality stats for a list of items."""
    stats = {
        "total": len(items),
        "date_source_distribution": {},
        "date_confidence_distribution": {"high": 0, "medium": 0, "low": 0},
        "old_items_filtered_count": 0,
        "low_confidence_date_count": 0,
        "collected_at_as_date_count": 0,
        "future_date_items_count": 0,
    }
    now = datetime.now(timezone.utc)
    for item in items:
        src = item.get("date_source", "none")
        conf = item.get("date_confidence", "low")
        stats["date_source_distribution"][src] = stats["date_source_distribution"].get(src, 0) + 1
        stats["date_confidence_distribution"][conf] = stats["date_confidence_distribution"].get(conf, 0) + 1
        if conf == "low":
            stats["low_confidence_date_count"] += 1
        if "collected_at" in src:
            stats["collected_at_as_date_count"] += 1
        if is_future_date(item, now):
            stats["future_date_items_count"] += 1
    return stats


def clean_title(title: str) -> tuple:
    """Clean a concatenated title like 'AnnouncementsFeb 4, 2026Claude is a space to think'.

    Returns (cleaned_title, extracted_date_or_None).
    If a date is found embedded mid-title, splits there and returns the part before it.
    """
    if not title:
        return title, None

    dt = _extract_text_date(title)
    if dt is None:
        return title, None

    # Try to split on the date pattern to extract just the title portion
    month_names = (
        r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|'
        r'July?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
    )
    date_pat = re.compile(
        r'(.*?)'  # group 1: prefix (title before date)
        + month_names +
        r'\s+\d{1,2},?\s+\d{4}'  # date (non-capturing)
        r'(.*?)'  # group 2: suffix (title after date, if any)
        r'$',     # end of string
        re.IGNORECASE
    )

    m = date_pat.match(title.strip())
    if m:
        prefix = m.group(1).strip().rstrip(",. ")
        suffix = m.group(2).strip().lstrip(",. ")
        # Choose the longer meaningful part as the real title
        if len(prefix) >= 20:
            return prefix, dt
        elif len(suffix) >= 20:
            return suffix, dt
        else:
            # Both short — use whichever is longer
            return prefix if len(prefix) > len(suffix) else suffix, dt

    return title, dt


def filter_old_items(items: list[dict], lookback_hours: int = 24,
                     now: datetime = None) -> tuple:
    """Split items into recent and old based on published_date.

    Returns (recent_items, old_items).
    """
    if now is None:
        now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=lookback_hours)

    recent = []
    old = []
    for item in items:
        pub_str = item.get("published_date", "")
        dt = _parse_iso_or_rfc(pub_str)
        if dt and dt < cutoff:
            old.append(item)
        else:
            recent.append(item)
    return recent, old


def get_report_date_mismatch(items: list[dict], report_date: str) -> int:
    """Count items whose published_date doesn't match the report date."""
    count = 0
    for item in items:
        pub_str = item.get("published_date", "")
        dt = _parse_iso_or_rfc(pub_str)
        if dt:
            item_date = dt.strftime("%Y-%m-%d")
            if item_date != report_date:
                count += 1
    return count
