#!/usr/bin/env python3
import json
import os
from typing import Any

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTERMEDIATE_DIR = os.path.join(SKILL_DIR, "reports", "intermediate")
PROMPT_TEMPLATE_PATH = os.path.join(SKILL_DIR, "prompts", "deepseek_editor_prompt.md")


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


def prepare_editor_prompt(candidate_pack: dict[str, Any], date_prefix: str) -> dict[str, Any]:
    os.makedirs(INTERMEDIATE_DIR, exist_ok=True)
    with open(PROMPT_TEMPLATE_PATH) as f:
        base_prompt = f.read().strip()
    candidate_json = json.dumps(candidate_pack.get("candidates", []), ensure_ascii=False, indent=2)
    prompt = (
        "# OpenClaw Editor Prompt\n\n"
        "你是 AI 日报编辑，请基于候选事件生成结构化 editor-output.json。\n\n"
        f"{base_prompt}\n\n"
        "输入 candidate pack 如下。只基于这些候选做判断，不要编造候选之外的事实。\n\n"
        "输出要求：只输出合法 JSON，不要输出 Markdown，不要添加解释。\n\n"
        "```json\n"
        f"{candidate_json}\n"
        "```\n"
    )
    prompt_path = os.path.join(INTERMEDIATE_DIR, f"{date_prefix}-editor-prompt.md")
    with open(prompt_path, "w") as f:
        f.write(prompt)
    return {
        "meta": {
            "llm_enabled": True,
            "llm_provider": "openclaw",
            "llm_backend": "openclaw",
            "llm_model": "openclaw-default-strong-model",
            "llm_call_success": False,
            "llm_error": "openclaw script runtime has no stable direct model-call API; prompt handoff required",
            "llm_input_candidates": len(candidate_pack.get("candidates", [])),
            "llm_output_events": 0,
            "llm_token_usage": {
                "usage_available": False,
                "reason": "handled by OpenClaw agent prompt handoff",
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
            },
            "editor_prompt_generated": True,
        },
        "_prompt_path": prompt_path,
    }


def load_editor_output(path: str, backend: str = "openclaw") -> dict[str, Any]:
    with open(path) as f:
        data = json.load(f)
    data.setdefault("meta", {})
    top_events = data.get("top_events", [])
    sections = data.get("sections", {})
    has_content = bool(top_events) or any(
        isinstance(v, list) and len(v) > 0 for v in sections.values()
    )
    data["meta"].update({
        "llm_enabled": True,
        "llm_provider": backend,
        "llm_backend": backend,
        "llm_call_success": has_content,
        "editor_output_used": True,
    })
    if not has_content:
        data["meta"]["llm_error"] = data["meta"].get("llm_error", "editor output empty or missing content")
    return data

