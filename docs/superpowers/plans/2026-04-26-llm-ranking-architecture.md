# LLM Ranking Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor the AI daily brief pipeline so LLM handles importance ranking and section classification, with rules only doing noise filtering. Add a fallback path for when LLM is unavailable.

**Architecture:** Rules filter noise → event merge (dedup only) → candidate pack (50 items) → LLM selects Top 5 + classifies into 8 sections → render. Fallback path uses relaxed rule-based scoring when LLM is unavailable.

**Tech Stack:** Python 3.10+, existing pipeline scripts, DeepSeek V4 Pro via Anthropic API

**Spec:** `docs/superpowers/specs/2026-04-26-llm-ranking-architecture-design.md`

---

## File Structure

| File | Action | Responsibility |
|------|--------|---------------|
| `scripts/noise_filter.py` | Create | Extract noise-filtering logic from rank_items; shared by LLM and fallback paths |
| `scripts/rank_items.py` | Modify | Keep scoring functions; remove Top 5 selection; add `score_items()` and `rank_items_fallback()` |
| `scripts/event_merge.py` | Modify | Add `rank_events_for_llm()`; simplify `select_top_events()` for fallback |
| `scripts/candidate_pack.py` | Modify | Increase max_candidates to 50; use `rank_events_for_llm` output |
| `scripts/deepseek_editor.py` | Modify | Adapt to new prompt format; ensure hydration works with larger candidate pool |
| `prompts/deepseek_editor_prompt.md` | Modify | Rewrite prompt: importance judgment + classification, not just editing |
| `scripts/run_daily_brief.py` | Modify | Add LLM/fallback branching; use noise_filter; remove old Top 5 flow |
| `scripts/render_report.py` | Modify | Accept LLM category field; fallback to rule classification |
| `config/scoring.yaml` | Modify | Add `fallback_thresholds` section |

---

### Task 1: Create noise_filter.py

**Files:**
- Create: `scripts/noise_filter.py`
- Modify: `scripts/rank_items.py` (will reference for now, refactor in Task 2)

- [ ] **Step 1: Create noise_filter.py with the filter_items() function**

