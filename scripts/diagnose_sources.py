#!/usr/bin/env python3
"""
Source diagnostics — test all sources in config/sources.yaml.

Usage:
  python3 scripts/diagnose_sources.py           # Full diagnostic
  python3 scripts/diagnose_sources.py --debug   # With debug output
  python3 scripts/diagnose_sources.py --json    # JSON only to stdout

Outputs:
  - Terminal table
  - reports/source_diagnostics/YYYY-MM-DD-source-diagnostics.json
  - reports/source_diagnostics/YYYY-MM-DD-source-diagnostics.md
"""
import os
import sys
import json
import yaml
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from io import StringIO

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")
CONFIG_DIR = os.path.join(SKILL_DIR, "config")
REPORTS_DIR = os.path.join(SKILL_DIR, "reports", "source_diagnostics")
os.makedirs(REPORTS_DIR, exist_ok=True)

# Import fetch_utils if available
try:
    from fetch_utils import fetch as fetch_url, detect_rss_feeds, set_debug, USER_AGENT
    HAS_FETCH_UTILS = True
except ImportError:
    HAS_FETCH_UTILS = False
    USER_AGENT = "ai-daily-brief/0.2"

    def fetch_url(url, **kwargs):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8", errors="replace"), resp.status, None
        except urllib.error.HTTPError as e:
            return None, e.code, f"HTTP {e.code}"
        except urllib.error.URLError as e:
            return None, 0, f"URL error: {e.reason}"
        except Exception as e:
            return None, 0, str(e)

    def detect_rss_feeds(html, base_url):
        return []

    def set_debug(enabled):
        pass


ALL_CATEGORIES = ["official", "media_en", "media_cn", "papers", "aggregators", "embodied_ai", "community"]


def _load_sources() -> list[dict]:
    path = os.path.join(CONFIG_DIR, "sources.yaml")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        raw = yaml.safe_load(f) or {}

    sources = []
    for category in ALL_CATEGORIES:
        for s in raw.get(category, []):
            s["_category"] = category
            sources.append(s)
    return sources


def _classify_status(code: int, error: str, body: str) -> str:
    if code == 200 and body and len(body) > 100:
        return "ok"
    elif code == 200:
        return "empty"
    elif code == 403:
        return "403"
    elif code == 404:
        return "404"
    elif code == 429:
        return "429"
    elif error and "ssl" in error.lower():
        return "ssl_error"
    elif error:
        return f"error({code})"
    return "unknown"


def _test_rss(rss_url: str) -> tuple[str, int, str]:
    """Test if an RSS feed is readable and has items."""
    if not rss_url:
        return "no_rss_url", 0, ""
    body, code, error = fetch_url(rss_url)
    if body is None:
        return _classify_status(code, error or "", ""), code, error or ""
    try:
        import feedparser
        feed = feedparser.parse(body)
        if feed.bozo and not feed.entries:
            return "parse_error", code, f"RSS parse error: {feed.bozo_exception}"
        entries = feed.entries
        if not entries:
            return "empty", code, "RSS feed has 0 entries"
        return "ok", code, f"{len(entries)} entries, latest: {entries[0].get('title','')[:80]}"
    except ImportError:
        # Fallback: check for valid XML with items
        try:
            root = ET.fromstring(body)
            items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
            if items:
                return "ok", code, f"{len(items)} items found"
            return "empty", code, "No items in feed"
        except ET.ParseError:
            return "parse_error", code, "Not valid XML"
    except Exception as e:
        return "parse_error", code, str(e)[:100]


def _test_html(url: str) -> tuple[str, int, str, list[dict]]:
    """Test HTML page accessibility and detect RSS feeds."""
    body, code, error = fetch_url(url)
    status = _classify_status(code, error or "", body or "")
    rss_feeds = detect_rss_feeds(body or "", url)
    item_count = 0
    if body and status == "ok":
        # Count likely article links
        from html.parser import HTMLParser
        class Counter(HTMLParser):
            def __init__(self):
                super().__init__()
                self.count = 0
                self._skip = {"script", "style", "nav", "footer", "header"}
                self._in_skip = 0

            def handle_starttag(self, tag, attrs):
                if tag in self._skip:
                    self._in_skip += 1
                elif tag == "a" and self._in_skip == 0:
                    self.count += 1

            def handle_endtag(self, tag):
                if tag in self._skip:
                    self._in_skip -= 1

        counter = Counter()
        try:
            counter.feed(body)
        except Exception:
            pass
        item_count = counter.count
    return status, code, (error or ""), rss_feeds


