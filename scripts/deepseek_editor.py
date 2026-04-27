#!/usr/bin/env python3
import json
import os
import re
import sys
from typing import Any

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTERMEDIATE_DIR = os.path.join(SKILL_DIR, "reports", "intermediate")
USAGE_DIR = os.path.join(SKILL_DIR, "reports", "usage")
PROMPT_PATH = os.path.join(SKILL_DIR, "prompts", "deepseek_editor_prompt.md")
STANDARD_DEEPSEEK_ENV = os.path.join(os.path.expanduser("~"), ".config", "openclaw", "deepseek.env")

try:
    from anthropic import Anthropic
    HAS_ANTHROPIC = True
except ImportError:
    HAS_ANTHROPIC = False


def _load_env_file(path: str) -> None:
    if not path or not os.path.isfile(path):
        return
    with open(path) as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'").strip('"')
            os.environ.setdefault(key, value)


def _bootstrap_deepseek_env() -> None:
    if os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return
    _load_env_file(os.environ.get("AI_DAILY_BRIEF_ENV_FILE", ""))
    _load_env_file(STANDARD_DEEPSEEK_ENV)


def _resolve_direct_auth(model: str | None, debug: bool = False) -> tuple[str, str, str, str]:
    _bootstrap_deepseek_env()
    # Credential reading order: DEEPSEEK_API_KEY > ANTHROPIC_AUTH_TOKEN > ANTHROPIC_API_KEY
    # _bootstrap_deepseek_env loads STANDARD_DEEPSEEK_ENV first, which sets DEEPSEEK_API_KEY
    credential_source = "none"
    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if api_key:
        credential_source = "DEEPSEEK_API_KEY"
    if not api_key:
        api_key = os.environ.get("ANTHROPIC_AUTH_TOKEN", "")
        if api_key:
            credential_source = "ANTHROPIC_AUTH_TOKEN"
    if not api_key:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if api_key:
            credential_source = "ANTHROPIC_API_KEY"
    key_detected = bool(api_key)
    if debug:
        key_preview = api_key[:8] + "..." if len(api_key) > 8 else "***"
        print(f"[deepseek_editor] credential_source={credential_source}", file=sys.stderr)
        print(f"[deepseek_editor] key_detected={'yes' if key_detected else 'no'}", file=sys.stderr)
    base_url = os.environ.get("ANTHROPIC_BASE_URL", "https://api.deepseek.com/anthropic")
    resolved_model = model or os.environ.get("ANTHROPIC_MODEL") or os.environ.get("DEEPSEEK_MODEL") or "deepseek-v4-pro"
    return api_key, base_url, resolved_model, credential_source


def _default_output() -> dict[str, Any]:
    return {
        "top_events": [],
        "sections": {
            "model_multimodal": [],
            "product_application": [],
            "open_source_dev": [],
            "paper_research": [],
            "infra_chip": [],
            "industry_policy": [],
            "community_signal": [],
            "embodied_robotics": [],
        },
        "low_priority_signals": [],
        "trends": [],
        "editor_notes": [],
        "quality_warnings": [],
    }


def _build_prompt(pack: dict[str, Any]) -> str:
    with open(PROMPT_PATH) as f:
        base = f.read().strip()
    slim_candidates = []
    for i, c in enumerate((pack.get("candidates", []) or [])):
        slim_candidates.append({
            "idx": i,
            "event_id": c.get("event_id", ""),
            "title": c.get("title", ""),
            "original_title": c.get("original_title", ""),
            "source_name": c.get("source_name", ""),
            "published_date": c.get("published_date", ""),
            "url": c.get("url", ""),
            "category_hint": c.get("category_hint", ""),
            "event_type_hint": c.get("event_type_hint", ""),
            "summary_hint": c.get("summary_hint", ""),
            "body_excerpt": c.get("body_excerpt", ""),
            "major_event": c.get("major_event", False),
            "event_confidence": c.get("event_confidence", "low"),
        })
    candidate_json = json.dumps(slim_candidates, ensure_ascii=False, indent=2)
    return (
        f"{base}\n\n"
        f"候选事件 JSON（共 {len(slim_candidates)} 条）。只基于这些候选做编辑判断。\n\n"
        f"{candidate_json}"
    )