```python
#!/usr/bin/env python3
"""
Noise filter for AI daily brief pipeline.

Filters out items that should not enter the candidate pool,
regardless of whether LLM or rule-based ranking is used.
This module is shared by both the LLM path and the fallback path.
"""
import os
import re
import yaml
from typing import tuple

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(SKILL_DIR, "config")


def _load_filter_config() -> dict:
    path = os.path.join(CONFIG_DIR, "scoring.yaml")
    if os.path.exists(path):
        with open(path) as f:
            return yaml.safe_load(f) or {}
    return {}


_CONFIG = _load_filter_config()
_HARD_NEGATIVE = [k.lower() for k in _CONFIG.get("hard_negative_keywords", [])]
_NAV_EXACT = {s.strip().lower() for s in _CONFIG.get("nav_exact_drop", [])}
_REJECT_URL = set(_CONFIG.get("reject_url_paths", []))
_MIN_DESC_LEN = _CONFIG.get("thresholds", {}).get("min_description_length", 40)

# Strict media sources requiring strong AI signal
_STRICT_MEDIA_SOURCES = {
    "Ars Technica AI", "The Verge AI", "TechCrunch AI",
}

_MEDIA_NON_AI_PATHS = [
    "/science/", "/health/", "/space/", "/policy/", "/security/", "/privacy/",
    "/gaming/", "/entertainment/", "/cars/", "/transportation/",
    "/tech/", "/apple/", "/google/", "/microsoft/", "/facebook/",
    "/features/", "/reviews/", "/buying-guide/", "/deals/",
]

_STRICT_AI_KEYWORDS = [
    "artificial intelligence", " ai ", "llm", "large language model",
    "gpt", "claude", "gemini", "deepseek", "llama", "grok", "mistral", "qwen",
    "chatbot", "copilot", "openai", "anthropic", "deepmind",
    "machine learning", "neural network", "transformer", "diffusion model",
    "generative ai", "gen ai", "genai",
    "agent", "agentic", "multi-agent",
    "robot", "robotics", "humanoid", "embodied",
    "vla", "vision-language", "world model",
    "multimodal", "reasoning model", "foundation model",
    "fine-tuning", "post-training", "reinforcement learning",
    "inference", "training", "benchmark", "token",
    "rag", "retrieval-augmented", "vector database",
    "mcp", "model context protocol", "tool use",
    "stable diffusion", "midjourney", "dall-e", "sora", "image generation",
    "huggingface", "open source model", "weights",
    "nvidia", "tpu", "gpu", "blackwell", "ai chip",
    "autonomous", "self-driving", "adas",
    "coding assistant", "code generation", "ai coding",
    "prompt", "context window", "chain of thought",
    "deep learning", "computer vision", "nlp",
    "人工智能", "大模型", "推理", "具身智能", "开源模型",
    "深度学习", "自然语言", "计算机视觉",
]

# Weak titles indicating meta-commentary, not real events
_WEAK_TITLE_KW = [
    "not much happened", "slow news", "quiet day", "nothing to report",
    "no major", "week in review", "daily roundup", "daily digest",
    "this week in ai", "nothing new", "recap", "roundup",
]


def _is_strict_media_source(item: dict) -> bool:
    return item.get("source", "") in _STRICT_MEDIA_SOURCES


def _url_has_non_ai_path(url: str) -> bool:
    from urllib.parse import urlparse
    try:
        path = urlparse(url).path.lower()
        for prefix in _MEDIA_NON_AI_PATHS:
            if prefix in path:
                return True
    except Exception:
        pass
    return False


def _has_strong_ai_signal(full_text: str) -> bool:
    return any(kw in full_text for kw in _STRICT_AI_KEYWORDS)


def filter_items(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """Filter out noise items. Returns (kept, dropped).
    
    Both LLM path and fallback path use this function.
    """
    kept = []
    dropped = []

    for item in items:
        drop, reason = _should_filter(item)
        if drop:
            dropped.append({"title": item.get("title", "")[:80], "reason": reason})
            continue
        kept.append(item)

    return kept, dropped


def _should_filter(item: dict) -> tuple[bool, str]:
    """Return (should_filter, reason) if item should be excluded from the pipeline."""
    title = (item.get("title") or "").strip().lower()
    desc = (item.get("description") or item.get("summary") or "").strip().lower()
    url = (item.get("url") or "").lower()
    full_text = f"{title} {desc}"

    # Hard negative keywords
    for kw in _HARD_NEGATIVE:
        if kw in full_text:
            return True, f"hard_negative:{kw}"

    # Navigation links
    if title in _NAV_EXACT:
        return True, f"nav_drop:{title}"

    # URL path rejection
    from urllib.parse import urlparse
    try:
        path = urlparse(url).path.lower()
        for rp in _REJECT_URL:
            if path.startswith(rp):
                return True, f"reject_url:{rp}"
    except Exception:
        pass

    # Title too short
    if len(title) < 15:
        return True, "title_too_short"

    # Content too thin (unless high-priority keyword match)
    if len(desc) < _MIN_DESC_LEN and not item.get("hit_high_priority"):
        return True, "content_too_thin"

    # body_quality=none — no body text at all
    if item.get("body_quality") == "none":
        return True, "body_quality_none"

    # body_quality=title_only with very short content
    if item.get("body_quality") == "title_only":
        body_len = len(item.get("body_text") or item.get("description") or item.get("summary") or "")
        if body_len < 50 and not item.get("hit_high_priority"):
            return True, "body_quality_title_only_thin"

    # Single-source low-level with no corroboration
    source_level = item.get("source_level", "B")
    supporting = len(item.get("supporting_sources", []))
    if source_level in ("B", "C") and supporting == 0 and not item.get("hit_high_priority"):
        # Allow if from official/RSS with good content
        if item.get("source_type") not in ("official", "rss", "rss_freshrss", "rss_miniflux"):
            return True, "low_source_no_corroboration"

    # GitHub repos with very low stars
    if item.get("source") == "GitHub Trending" and item.get("stars", 0) < 10:
        return True, "github_low_stars"

    # HuggingFace models with zero engagement
    if item.get("source") == "HuggingFace Models":
        if item.get("downloads", 0) == 0 and item.get("likes", 0) == 0:
            return True, "hf_zero_engagement"

    # HF without pipeline and low downloads
    if item.get("source") == "HuggingFace Models":
        pipeline = (item.get("pipeline") or "").strip()
        if not pipeline and item.get("downloads", 0) < 100:
            return True, "hf_low_quality"

    # Strict media source AI relevance gate
    if _is_strict_media_source(item):
        if _url_has_non_ai_path(url):
            return True, "media_non_ai_path"
        if not _has_strong_ai_signal(full_text):
            return True, "media_no_strong_ai"

    # General AI relevance (word-boundary matching for "ai" and "model")
    ai_signals = [
        "llm", "gpt", "claude", "gemini", "agent", "robot",
        "embodied", "vla", "diffusion", "transformer", "reasoning",
        "大模型", "推理", "具身智能", "开源模型",
        "nvidia", "deepseek", "llama", "grok", "openai", "anthropic",
        "deepmind", "mcp", "rag", "inference", "benchmark", "coding",
        "multimodal", "foundation model", "world model",
        "machine learning", "reinforcement learning", "neural network",
        "comfyui", "stable diffusion", "midjourney", "huggingface",
    ]
    if not any(s in full_text for s in ai_signals) and not re.search(r'\b(?:ai|model)s?\b', full_text, re.IGNORECASE):
        return True, "no_ai_relevance"

    # Weak title meta-commentary
    if any(kw in title for kw in _WEAK_TITLE_KW):
        return True, "weak_title_meta"

    # Community from non-community sources
    if item.get("is_community_signal") and item.get("source") in _CONFIG.get("non_community_sources", []):
        item["is_community_signal"] = False

    return False, ""
```

