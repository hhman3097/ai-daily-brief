#!/usr/bin/env python3
"""
Audit FINAL rendered Markdown report (not intermediate data).

Checks the actual output file for:
  - Forbidden phrases ("无新内容，略", etc.)
  - Duplicate events across sections
  - Invalid community sources
  - Category misroutes
  - Title entity mismatches
  - Summary length violations

All checks operate on the final Markdown text, not on items/events dicts.
"""
import os
import re
import sys
import json
import glob
from datetime import datetime, timezone

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUDIT_DIR = os.path.join(SKILL_DIR, "reports", "audit")
INTERMEDIATE_DIR = os.path.join(SKILL_DIR, "reports", "intermediate")


def audit_markdown(md_text: str, debug: bool = False) -> dict:
    """Audit a final Markdown report and return check results."""
    results = {
        "rendered_forbidden_phrase_count": 0,
        "rendered_duplicate_event_count": 0,
        "rendered_invalid_community_count": 0,
        "rendered_category_misroute_count": 0,
        "rendered_title_entity_mismatch_count": 0,
        "rendered_summary_length_violation_count": 0,
        "rendered_english_fragment_count": 0,
        "rendered_summary_noise_count": 0,
        "rendered_top5_weak_event_count": 0,
        "rendered_model_category_noise_count": 0,
        "rendered_trend_invalid_reference_count": 0,
        "rendered_low_quality_github_count": 0,
        "rendered_template_importance_count": 0,
        "llm_editor_used": False,
        "llm_backend": "",
        "openclaw_editor_used": False,
        "direct_deepseek_used": False,
        "editor_output_used": False,
        "editor_prompt_generated": False,
        "fallback_report": False,
        "llm_call_success": None,
        "low_priority_items_count": 0,
        "low_priority_in_main_sections_count": 0,
        "trend_uses_low_priority_count": 0,
        "full_top5_avg_summary_length": 0.0,
        "full_avg_summary_length": 0.0,
        "brief_avg_summary_length": 0.0,
        "full_summary_too_short_count": 0,
        "violations": [],
        "report_ready_for_auto_push": True,
    }
    is_brief = "## 二、模型、产品与开发者工具" in md_text
    top5_section = _extract_section(md_text, "今日最重要的AI消息")
    report_meta = _extract_report_meta(md_text)
    results["llm_editor_used"] = bool(report_meta.get("llm_editor_used"))
    results["llm_backend"] = report_meta.get("llm_backend", "")
    results["openclaw_editor_used"] = bool(report_meta.get("openclaw_editor_used"))
    results["direct_deepseek_used"] = bool(report_meta.get("direct_deepseek_used"))
    results["editor_output_used"] = bool(report_meta.get("editor_output_used"))
    results["editor_prompt_generated"] = bool(report_meta.get("editor_prompt_generated"))
    results["fallback_report"] = bool(report_meta.get("fallback_report"))
    results["llm_call_success"] = report_meta.get("llm_call_success")

    # ---- 1. Forbidden phrases ----
    _forbidden = [
        "无新内容，略", "同第1条", "同第一条",
        "详情见原文链接", "建议查看原文了解详情",
    ]
    for phrase in _forbidden:
        if phrase in md_text:
            results["rendered_forbidden_phrase_count"] += md_text.count(phrase)
            results["violations"].append(f"Forbidden phrase found: '{phrase}'")

    template_phrases = [
        "最新动态",
        "建议查看原文",
        "值得关注后续发展",
        "可能影响模型竞争格局与生态发展",
        "量子位发布",
        "TechCrunch AI最新动态",
        "The Verge AI最新动态",
    ]
    for phrase in template_phrases:
        if phrase in md_text:
            results["rendered_template_importance_count"] += md_text.count(phrase)
            results["violations"].append(f"Template importance phrase found: '{phrase}'")

    low_priority_markers = [
        "当前仅能确认标题与来源信息",
        "暂未呈现足够多的新增细节",
        "建议结合原文判断",
        "信息价值有限",
    ]
    low_priority_section = _extract_section(md_text, "低优先级线索")
    main_sections_text = "\n".join([
        _extract_section(md_text, "今日最重要的AI消息"),
        _extract_section(md_text, "大模型与多模态"),
        _extract_section(md_text, "AI产品"),
        _extract_section(md_text, "产业、融资与政策监管"),
        _extract_section(md_text, "具身智能与机器人专项"),
    ])
    if low_priority_section:
        results["low_priority_items_count"] = len(_extract_item_blocks(low_priority_section))
    for marker in low_priority_markers:
        count = main_sections_text.count(marker)
        if count:
            results["low_priority_in_main_sections_count"] += count
            results["violations"].append(f"Low-priority marker found in main sections: '{marker}'")

    # ---- 2. Invalid community sources ----
    _invalid_community_sources = [
        "NVIDIA Blog", "Google DeepMind Blog", "The Decoder",
        "TechCrunch", "The Verge", "Ars Technica", "MIT Technology Review",
        "Anthropic News", "Meta AI Blog", "OpenAI Blog", "Google AI Blog",
    ]
    community_section = _extract_section(md_text, "社区信号")
    if community_section:
        for src in _invalid_community_sources:
            if src in community_section:
                results["rendered_invalid_community_count"] += 1
                results["violations"].append(f"Invalid community source: {src}")

    # ---- 3. Duplicate events across sections ----
    # Extract all section titles (### headings)
    sections = {}
    current_section = "preamble"
    for line in md_text.split("\n"):
        if line.startswith("## "):
            current_section = line.strip("# ").strip()
            sections.setdefault(current_section, [])
        elif line.startswith("### ") or line.startswith("**"):
            title = line.strip("#* ").strip()
            if len(title) > 5:
                sections.setdefault(current_section, []).append(title)

    # Check: same title in multiple sections
    all_titles = []
    for sec, titles in sections.items():
        for t in titles:
            all_titles.append((sec, t))
    seen_titles = {}
    for sec, t in all_titles:
        key = t.lower().strip("*").strip()
        if key in seen_titles and sec != seen_titles[key]:
            results["rendered_duplicate_event_count"] += 1
            results["violations"].append(f"Duplicate: '{t[:60]}' in '{sec}' and '{seen_titles[key]}'")
        seen_titles[key] = sec

    # ---- 4. DeepSeek V4 specific: should only appear once ----
    deepseek_count = 0
    for sec, t in all_titles:
        if re.search(r'deepseek.*[vV]4|V4.*[Dd]eep[Ss]eek', t):
            deepseek_count += 1
    if deepseek_count > 1:
        results["violations"].append(f"DeepSeek V4 appears {deepseek_count} times across sections (target: 1)")

    # ---- 5. Category misroutes ----
    # SAM 3.1 in infra
    infra_section = _extract_section(md_text, "算力、芯片")
    if infra_section and ("SAM 3.1" in infra_section or "SAM 3" in infra_section):
        results["rendered_category_misroute_count"] += 1
        results["violations"].append("SAM 3.1 found in 算力、芯片与基础设施")

    # UAE government in infra
    if infra_section and ("阿联酋" in infra_section and "Agent" in infra_section):
        results["rendered_category_misroute_count"] += 1
        results["violations"].append("阿联酋 AI Agent found in 算力、芯片与基础设施")

    # ComfyUI funding in infra
    if infra_section and "ComfyUI" in infra_section:
        results["rendered_category_misroute_count"] += 1
        results["violations"].append("ComfyUI found in 算力、芯片与基础设施")

    # Anthropic + NEC in llm section
    llm_section = _extract_section(md_text, "大模型与多模态")
    if llm_section and ("Anthropic" in llm_section and "NEC" in llm_section):
        results["rendered_category_misroute_count"] += 1
        results["violations"].append("Anthropic+NEC found in 大模型与多模态模型")

    # UAE government in llm section
    if llm_section and "阿联酋" in llm_section:
        results["rendered_category_misroute_count"] += 1
        results["violations"].append("阿联酋 AI Agent found in 大模型与多模态模型")

    # Photography in AI products
    product_section = _extract_section(md_text, "AI产品")
    if product_section and ("摄影" in product_section or "照片" in product_section):
        results["rendered_category_misroute_count"] += 1
        results["violations"].append("Photography content found in AI产品与应用")

    # ---- 5b. Top 5 weak items ----
    weak_top5_kw = [
        "宠物健康", "Tuya", "全屋智能", "智能家居", "AIoT", "conference", "summit",
        "摄影", "photo contest", "Mac mini", "eBay", "活动", "峰会",
    ]
    for block in _extract_item_blocks(top5_section):
        block_text = block.lower()
        if any(kw.lower() in block_text for kw in weak_top5_kw):
            results["rendered_top5_weak_event_count"] += 1
            results["violations"].append(f"Weak Top 5 item found: '{block.splitlines()[0][:80]}'")

    # ---- 5c. Model category noise ----
    llm_section = _extract_section(md_text, "大模型与多模态")
    model_noise_kw = [
        "tokyo", "sushi tech", "strictlyvc", "fragment", "收购", "acquisition",
        "lawsuit", "治理", "Mac mini", "eBay", "摄影", "photo contest", "Uber CTO",
        "NEC", "智能家居", "AIoT", "宠物健康", "华为 ADS", "轻舟智航",
    ]
    for block in _extract_item_blocks(llm_section):
        block_text = block.lower()
        if any(kw.lower() in block_text for kw in model_noise_kw):
            results["rendered_model_category_noise_count"] += 1
            results["violations"].append(f"Model category noise found: '{block.splitlines()[0][:80]}'")

    # ---- 5d. Open-source low quality GitHub ----
    os_section = _extract_section(md_text, "开源模型与开发者生态")
    low_quality_gh_kw = [
        "Autosearch", "ZimaOS", "World-Simulator", "eCan.ai", "操作系统支持",
        "自动化搜索功能", "电子政务", "硬件优化", "GitHub热门仓库",
    ]
    for block in _extract_item_blocks(os_section):
        if any(kw.lower() in block.lower() for kw in low_quality_gh_kw):
            results["rendered_low_quality_github_count"] += 1
            results["violations"].append(f"Low-quality GitHub item found: '{block.splitlines()[0][:80]}'")

    # ---- 6. Title entity mismatches ----
    # "Meta SAM" title but "Samsung" in original
    samsung_mismatch = re.findall(
        r'\*\*(Meta SAM[^*]*)\*\*.*?\n\*(Samsung[^*]*)\*',
        md_text, re.IGNORECASE
    )
    if samsung_mismatch:
        results["rendered_title_entity_mismatch_count"] += len(samsung_mismatch)
        results["violations"].append(f"Meta SAM title paired with Samsung text: {samsung_mismatch}")

    # ---- 7. Summary length violations ----
    brief_summaries = re.findall(r'^>\s*(.+)$', md_text, re.MULTILINE)
    full_summaries = re.findall(r'^\-\s+\*\*摘要\*\*:\s*(.+)$', md_text, re.MULTILINE)
    top5_titles = []
    for block in _extract_item_blocks(top5_section):
        first = block.splitlines()[0].strip()
        if first.startswith("### "):
            top5_titles.append(first[4:].strip())
        elif first.startswith("**") and first.endswith("**"):
            top5_titles.append(first.strip("* ").strip())

    def _is_top5_summary(summary_text: str) -> bool:
        for title in top5_titles:
            if title and title in md_text and f"- **摘要**: {summary_text}" in top5_section:
                return True
        return False

    for s in brief_summaries:
        if len(s) > 80:
            results["rendered_summary_length_violation_count"] += 1
        if _looks_english_fragment(s):
            results["rendered_english_fragment_count"] += 1
            results["violations"].append(f"English fragment in summary: '{s[:80]}'")
        if _contains_summary_noise(s):
            results["rendered_summary_noise_count"] += 1
            results["violations"].append(f"Summary noise found: '{s[:80]}'")

    full_lengths = []
    full_top_lengths = []
    for s in full_summaries:
        is_top5_summary = _is_top5_summary(s)
        limit = 250 if is_top5_summary else 180
        if len(s) > limit:
            results["rendered_summary_length_violation_count"] += 1
        if len(s) < (120 if is_top5_summary else 80):
            results["full_summary_too_short_count"] += 1
        if _looks_english_fragment(s):
            results["rendered_english_fragment_count"] += 1
            results["violations"].append(f"English fragment in summary: '{s[:80]}'")
        if _contains_summary_noise(s):
            results["rendered_summary_noise_count"] += 1
            results["violations"].append(f"Summary noise found: '{s[:80]}'")
        full_lengths.append(len(s))
        if is_top5_summary:
            full_top_lengths.append(len(s))

    if brief_summaries:
        results["brief_avg_summary_length"] = round(sum(len(s) for s in brief_summaries) / len(brief_summaries), 1)
    if full_lengths:
        results["full_avg_summary_length"] = round(sum(full_lengths) / len(full_lengths), 1)
    if full_top_lengths:
        results["full_top5_avg_summary_length"] = round(sum(full_top_lengths) / len(full_top_lengths), 1)

    # ---- 8. "NVIDIA AI应用新探索" in Top 5 with "无新内容" or weak summary ----
    if top5_section and "NVIDIA AI应用新探索" in top5_section:
        if "无新内容" in top5_section or "略" in top5_section:
            results["violations"].append("NVIDIA AI应用新探索 in Top 5 with weak/no content")

    # ---- 9. 自动驾驶 article labeled as DeepSeek model news ----
    # Check section headings (### or **), not trend evidence or body text
    for sec, t in all_titles:
        if "deepseek" in t.lower() and "自动驾驶" in t:
            results["rendered_title_entity_mismatch_count"] += 1
            results["violations"].append(
                f"DeepSeek-labeled heading with 自动驾驶: '{t[:60]}' in '{sec}'")
        if "deepseek" in t.lower() and "轻舟" in t:
            results["rendered_title_entity_mismatch_count"] += 1
            results["violations"].append(
                f"DeepSeek-labeled heading with 轻舟智航: '{t[:60]}' in '{sec}'")

    # ---- 10. Trend references must exist in rendered event titles ----
    headings = set()
    for _, t in all_titles:
        headings.add(t.strip())
    trend_section = _extract_section(md_text, "顶尖趋势与研究启发")
    for line in trend_section.splitlines():
        if line.startswith("- 今日依据："):
            refs = [p.strip() for p in line.split("：", 1)[-1].split("；") if p.strip()]
            for ref in refs:
                if ref not in headings:
                    results["rendered_trend_invalid_reference_count"] += 1
                    results["violations"].append(f"Trend references non-rendered item: '{ref[:80]}'")
                if low_priority_section and ref and ref in low_priority_section:
                    results["trend_uses_low_priority_count"] += 1
                    results["violations"].append(f"Trend references low-priority item: '{ref[:80]}'")

    editor_output = _load_latest_editor_output(md_text)
    if results["llm_editor_used"] and not results["llm_call_success"]:
        results["violations"].append("LLM editor requested but call did not succeed")
    if results["llm_backend"] == "openclaw" and results["editor_prompt_generated"] and not results["editor_output_used"]:
        results["violations"].append("OpenClaw editor prompt generated but editor-output.json not yet used")
    if results["fallback_report"]:
        results["violations"].append("Fallback report detected; auto push should be reviewed")
    if editor_output:
        valid_event_ids = set()
        for item in editor_output.get("top_events", []) or []:
            if isinstance(item, dict) and item.get("event_id"):
                valid_event_ids.add(item["event_id"])
            if isinstance(item, dict) and item.get("confidence") == "low":
                results["violations"].append(f"Top event has low confidence: {item.get('title_cn') or item.get('event_id')}")
        for sec_items in (editor_output.get("sections", {}) or {}).values():
            for item in sec_items or []:
                if isinstance(item, dict) and item.get("event_id"):
                    valid_event_ids.add(item["event_id"])
                elif isinstance(item, str) and item.strip():
                    valid_event_ids.add(item.strip())
        for trend in editor_output.get("trends", []) or []:
            for eid in trend.get("evidence_event_ids", []) or []:
                if eid not in valid_event_ids:
                    results["violations"].append(f"Editor trend references missing event_id: '{eid}'")

    required_zero_metrics = [
        "rendered_forbidden_phrase_count",
        "rendered_duplicate_event_count",
        "rendered_invalid_community_count",
        "rendered_category_misroute_count",
        "rendered_title_entity_mismatch_count",
        "rendered_summary_length_violation_count",
        "rendered_english_fragment_count",
        "rendered_summary_noise_count",
        "rendered_top5_weak_event_count",
        "rendered_model_category_noise_count",
        "rendered_trend_invalid_reference_count",
        "rendered_low_quality_github_count",
        "rendered_template_importance_count",
        "low_priority_in_main_sections_count",
        "trend_uses_low_priority_count",
    ]

    # ---- Final determination ----
    if results["violations"] or any(results[k] != 0 for k in required_zero_metrics):
        results["report_ready_for_auto_push"] = False

    if debug:
        for v in results["violations"]:
            print(f"[rendered_audit] VIOLATION: {v}", file=sys.stderr)
        status = "READY" if results["report_ready_for_auto_push"] else "NEEDS REVIEW"
        print(f"[rendered_audit] Auto push: {status}", file=sys.stderr)

    return results