def _extract_json(text: str) -> dict[str, Any]:
    """Extract valid JSON from model output, handling markdown fences and minor issues."""
    text = text.strip()
    # Strip markdown code fences: ```json ... ``` or ``` ... ```
    fence_m = re.match(r'```(?:json)?\s*\n(.*?)\n```\s*$', text, re.S)
    if fence_m:
        text = fence_m.group(1).strip()
    # Try direct parse first
    try:
        return json.loads(text)
    except Exception:
        pass
    # Try to find the outermost JSON object — use non-greedy approach:
    # find first '{' and last '}', strip everything outside
    start = text.find('{')
    end = text.rfind('}')
    if start >= 0 and end > start:
        candidate = text[start:end + 1]
        try:
            return json.loads(candidate)
        except Exception:
            pass
    # Last resort: regex extraction
    m = re.search(r'(\{.*\})', text, re.S)
    if not m:
        raise ValueError("No JSON object found in model output")
    return json.loads(m.group(1))


def _usage_dict(resp: Any) -> tuple[dict[str, Any], bool]:
    usage = getattr(resp, "usage", None)
    if not usage:
        return {
            "usage_available": False,
            "reason": "provider did not return token usage",
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        }, False
    in_tokens = getattr(usage, "input_tokens", None)
    out_tokens = getattr(usage, "output_tokens", None)
    total = None
    if in_tokens is not None and out_tokens is not None:
        total = in_tokens + out_tokens
    return {
        "usage_available": True,
        "input_tokens": in_tokens,
        "output_tokens": out_tokens,
        "total_tokens": total,
    }, True


def _hydrate_item(candidate_lookup: dict[str, dict[str, Any]], raw_item: Any) -> dict[str, Any] | None:
    if isinstance(raw_item, str):
        base = dict(candidate_lookup.get(raw_item, {}))
        if not base:
            return None
        base.setdefault("event_id", raw_item)
        base.setdefault("title_cn", base.get("title") or base.get("original_title") or raw_item)
        base.setdefault("title_original", base.get("original_title") or base.get("title") or "")
        base.setdefault("source_name", base.get("source_name", ""))
        base.setdefault("published_date", base.get("published_date", ""))
        base.setdefault("url", base.get("url", ""))
        base.setdefault("confidence", base.get("event_confidence", "medium"))
        base.setdefault("brief_summary", base.get("summary_hint", ""))
        base.setdefault("full_summary", base.get("summary_hint", ""))
        base.setdefault("why_important", "")
        base.setdefault("include_in_brief", True)
        base.setdefault("include_in_full", True)
        return base
    if isinstance(raw_item, dict):
        event_id = raw_item.get("event_id")
        base = dict(candidate_lookup.get(event_id, {})) if event_id else {}
        merged = {}
        merged.update(base)
        merged.update(raw_item)
        merged.setdefault("event_id", event_id or merged.get("event_id"))
        merged.setdefault("title_cn", merged.get("title") or merged.get("title_original") or "Untitled")
        merged.setdefault("title_original", merged.get("original_title") or merged.get("title_original") or merged.get("title") or "")
        merged.setdefault("source_name", merged.get("source_name", ""))
        merged.setdefault("published_date", merged.get("published_date", ""))
        merged.setdefault("url", merged.get("url", ""))
        merged.setdefault("confidence", merged.get("event_confidence", "medium"))
        merged.setdefault("brief_summary", merged.get("summary_hint", ""))
        merged.setdefault("full_summary", merged.get("summary_hint", ""))
        merged.setdefault("why_important", "")
        merged.setdefault("include_in_brief", True)
        merged.setdefault("include_in_full", True)
        return merged
    return None