- [ ] **Step 2: Create test file for noise_filter**

```python
# tests/test_noise_filter.py
import sys
sys.path.insert(0, "scripts")
from noise_filter import filter_items, _should_filter

def test_hard_negative():
    item = {"title": "New AirPods Pro announced", "description": "Apple announced new AirPods", "url": "", "source_level": "A"}
    drop, reason = _should_filter(item)
    assert drop, f"Should filter AirPods: {reason}"
    assert "hard_negative" in reason

def test_no_ai_relevance():
    item = {"title": "Business model innovation in 2026", "description": "Strategies for certain outcomes", "url": "", "source_level": "B"}
    drop, reason = _should_filter(item)
    assert drop, f"Should filter non-AI: {reason}"
    assert reason == "no_ai_relevance"

def test_ai_article_passes():
    item = {"title": "OpenAI announces GPT-5.5 with major improvements", "description": "GPT-5.5 shows significant advances in reasoning and multimodal AI capabilities", "url": "https://example.com/gpt55", "source_level": "A", "body_quality": "full"}
    drop, reason = _should_filter(item)
    assert not drop, f"Should pass AI article: {reason}"

def test_body_quality_none_filtered():
    item = {"title": "New AI model released today with great improvements", "description": "x" * 60, "url": "", "source_level": "B", "body_quality": "none"}
    drop, reason = _should_filter(item)
    assert drop, f"Should filter body_quality=none: {reason}"

def test_title_only_thin_filtered():
    item = {"title": "New AI model released today with great improvements", "description": "short", "url": "", "source_level": "B", "body_quality": "title_only"}
    drop, reason = _should_filter(item)
    assert drop, f"Should filter thin title_only: {reason}"

def test_weak_title_filtered():
    item = {"title": "Not much happened today in AI", "description": "x" * 100, "url": "", "source_level": "A", "body_quality": "full"}
    drop, reason = _should_filter(item)
    assert drop, f"Should filter weak title: {reason}"

def test_filter_items_returns_kept_and_dropped():
    items = [
        {"title": "GPT-5.5 released with new capabilities for AI research", "description": "x" * 100, "url": "", "source_level": "A", "body_quality": "full"},
        {"title": "New AirPods Pro launched", "description": "Apple launched new AirPods", "url": "", "source_level": "A"},
    ]
    kept, dropped = filter_items(items)
    assert len(kept) == 1, f"Should keep 1, got {len(kept)}"
    assert len(dropped) == 1, f"Should drop 1, got {len(dropped)}"
```

- [ ] **Step 3: Run tests to verify**

Run: `cd /root/.openclaw/skills/ai-daily-brief && python3 -m pytest tests/test_noise_filter.py -v`
Expected: All tests pass

---

### Task 2: Refactor rank_items.py

**Files:**
- Modify: `scripts/rank_items.py`

- [ ] **Step 1: Add `score_items()` function**

Add a new function that computes scores without doing Top 5 selection:

