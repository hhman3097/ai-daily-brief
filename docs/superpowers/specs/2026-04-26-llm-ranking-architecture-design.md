# AI Daily Brief 排序架构改造设计文档

## 日期：2026-04-26

## 1. 问题背景

当前管道的排序系统存在两个核心问题：

1. **Top 5 填不满**：双层硬门控（rank_items + event_merge）把大量合格条目过滤掉，实测经常只选到 3 条
2. **重要新闻上不去**：规则打分依赖关键词匹配和来源等级，无法理解语义重要性（如"Cohere 与 Aleph Alpha 合并"是产业级大事，但 impact 只有 0.40）

根本原因：规则打分系统无法判断"这件事到底重不重要"，只能看表面特征。

## 2. 设计决策

基于用户选择：
- LLM 角色：**完全替代规则排序**（规则只做降噪，LLM 负责重要性判断和 Top 5 选择）
- 调用方式：**单次全量调用**（最多 50 条候选，LLM 一次性选出 Top 5 + 栏目分类）
- 排序范围：**Top 5 + 栏目分类**
- 低质量过滤：去掉 body_quality=none、title_only<50字、单来源低等级无佐证、内容太薄等

## 3. 新管道流程

```
采集 → noise_filter(降噪) → 日期规范化 → 去重 → 正文提取
     → event_merge(只合并去重，不选Top5)
     → candidate_pack(扩大到50条)
     → LLM编辑器(选Top5 + 栏目分类)
     → 渲染

Fallback(LLM不可用): noise_filter → score_items(低门槛) → event_merge → 渲染(标注LLM不可用)
```

## 4. noise_filter 模块

### 4.1 功能

从 rank_items 中抽出降噪逻辑，独立为模块。LLM 路径和 fallback 路径共用。

### 4.2 过滤规则

| 规则 | 说明 | 当前来源 |
|------|------|----------|
| 硬负例关键词 | AirPods、Tim Cook、疫苗、碳纳米管等 | `_should_drop` 中 `_HARD_NEGATIVE` |
| 非AI内容 | 使用单词边界匹配的AI相关性检查 | `_should_drop` 中 `ai_signals` + `\b(?:ai\|model)s?\b` |
| 严格媒体源AI门控 | 严格媒体源(Ars Technica等)需强AI信号 | `_should_drop` 中严格媒体源逻辑 |
| 标题太短 | <15字符 | `title_too_short` |
| 内容太薄 | description<40字且无高优先级关键词 | `content_too_thin` |
| body_quality=none | 无正文 | 新增 |
| body_quality=title_only且内容<50字 | 只有标题和极短描述 | 新增 |
| 单来源低等级+无佐证 | source_level=B/C 且 supporting_sources=0 | 新增 |
| GitHub低星 | <10 stars | 已有 |
| HF零互动 | downloads=0 且 likes=0 | 已有 |
| 导航/产品URL | /product, /pricing, /about 等 | `_REJECT_URL` |
| 弱标题元描述 | "not much happened"、"slow news"、"roundup"等 | 已有 + event_merge 扩展 |

### 4.3 不过滤的条目

以下条目通过 noise_filter 进入候选池：

- body_quality=full 或 partial
- body_quality=title_open 但 >= 50 字
- 来自 S/A 级源的 title_only 条目
- 有 >=1 个佐证源的 B 级条目

### 4.4 输出

返回通过降噪的条目列表，每条带有 `_dropped: False`。被过滤的条目记录到 `dropped` 列表用于审计。

## 5. rank_items 重构

### 5.1 当前职责（删除）

- Top 5 选择和硬门控 → 删除
- `_top5_eligible` 门控 → 删除
- Top5 阈值筛选 → 删除

### 5.2 保留职责

- `_compute_impact()` → 保留，fallback 使用
- `_compute_source_score()` → 保留，fallback 使用
- `_compute_freshness()` → 保留，fallback 使用
- `_compute_novelty()` → 保留，fallback 使用
- `_compute_total()` → 保留，fallback 使用
- `_compute_paper_priority()` → 保留，fallback 使用

### 5.3 新接口

```python
def score_items(items: list[dict]) -> list[dict]:
    """为每个条目计算分数，返回带 _scores, _cat_total 等字段的列表。
    不做 Top 5 选择，不做硬门控。"""
    ...

def rank_items_fallback(items: list[dict], threshold: float = 0.55) -> dict:
    """Fallback 排序：低门槛版本，LLM 不可用时使用。
    返回 {top_items, category_items, community_items, all_scored, dropped}"""
    ...
```