def _hydrate_editor_output(parsed: dict[str, Any], candidate_pack: dict[str, Any]) -> dict[str, Any]:
    candidates = candidate_pack.get("candidates", []) or []
    candidate_lookup = {
        item.get("event_id"): item for item in candidates if isinstance(item, dict) and item.get("event_id")
    }
    hydrated = dict(parsed)

    top_events = []
    if "top5" in hydrated and hydrated["top5"]:
        for entry in hydrated["top5"] or []:
            if isinstance(entry, dict) and "idx" in entry:
                idx = entry["idx"]
                if isinstance(idx, int) and 0 <= idx < len(candidates):
                    base = dict(candidates[idx])
                    base["why_important"] = entry.get("reason", "")
                    if entry.get("summary_cn"):
                        base["summary_cn"] = entry["summary_cn"]
                    if entry.get("why_important_cn"):
                        base["why_important_cn"] = entry["why_important_cn"]
                    top_events.append(base)
    if not top_events:
        for raw_item in hydrated.get("top_events", []) or []:
            item = _hydrate_item(candidate_lookup, raw_item)
            if item:
                top_events.append(item)
    hydrated["top_events"] = top_events

    sections_input = hydrated.get("sections", {}) or {}
    candidate_idx_used = set()
    for entry in hydrated.get("top5", []) or []:
        if isinstance(entry, dict) and "idx" in entry:
            candidate_idx_used.add(entry["idx"])

    sections = {}
    _SECTION_KEY_MAP = {
        "大模型": "model_multimodal",
        "智能体": "product_application",
        "研究": "paper_research",
        "产业": "industry_policy",
        "政策": "industry_policy",
        "开源": "open_source_dev",
        "机器人": "embodied_robotics",
        "社区": "community_signal",
        "infra_chip": "infra_chip",
        "model_multimodal": "model_multimodal",
        "product_application": "product_application",
        "open_source_dev": "open_source_dev",
        "paper_research": "paper_research",
        "industry_policy": "industry_policy",
        "community_signal": "community_signal",
        "embodied_robotics": "embodied_robotics",
    }
    for key, values in sections_input.items():
        canonical_key = _SECTION_KEY_MAP.get(key, key)
        section_items = []
        for raw_val in values or []:
            if isinstance(raw_val, int):
                if 0 <= raw_val < len(candidates):
                    item = dict(candidates[raw_val])
                    item["_llm_section"] = key
                    section_items.append(item)
                    candidate_idx_used.add(raw_val)
            elif isinstance(raw_val, dict):
                item = _hydrate_item(candidate_lookup, raw_val)
                if item:
                    item["_llm_section"] = key
                    section_items.append(item)
            elif isinstance(raw_val, str):
                item = _hydrate_item(candidate_lookup, raw_val)
                if item:
                    item["_llm_section"] = key
                    section_items.append(item)
        sections[canonical_key] = section_items

    if candidate_idx_used:
        for idx in sorted(candidate_idx_used):
            if idx < len(candidates):
                item = dict(candidates[idx])
                item["why_important"] = ""
                placed = False
                for sec_items in sections.values():
                    for si in sec_items:
                        if si.get("event_id") == item.get("event_id"):
                            placed = True
                            break
                    if placed:
                        break
                if not placed:
                    for entry in hydrated.get("top5", []) or []:
                        if isinstance(entry, dict) and entry.get("idx") == idx:
                            item["why_important"] = entry.get("reason", "")
                            break
                    top_event_ids = {e.get("event_id") for e in top_events if isinstance(e, dict)}
                    if item.get("event_id") not in top_event_ids:
                        for canonical_key in ["model_multimodal", "industry_policy", "open_source_dev", "paper_research", "product_application", "embodied_robotics", "community_signal", "infra_chip"]:
                            break
    hydrated["sections"] = sections

    low_priority = []
    for raw_item in hydrated.get("low_priority_signals", []) or []:
        item = _hydrate_item(candidate_lookup, raw_item)
        if item:
            low_priority.append(item)
    hydrated["low_priority_signals"] = low_priority
    return hydrated