def _test_api(url: str) -> tuple[str, int, str]:
    """Test API endpoint."""
    body, code, error = fetch_url(url)
    status = _classify_status(code, error or "", body or "")
    return status, code, error or ""


def diagnose(debug: bool = False) -> list[dict]:
    """Run full source diagnosis and return results."""
    if debug:
        set_debug(True)

    sources = _load_sources()
    results = []

    for s in sources:
        name = s.get("name", "unknown")
        url = s.get("url", "")
        fetch_mode = s.get("fetch_mode", "html")
        enabled = s.get("enabled", True)
        rss_url = s.get("rss_url", "")
        requires_proxy = s.get("requires_proxy", False)
        tags = s.get("tags", [])
        category = s.get("_category", "")
        source_level = s.get("source_level", "B")

        result = {
            "name": name,
            "url": url,
            "fetch_mode": fetch_mode,
            "enabled": enabled,
            "category": category,
            "source_level": source_level,
            "requires_proxy": requires_proxy,
            "status": "disabled",
            "item_count": 0,
            "has_rss": False,
            "rss_url": rss_url,
            "detected_feeds": [],
            "body_quality": "none",
            "error": "",
            "recommendation": "",
            "tags": tags,
        }

        if not enabled or fetch_mode == "disabled":
            result["status"] = "disabled"
            result["recommendation"] = "Source is disabled — enable if conditions change"
            results.append(result)
            continue

        if fetch_mode == "manual":
            result["status"] = "ok"
            result["body_quality"] = "none"
            result["recommendation"] = "Manual reference — no auto-fetch"
            results.append(result)
            continue

        # Test primary fetch mode
        if fetch_mode == "rss":
            if not rss_url:
                result["status"] = "no_rss_url"
                result["recommendation"] = "fetch_mode=rss but no rss_url configured — add RSS URL or change fetch_mode"
            else:
                status, code, detail = _test_rss(rss_url)
                result["status"] = status
                result["error"] = detail
                result["has_rss"] = True
                if status == "ok":
                    result["body_quality"] = "full"
                    # Try to count items
                    try:
                        import re
                        count_match = re.search(r'(\d+)\s+entries', detail)
                        if count_match:
                            result["item_count"] = int(count_match.group(1))
                    except Exception:
                        pass
                    result["recommendation"] = "RSS working — maintain"
                elif status == "403":
                    result["body_quality"] = "none"
                    result["recommendation"] = "RSS returns 403 — set requires_proxy=true or use fallback"
                elif status == "404":
                    result["body_quality"] = "none"
                    result["recommendation"] = "RSS URL 404 — check and update rss_url"
                elif status == "empty":
                    result["body_quality"] = "none"
                    result["recommendation"] = "RSS valid but empty — may be temporary"
                else:
                    result["body_quality"] = "none"
                    result["recommendation"] = f"RSS error ({status}) — investigate or change fetch_mode"

        elif fetch_mode == "api":
            status, code, detail = _test_api(url)
            result["status"] = status
            result["error"] = detail
            if status == "ok":
                result["body_quality"] = "full"
                result["recommendation"] = "API working — maintain"
            else:
                result["body_quality"] = "none"
                result["recommendation"] = f"API error ({status}) — investigate"

        elif fetch_mode == "html":
            status, code, detail, feeds = _test_html(url)
            result["status"] = status
            result["error"] = detail
            result["detected_feeds"] = feeds
            if feeds:
                result["has_rss"] = True
            if status == "ok":
                result["body_quality"] = "partial"
                # Try to detect body quality from response
                if detail:
                    pass
                if feeds:
                    result["recommendation"] = f"HTML accessible — consider switching to RSS: {feeds[0].get('url', '')}"
                else:
                    result["recommendation"] = "HTML accessible — no RSS detected; accept thin content risk"
            elif status == "403":
                result["body_quality"] = "none"
                result["recommendation"] = "403 blocked — set requires_proxy=true, switch to search/rss"
            elif status == "429":
                result["body_quality"] = "none"
                result["recommendation"] = "429 rate limited — set requires_proxy=true or disable"
            elif status == "404":
                result["body_quality"] = "none"
                result["recommendation"] = "URL returns 404 — fix URL or disable source"
            elif "ssl" in status:
                result["body_quality"] = "none"
                result["recommendation"] = "SSL error — may need proxy or different URL"
            else:
                result["body_quality"] = "none"
                result["recommendation"] = f"HTML fetch failed ({status}) — switch to search or disable"

        elif fetch_mode == "search":
            searx_url = os.environ.get("SEARCHENGINE_URL", "")
            if searx_url:
                result["status"] = "ok"
                result["body_quality"] = "partial"
                result["recommendation"] = "Search fallback available via SearXNG"
            else:
                result["status"] = "no_backend"
                result["body_quality"] = "none"
                result["recommendation"] = "Search mode but SEARCHENGINE_URL not set — configure SearXNG"

        else:
            result["status"] = "unknown_mode"
            result["recommendation"] = f"Unknown fetch_mode: {fetch_mode}"

        # If source requires proxy, note it
        if requires_proxy:
            if result["status"] in ("403", "429", "ssl_error"):
                result["recommendation"] += "; proxy required but may work with REDDIT_PROXY_BASE_URL or RSSBRIDGE_URL"
            else:
                result["recommendation"] += "; marked as requires_proxy — ensure proxy is configured"

        results.append(result)

    return results