### 5.4 Fallback 阈值

```yaml
fallback_thresholds:
  top_news: 0.55          # 当前 0.73
  min_impact: 0.50        # 当前 0.65
  min_source: 0.45        # 当前 0.60
  normal_include: 0.40    # 当前 0.55
  community_include: 0.35  # 当前 0.50
```

## 6. event_merge 重构

### 6.1 `merge_items_to_events()` — 不变

合并逻辑保持不变。

### 6.2 `select_top_events()` — 重构

**当前行为**：6 层硬门控 + 优先级排序 + 多样性限制 → 返回最多 5 条

**新行为**：
- LLM 路径：**去掉 `select_top_events()` 调用**。所有合并后的事件按优先级排序，交给 candidate_pack → LLM 选择
- Fallback 路径：保留简化版 `select_top_events()`，使用回退机制（已有两级回退），门槛降低

```python
def rank_events_for_llm(events: list[dict], max_candidates: int = 50) -> list[dict]:
    """按优先级排序所有事件，不硬门控，返回前 max_candidates 条供 LLM 选择。"""
    event_priority = { ... }  # 同当前
    for ev in events:
        # 只排除明显的垃圾
        title_lower = ev.get("event_title", "").lower()
        if any(kw in title_lower for kw in _weak_title_kw):
            continue
        summary = (ev.get("summary") or "").strip()
        if not summary or len(summary) < 15:
            continue
        if summary in ("无新内容，略。", "同第1条。", "无新内容，略"):
            continue
        ev["_rank_priority"] = event_priority.get(ev.get("event_type", "other"), 10)
        # 乘以置信度和来源数乘子
        multiplier = 1.0
        if ev.get("event_confidence") == "high": multiplier *= 1.3
        if ev.get("verification_status") == "verified": multiplier *= 1.2
        if ev.get("source_count", 1) >= 3: multiplier *= 1.2
        if ev.get("body_quality") == "full": multiplier *= 1.1
        ev["_rank_score"] = ev["_rank_priority"] * multiplier
    events.sort(key=lambda x: -x.get("_rank_score", 0))
    return events[:max_candidates]
```

### 6.3 `_is_major_event` 和 `_classify_event_type` — 保留

这些仍然用于 Fallback 路径和 candidate_pack 的 `event_type_hint` 字段。

## 7. candidate_pack 扩大

### 7.1 变更

- `max_candidates` 从 40 提升到 50
- 不再依赖 rank_items 的 top_items/category_items 分类，而是从 `rank_events_for_llm` 的输出中取前 50 条
- `event_type_hint` 和 `category_hint` 仍然从规则分类中取（LLM 可以参考但可以覆盖）

### 7.2 新增字段

在 candidate_pack 中为每条候选新增 `body_excerpt` 字段（最多 600 字），让 LLM 能看到正文片段。当前 `_body_excerpt()` 已经实现了这个功能。

## 8. LLM 编辑器 Prompt 改版

### 8.1 核心任务变化

| 当前 | 新版 |
|------|------|
| "你是 AI 资讯日报编辑。你的任务不是翻译标题，而是判断哪些事件值得进入日报。" | "你是 AI 资讯日报主编。你的核心任务是判断哪些事件真正重要。Top 5 可以少于 5 条，不要凑数。" |

### 8.2 新增指令

1. 明确要求 LLM 从候选中选择 Top 5 + 8 栏目分类
2. 增加 `category` 字段要求（LLM 自己分类）
3. `brief_summary` 和 `full_summary` 仍然要求中文
4. `why_important` 强调要具体，不要模板化
5. 增加 `low_priority_signals` 的 reason 要求（为什么低优先级）
6. 强调"不要凑数"

### 8.3 输入格式

每条候选包含：
```json
{
  "event_id": "abc123",
  "title": "中文标题",
  "original_title": "English Title",
  "source_name": "TechCrunch AI",
  "published_date": "2026-04-26",
  "url": "https://...",
  "category_hint": "llm",
  "event_type_hint": "major_model_release",
  "summary_hint": "简短摘要...",
  "body_excerpt": "正文前600字...",
  "major_event": true,
  "event_confidence": "high"
}
```

### 8.4 输出格式

同当前，增加 `category` 字段。

## 9. run_daily_brief.py 重构

### 9.1 新流程