def run_editor(candidate_pack: dict[str, Any], date_prefix: str, model: str | None = None,
               enabled: bool = True, debug: bool = False) -> dict[str, Any]:
    os.makedirs(INTERMEDIATE_DIR, exist_ok=True)
    os.makedirs(USAGE_DIR, exist_ok=True)
    base_output = _default_output()

    meta = {
        "llm_enabled": bool(enabled),
        "llm_provider": "direct-deepseek",
        "llm_backend": "direct-deepseek",
        "llm_model": model or os.environ.get("ANTHROPIC_MODEL", "deepseek-v4-pro"),
        "credential_source": "unknown",
        "llm_call_success": False,
        "llm_error": "",
        "llm_input_candidates": len(candidate_pack.get("candidates", [])),
        "llm_output_events": 0,
        "llm_token_usage": {
            "usage_available": False,
            "reason": "editor not called",
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        },
    }

    result = dict(base_output)
    result["meta"] = meta

    if not enabled:
        meta["llm_error"] = "llm editor disabled"
        return _save_outputs(result, date_prefix)
    if not HAS_ANTHROPIC:
        meta["llm_error"] = "anthropic sdk not available"
        return _save_outputs(result, date_prefix)

    api_key, base_url, model, credential_source = _resolve_direct_auth(model, debug=debug)
    meta["llm_model"] = model
    meta["credential_source"] = credential_source
    if not api_key:
        meta["llm_error"] = "missing direct deepseek auth token"
        meta["llm_token_usage"]["reason"] = "missing direct-deepseek credentials"
        return _save_outputs(result, date_prefix)
    if not base_url:
        meta["llm_error"] = "missing ANTHROPIC_BASE_URL"
        meta["llm_token_usage"]["reason"] = "missing direct-deepseek base url"
        return _save_outputs(result, date_prefix)

    prompt = _build_prompt(candidate_pack)
    client = Anthropic(api_key=api_key, base_url=base_url)
    try:
        resp = client.messages.create(
            model=model,
            max_tokens=8000,
            system="你是严谨的 AI 新闻编辑。只使用候选 JSON 中的信息，输出严格 JSON。",
            messages=[{"role": "user", "content": prompt}],
            extra_body={"response_format": {"type": "json_object"}},
        )
        text_blocks = [b.text for b in resp.content if hasattr(b, "text")]
        content = "".join(text_blocks).strip()
        usage_dict, _ = _usage_dict(resp)
        meta["llm_token_usage"] = usage_dict
        # Check for truncation
        out_tokens = usage_dict.get("output_tokens") or 0
        if out_tokens >= 7800:
            if debug:
                print(f"[deepseek_editor] WARNING: output may be truncated (tokens={out_tokens})", file=sys.stderr)
        parsed = _extract_json(content)
        merged = dict(base_output)
        hydrated = _hydrate_editor_output(parsed if isinstance(parsed, dict) else {}, candidate_pack)
        merged.update(hydrated)
        merged["meta"] = meta
        meta["llm_call_success"] = True
        meta["llm_output_events"] = len(merged.get("top_events", []))
        result = merged
    except Exception as e:
        meta["llm_error"] = str(e)
        meta["llm_token_usage"]["reason"] = f"editor call failed: {e}"
        if debug:
            print(f"[deepseek_editor] call failed: {e}", file=sys.stderr)
        if 'content' in dir() and content:
            _save_raw_failure(content, date_prefix, str(e))

    return _save_outputs(result, date_prefix)


def _save_raw_failure(raw_response: str, date_prefix: str, error: str) -> None:
    """Save the raw model response when JSON parsing fails, for debugging."""
    if not raw_response:
        return
    fail_path = os.path.join(INTERMEDIATE_DIR, f"{date_prefix}-editor-raw-failure.txt")
    try:
        with open(fail_path, "w") as f:
            f.write(f"# Editor raw response (parse failed)\n")
            f.write(f"# Error: {error}\n\n")
            f.write(raw_response)
    except Exception:
        pass


def _save_outputs(result: dict[str, Any], date_prefix: str) -> dict[str, Any]:
    editor_path = os.path.join(INTERMEDIATE_DIR, f"{date_prefix}-editor-output.json")
    usage_path = os.path.join(USAGE_DIR, f"{date_prefix}-usage.json")
    with open(editor_path, "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    meta = result.get("meta", {})
    usage_data = dict(meta.get("llm_token_usage", {}))
    usage_data["credential_source"] = meta.get("credential_source", "unknown")
    usage_data["llm_model"] = meta.get("llm_model", "")
    usage_data["llm_call_success"] = meta.get("llm_call_success", False)
    with open(usage_path, "w") as f:
        json.dump(usage_data, f, ensure_ascii=False, indent=2)
    result["_path"] = editor_path
    result["_usage_path"] = usage_path
    return result
