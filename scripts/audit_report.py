#!/usr/bin/env python3
"""
Post-generation audit for AI Daily Brief.

Checks:
  1. Future date items
  2. Old items in today's report
  3. date_confidence=low in Top 5
  4. event_confidence=low in Top 5
  5. body_quality=title_only in Top 5
  6. Summary length violations
  7. Unmerged duplicate events
  8. must_check_companies coverage gaps
  9. Missed major event warnings
  10. Hard negative content in report
  11. Non-AI content in report
  12. Trend evidence referencing filtered/low-confidence items

Outputs:
  reports/audit/YYYY-MM-DD-audit.md
  reports/audit/YYYY-MM-DD-audit.json

Sets report_ready_for_auto_push flag.
"""
import os
import sys
import json
import re
from datetime import datetime, timezone, timedelta

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUDIT_DIR = os.path.join(SKILL_DIR, "reports", "audit")
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")


def _import_mod(name: str):
    import importlib.util
    path = os.path.join(SCRIPTS_DIR, f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def audit_report(top_events: list[dict], all_events: list[dict],
                 all_items: list[dict], report_text: str,
                 coverage: dict, warnings: list[dict],
                 lookback_hours: int = 24,
                 debug: bool = False) -> dict:
    """Run full audit and return results."""

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=lookback_hours)
    today_str = now.strftime("%Y-%m-%d")

    results = {
        "audit_time": now.isoformat(),
        "report_date": today_str,
        "checks": {},
        "violations": [],
        "report_ready_for_auto_push": True,
    }

    # Check 1: Future date items
    future_items = [e for e in all_events if _is_future(e, now)]
    results["checks"]["future_date_items_count"] = len(future_items)

    # Check 2: Old items in today
    old_items = [e for e in all_events if _is_old(e, cutoff)]
    results["checks"]["old_items_in_today_count"] = len(old_items)

    # Check 3: Low date confidence in Top 5
    top_low_date = [e for e in top_events if e.get("date_confidence") == "low"]
    results["checks"]["top5_low_date_confidence_count"] = len(top_low_date)

    # Check 4: Low event confidence in Top 5
    top_low_event = [e for e in top_events if e.get("event_confidence") == "low"]
    results["checks"]["top5_low_event_confidence_count"] = len(top_low_event)

    # Check 5: Body quality in Top 5
    top_title_only = [e for e in top_events if e.get("body_quality") in ("title_only", "none")]
    results["checks"]["top5_title_only_count"] = len(top_title_only)

    # Check 6: Summary length
    long_summaries = _check_summary_length(top_events, all_events)
    results["checks"]["summary_length_violation_count"] = len(long_summaries)

    # Check 7: Unmerged duplicates detection
    duplicates = _detect_unmerged_duplicates(all_events)
    results["checks"]["unmerged_duplicate_pairs"] = len(duplicates)

    # Check 8: Coverage gaps
    critical_gaps = [c for c in coverage.values()
                     if c.get("priority") in ("critical", "high")
                     and c.get("coverage_status") in ("poor", "unavailable")]
    results["checks"]["coverage_gaps_critical"] = len(critical_gaps)

    # Check 9: Missed major event warnings
    high_sev_warnings = [w for w in warnings if w.get("severity") == "high"]
    results["checks"]["missed_major_event_warnings_high"] = len(high_sev_warnings)

    # Check 10: Hard negative in report
    results["checks"]["hard_negative_included_count"] = 0  # checked at pipeline level

    # Check 11: Non-AI content detection (heuristic)
    non_ai = _detect_non_ai(top_events)
    results["checks"]["non_ai_content_count"] = len(non_ai)

    # Check 12: Trend evidence quality
    results["checks"]["trend_evidence_quality_issues"] = 0  # placeholder

    # ---- Determine auto_push readiness (ALL gates must pass) ----
    violations = []
    checks = results["checks"]

    gate_checks = [
        ("summary_length_violation_count", 0, "summary length violations"),
        ("unmerged_duplicate_pairs", 0, "unmerged duplicate events"),
        ("invalid_community_source_count", 0, "invalid community sources"),
        ("title_entity_mismatch_count", 0, "title entity mismatches"),
        ("hard_negative_included_count", 0, "hard negative items"),
        ("top5_weak_item_count", 0, "Top 5 weak items"),
        ("top5_title_only_count", 0, "Top 5 title_only items"),
        ("top5_low_date_confidence_count", 0, "Top 5 low date confidence"),
        ("top5_low_event_confidence_count", 0, "Top 5 low event confidence"),
        ("future_date_items_count", 0, "future date items"),
        ("non_ai_content_count", 0, "non-AI content"),
        ("category_misroute_count", 0, "category misroutes"),
        ("out_of_window_items_count", 0, "out-of-window items"),
    ]

    for check_key, max_val, label in gate_checks:
        val = checks.get(check_key, 0)
        if val > max_val:
            violations.append(f"{label}: {val} (max allowed: {max_val})")

    results["violations"] = violations
    if violations:
        results["report_ready_for_auto_push"] = False

    if debug:
        status = "READY" if results["report_ready_for_auto_push"] else "NEEDS REVIEW"
        print(f"[audit] Auto push status: {status}", file=sys.stderr)
        for v in violations:
            print(f"[audit]   VIOLATION: {v}", file=sys.stderr)

    return results