def _fmt_table(results: list[dict]) -> str:
    """Format results as a readable table."""
    lines = []
    lines.append(f"{'Source':<30} {'Mode':<8} {'En':<4} {'Status':<12} {'Items':<6} {'RSS':<4} {'Quality':<12} {'Recommendation'}")
    lines.append("-" * 140)
    for r in results:
        status_icon = {
            "ok": "✅ ok",
            "empty": "⚠ empty",
            "403": "🚫 403",
            "404": "❌ 404",
            "429": "⛔ 429",
            "ssl_error": "🔒 SSL",
            "parse_error": "💥 parse",
            "disabled": "⚫ off",
            "no_rss_url": "❓ no_url",
            "no_backend": "⚙ no_cfg",
            "error": "❌ error",
        }.get(r["status"].split("(")[0] if "(" in r["status"] else r["status"], f"❓ {r['status']}")

        lines.append(
            f"{r['name']:<30} {r['fetch_mode']:<8} {'on' if r['enabled'] else 'off':<4} "
            f"{status_icon:<12} {r['item_count']:<6} {'yes' if r['has_rss'] else 'no':<4} "
            f"{r['body_quality']:<12} {r['recommendation'][:60]}"
        )
    return "\n".join(lines)


def _gen_recommendations(results: list[dict]) -> str:
    """Generate actionable recommendations summary."""
    lines = []
    lines.append("## 优化建议")
    lines.append("")

    # Count issues
    blocked = [r for r in results if r["status"] in ("403", "429")]
    broken = [r for r in results if r["status"] in ("404", "ssl_error", "parse_error")]
    no_rss = [r for r in results if r["status"] == "no_rss_url"]
    html_sources = [r for r in results if r["fetch_mode"] == "html" and r["enabled"]]
    rss_sources = [r for r in results if r["fetch_mode"] == "rss" and r["enabled"] and r["status"] == "ok"]
    search_sources = [r for r in results if r["fetch_mode"] == "search" and r["enabled"]]

    if blocked:
        lines.append("### 被屏蔽的来源 (403/429)")
        for r in blocked:
            lines.append(f"- **{r['name']}**: {r['status']} — {r['recommendation']}")
        lines.append("")

    if broken:
        lines.append("### 无法访问的来源 (404/SSL/Parse)")
        for r in broken:
            lines.append(f"- **{r['name']}**: {r['status']} — {r['recommendation']}")
        lines.append("")

    if no_rss:
        lines.append("### RSS URL 缺失")
        for r in no_rss:
            lines.append(f"- **{r['name']}**: fetch_mode=rss but no rss_url configured")
        lines.append("")

    if html_sources:
        lines.append("### 仍在使用 HTML 裸抓的来源")
        for r in html_sources:
            lines.append(f"- **{r['name']}**: status={r['status']} — {r['recommendation']}")
        lines.append("")

    lines.append("### 统计摘要")
    lines.append(f"- 总来源数: {len(results)}")
    lines.append(f"- 已启用: {sum(1 for r in results if r['enabled'])}")
    lines.append(f"- RSS 源 (可用): {len(rss_sources)}")
    lines.append(f"- 搜索回退源: {len(search_sources)}")
    lines.append(f"- HTML 裸抓源: {len(html_sources)}")
    lines.append(f"- 被屏蔽: {len(blocked)}")
    lines.append(f"- 无法访问: {len(broken)}")
    lines.append("")

    return "\n".join(lines)


