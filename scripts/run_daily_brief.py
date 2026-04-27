#!/usr/bin/env python3
"""
Main entry point for AI Daily Brief skill.
Orchestrates the full pipeline: collect → dedupe → rank → render → save.

Usage:
  python3 run_daily_brief.py --lookback-hours 168 --full
  python3 run_daily_brief.py --date yesterday
  python3 run_daily_brief.py --date 2026-04-24
  python3 run_daily_brief.py search --company Anthropic --days 7
"""
import os
import sys
import json
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")
REPORTS_DIR = os.path.join(SKILL_DIR, "reports")

os.makedirs(REPORTS_DIR, exist_ok=True)


def _parse_bool_arg(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _import_module(name: str):
    import importlib.util
    path = os.path.join(SCRIPTS_DIR, f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parse_date(date_arg: str) -> str:
    """Parse date argument to YYYY-MM-DD."""
    today = datetime.now(timezone.utc)
    date_arg = date_arg.strip().lower()
    if date_arg == "today":
        return today.strftime("%Y-%m-%d")
    elif date_arg == "yesterday":
        return (today - timedelta(days=1)).strftime("%Y-%m-%d")
    elif date_arg == "before-yesterday" or date_arg == "day-before-yesterday":
        return (today - timedelta(days=2)).strftime("%Y-%m-%d")
    else:
        # Try YYYY-MM-DD
        try:
            datetime.strptime(date_arg, "%Y-%m-%d")
            return date_arg
        except ValueError:
            print(f"[run_daily_brief] Invalid date: {date_arg}, using today", file=sys.stderr)
            return today.strftime("%Y-%m-%d")


def _compress_summary_text(text: str, max_chars: int = 150) -> str:
    """Compress summary to fit within max_chars at a natural break point."""
    if not text or len(text) <= max_chars:
        return text or ""
    for punct in ['。', '！', '？', '；']:
        idx = text.rfind(punct, 0, max_chars)
        if idx > max_chars // 2:
            return text[:idx + 1]
    for punct in ['，', ',']:
        idx = text.rfind(punct, 0, max_chars)
        if idx > max_chars // 2:
            return text[:idx] + '。'
    return text[:max_chars - 1] + '。'


def _event_to_render_item(ev: dict) -> dict:
    """Convert a merged event to a render-compatible item dict."""
    merged = ev.get("merged_items", [ev])
    primary = merged[0] if merged else {}
    raw_summary = ev.get("summary", primary.get("description", primary.get("summary", "")))
    raw_etf = ev.get("extracted_text_full") or primary.get("extracted_text_full") or ""
    summary = raw_summary or ""
    summary_full = _compress_summary_text(raw_summary, max_chars=800) if raw_summary else ""
    summary_brief = _compress_summary_text(raw_summary, max_chars=150) if raw_summary else ""
    all_tags = list(dict.fromkeys(
        tag for item in merged for tag in (item.get("tags") or [])
    ))
    has_community = any(i.get("source_type") == "community" for i in merged)
    cn_full = ev.get("_cn_summary_full") or primary.get("_cn_summary_full") or ""
    cn_brief = ev.get("_cn_summary_brief") or primary.get("_cn_summary_brief") or ""
    cn_summary = ev.get("_cn_summary") or primary.get("_cn_summary") or ""
    result = {
        "title": ev.get("event_title", primary.get("title", "")),
        "url": (ev.get("evidence", {}).get("primary_source_url", "") or primary.get("url", "")),
        "description": summary_brief,
        "summary": summary_full,
        "body_excerpt": raw_etf[:2000] if raw_etf else "",
        "published": ev.get("published_date", primary.get("published_date", "")),
        "published_date": ev.get("published_date", primary.get("published_date", "")),
        "date_confidence": ev.get("date_confidence", "medium"),
        "event_confidence": ev.get("event_confidence", "medium"),
        "verification_status": ev.get("verification_status", "partially_verified"),
        "source": ev.get("primary_source", primary.get("source", "")),
        "source_type": primary.get("source_type", "web"),
        "source_level": primary.get("source_level", "B"),
        "body_quality": ev.get("body_quality", primary.get("body_quality", "partial")),
        "supporting_sources": ev.get("supporting_sources", []),
        "company": ev.get("company", ""),
        "event_type": ev.get("event_type", "other"),
        "major_event": ev.get("major_event", False),
        "event_id": ev.get("event_id", ""),
        "evidence": ev.get("evidence", {}),
        "uncertainty_notes": ev.get("uncertainty_notes", []),
        "is_community_signal": any(i.get("is_community_signal") for i in merged) or primary.get("is_community_signal", False),
        "tags": all_tags if all_tags else primary.get("tags", []),
        "_scores": primary.get("_scores", {}),
        "_cat_total": primary.get("_cat_total", 0),
        "_paper_priority": primary.get("_paper_priority", 0),
        "_is_merged": len(merged) > 1 or ev.get("is_merged_event", False),
        "_merged_urls": ev.get("all_urls", [primary.get("url", "")]) if len(merged) > 1 else [],
        "_merged_sources": ev.get("all_titles", [])[:3] if len(merged) > 1 else [],
        "is_merged_event": True,
        "_from_event_merge": True,
    }
    if cn_full:
        result["_cn_summary_full"] = cn_full
    if cn_brief:
        result["_cn_summary_brief"] = cn_brief
    if cn_summary:
        result["_cn_summary"] = cn_summary
    return result


def _events_to_render_items(events: list[dict]) -> list[dict]:
    """Convert a list of events to render items."""
    return [_event_to_render_item(ev) for ev in events]


def _load_json_file(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def run_pipeline(lookback_hours: int = 24, mode: str = "brief",
                 date_str: str = None, debug: bool = False,
                 use_state: bool = True, state_days: int = 7,
                 use_llm_editor: bool = True,
                 llm_editor_model: str = "deepseek-v4-pro",
                 max_candidates: int = 25,
                 fallback_without_llm: bool = True,
                 llm_backend: str = "skill-managed-deepseek",
                 prepare_editor: bool = False,
                 use_editor_output: str = None,
                 skip_llm_editor: bool = False) -> str:
    """Run the complete daily brief pipeline."""
    today = date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    print(f"[run_daily_brief] Pipeline: lookback={lookback_hours}h, mode={mode}, date={today}",
          file=sys.stderr)

    # Step 1: Collect
    print("[run_daily_brief] Step 1/5: Collecting sources...", file=sys.stderr)
    collect_mod = _import_module("collect_sources")
    raw_items = collect_mod.collect_all(lookback_hours)

    # Try smol.ai if available
    try:
        smol_mod = _import_module("smol_collect")
        smol_items = smol_mod.fetch_smol(today)
        print(f"[run_daily_brief] smol.ai: {len(smol_items)} items", file=sys.stderr)
        raw_items.extend(smol_items)
    except Exception as e:
        if debug:
            print(f"[run_daily_brief] smol.ai skipped: {e}", file=sys.stderr)

    # Try SearXNG if configured
    searx_url = os.environ.get("SEARCHENGINE_URL", "")
    if searx_url:
        try:
            search_mod = _import_module("search_collect")
            search_items = search_mod.search_companies(lookback_hours)
            print(f"[run_daily_brief] SearXNG: {len(search_items)} items", file=sys.stderr)
            raw_items.extend(search_items)
        except Exception as e:
            if debug:
                print(f"[run_daily_brief] SearXNG skipped: {e}", file=sys.stderr)

    print(f"[run_daily_brief] Collected {len(raw_items)} raw items", file=sys.stderr)

    if not raw_items:
        return f"# AI 圈综合日报｜{today}\n\n今日未能采集到有效信息。请检查网络连接或稍后重试。\n"

    # Compute report time window in JST (used for filtering and rendering)
    from datetime import timedelta as _td
    JST = timezone(timedelta(hours=9))
    report_end_time = datetime.now(JST)
    report_start_time = report_end_time - _td(hours=lookback_hours)
    collected_at = datetime.now(timezone.utc)

    # Step 1.5: Normalize dates and add confidence fields to all items
    print("[run_daily_brief] Step 1.5/5: Normalizing dates and confidence...", file=sys.stderr)
    try:
        date_mod = _import_module("date_utils")
        for item in raw_items:
            date_mod.parse_date_from_item(item, collected_at=collected_at)
            # Clean concatenated titles like "AnnouncementsFeb 4, 2026Claude..."
            title = item.get("title", "")
            if title:
                clean_title, title_date = date_mod.clean_title(title)
                if clean_title and clean_title != title:
                    item["title"] = clean_title
                    item["_original_title"] = title
            # Initialize confidence fields
            item.setdefault("date_confidence", "medium")
            item.setdefault("content_confidence", "medium")
            item.setdefault("source_confidence", "medium")
            item.setdefault("event_confidence", "medium")
            item.setdefault("verification_status", "partially_verified")
            item.setdefault("collected_at", collected_at.isoformat())
            item.setdefault("evidence", {
                "primary_source_url": item.get("url", ""),
                "supporting_source_urls": [],
                "official_source_url": None,
                "media_source_urls": [],
                "community_source_urls": [],
            })
            item.setdefault("uncertainty_notes", [])
    except Exception as e:
        if debug:
            print(f"[run_daily_brief] Date normalization error (non-fatal): {e}", file=sys.stderr)

    # Step 1.6: Strict window filtering based on published_date
    # Items MUST satisfy: report_start_time <= published_date <= report_end_time
    recent_items, out_of_window_items = [], []
    try:
        date_mod = _import_module("date_utils")
        recent_items, out_of_window_items = date_mod.filter_old_items(
            raw_items, lookback_hours, now=report_end_time
        )
        if debug and out_of_window_items:
            print(f"[debug] Out-of-window items filtered: {len(out_of_window_items)}", file=sys.stderr)
            for item in out_of_window_items[:5]:
                pub = item.get("published_date", "")[:19]
                print(f"[debug]   [out-of-window:{pub}] {item.get('title','')[:80]}", file=sys.stderr)
    except Exception as e:
        recent_items = raw_items
        out_of_window_items = []

    print(f"[run_daily_brief] {len(recent_items)} items in window, "
          f"{len(out_of_window_items)} out-of-window filtered",
          file=sys.stderr)

    # Use only in-window items for the rest of the pipeline
    raw_items = recent_items

    # Step 2: Deduplicate
    print("[run_daily_brief] Step 2/5: Deduplicating...", file=sys.stderr)
    dedupe_mod = _import_module("dedupe")
    deduped = dedupe_mod.deduplicate(raw_items)
    print(f"[run_daily_brief] {len(deduped)} items after dedup", file=sys.stderr)

    # Step 2.5: Enrich title_only items with full article body extraction
    need_enrich = [i for i in deduped if i.get("body_quality") not in ("full",) and i.get("url")]
    # Record pre-enrichment body quality
    for item in deduped:
        item["_bq_before_enrich"] = item.get("body_quality", "none")
    if need_enrich:
        print(f"[run_daily_brief] Step 2.5/5: Enriching {len(need_enrich)} title_only items...", file=sys.stderr)
        try:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            enrich_mod = _import_module("article_extract")
            enriched_count = 0
            with ThreadPoolExecutor(max_workers=5) as ex:
                futures = {ex.submit(enrich_mod.enrich_item, item): item for item in need_enrich}
                for future in as_completed(futures):
                    result = future.result()
                    if result.get("body_quality") in ("full", "partial"):
                        enriched_count += 1
            print(f"[run_daily_brief] Enriched {enriched_count}/{len(need_enrich)} items with full body", file=sys.stderr)
        except Exception as e:
            print(f"[run_daily_brief] Enrichment error (non-fatal): {e}", file=sys.stderr)

    # Step 2.6: Re-filter stale items (enrichment may update published_date to older dates)
    enrichment_filter_count = 0
    try:
        date_mod = _import_module("date_utils")
        recent_after_enrich, stale_after_enrich = date_mod.filter_old_items(
            deduped, lookback_hours, now=report_end_time
        )
        enrichment_filter_count = len(deduped) - len(recent_after_enrich)
        if enrichment_filter_count > 0:
            if debug:
                for item in stale_after_enrich[:5]:
                    pub = item.get("published_date", "")[:10]
                    src = item.get("date_source", "")
                    print(f"[debug]   [post-enrich-stale:{pub} src={src}] {item.get('title','')[:80]}",
                          file=sys.stderr)
            deduped = recent_after_enrich
            print(f"[run_daily_brief] {enrichment_filter_count} items re-filtered after enrichment "
                  f"(enrichment changed published_date to outside window)", file=sys.stderr)
    except Exception as e:
        if debug:
            print(f"[run_daily_brief] Post-enrichment re-filter error (non-fatal): {e}", file=sys.stderr)

    # Step 3: Rank
    print("[run_daily_brief] Step 3/5: Ranking items...", file=sys.stderr)
    rank_mod = _import_module("rank_items")
    ranked = rank_mod.rank_items(deduped, lookback_hours=lookback_hours,
                                  report_end=report_end_time)

    # Initialize stats that debug block and later steps both use
    cross_day_duplicate_count = 0
    repeated_events_sample = []
    updates_of_previous_events = []
    major_events_result = {"major_events": [], "company_coverage": {}, "missed_warnings": []}
    top_events = []
    all_events = []

    if debug:
        top = ranked.get("top_items", [])
        cat = ranked.get("category_items", [])
        comm = ranked.get("community_items", [])
        dropped = ranked.get("dropped", [])
        all_scored = ranked.get("all_scored", [])

        # Body quality stats
        bq_counts = {"full": 0, "partial": 0, "title_only": 0, "none": 0}
        for item in all_scored:
            bq = item.get("body_quality", "none")
            bq_counts[bq] = bq_counts.get(bq, 0) + 1

        top5_title_only = sum(1 for i in top if i.get("body_quality") == "title_only")
        top5_arxiv = sum(1 for i in top if i.get("is_arxiv_only"))

        # Community degraded check
        comm_sources = [i.get("source") for i in raw_items if i.get("source_type") == "community"]
        has_reddit = any("r/" in src for src in comm_sources)
        comm_degraded = not has_reddit and len(comm_sources) < 3

        # Drop reason breakdown
        from collections import Counter
        drop_reasons = Counter()
        hard_neg_count = 0
        media_drop_count = 0
        no_ai_count = 0
        for d in dropped:
            reason = d.get("reason", "unknown")
            drop_reasons[reason] += 1
            if "hard_negative" in reason:
                hard_neg_count += 1
            elif "media_" in reason:
                media_drop_count += 1
            elif reason == "no_ai_relevance":
                no_ai_count += 1

        # Per-category breakdown using _category_for_item
        render_mod = _import_module("render_report")
        category_counts = Counter()
        unclassified = []
        for item in cat:
            cat_name = render_mod._category_for_item(item)
            category_counts[cat_name] += 1
            if item.get("_unclassified"):
                unclassified.append(item.get("title", "")[:80])

        # Items where tag-based routing would disagree with _category_for_item
        moved_items = []
        for item in cat:
            tags = item.get("tags", [])
            if "open-source" in tags or "github" in tags:
                actual = render_mod._category_for_item(item)
                if actual not in ("open_source", "robotics"):
                    moved_items.append({
                        "title": item.get("title", "")[:80],
                        "tags": tags,
                        "actual_category": actual,
                    })

        print(f"\n[debug] ===== Quality Report =====", file=sys.stderr)
        print(f"[debug] Raw collected:     {len(raw_items)}", file=sys.stderr)
        print(f"[debug] After dedup:       {len(deduped)}", file=sys.stderr)
        print(f"[debug] Noise dropped:     {len(dropped)}", file=sys.stderr)
        print(f"[debug]   hard_negative:   {hard_neg_count}", file=sys.stderr)
        print(f"[debug]   media_non_ai:    {media_drop_count}", file=sys.stderr)
        print(f"[debug]   no_ai_relevance: {no_ai_count}", file=sys.stderr)
        print(f"[debug]   other:           {len(dropped) - hard_neg_count - media_drop_count - no_ai_count}", file=sys.stderr)
        print(f"[debug] Top 5 candidates:  {len([i for i in all_scored if i.get('_top5_eligible')])}", file=sys.stderr)
        print(f"[debug] Top 5 selected:    {len(top)}", file=sys.stderr)
        print(f"[debug] Top 5 arxiv count: {top5_arxiv} (goal: ≤1)", file=sys.stderr)
        print(f"[debug] Top 5 title_only:  {top5_title_only} (goal: 0)", file=sys.stderr)
        print(f"[debug] Top 5 titles:", file=sys.stderr)
        for i, item in enumerate(top, 1):
            bq = item.get("body_quality", "?")
            src = item.get("source", "")[:20]
            is_arx = "ARX" if item.get("is_arxiv_only") else "   "
            print(f"[debug]   {i}. {is_arx} [{src}] [{bq}] {item.get('title','')[:100]}", file=sys.stderr)
        print(f"[debug] Category items:    {len(cat)}", file=sys.stderr)
        print(f"[debug] Per-category:      {dict(sorted(category_counts.items(), key=lambda x: -x[1]))}", file=sys.stderr)
        if unclassified:
            print(f"[debug] Unclassified ({len(unclassified)}):", file=sys.stderr)
            for u in unclassified[:5]:
                print(f"[debug]   [?] {u}", file=sys.stderr)
        if moved_items:
            print(f"[debug] Moved from open_source ({len(moved_items)}):", file=sys.stderr)
            for m in moved_items[:5]:
                print(f"[debug]   [{m['actual_category']}] {m['title']}", file=sys.stderr)
        print(f"[debug] Community items:   {len(comm)}", file=sys.stderr)
        print(f"[debug] Community degraded: {comm_degraded}", file=sys.stderr)
        print(f"[debug] Body quality (after enrichment): full={bq_counts.get('full',0)} partial={bq_counts.get('partial',0)} title_only={bq_counts.get('title_only',0)} none={bq_counts.get('none',0)}", file=sys.stderr)

        # Body quality before/after enrichment comparison
        bq_before = {"full": 0, "partial": 0, "title_only": 0, "none": 0}
        for item in deduped:
            bq = item.get("_bq_before_enrich", item.get("body_quality", "none"))
            bq_before[bq] = bq_before.get(bq, 0) + 1
        print(f"[debug] Body quality (before enrich): full={bq_before.get('full',0)} partial={bq_before.get('partial',0)} title_only={bq_before.get('title_only',0)} none={bq_before.get('none',0)}", file=sys.stderr)

        # Extraction method distribution
        extract_methods = {}
        for item in all_scored:
            method = item.get("extraction_method", item.get("body_extraction_method", "none"))
            extract_methods[method] = extract_methods.get(method, 0) + 1
        print(f"[debug] Extraction methods: {dict(extract_methods)}", file=sys.stderr)

        # Article extract success rate
        enriched_attempted = len(need_enrich)
        enriched_succeeded = sum(1 for i in all_scored if i.get("extraction_method") and i.get("extraction_method") != "failed" and i.get("extraction_method") != "none")
        print(f"[debug] Article extract success: {enriched_succeeded}/{enriched_attempted} (attempted)" if enriched_attempted else "[debug] Article extract: N/A", file=sys.stderr)

        # Community body_quality distribution
        comm_items = [i for i in all_scored if i.get("is_community_signal")]
        comm_bq = {"full": 0, "partial": 0, "title_only": 0, "none": 0}
        for item in comm_items:
            bq = item.get("body_quality", "none")
            comm_bq[bq] = comm_bq.get(bq, 0) + 1
        print(f"[debug] Community body_quality: full={comm_bq['full']} partial={comm_bq['partial']} title_only={comm_bq['title_only']} none={comm_bq['none']} (of {len(comm_items)} items)", file=sys.stderr)

        # FreshRSS/Miniflux unmatched feed count
        try:
            rss_mod = _import_module("rss_fetch")
            unmatched = rss_mod.get_unmatched_feeds()
            unmatched_count = len(unmatched.get("freshrss", [])) + len(unmatched.get("miniflux", []))
            if unmatched_count:
                print(f"[debug] FreshRSS/Miniflux unmatched feeds: {unmatched_count}", file=sys.stderr)
                for name in unmatched.get("freshrss", [])[:3]:
                    print(f"[debug]   unmatched FreshRSS: {name}", file=sys.stderr)
                for name in unmatched.get("miniflux", [])[:3]:
                    print(f"[debug]   unmatched Miniflux: {name}", file=sys.stderr)
        except Exception:
            pass

        # GitHub API mode
        try:
            gh_mod = _import_module("github_collect")
            gh_authed = gh_mod.is_authenticated()
            print(f"[debug] GitHub API mode: {'authenticated' if gh_authed else 'unauthenticated (limited)'}", file=sys.stderr)
        except Exception:
            pass

        # Cross-day dedup stats are printed after the state check (Step 3.25)

        # Top 5 body_quality distribution
        top5_bq = {"full": 0, "partial": 0, "title_only": 0, "none": 0}
        for item in top:
            bq = item.get("body_quality", "none")
            top5_bq[bq] = top5_bq.get(bq, 0) + 1
        print(f"[debug] Top 5 body_quality: {dict(top5_bq)}", file=sys.stderr)

        # Top 5 state duplicate count
        if use_state:
            top5_repeats = sum(1 for item in top if item.get("_is_cross_day_repeat"))
            print(f"[debug] Top 5 state duplicates: {top5_repeats}", file=sys.stderr)

        # Date quality stats
        try:
            date_mod = _import_module("date_utils")
            date_stats = date_mod.get_date_stats(all_scored)
            print(f"[debug] Date source distribution: {date_stats['date_source_distribution']}", file=sys.stderr)
            print(f"[debug] Date confidence: high={date_stats['date_confidence_distribution'].get('high',0)} "
                  f"medium={date_stats['date_confidence_distribution'].get('medium',0)} "
                  f"low={date_stats['date_confidence_distribution'].get('low',0)}", file=sys.stderr)
            print(f"[debug] Collected_at as date: {date_stats['collected_at_as_date_count']}", file=sys.stderr)
            print(f"[debug] Future date items: {date_stats['future_date_items_count']}", file=sys.stderr)
            print(f"[debug] Low confidence date: {date_stats['low_confidence_date_count']}", file=sys.stderr)
            # Report date mismatch
            mismatch = date_mod.get_report_date_mismatch(all_scored, today)
            print(f"[debug] Report date mismatch: {mismatch}", file=sys.stderr)
        except Exception:
            pass

        # Major event recall stats
        print(f"[debug] Major events detected: {len(major_events_result.get('major_events', []))}", file=sys.stderr)
        print(f"[debug] Missed major event warnings: {len(major_events_result.get('missed_warnings', []))}", file=sys.stderr)

        print(f"[debug] Drop reason breakdown:", file=sys.stderr)
        for reason, count in drop_reasons.most_common(10):
            print(f"[debug]   {reason}: {count}", file=sys.stderr)

        print(f"[debug] Noise samples:", file=sys.stderr)
        for d in dropped[:10]:
            print(f"[debug]   [{d['reason']}]: {d['title'][:80]}", file=sys.stderr)
        print(f"[debug] ===== End Report =====\n", file=sys.stderr)

    print(f"[run_daily_brief] Top: {len(ranked.get('top_items', []))}, "
          f"Category: {len(ranked.get('category_items', []))}, "
          f"Community: {len(ranked.get('community_items', []))}",
          file=sys.stderr)

    # Step 3.15: Major event active recall
    print("[run_daily_brief] Step 3.15/5: Active major event recall...", file=sys.stderr)
    try:
        major_mod = _import_module("major_event_collect")
        all_for_check = (ranked.get("top_items", []) + ranked.get("category_items", [])
                         + ranked.get("community_items", []) + ranked.get("dropped", []))
        major_events_result = major_mod.detect_major_events(all_for_check, debug=debug)
        if debug:
            print(f"[debug] Major events detected: {len(major_events_result.get('major_events', []))}",
                  file=sys.stderr)
            for w in major_events_result.get("missed_warnings", []):
                print(f"[debug]   ⚠ coverage gap: {w['company']} ({w['severity']})", file=sys.stderr)
    except Exception as e:
        if debug:
            print(f"[run_daily_brief] Major event check error (non-fatal): {e}", file=sys.stderr)

    # Step 3.25: Cross-day dedup check
    if use_state:
        print("[run_daily_brief] Step 3.25/5: Checking cross-day state...", file=sys.stderr)
        try:
            state_mod = _import_module("state_store")
            store = state_mod.StateStore(state_days=state_days)
            store.load()

            all_ranked = (ranked.get("top_items", []) + ranked.get("category_items", [])
                          + ranked.get("community_items", []) + ranked.get("dropped", []))
            state_results = store.check_items(all_ranked)

            cross_day_duplicate_count = state_results["repeats_count"] + state_results["updates_count"]
            for r in state_results["repeats"][:5]:
                repeated_events_sample.append({
                    "title": r["item"].get("title", "")[:80],
                    "matched": r["matched"].get("title", "")[:80],
                })
            for u in state_results["updates"][:5]:
                updates_of_previous_events.append({
                    "title": u["item"].get("title", "")[:80],
                    "matched": u["matched"].get("title", "")[:80],
                })

            if debug:
                print(f"[debug] Cross-day state: {state_results['events_in_store']} events stored, "
                      f"{state_results['repeats_count']} repeats, {state_results['updates_count']} updates",
                      file=sys.stderr)

            # Downgrade repeat items: if in Top 5 and is a repeat, move to category
            top_items = ranked.get("top_items", [])
            downgraded = []
            kept_top = []
            for item in top_items:
                result = store.check_item(item)
                if result["is_repeat"] and not result["is_update"]:
                    # Pure repeat — move to category items instead
                    ranked.setdefault("category_items", []).append(item)
                    downgraded.append(item.get("title", "")[:60])
                else:
                    kept_top.append(item)
            if downgraded:
                ranked["top_items"] = kept_top
                print(f"[run_daily_brief] Cross-day dedup: downgraded {len(downgraded)} Top 5 repeats to category",
                      file=sys.stderr)
                if debug:
                    for d in downgraded:
                        print(f"[debug]   downgraded: {d}", file=sys.stderr)

        except Exception as e:
            print(f"[run_daily_brief] State check error (non-fatal): {e}", file=sys.stderr)

    # Step 3.35: Event-level merge — GLOBAL: all sections use merged events
    print("[run_daily_brief] Step 3.35/5: Merging items into events (global)...", file=sys.stderr)
    global_duplicate_event_count = 0
    raw_items_suppressed_by_event_merge_count = 0
    try:
        event_mod = _import_module("event_merge")
        all_items_for_merge = (ranked.get("top_items", []) + ranked.get("category_items", [])
                               + ranked.get("community_items", []))
        all_events = event_mod.merge_items_to_events(all_items_for_merge, debug=debug)
        top_events = event_mod.select_top_events(all_events, max_events=5)

        if debug:
            print(f"[debug] Events: {len(all_events)} total, {len(top_events)} selected for Top 5",
                  file=sys.stderr)

        # Build Top 5 event ID set for dedup
        top_event_ids = {ev.get("event_id", "") for ev in top_events}

        # Convert Top 5 events to render items
        event_top_items = _events_to_render_items(top_events)

        # Convert ALL non-Top-5 events to category/community items
        event_category_items = []
        event_community_items = []
        duplicate_event_examples = []

        for ev in all_events:
            if ev.get("event_id", "") in top_event_ids:
                # Already in Top 5 — don't repeat in body
                global_duplicate_event_count += 1
                if len(duplicate_event_examples) < 5:
                    duplicate_event_examples.append(ev.get("event_title", "")[:80])
                continue

            item = _event_to_render_item(ev)
            # Route to community or category
            if ev.get("source_type") == "community" or item.get("is_community_signal"):
                event_community_items.append(item)
            else:
                event_category_items.append(item)

        # Count raw items that got merged (suppressed)
        total_event_items = len(top_events) + len(event_category_items) + len(event_community_items)
        raw_items_suppressed_by_event_merge_count = len(all_items_for_merge) - total_event_items

        # Replace ranked dict with event-based items
        ranked["top_items"] = event_top_items
        ranked["category_items"] = event_category_items
        ranked["community_items"] = event_community_items
        if debug:
            print(f"[debug] Event merge: {len(event_top_items)} Top 5 + "
                  f"{len(event_category_items)} category + {len(event_community_items)} community "
                  f"(suppressed {raw_items_suppressed_by_event_merge_count} raw items)",
                  file=sys.stderr)

        if debug and top_events:
            print(f"[debug] Top events:", file=sys.stderr)
            for i, ev in enumerate(top_events, 1):
                print(f"[debug]   {i}. [{ev.get('event_confidence','?')}] {ev.get('event_title','')[:100]} "
                      f"({ev.get('source_count',1)} sources, {ev.get('verification_status','?')})",
                      file=sys.stderr)
        if debug and duplicate_event_examples:
            print(f"[debug] Duplicate events (in Top 5, suppressed from body): "
                  f"{len(duplicate_event_examples)}", file=sys.stderr)
            for d in duplicate_event_examples[:3]:
                print(f"[debug]   suppressed: {d}", file=sys.stderr)
    except Exception as e:
        if debug:
            print(f"[run_daily_brief] Event merge error (non-fatal): {e}", file=sys.stderr)
            import traceback
            traceback.print_exc(file=sys.stderr)

    # Step 3.5: Build candidate pack + LLM editor
    all_items = (ranked.get("top_items", []) + ranked.get("category_items", [])
                 + ranked.get("community_items", []))
    llm_editor_results = {
        "meta": {
            "llm_enabled": bool(use_llm_editor and not skip_llm_editor and llm_backend != "none"),
            "llm_provider": llm_backend,
            "llm_backend": llm_backend,
            "llm_model": llm_editor_model if llm_backend in ("direct-deepseek", "skill-managed-deepseek") else "openclaw-default-strong-model",
            "llm_call_success": False,
            "llm_error": "editor not run",
            "llm_input_candidates": 0,
            "llm_output_events": 0,
            "llm_token_usage": {
                "usage_available": False,
                "reason": "editor not run",
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
            },
            "editor_prompt_generated": False,
            "editor_output_used": False,
        }
    }
    candidate_pack = None
    if all_events:
        print(f"[run_daily_brief] Step 3.5/5: Building candidate pack...", file=sys.stderr)
        try:
            pack_mod = _import_module("candidate_pack")
            candidate_pack = pack_mod.build_candidate_pack(all_events, date_prefix=report_end_time.strftime("%Y-%m-%d"), max_candidates=max_candidates)
            if use_editor_output:
                editor_mod = _import_module("openclaw_editor")
                llm_editor_results = editor_mod.load_editor_output(use_editor_output, backend=llm_backend)
                llm_editor_results["_path"] = use_editor_output
            elif prepare_editor or (llm_backend == "openclaw" and not skip_llm_editor):
                editor_mod = _import_module("openclaw_editor")
                llm_editor_results = editor_mod.prepare_editor_prompt(
                    candidate_pack,
                    date_prefix=report_end_time.strftime("%Y-%m-%d"),
                )
                if debug:
                    print(f"[debug] editor_prompt_generated={llm_editor_results.get('_prompt_path','')}", file=sys.stderr)
            elif llm_backend in ("direct-deepseek", "skill-managed-deepseek") and not skip_llm_editor:
                print(f"[run_daily_brief] Step 3.6/5: Running direct DeepSeek editor on {candidate_pack.get('candidate_count', 0)} candidates...", file=sys.stderr)
                editor_mod = _import_module("deepseek_editor")
                llm_editor_results = editor_mod.run_editor(
                    candidate_pack,
                    date_prefix=report_end_time.strftime("%Y-%m-%d"),
                    model=llm_editor_model,
                    enabled=True,
                    debug=debug,
                )
            elif llm_backend == "none" or skip_llm_editor:
                llm_editor_results["meta"]["llm_error"] = "llm editor skipped"
                llm_editor_results["meta"]["llm_token_usage"]["reason"] = "llm backend disabled"
        except Exception as e:
            llm_editor_results["meta"]["llm_error"] = str(e)
            if debug:
                print(f"[run_daily_brief] LLM editor setup error: {e}", file=sys.stderr)

    llm_meta = llm_editor_results.get("meta", {})
    llm_editor_results["report_meta"] = {
        "llm_editor_used": bool(llm_meta.get("llm_enabled")),
        "llm_backend": llm_backend,
        "openclaw_editor_used": llm_backend == "openclaw",
        "direct_deepseek_used": llm_backend in ("direct-deepseek", "skill-managed-deepseek"),
        "editor_output_used": bool(llm_meta.get("editor_output_used")),
        "editor_prompt_generated": bool(llm_meta.get("editor_prompt_generated") or llm_editor_results.get("_prompt_path")),
        "fallback_report": False,
        "llm_call_success": bool(llm_meta.get("llm_call_success")),
        "llm_model": llm_meta.get("llm_model", ""),
        "llm_error": llm_meta.get("llm_error", ""),
    }
    ranked["_editor_output"] = llm_editor_results
    ranked["_fallback_due_to_llm"] = bool(
        (llm_backend in {"direct-deepseek", "skill-managed-deepseek", "none"} or (llm_backend == "openclaw" and not use_editor_output))
        and not llm_meta.get("llm_call_success")
        and fallback_without_llm
    )
    ranked["_report_meta"] = {
        "llm_editor_used": bool(llm_meta.get("llm_enabled")),
        "llm_backend": llm_backend,
        "openclaw_editor_used": llm_backend == "openclaw",
        "direct_deepseek_used": llm_backend in ("direct-deepseek", "skill-managed-deepseek"),
        "editor_output_used": bool(llm_meta.get("editor_output_used")),
        "editor_prompt_generated": bool(llm_meta.get("editor_prompt_generated") or llm_editor_results.get("_prompt_path")),
        "fallback_report": bool(ranked["_fallback_due_to_llm"]),
        "llm_call_success": bool(llm_meta.get("llm_call_success")),
        "llm_model": llm_meta.get("llm_model", ""),
        "llm_error": llm_meta.get("llm_error", ""),
    }
    ranked.setdefault("debug", {}).update({
        "llm_editor_enabled": bool(llm_meta.get("llm_enabled")),
        "llm_backend": llm_backend,
        "llm_model": llm_meta.get("llm_model", llm_editor_model),
        "llm_call_success": bool(llm_meta.get("llm_call_success")),
        "llm_error": llm_meta.get("llm_error", ""),
        "llm_input_candidates": llm_meta.get("llm_input_candidates", 0),
        "llm_selected_top_events": len(llm_editor_results.get("top_events", []) or []),
        "llm_low_priority_count": len(llm_editor_results.get("low_priority_signals", []) or []),
        "llm_token_usage": llm_meta.get("llm_token_usage", {}),
        "editor_prompt_generated": ranked["_report_meta"]["editor_prompt_generated"],
        "editor_output_used": ranked["_report_meta"]["editor_output_used"],
    })
    if debug:
        print(f"[debug] llm_editor_enabled={use_llm_editor}", file=sys.stderr)
        print(f"[debug] llm_model={llm_meta.get('llm_model', llm_editor_model)}", file=sys.stderr)
        print(f"[debug] llm_call_success={llm_meta.get('llm_call_success', False)}", file=sys.stderr)
        print(f"[debug] llm_error={llm_meta.get('llm_error', '')}", file=sys.stderr)
        print(f"[debug] llm_input_candidates={llm_meta.get('llm_input_candidates', 0)}", file=sys.stderr)
        print(f"[debug] llm_selected_top_events={len(llm_editor_results.get('top_events', []) or [])}", file=sys.stderr)
        print(f"[debug] llm_low_priority_count={len(llm_editor_results.get('low_priority_signals', []) or [])}", file=sys.stderr)
        print(f"[debug] llm_token_usage={llm_meta.get('llm_token_usage', {})}", file=sys.stderr)

    # ── LLM ranking vs fallback ──────────────────────────────────────
    USE_LLM_RANKING = os.environ.get("USE_LLM_RANKING", "1") == "1"

    if USE_LLM_RANKING:
        llm_top_events_raw = llm_editor_results.get("top_events") or []
        llm_sections_raw = llm_editor_results.get("sections") or {}

        if llm_meta.get("llm_call_success") and llm_top_events_raw:
            event_id_to_event = {}
            for ev in all_events:
                ev_id = ev.get("event_id", "")
                if ev_id:
                    event_id_to_event[ev_id] = ev

            top_event_ids_llm = set()
            top_items_llm = []
            for ev_data in llm_top_events_raw:
                ev_id = ev_data.get("event_id", "")
                if ev_id and ev_id in event_id_to_event:
                    item = _event_to_render_item(event_id_to_event[ev_id])
                    if ev_data.get("why_important"):
                        item["why_important"] = ev_data["why_important"]
                    if ev_data.get("why_important_cn"):
                        item["why_important_cn"] = ev_data["why_important_cn"]
                    if ev_data.get("summary_cn"):
                        item["_cn_summary"] = ev_data["summary_cn"]
                        item["_cn_summary_brief"] = ev_data["summary_cn"]
                        item["_cn_summary_full"] = ev_data["summary_cn"]
                    top_items_llm.append(item)
                    top_event_ids_llm.add(ev_id)
                else:
                    item = {
                        "title": (ev_data.get("title_cn") or ev_data.get("title") or ev_data.get("original_title", "")),
                        "url": ev_data.get("url", ""),
                        "description": (ev_data.get("brief_summary") or ev_data.get("summary_hint", "")),
                        "summary": (ev_data.get("brief_summary") or ev_data.get("summary_hint", "")),
                        "published": ev_data.get("published_date", ""),
                        "published_date": ev_data.get("published_date", ""),
                        "source": ev_data.get("source_name", ""),
                        "source_type": ev_data.get("source_type", "web"),
                        "source_level": ev_data.get("source_level", "B"),
                        "body_quality": ev_data.get("body_quality", "partial"),
                        "company": ev_data.get("company", ""),
                        "event_type": ev_data.get("event_type_hint", "other"),
                        "major_event": ev_data.get("major_event", False),
                        "event_confidence": ev_data.get("confidence", ev_data.get("event_confidence", "medium")),
                        "verification_status": ev_data.get("verification_status", "partially_verified"),
                        "tags": ev_data.get("tags", []),
                        "_from_event_merge": True,
                        "_from_llm_ranking": True,
                    }
                    if ev_data.get("why_important"):
                        item["why_important"] = ev_data["why_important"]
                    if ev_data.get("why_important_cn"):
                        item["why_important_cn"] = ev_data["why_important_cn"]
                    if ev_data.get("summary_cn"):
                        item["_cn_summary"] = ev_data["summary_cn"]
                        item["_cn_summary_brief"] = ev_data["summary_cn"]
                        item["_cn_summary_full"] = ev_data["summary_cn"]
                    top_items_llm.append(item)
                    if ev_id:
                        top_event_ids_llm.add(ev_id)

            _CHINESE_SECTIONS = {"大模型", "智能体", "研究", "产业", "政策", "开源", "机器人", "社区"}
            category_items_llm = []
            community_items_llm = []
            for section_name, section_events in llm_sections_raw.items():
                for ev_data in (section_events or []):
                    if not isinstance(ev_data, dict):
                        continue
                    llm_section = ev_data.get("_llm_section", section_name)
                    ev_id = ev_data.get("event_id", "")
                    in_top5 = ev_id in top_event_ids_llm
                    if ev_id and ev_id in event_id_to_event:
                        item = _event_to_render_item(event_id_to_event[ev_id])
                    else:
                        item = {
                            "title": (ev_data.get("title_cn") or ev_data.get("title") or ev_data.get("original_title", "")),
                            "url": ev_data.get("url", ""),
                            "description": (ev_data.get("brief_summary") or ev_data.get("summary_hint", "")),
                            "summary": (ev_data.get("brief_summary") or ev_data.get("summary_hint", "")),
                            "published": ev_data.get("published_date", ""),
                            "published_date": ev_data.get("published_date", ""),
                            "source": ev_data.get("source_name", ""),
                            "source_type": ev_data.get("source_type", "web"),
                            "source_level": ev_data.get("source_level", "B"),
                            "body_quality": ev_data.get("body_quality", "partial"),
                            "company": ev_data.get("company", ""),
                            "event_type": ev_data.get("event_type_hint", "other"),
                            "tags": ev_data.get("tags", []),
                            "_from_event_merge": True,
                            "_from_llm_ranking": True,
                        }
                    if llm_section in _CHINESE_SECTIONS:
                        item["_llm_section"] = llm_section
                    elif section_name in _CHINESE_SECTIONS:
                        item["_llm_section"] = section_name
                    if in_top5:
                        item["_in_top5"] = True
                    if llm_section == "社区" or section_name == "community_signal" or ev_data.get("is_community_signal"):
                        community_items_llm.append(item)
                    else:
                        category_items_llm.append(item)

            ranked["top_items"] = top_items_llm
            ranked["category_items"] = category_items_llm
            ranked["community_items"] = community_items_llm
            ranked["_report_meta"]["fallback_report"] = False
            ranked["_report_meta"]["llm_ranking_used"] = True
            ranked["_fallback_due_to_llm"] = False
            ranked.setdefault("debug", {})["llm_ranking_used"] = True
            ranked["debug"]["llm_top_events_count"] = len(top_items_llm)
            ranked["debug"]["llm_category_events_count"] = len(category_items_llm)
            ranked["debug"]["llm_community_events_count"] = len(community_items_llm)
            print(f"[run_daily_brief] LLM ranking: {len(top_items_llm)} top events, "
                  f"{len(category_items_llm)} section events, {len(community_items_llm)} community events",
                  file=sys.stderr)
            if debug:
                print(f"[debug] LLM ranking top events:", file=sys.stderr)
                for i, item in enumerate(top_items_llm, 1):
                    print(f"[debug]   {i}. {item.get('title', '')[:100]}", file=sys.stderr)
                for sec_name, sec_items in llm_sections_raw.items():
                    print(f"[debug] LLM section '{sec_name}': {len(sec_items or [])} items", file=sys.stderr)
        else:
            USE_LLM_RANKING = False
            ranked["_fallback_due_to_llm"] = True
            ranked["_report_meta"]["fallback_report"] = True
            ranked["_report_meta"]["llm_ranking_used"] = False
            ranked.setdefault("debug", {})["llm_ranking_used"] = False
            reason = "LLM call did not succeed" if not llm_meta.get("llm_call_success") else "no top_events in LLM result"
            print(f"[run_daily_brief] LLM ranking: {reason}, falling back to rule-based", file=sys.stderr)
    else:
        ranked["_report_meta"]["llm_ranking_used"] = False
        ranked.setdefault("debug", {})["llm_ranking_used"] = False
        print("[run_daily_brief] LLM ranking disabled (USE_LLM_RANKING=0), using rule-based ranking", file=sys.stderr)

    if all_items and not skip_llm_editor:
        print(f"[run_daily_brief] Step 3.7/5: Generating Chinese summaries for {len(all_items)} items...", file=sys.stderr)
        try:
            os.environ["REPORT_DATE"] = report_end_time.strftime("%Y-%m-%d")
            translate_mod = _import_module("translate_summary")
            translate_mod.generate_chinese_summaries(all_items, model=llm_editor_model, max_items_per_batch=15)
        except Exception as e:
            print(f"[run_daily_brief] Translation error (non-fatal): {e}", file=sys.stderr)

    # Ensure Chinese summaries are on the final render items (which may differ
    # from all_items after LLM ranking + event merge). If any render item lacks
    # _cn_summary, propagate it from the matching all_items entry.
    render_items = ranked.get("top_items", []) + ranked.get("category_items", []) + ranked.get("community_items", [])
    if render_items:
        all_items_by_url = {}
        for item in all_items:
            url = item.get("url", "")
            if url:
                all_items_by_url[url] = item
        for ri in render_items:
            if ri.get("_cn_summary_full") or ri.get("_cn_summary_brief") or ri.get("_cn_summary"):
                continue
            url = ri.get("url", "")
            source = all_items_by_url.get(url)
            if source:
                for field in ("_cn_summary", "_cn_summary_brief", "_cn_summary_full"):
                    if source.get(field) and not ri.get(field):
                        ri[field] = source[field]

    if prepare_editor:
        prompt_path = llm_editor_results.get("_prompt_path", "")
        pack_path = (candidate_pack or {}).get("_path", "")
        expected_editor_output_path = str((Path(__file__).resolve().parents[1] / "reports" / "intermediate" / f"{report_end_time.strftime('%Y-%m-%d')}-editor-output.json"))
        return (
            f"已生成 candidate pack 与 OpenClaw editor prompt。\n\n"
            f"CANDIDATE_PACK_PATH={pack_path}\n"
            f"EDITOR_PROMPT_PATH={prompt_path}\n"
            f"EXPECTED_EDITOR_OUTPUT_PATH={expected_editor_output_path}\n"
            "NEXT_STEP_FOR_AGENT=Read EDITOR_PROMPT_PATH and write valid JSON to EXPECTED_EDITOR_OUTPUT_PATH\n"
        )

    # Step 4: Render
    print(f"[run_daily_brief] Step 4/5: Rendering report ({mode})...", file=sys.stderr)

    # Build time context (report_start/end computed earlier)
    time_ctx = {
        "report_start_time": report_start_time.isoformat(),
        "report_end_time": report_end_time.isoformat(),
        "generated_at": report_end_time.isoformat(),
        "timezone": "Asia/Tokyo",
        "lookback_hours": lookback_hours,
        "report_mode": "lookback" if lookback_hours > 24 else "daily",
    }

    render_mod = _import_module("render_report")
    report = render_mod.render_report(ranked, mode=mode, date_str=today,
                                       lookback_hours=lookback_hours,
                                       time_ctx=time_ctx, debug=debug)

    # Step 5: Save
    print("[run_daily_brief] Step 5/5: Saving reports...", file=sys.stderr)
    date_prefix = report_end_time.strftime("%Y-%m-%d")

    # File naming: lookback mode uses hour-based names, date mode uses daily names
    if lookback_hours == 24:
        suffix = "last-24h"
    elif lookback_hours == 72:
        suffix = "last-72h"
    elif lookback_hours == 168:
        suffix = "last-7d"
    else:
        suffix = f"last-{lookback_hours}h"

    if lookback_hours >= 24:
        brief_name = f"{date_prefix}-ai-brief-{suffix}-brief.md"
        full_name = f"{date_prefix}-ai-brief-{suffix}-full.md"
    else:
        brief_name = f"{date_prefix}-ai-daily-brief-brief.md"
        full_name = f"{date_prefix}-ai-daily-brief-full.md"

    brief_path = os.path.join(REPORTS_DIR, brief_name)
    full_path = os.path.join(REPORTS_DIR, full_name)

    # Always generate and save the full version
    full_report = render_mod.render_report(ranked, mode="full", date_str=today,
                                            lookback_hours=lookback_hours,
                                            time_ctx=time_ctx, debug=debug)
    with open(full_path, "w") as f:
        f.write(full_report)
    print(f"[run_daily_brief] Full: {full_path}", file=sys.stderr)

    # Always generate and save the brief version (regardless of CLI mode flag)
    brief_report = render_mod.render_report(ranked, mode="brief", date_str=today,
                                             lookback_hours=lookback_hours,
                                             time_ctx=time_ctx, debug=debug)
    with open(brief_path, "w") as f:
        f.write(brief_report)
    print(f"[run_daily_brief] Brief: {brief_path}", file=sys.stderr)

    # Save debug data
    data_path = os.path.join(REPORTS_DIR, f"{date_prefix}-raw-data.json")
    with open(data_path, "w") as f:
        json.dump(
            {"raw_count": len(raw_items), "deduped_count": len(deduped), "ranked": ranked},
            f, ensure_ascii=False, indent=2,
        )

    # Step 6: Save cross-day state
    if use_state:
        try:
            state_mod = _import_module("state_store")
            store = state_mod.StateStore(state_days=state_days)
            store.load()
            all_kept = (ranked.get("top_items", []) + ranked.get("category_items", [])
                        + ranked.get("community_items", []))
            store.save(all_kept, all_kept)
            if debug:
                print(f"[debug] State saved: {len(store.events)} events retained", file=sys.stderr)
        except Exception as e:
            if debug:
                print(f"[debug] State save error (non-fatal): {e}", file=sys.stderr)

    # Step 6: Intermediate audit + final rendered audit gate
    report_ready_for_auto_push = True
    audit_results = {}
    rendered_audit_results = {}
    try:
        audit_mod = _import_module("audit_report")
        audit_results = audit_mod.audit_report(
            top_events=top_events,
            all_events=all_events,
            all_items=(ranked.get("top_items", []) + ranked.get("category_items", [])
                       + ranked.get("community_items", [])),
            report_text=report,
            coverage=major_events_result.get("company_coverage", {}),
            warnings=major_events_result.get("missed_warnings", []),
            lookback_hours=lookback_hours,
            debug=debug,
        )
        audit_mod.save_audit(audit_results, today)
    except Exception as e:
        if debug:
            print(f"[run_daily_brief] Audit error (non-fatal): {e}", file=sys.stderr)

    try:
        rendered_audit_mod = _import_module("audit_rendered_report")
        audit_target_path = brief_path if mode == "brief" else full_path
        with open(audit_target_path) as f:
            rendered_md = f.read()
        rendered_audit_results = rendered_audit_mod.audit_markdown(rendered_md, debug=debug)
        rendered_audit_mod.save_rendered_audit(rendered_audit_results, audit_target_path)
        report_ready_for_auto_push = rendered_audit_results.get("report_ready_for_auto_push", False)
    except Exception as e:
        report_ready_for_auto_push = False
        if debug:
            print(f"[run_daily_brief] Rendered audit error: {e}", file=sys.stderr)

    if use_llm_editor and not llm_meta.get("llm_call_success"):
        report_ready_for_auto_push = False

    # Generate coverage report
    try:
        os.makedirs(os.path.join(REPORTS_DIR, "coverage"), exist_ok=True)
        coverage_path = os.path.join(REPORTS_DIR, "coverage", f"{today}-coverage.json")
        with open(coverage_path, "w") as f:
            json.dump(major_events_result.get("company_coverage", {}), f, ensure_ascii=False, indent=2)
    except Exception:
        pass

    # Append auto-push notice to report if needed
    if not report_ready_for_auto_push:
        notice = (
            "\n\n---\n"
            "⚠️ **本期报告建议人工审阅后再推送。**\n"
        )
        violations = rendered_audit_results.get("violations") or audit_results.get("violations", [])
        if violations:
            notice += "\n审计发现问题：\n"
            for v in violations[:5]:
                notice += f"- {v}\n"
        report += notice

    print(f"[run_daily_brief] Pipeline complete"
          f" | auto_push={'ready' if report_ready_for_auto_push else 'needs_review'}",
          file=sys.stderr)
    return report


def _cmd_search(args):
    """Search for company news using SearXNG."""
    searx_url = os.environ.get("SEARCHENGINE_URL", "")
    if not searx_url:
        print("Error: SEARCHENGINE_URL not set. Please set it to your SearXNG instance.")
        sys.exit(1)

    try:
        search_mod = _import_module("search_collect")
        results = search_mod.search_company(args.company, args.days)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"Search failed: {e}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="AI Daily Brief — 中文AI圈综合日报",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 run_daily_brief.py                                    # Today, brief
  python3 run_daily_brief.py --full --lookback-hours 168        # Full, 7-day lookback
  python3 run_daily_brief.py --date yesterday                   # Yesterday
  python3 run_daily_brief.py --date 2026-04-24 --full           # Specific date
  python3 run_daily_brief.py --debug --full                     # With debug output
  python3 run_daily_brief.py search --company Anthropic --days 7
        """,
    )
    subparsers = parser.add_subparsers(dest="command", help="Subcommands")

    # generate (default)
    gen = subparsers.add_parser("generate", help="Generate daily brief (default)")
    gen.add_argument("--lookback-hours", type=int, default=24)
    gen.add_argument("--date", type=str, default="today")
    gen.add_argument("--full", action="store_true", help="Full version")
    gen.add_argument("--debug", action="store_true", help="Debug output")
    gen.add_argument("--output", "-o", type=str)
    gen.add_argument("--no-state", action="store_true", help="Disable cross-day dedup state")
    gen.add_argument("--state-days", type=int, default=7, help="Days to retain cross-day state (default: 7)")
    gen.add_argument("--use-llm-editor", type=_parse_bool_arg, default=True)
    gen.add_argument("--llm-editor-model", type=str, default="deepseek-v4-pro")
    gen.add_argument("--max-candidates", type=int, default=25)
    gen.add_argument("--fallback-without-llm", type=_parse_bool_arg, default=True)
    gen.add_argument("--llm-backend", choices=["skill-managed-deepseek", "openclaw", "direct-deepseek", "none"], default="skill-managed-deepseek")
    gen.add_argument("--prepare-editor", action="store_true")
    gen.add_argument("--use-editor-output", type=str)
    gen.add_argument("--skip-llm-editor", action="store_true")

    # search subcommand
    search = subparsers.add_parser("search", help="Search company news via SearXNG")
    search.add_argument("--company", type=str, required=True)
    search.add_argument("--days", type=int, default=7)

    # Also support top-level args for backwards compat
    parser.add_argument("--lookback-hours", type=int, default=24)
    parser.add_argument("--date", type=str, default="today")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--output", "-o", type=str)
    parser.add_argument("--no-state", action="store_true")
    parser.add_argument("--state-days", type=int, default=7)
    parser.add_argument("--use-llm-editor", type=_parse_bool_arg, default=True)
    parser.add_argument("--llm-editor-model", type=str, default="deepseek-v4-pro")
    parser.add_argument("--max-candidates", type=int, default=25)
    parser.add_argument("--fallback-without-llm", type=_parse_bool_arg, default=True)
    parser.add_argument("--llm-backend", choices=["skill-managed-deepseek", "openclaw", "direct-deepseek", "none"], default="skill-managed-deepseek")
    parser.add_argument("--prepare-editor", action="store_true")
    parser.add_argument("--use-editor-output", type=str)
    parser.add_argument("--skip-llm-editor", action="store_true")

    args = parser.parse_args()

    if args.command == "search":
        _cmd_search(args)
        return

    # Normal pipeline
    mode = "full" if args.full else "brief"
    date_str = _parse_date(args.date)
    debug = args.debug

    try:
        report = run_pipeline(
            lookback_hours=args.lookback_hours,
            mode=mode,
            date_str=date_str,
            debug=debug,
            use_state=not args.no_state,
            state_days=args.state_days,
            use_llm_editor=args.use_llm_editor,
            llm_editor_model=args.llm_editor_model,
            max_candidates=args.max_candidates,
            fallback_without_llm=args.fallback_without_llm,
            llm_backend=args.llm_backend,
            prepare_editor=args.prepare_editor,
            use_editor_output=args.use_editor_output,
            skip_llm_editor=args.skip_llm_editor,
        )
    except Exception as e:
        today = _parse_date(args.date)
        report = (
            f"# AI 圈综合日报｜{today}\n\n"
            f"⚠️ 日报生成失败。\n\n"
            f"错误: {e}\n\n"
            f"请检查网络连接、配置文件与Python依赖。\n"
        )
        import traceback
        traceback.print_exc(file=sys.stderr)

    if args.output:
        os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
        with open(args.output, "w") as f:
            f.write(report)
        print(f"[run_daily_brief] Saved to {args.output}")

    print(report)


if __name__ == "__main__":
    main()