def _extract_section(md_text: str, keyword: str) -> str:
    """Extract text of a section by keyword in its ## heading."""
    lines = md_text.split("\n")
    in_section = False
    result = []
    for line in lines:
        if line.startswith("## ") and keyword in line:
            in_section = True
            continue
        if in_section:
            if line.startswith("## "):
                break
            result.append(line)
    return "\n".join(result)


def _extract_report_meta(md_text: str) -> dict:
    m = re.search(r'<!-- REPORT_META:\s*(\{.*?\})\s*-->', md_text, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except Exception:
        return {}


def _load_latest_editor_output(md_text: str) -> dict:
    meta = _extract_report_meta(md_text)
    if not meta.get("llm_editor_used"):
        return {}
    files = sorted(glob.glob(os.path.join(INTERMEDIATE_DIR, "*-editor-output.json")), reverse=True)
    if not files:
        return {}
    try:
        with open(files[0]) as f:
            return json.load(f)
    except Exception:
        return {}


def _extract_item_blocks(section_text: str) -> list[str]:
    blocks = []
    current = []
    for line in section_text.split("\n"):
        if line.startswith("### ") or line.startswith("**"):
            if current:
                blocks.append("\n".join(current).strip())
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append("\n".join(current).strip())
    return blocks


def _contains_summary_noise(text: str) -> bool:
    lower = text.lower()
    tokens = [
        "published april", "published ", " apr ", "matthias bastian",
        "in brief posted", "image credits", "posted:", "view bio", "linkedin profile",
    ]
    return any(tok in lower for tok in tokens)


def _looks_english_fragment(text: str) -> bool:
    lower = text.lower()
    cjk_count = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    if _contains_summary_noise(text):
        return True
    if cjk_count < 8 and re.search(r'\b[a-z]{4,}(?:\s+[a-z]{2,}){3,}\b', lower):
        return True
    if cjk_count < 8 and re.search(r'published|posted|image credits|apr \d{1,2}', lower):
        return True
    return False


def save_rendered_audit(results: dict, md_path: str = None) -> str:
    """Save rendered audit to reports/audit/."""
    os.makedirs(AUDIT_DIR, exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    json_path = os.path.join(AUDIT_DIR, f"{today}-rendered-audit.json")

    with open(json_path, "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    return json_path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Audit final rendered Markdown report")
    p.add_argument("--file", "-f", help="Path to Markdown report file")
    p.add_argument("--latest", action="store_true", help="Audit latest report")
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()

    md_path = args.file
    if args.latest:
        pattern = os.path.join(SKILL_DIR, "reports", "*-ai-brief-last-*full.md")
        files = sorted(glob.glob(pattern), reverse=True)
        if not files:
            pattern = os.path.join(SKILL_DIR, "reports", "*-ai-daily-brief-full.md")
            files = sorted(glob.glob(pattern), reverse=True)
        if not files:
            pattern = os.path.join(SKILL_DIR, "reports", "*-ai-brief-last-*brief.md")
            files = sorted(glob.glob(pattern), reverse=True)
        if not files:
            pattern = os.path.join(SKILL_DIR, "reports", "*-ai-daily-brief-brief.md")
            files = sorted(glob.glob(pattern), reverse=True)
        if files:
            md_path = files[0]
            print(f"[rendered_audit] Using latest: {md_path}", file=sys.stderr)
        else:
            print("No report found", file=sys.stderr)
            sys.exit(1)

    if md_path and os.path.exists(md_path):
        with open(md_path) as f:
            md_text = f.read()
        results = audit_markdown(md_text, debug=args.debug)
        json_path = save_rendered_audit(results, md_path)
        print(json.dumps({
            "report": md_path,
            "rendered_forbidden_phrase_count": results["rendered_forbidden_phrase_count"],
            "rendered_duplicate_event_count": results["rendered_duplicate_event_count"],
            "rendered_invalid_community_count": results["rendered_invalid_community_count"],
            "rendered_category_misroute_count": results["rendered_category_misroute_count"],
            "rendered_title_entity_mismatch_count": results["rendered_title_entity_mismatch_count"],
            "rendered_summary_length_violation_count": results["rendered_summary_length_violation_count"],
            "rendered_english_fragment_count": results["rendered_english_fragment_count"],
            "rendered_summary_noise_count": results["rendered_summary_noise_count"],
            "rendered_top5_weak_event_count": results["rendered_top5_weak_event_count"],
            "rendered_model_category_noise_count": results["rendered_model_category_noise_count"],
            "rendered_trend_invalid_reference_count": results["rendered_trend_invalid_reference_count"],
            "rendered_low_quality_github_count": results["rendered_low_quality_github_count"],
            "rendered_template_importance_count": results["rendered_template_importance_count"],
            "llm_editor_used": results["llm_editor_used"],
            "llm_backend": results["llm_backend"],
            "openclaw_editor_used": results["openclaw_editor_used"],
            "direct_deepseek_used": results["direct_deepseek_used"],
            "editor_output_used": results["editor_output_used"],
            "editor_prompt_generated": results["editor_prompt_generated"],
            "fallback_report": results["fallback_report"],
            "llm_call_success": results["llm_call_success"],
            "low_priority_items_count": results["low_priority_items_count"],
            "low_priority_in_main_sections_count": results["low_priority_in_main_sections_count"],
            "trend_uses_low_priority_count": results["trend_uses_low_priority_count"],
            "full_top5_avg_summary_length": results["full_top5_avg_summary_length"],
            "full_avg_summary_length": results["full_avg_summary_length"],
            "brief_avg_summary_length": results["brief_avg_summary_length"],
            "full_summary_too_short_count": results["full_summary_too_short_count"],
            "report_ready_for_auto_push": results["report_ready_for_auto_push"],
            "violations": results["violations"],
            "audit_file": json_path,
        }, ensure_ascii=False, indent=2))
    else:
        print(f"Report not found: {md_path}", file=sys.stderr)
        sys.exit(1)