```python
def score_items(items: list[dict]) -> list[dict]:
    """Score all items without selection or hard gates.
    
    Returns items with _scores, _cat_total, _top5_total, _paper_priority, _is_embodied fields.
    Used by fallback path and as input to event_merge.
    """
    for item in items:
        cat_scores = {
            "freshness": round(_compute_freshness(item), 3),
            "source": round(_compute_source_score(item), 3),
            "impact": round(_compute_impact(item), 3),
            "novelty": round(_compute_novelty(item), 3),
            "community_signal": round(_compute_community_signal(item), 3),
        }
        cat_total = round(sum(
            _CAT_WEIGHTS.get(k, 0.25) * v
            for k, v in cat_scores.items()
        ), 3)
        top5_total = round(sum(
            _TOP5_WEIGHTS.get(k, 0.25) * v
            for k, v in cat_scores.items()
        ), 3)

        item["_scores"] = cat_scores
        item["_cat_total"] = cat_total
        item["_top5_total"] = top5_total
        item["_paper_priority"] = _compute_paper_priority(item)
        item["_is_embodied"] = _is_embodied_ai(item)

    return items
```

- [ ] **Step 2: Add `rank_items_fallback()` function**

Add a fallback ranking function with relaxed thresholds:

```python
def rank_items_fallback(items: list[dict], threshold: float = 0.55) -> dict:
    """Score and rank items with relaxed thresholds for fallback path.
    
    Returns same format as the old rank_items() for compatibility.
    """
    # Load fallback thresholds
    fallback = _CONFIG.get("fallback_thresholds", {})
    top_news_threshold = fallback.get("top_news", threshold)
    min_impact = fallback.get("min_impact", 0.50)
    min_source = fallback.get("min_source", 0.45)
    normal_include = fallback.get("normal_include", 0.40)
    community_include = fallback.get("community_include", 0.35)
    
    scored = score_items(items)
    
    top_items = []
    category_items = []
    community_items = []
    
    for item in scored:
        cat_total = item.get("_cat_total", 0)
        is_community = item.get("is_community_signal", False)
        
        # Relaxed Top 5 gate
        if cat_total >= top_news_threshold:
            impact = item.get("_scores", {}).get("impact", 0)
            source = item.get("_scores", {}).get("source", 0)
            if impact >= min_impact and source >= min_source:
                top_items.append(item)
                continue
        
        if is_community and item.get("source") not in _NON_COMMUNITY_SOURCES:
            if cat_total >= community_include:
                community_items.append(item)
                continue
        
        if cat_total >= normal_include:
            category_items.append(item)
    
    # Sort each list
    top_items.sort(key=lambda x: x.get("_top5_total", 0), reverse=True)
    category_items.sort(key=lambda x: x.get("_cat_total", 0), reverse=True)
    community_items.sort(key=lambda x: x.get("_cat_total", 0), reverse=True)
    
    # Limit top to 5
    top_items = top_items[:5]
    
    return {
        "top_items": top_items,
        "category_items": category_items,
        "community_items": community_items,
        "all_scored": scored,
        "dropped": [],
    }
```

- [ ] **Step 3: Keep the existing `rank_items()` function**

Keep the existing `rank_items()` function intact for backward compatibility. It will still be used if someone runs `rank_items.py` directly. The new `score_items()` and `rank_items_fallback()` are the primary API for `run_daily_brief.py`.

- [ ] **Step 4: Add fallback_thresholds to scoring.yaml**

Append to `config/scoring.yaml`:

```yaml
# ============================================================
# Fallback thresholds — used when LLM is unavailable
# More permissive than main thresholds to ensure enough content
# ============================================================
fallback_thresholds:
  top_news: 0.55
  min_impact: 0.50
  min_source: 0.45
  normal_include: 0.40
  community_include: 0.35
```

- [ ] **Step 5: Test the new functions**

Run: `cd /root/.openclaw/skills/ai-daily-brief && python3 -c "import sys; sys.path.insert(0,'scripts'); from rank_items import score_items, rank_items_fallback; print('score_items and rank_items_fallback imported OK')"`

Expected: Import succeeds without error

---

### Task 3: Add rank_events_for_llm() to event_merge.py

**Files:**
- Modify: `scripts/event_merge.py`

- [ ] **Step 1: Add `rank_events_for_llm()` function**

Add this function after the existing `select_top_events()`:

```python
def rank_events_for_llm(events: list[dict], max_candidates: int = 50, debug: bool = False) -> list[dict]:
    """Rank events by priority for LLM candidate selection.
    
    Unlike select_top_events(), this does NOT apply hard gates.
    It sorts by priority and returns up to max_candidates events,
    excluding only obvious junk (weak titles, empty summaries).
    
    Used by the LLM path: all candidates go to LLM for selection.
    """
    _weak_title_kw = [
        "not much happened", "slow news", "quiet day", "nothing to report",
        "no major", "week in review", "daily roundup", "daily digest",
        "this week in ai", "nothing new", "recap", "roundup",
    ]
    
    event_priority = {
        "major_model_release": 100,
        "open_weight_model_release": 95,
        "major_robotics_release": 90,
        "major_infra_chip_update": 85,
        "major_funding_or_acquisition": 80,
        "major_policy_regulation": 75,
        "major_open_source_release": 72,
        "major_agent_or_coding_update": 70,
        "benchmark_breakthrough": 65,
        "api_model_update": 60,
        "pricing_change": 55,
        "major_safety_incident": 50,
        "major_dataset_benchmark": 40,
        "other": 10,
    }
    
    filtered = []
    for ev in events:
        # Only exclude truly empty or junk events
        summary = (ev.get("summary") or "").strip()
        if not summary or len(summary) < 10:
            continue
        if summary in ("无新内容，略。", "同第1条。", "无新内容，略"):
            continue
        title_lower = ev.get("event_title", "").lower()
        if any(kw in title_lower for kw in _weak_title_kw):
            continue
        
        # Compute ranking score
        base = event_priority.get(ev.get("event_type", "other"), 10)
        multiplier = 1.0
        if ev.get("event_confidence") == "high":
            multiplier *= 1.3
        if ev.get("verification_status") == "verified":
            multiplier *= 1.2
        if ev.get("source_count", 1) >= 3:
            multiplier *= 1.2
        if ev.get("body_quality") == "full":
            multiplier *= 1.1
        ev["_rank_score"] = round(base * multiplier, 1)
        filtered.append(ev)
    
    filtered.sort(key=lambda x: -x.get("_rank_score", 0))
    
    if debug:
        print(f"[event_merge] rank_events_for_llm: {len(events)} events -> {len(filtered)} after filtering, returning top {min(len(filtered), max_candidates)}", file=sys.stderr)
    
    return filtered[:max_candidates]
```

- [ ] **Step 2: Test the new function**

Run: `cd /root/.openclaw/skills/ai-daily-brief && python3 -c "
import sys; sys.path.insert(0, 'scripts')
from event_merge import rank_events_for_llm
events = [
    {'event_title': 'GPT-6 Launch', 'event_type': 'major_model_release', 'major_event': True,
     'summary': 'OpenAI launches GPT-6', 'source_count': 2, 'event_confidence': 'high', 'verification_status': 'verified', 'body_quality': 'full'},
    {'event_title': 'not much happened', 'event_type': 'other', 'major_event': False,
     'summary': 'Slow news day', 'source_count': 1, 'event_confidence': 'medium', 'verification_status': 'unverified', 'body_quality': 'partial'},
]
result = rank_events_for_llm(events, max_candidates=10)
assert len(result) == 1, f'Expected 1 event (weak title filtered), got {len(result)}'
print('rank_events_for_llm: PASS')
"`

Expected: 1 event (weak title filtered out)

---

### Task 4: Modify candidate_pack.py

**Files:**
- Modify: `scripts/candidate_pack.py`

- [ ] **Step 1: Change max_candidates default from 40 to 50**

Find `def build_candidate_pack(events: list[dict], date_prefix: str, max_candidates: int = 40)` and change to `max_candidates: int = 50`.

- [ ] **Step 2: Add `_rank_score` to candidate output**

In the `candidates.append({...})` block, add:

```python
"rank_score": event.get("_rank_score", 0),
```

This lets the LLM see the rule-based priority score as a reference.

---

### Task 5: Rewrite deepseek_editor_prompt.md

**Files:**
- Modify: `prompts/deepseek_editor_prompt.md`

- [ ] **Step 1: Replace the entire prompt content**

Replace the entire file content with:

```markdown
你是 AI 资讯日报主编。你的核心任务是判断哪些事件真正重要。

规则：
1. 只基于给定 candidate 中的信息，不编造外部事实。
2. Top 5 可以少于 5 条——宁可少选，不要凑数。
3. 以下类型的事件通常最重要：模型发布/更新、重大产业变动（合并/融资/政策）、具身智能突破、重要开源发布。
4. 把低价值内容（普通教程、营销通稿、会议预告、无关硬核论文）放入 low_priority_signals。
5. 不要把普通会议、摄影、硬件转售、营销稿件放进重点栏目。
6. `brief_summary` 要短（1-2 句中文，≤80 字）。
7. `full_summary` 要更完整（2-3 句中文，≤180 字）。
8. `why_important` 要具体——说清楚这件事影响谁、改变什么，不要写"某媒体最新动态"。
9. `trends` 只能引用最终入选的事件，不可引用 low_priority 中的事件。
10. 如果信息不足，标注 confidence=low，不要编造。
11. events 可以只引用 event_id，其他字段（source_name, published_date, url）会从候选包自动补充。
12. category 必须是以下之一：model_multimodal、product_application、open_source_dev、paper_research、infra_chip、industry_policy、community_signal、embodied_robotics。
13. 仔细阅读 body_excerpt——它是正文片段，帮助你判断内容质量和重要性。

输出格式（严格 JSON，不要用 ``` 包裹，不要解释）：

```json
{
  "top_events": [
    {
      "event_id": "<candidate中的event_id>",
      "category": "<model_multimodal|product_application|open_source_dev|paper_research|infra_chip|industry_policy|community_signal|embodied_robotics>",
      "brief_summary": "<1-2句中文，≤80字>",
      "full_summary": "<2-3句中文，≤180字>",
      "why_important": "<1句中文，说明为什么值得关注>",
      "confidence": "<high|medium|low>"
    }
  ],
  "sections": {
    "model_multimodal": [],
    "product_application": [],
    "open_source_dev": [],
    "paper_research": [],
    "infra_chip": [],
    "industry_policy": [],
    "community_signal": [],
    "embodied_robotics": []
  },
  "low_priority_signals": [
    {
      "event_id": "<candidate中的event_id>",
      "reason": "<为什么放入低优先级>"
    }
  ],
  "trends": [
    {
      "title": "<趋势标题，中文>",
      "evidence_event_ids": ["<event_id>"],
      "judgment": "<判断，中文>",
      "why_watch": "<值得关注的原因，中文>",
      "uncertainty": "<不确定性，中文>"
    }
  ],
  "editor_notes": [],
  "quality_warnings": []
}
```

sections 中每项格式与 top_events 相同。top_events 中已出现的事件不要重复出现在 sections 中。trends 最多 2 条。key 名用英文，值用中文。只输出纯 JSON。
```

---

### Task 6: Refactor run_daily_brief.py

**Files:**
- Modify: `scripts/run_daily_brief.py`

This is the largest task. It adds the LLM/fallback branching logic.

- [ ] **Step 1: Add noise_filter import**

Near the top of `run_daily_brief.py`, add:

```python
import sys
import os
SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)))
```

And in `_import_module()` function (already exists), no changes needed — we'll use it to import `noise_filter`.

- [ ] **Step 2: Add the LLM/fallback branching in `run_pipeline()`**

Find the section after "Step 3/5: Ranking items..." and replace it with the new flow. The key changes:

1. After dedup and article_extract, call `noise_filter.filter_items()` instead of `rank_items.rank_items()`
2. Then call `rank_items.score_items()` on the kept items
3. After event_merge, check `llm_backend`:
   - If LLM available: call `rank_events_for_llm()` → `candidate_pack(50)` → `deepseek_editor.run_editor()` → use LLM output
   - If LLM unavailable: call `rank_items_fallback()` → use fallback output, mark report as fallback

Here is the replacement for the Step 3 section (starting after article_extract and ending before Step 3.15):

```python
    # Step 3: Filter noise and score items
    print("[run_daily_brief] Step 3/5: Filtering and scoring...", file=sys.stderr)
    noise_mod = _import_module("noise_filter")
    kept_items, noise_dropped = noise_mod.filter_items(enriched_items)
    print(f"[run_daily_brief] Noise filtered: {len(noise_dropped)} dropped, {len(kept_items)} kept", file=sys.stderr)

    rank_mod = _import_module("rank_items")
    scored_items = rank_mod.score_items(kept_items)

    if debug:
        for d in noise_dropped[:10]:
            print(f"[debug]   NOISE [{d['reason']}]: {d['title']}", file=sys.stderr)

    # Community items are separated before scoring
    community_items = [i for i in scored_items if i.get("is_community_signal")]
    non_community_items = [i for i in scored_items if not i.get("is_community_signal")]