```python
# Step 1: 采集 (不变)
raw_items = collect_sources(...)

# Step 2: 日期规范化 (不变) + 去重 (不变) + 正文提取 (不变)

# Step 3: 降噪 (新模块)
filtered_items, dropped = noise_filter.filter(raw_items=deduped_items)

# Step 4: 评分 (fallback 用，LLM 路径也计算用于排序)
scored_items = rank_items.score_items(filtered_items)

# Step 5: event_merge (只合并，不选Top5)
all_events = event_merge.merge_items_to_events(
    scored_items + community_items, debug=debug
)

# Step 6: 分支
if llm_backend != "none":
    # LLM 路径
    ranked_events = event_merge.rank_events_for_llm(all_events, max_candidates=50)
    candidate_pack = candidate_pack.build_candidate_pack(ranked_events, ...)
    llm_result = deepseek_editor.run_editor(candidate_pack, ...)
    if llm_result["meta"]["llm_call_success"]:
        # 用 LLM 结果渲染
        top_items = hydrate_top_events(llm_result, candidate_pack)
        section_items = hydrate_sections(llm_result, candidate_pack)
    else:
        # LLM 调用失败，fallback
        ranked = rank_items.rank_items_fallback(scored_items, threshold=0.55)
        top_items = ranked["top_items"]
        section_items = categorized_from_rules(ranked)
        report_meta["fallback_report"] = True
        report_meta["llm_error"] = llm_result["meta"]["llm_error"]
else:
    # Fallback 路径
    ranked = rank_items.rank_items_fallback(scored_items, threshold=0.55)
    top_items, section_items = ...
    report_meta["fallback_report"] = True

# Step 7: 渲染 (不变)
report = render_report.build_report(top_items, section_items, ...)
```

### 9.2 报告元数据

```json
{
  "llm_editor_used": true/false,
  "llm_backend": "skill-managed-deepseek",
  "llm_call_success": true/false,
  "fallback_report": true/false,
  "llm_model": "deepseek-v4-pro",
  "llm_error": ""
}
```

Fallback 时报告头部标注：
> ⚠️ **本期报告 LLM 编辑不可用，由规则 fallback 生成。**

## 10. render_report.py 变更

### 10.1 栏目分类来源

| 当前 | 新版 |
|------|------|
| 全部由 `_category_for_item()` 规则分类 | LLM 路径：优先用 LLM 返回的 `category` 字段 |
| | Fallback 路径：继续用 `_category_for_item()` |

### 10.2 分类映射

LLM 返回的 category 字段与栏目名的映射：

```python
CATEGORY_TO_SECTION = {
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

### 10.3 不变

- 摘要渲染逻辑
- 中文标题生成
- 趋势渲染
- 审计逻辑

## 11. scoring.yaml 变更

新增 fallback 段：

```yaml
fallback_thresholds:
  top_news: 0.55
  min_impact: 0.50
  min_source: 0.45
  normal_include: 0.40
  community_include: 0.35
```

当前阈值段保留，LLM 路径不使用这些阈值。

## 12. 风险与缓解

| 风险 | 缓解 |
|------|------|
| LLM 幻觉（编造事件） | candidate_pack 只传 event_id，hydration 时从候选池补全，LLM 无法编造不存在的事件 |
| LLM 分类错误 | category_hint 作为参考提供给 LLM，LLM 可以覆盖但需要合理性 |
| LLM 调用失败 | fallback 路径用简化规则排序，报告标注"LLM 不可用" |
| LLM 成本 | 单次调用约 50 条候选，DeepSeek V4 Pro 约 2000-4000 输入 token，输出约 3000-5000 token。单次成本约 ¥0.1-0.3 |
| 候选池过大影响 LLM 效果 | 限制 50 条，按优先级排序，确保重要事件在前 |

## 13. 实施顺序

1. 新建 `noise_filter.py`，从 `rank_items.py` 抽出降噪逻辑
2. 重构 `rank_items.py`，保留打分函数，删除 Top5 选择，新增 `score_items()` 和 `rank_items_fallback()`
3. 修改 `event_merge.py`，新增 `rank_events_for_llm()`，修改 `select_top_events()` 为 fallback 版本
4. 修改 `candidate_pack.py`，max_candidates 提升到 50
5. 改版 `deepseek_editor_prompt.md`
6. 修改 `deepseek_editor.py`，适配新 prompt
7. 重构 `run_daily_brief.py` 主流程，增加 LLM/fallback 分支
8. 修改 `render_report.py`，支持 LLM category 字段
9. 更新 `scoring.yaml`，增加 fallback 段
10. 端到端测试