def save_report(results: list[dict], today: str):
    """Save JSON and Markdown reports."""
    json_path = os.path.join(REPORTS_DIR, f"{today}-source-diagnostics.json")
    md_path = os.path.join(REPORTS_DIR, f"{today}-source-diagnostics.md")

    # JSON
    with open(json_path, "w") as f:
        json.dump({"date": today, "results": results}, f, ensure_ascii=False, indent=2)

    # Markdown
    md_lines = [f"# Source Diagnostics — {today}", ""]
    md_lines.append("```")
    md_lines.append(_fmt_table(results))
    md_lines.append("```")
    md_lines.append("")
    md_lines.append(_gen_recommendations(results))

    with open(md_path, "w") as f:
        f.write("\n".join(md_lines))

    print(f"[diagnose] JSON report: {json_path}", file=sys.stderr)
    print(f"[diagnose] MD report:   {md_path}", file=sys.stderr)


def main():
    import argparse
    p = argparse.ArgumentParser(description="Source diagnostics")
    p.add_argument("--debug", action="store_true", help="Debug output")
    p.add_argument("--json", action="store_true", help="JSON output only")
    args = p.parse_args()

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    results = diagnose(debug=args.debug)

    if args.json:
        print(json.dumps({"date": today, "results": results}, ensure_ascii=False, indent=2))
        return

    # Terminal output
    print(f"\n{'='*140}")
    print(f"  AI Daily Brief — Source Diagnostics ({today})")
    print(f"{'='*140}\n")
    print(_fmt_table(results))
    print(f"\n{'='*140}")
    print(_gen_recommendations(results))

    # Save reports
    save_report(results, today)

    # Summary stats for quick reference
    enabled = [r for r in results if r["enabled"]]
    ok = [r for r in enabled if r["status"] == "ok"]
    blocked = [r for r in enabled if r["status"] in ("403", "429")]
    broken = [r for r in enabled if r["status"] in ("404", "ssl_error", "parse_error")]
    rss_ok = [r for r in ok if r["fetch_mode"] == "rss"]
    html_ok = [r for r in ok if r["fetch_mode"] == "html"]
    api_ok = [r for r in ok if r["fetch_mode"] == "api"]
    search_ok = [r for r in ok if r["fetch_mode"] == "search"]

    print(f"\n📊 Quick Stats:")
    print(f"   Total sources: {len(results)}")
    print(f"   Enabled: {len(enabled)}")
    print(f"   Working OK: {len(ok)}")
    print(f"   Blocked: {len(blocked)}")
    print(f"   Broken: {len(broken)}")
    print(f"   RSS working: {len(rss_ok)} | API working: {len(api_ok)} | HTML OK: {len(html_ok)} | Search OK: {len(search_ok)}")
    print()


if __name__ == "__main__":
    main()