```

- [ ] **Step 3: Replace the Step 3.35 event_merge and subsequent steps**

After the event_merge step, add the LLM/fallback branching:

```python
    # Step 3.35: Event-level merge
    print("[run_daily_brief] Step 3.35/5: Merging items into events...", file=sys.stderr)
    event_mod = _import_module("event_merge")
    all_items_for_merge = scored_items + community_items
    if use_state:
        all_items_for_merge = _downgrade_state_repeats(all_items_for_merge, state_days, debug)
    all_events = event_mod.merge_items_to_events(all_items_for_merge, debug=debug)

    # Step 3.5: Build report — LLM path or fallback
    llm_available = bool(use_llm_editor and not skip_llm_editor and llm_backend != "none")

    if llm_available:
        # LLM path: send up to 50 events to LLM for selection and classification
        print("[run_daily_brief] Step 3.5/5: Building candidate pack for LLM...", file=sys.stderr)
        ranked_events = event_mod.rank_events_for_llm(all_events, max_candidates=50, debug=debug)
        candidate_pack = pack_mod.build_candidate_pack(
            ranked_events, date_prefix=report_end_time.strftime("%Y-%m-%d"), max_candidates=50
        )
        # LLM editor call logic (existing code handles openclaw/direct-deepseek/skill-managed-deepseek)
        # ... existing LLM editor code stays the same ...
    else:
        # Fallback path: use relaxed rule-based ranking
        print("[run_daily_brief] Step 3.5/5: LLM unavailable, using fallback ranking...", file=sys.stderr)
        ranked = rank_mod.rank_items_fallback(scored_items)
        # ... existing cross-day dedup, state check, etc. on ranked items ...
        # ... flag report as fallback ...
```

This is the most complex step. The key principle is: the existing LLM editor invocation code (openclaw/direct-deepseek/skill-managed-deepseek) stays the same, but the input changes from `ranked["top_items"] + ranked["category_items"]` to `ranked_events` from `rank_events_for_llm()`.

When the LLM call succeeds, use `llm_editor_results` for rendering just like before. When it fails or is unavailable, fall back to `rank_items_fallback()`.

- [ ] **Step 4: Verify pipeline runs with `--llm-backend none`**

Run: `cd /root/.openclaw/skills/ai-daily-brief && timeout 180 python3 scripts/run_daily_brief.py --lookback-hours 168 --llm-backend none 2>&1 | head -40`

Expected: Pipeline runs, shows "LLM unavailable, using fallback ranking", generates a report.

---

### Task 7: Modify render_report.py for LLM category support

**Files:**
- Modify: `scripts/render_report.py`

- [ ] **Step 1: Add LLM category mapping**

Near the top of render_report.py, add:

```python
_CATEGORY_MAP = {
    "model_multimodal": "llm",
    "product_application": "product",
    "open_source_dev": "open_source",
    "paper_research": "paper",
    "infra_chip": "infra",
    "industry_policy": "industry",
    "community_signal": "community",
    "embodied_robotics": "robotics",
}
```

- [ ] **Step 2: Modify item routing in `build_report()`**

In the section where items are routed to sections (the section that currently uses `_category_for_item()`), add a check for LLM-provided category:

For each item, check if it has a `category` field from LLM output. If so, use `_CATEGORY_MAP` to route it. Otherwise, fall back to `_category_for_item()`.

This is a minimal change — the existing `_category_for_item()` function stays as the fallback.

---

### Task 8: End-to-end testing

- [ ] **Step 1: Test `--llm-backend none` fallback path**

Run: `cd /root/.openclaw/skills/ai-daily-brief && timeout 240 python3 scripts/run_daily_brief.py --lookback-hours 168 --llm-backend none --debug 2>&1 | tail -50`

Expected: Pipeline completes, report generated, shows "fallback" in metadata.

- [ ] **Step 2: Verify noise_filter integration**

Check the debug output for "Noise filtered" line. Should show items dropped.

- [ ] **Step 3: Verify fallback ranking produces reasonable Top 5**

Check the report for Top 5 content. Should have more items than before due to lower thresholds.

- [ ] **Step 4: Test `--llm-backend skill-managed-deepseek` path**

This requires the DeepSeek API key. Test that the LLM path works end-to-end if credentials are available. If not, verify the fallback path activates correctly.

- [ ] **Step 5: Run audit**

Run: `cd /root/.openclaw/skills/ai-daily-brief && python3 scripts/audit_rendered_report.py --latest`

Expected: Audit passes with acceptable results.