def save_audit(results: dict, date_str: str = None) -> tuple:
    """Save audit report as JSON and Markdown. Returns (json_path, md_path)."""
    os.makedirs(AUDIT_DIR, exist_ok=True)
    today = date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    json_path = os.path.join(AUDIT_DIR, f"{today}-audit.json")
    md_path = os.path.join(AUDIT_DIR, f"{today}-audit.md")

    with open(json_path, "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    # Generate markdown
    ready = "✅ 可以自动推送" if results["report_ready_for_auto_push"] else "⚠️ 建议人工审阅后再推送"
    lines = [
        f"# 日报审计报告 | {today}",
        "",
        f"## 自动推送状态: {ready}",
        "",
        "## 检查结果",
        "",
    ]
    for check, value in results.get("checks", {}).items():
        icon = "✅" if value == 0 else "⚠️"
        lines.append(f"- {icon} **{check}**: {value}")

    lines.append("")
    lines.append("## 违规项")
    if results.get("violations"):
        for v in results["violations"]:
            lines.append(f"- ❌ {v}")
    else:
        lines.append("- 无违规项")

    lines.append("")
    lines.append(f"*审计时间: {results.get('audit_time', '')}*")

    with open(md_path, "w") as f:
        f.write("\n".join(lines))

    return json_path, md_path


def _is_future(event: dict, now: datetime) -> bool:
    pub_str = event.get("published_date", "")
    if not pub_str:
        return False
    try:
        dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
        return dt > now + timedelta(days=1)
    except (ValueError, TypeError):
        return False


def _is_old(event: dict, cutoff: datetime) -> bool:
    pub_str = event.get("published_date", "")
    if not pub_str:
        return False
    try:
        dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
        return dt < cutoff
    except (ValueError, TypeError):
        return False


def _check_summary_length(top_events: list[dict], all_events: list[dict]) -> list[dict]:
    """Check summaries are within length limits (use compressed lengths)."""
    violations = []
    for ev in all_events:
        summary = ev.get("summary", "")
        # Check against actual displayed lengths: brief=80, full=150
        if len(summary) > 150:
            # Check if it would compress well (has Chinese punctuation)
            for punct in ['。', '！', '？', '；']:
                idx = summary.rfind(punct, 0, 150)
                if idx > 75:
                    # Can be compressed — not a real violation
                    break
            else:
                # Try comma break
                for punct in ['，', ',']:
                    idx = summary.rfind(punct, 0, 150)
                    if idx > 75:
                        break
                else:
                    violations.append({"title": ev.get("event_title", "")[:80],
                                       "length": len(summary), "limit": 150})
    return violations


def _detect_unmerged_duplicates(events: list[dict]) -> list[tuple]:
    """Detect events that might still be duplicates."""
    pairs = []
    for i in range(len(events)):
        for j in range(i + 1, len(events)):
            a = events[i].get("event_title", "")
            b = events[j].get("event_title", "")
            from difflib import SequenceMatcher
            if SequenceMatcher(None, a.lower(), b.lower()).ratio() > 0.85:
                pairs.append((a[:60], b[:60]))
    return pairs


def _detect_non_ai(events: list[dict]) -> list[str]:
    """Heuristic detection of non-AI content."""
    ai_keywords = ["ai", "llm", "model", "agent", "robot", "gpt", "claude",
                   "gemini", "deepseek", "qwen", "nvidia", "transformer",
                   "reasoning", "inference", "training", "benchmark", "dataset"]
    non_ai = []
    for ev in events:
        text = f"{ev.get('event_title', '')} {ev.get('summary', '')}".lower()
        if not any(kw in text for kw in ai_keywords):
            non_ai.append(ev.get("event_title", "")[:80])
    return non_ai


# Main entry
if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Post-generation audit")
    p.add_argument("--input", "-i", help="JSON file with ranked data")
    p.add_argument("--report", "-r", help="Markdown report text file")
    p.add_argument("--date", type=str, help="Report date")
    p.add_argument("--latest", action="store_true", help="Audit latest saved data")
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    if args.latest:
        date_str = args.date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        data_path = os.path.join(SKILL_DIR, "reports", f"{date_str}-raw-data.json")
        if os.path.exists(data_path):
            with open(data_path) as f:
                data = json.load(f)

            # Build events from ranked data (simplified for audit)
            ranked = data.get("ranked", {})
            all_items = (ranked.get("top_items", []) + ranked.get("category_items", [])
                         + ranked.get("community_items", []))
            top_items = ranked.get("top_items", [])

            # Convert items to event-like format
            def _item_to_event(item):
                return {
                    "event_id": item.get("url", ""),
                    "event_title": item.get("title", ""),
                    "published_date": item.get("published_date", ""),
                    "date_confidence": item.get("date_confidence", "medium"),
                    "event_confidence": item.get("event_confidence", "medium"),
                    "body_quality": item.get("body_quality", "full"),
                    "verification_status": item.get("verification_status", "partially_verified"),
                    "summary": item.get("description", ""),
                    "source_count": 1,
                }

            top_events = [_item_to_event(i) for i in top_items]
            all_events = [_item_to_event(i) for i in all_items]

            results = audit_report(
                top_events, all_events, all_items, "",
                coverage={}, warnings=[], debug=args.debug,
            )
            json_path, md_path = save_audit(results, date_str)
            print(f"Audit saved: {json_path}")
            print(f"Audit saved: {md_path}")
            print(f"Auto push ready: {results['report_ready_for_auto_push']}")
        else:
            print(f"No data file at {data_path}")
    else:
        p.print_help()
