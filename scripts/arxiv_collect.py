#!/usr/bin/env python3
"""
Collect recent papers from arXiv based on configured categories and keywords.
Uses arXiv API (free, no key required).
"""
import os
import sys
import json
import yaml
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta


SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")

ARXIV_CATEGORIES = [
    "cs.AI",
    "cs.CL",
    "cs.CV",
    "cs.LG",
    "cs.RO",
    "stat.ML",
]


def _load_keywords() -> list[str]:
    """Load all keywords from config/keywords.yaml."""
    path = os.path.join(CONFIG_DIR, "keywords.yaml")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        raw = yaml.safe_load(f) or {}

    keywords = []
    for category_kws in raw.values():
        if isinstance(category_kws, list):
            keywords.extend(category_kws)
    return list(set(keywords))


def _query_arxiv_category(category: str, max_results: int = 30) -> list[dict]:
    """Query arXiv API for a single category, sorted by last updated date."""
    base = "http://export.arxiv.org/api/query"
    params = {
        "search_query": f"cat:{category}",
        "sortBy": "lastUpdatedDate",
        "sortOrder": "descending",
        "max_results": str(max_results),
    }
    url = f"{base}?{urllib.parse.urlencode(params)}"

    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=30) as resp:
            xml_data = resp.read().decode("utf-8")
    except Exception as e:
        print(f"[arxiv_collect] Query failed for {category}: {e}", file=sys.stderr)
        return []

    return _parse_arxiv_xml(xml_data, category)


def _parse_arxiv_xml(xml_data: str, category: str) -> list[dict]:
    """Parse arXiv API XML response."""
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "arxiv": "http://arxiv.org/schemas/atom",
    }

    try:
        root = ET.fromstring(xml_data)
    except ET.ParseError as e:
        print(f"[arxiv_collect] XML parse error for {category}: {e}", file=sys.stderr)
        return []

    papers = []
    for entry in root.findall("atom:entry", ns):
        title_el = entry.find("atom:title", ns)
        summary_el = entry.find("atom:summary", ns)
        link_el = entry.find("atom:id", ns)
        published_el = entry.find("atom:published", ns)
        updated_el = entry.find("atom:updated", ns)

        title = title_el.text.strip().replace("\n", " ") if title_el is not None and title_el.text else ""
        summary = summary_el.text.strip().replace("\n", " ") if summary_el is not None and summary_el.text else ""
        link = link_el.text.strip() if link_el is not None and link_el.text else ""
        published = published_el.text if published_el is not None and published_el.text else ""
        updated = updated_el.text if updated_el is not None and updated_el.text else ""

        authors = []
        for author_el in entry.findall("atom:author", ns):
            name_el = author_el.find("atom:name", ns)
            if name_el is not None and name_el.text:
                authors.append(name_el.text.strip())

        # Extract arxiv ID from link
        arxiv_id = link.split("/abs/")[-1] if "/abs/" in link else ""

        body_len = len(summary)
        body_quality = "full" if body_len > 400 else ("partial" if body_len > 100 else "title_only")

        papers.append(
            {
                "title": title,
                "summary": summary[:800],
                "description": summary[:800],
                "url": link.replace("http://", "https://"),
                "arxiv_id": arxiv_id,
                "authors": authors[:5],  # first 5 authors
                "published": published,
                "updated": updated,
                "category": category,
                "source": f"arXiv {category}",
                "source_type": "paper",
                "source_level": "S",
                "body_quality": body_quality,
                "tags": ["paper", category.split(".")[-1].lower()],
            }
        )

    return papers


def _load_high_priority() -> list[str]:
    """Load high-priority keywords from scoring config."""
    scoring_path = os.path.join(CONFIG_DIR, "scoring.yaml")
    if os.path.exists(scoring_path):
        with open(scoring_path) as f:
            raw = yaml.safe_load(f) or {}
        return [k.lower() for k in raw.get("high_priority_keywords", [])]
    return []


def _hit_high_priority(text: str, high_kw: list[str]) -> bool:
    """Check if text hits at least one high-priority keyword."""
    t = text.lower()
    for kw in high_kw:
        if kw.lower() in t:
            return True
    return False


def _match_keywords(paper: dict, keywords: list[str]) -> bool:
    """Check if paper title or summary matches any keyword."""
    text = f"{paper.get('title', '')} {paper.get('summary', '')}".lower()
    for kw in keywords:
        if kw.lower() in text:
            return True
    return False


def collect_arxiv(lookback_hours: int = 48) -> list[dict]:
    """Collect recent papers from all configured arXiv categories."""
    keywords = _load_keywords()
    high_priority = _load_high_priority()
    all_papers = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

    for category in ARXIV_CATEGORIES:
        papers = _query_arxiv_category(category, max_results=30)
        for paper in papers:
            # Parse published date
            try:
                pub_dt = datetime.fromisoformat(
                    paper.get("published", "").replace("Z", "+00:00")
                )
            except (ValueError, AttributeError):
                pub_dt = datetime.now(timezone.utc)
            if pub_dt < cutoff:
                continue
            # Filter by keywords
            if keywords and not _match_keywords(paper, keywords):
                continue

            # Tag high-priority
            full_text = f"{paper.get('title', '')} {paper.get('summary', '')}"
            is_high = _hit_high_priority(full_text, high_priority)

            paper["is_arxiv_only"] = True
            paper["hit_high_priority"] = is_high
            paper["source_level"] = "S"
            # ArXiv papers are NOT automatically top-impact
            paper["arxiv_high_priority"] = is_high
            all_papers.append(paper)

    # Deduplicate by arxiv_id
    seen = set()
    unique = []
    for p in all_papers:
        aid = p.get("arxiv_id", "")
        if aid and aid in seen:
            continue
        seen.add(aid)
        unique.append(p)

    return unique


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="arXiv paper collector")
    p.add_argument("--lookback-hours", type=int, default=48)
    args = p.parse_args()

    results = collect_arxiv(args.lookback_hours)
    print(json.dumps(results, ensure_ascii=False, indent=2))
