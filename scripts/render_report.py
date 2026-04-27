#!/usr/bin/env python3
"""
Render the daily brief Markdown report from ranked items.
Generates both brief (Discord-friendly) and full versions.

Brief: merged sections, 3-5 items per section, ~1200-2500 chars
Full:  detailed sections, 8-10 items max, longer summaries
"""
import os
import sys
import json
import yaml
import re
from datetime import datetime, timezone
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS_DIR = os.path.join(SKILL_DIR, "reports")
CONFIG_DIR = os.path.join(SKILL_DIR, "config")

_LLM_SECTION_TITLES = {
    "大模型": "🧠 大模型与基础模型",
    "智能体": "🤖 智能体与编码助手",
    "研究": "🔬 研究与基准",
    "产业": "🏢 产业与商业",
    "政策": "📜 政策与安全",
    "开源": "💻 开源与社区项目",
    "机器人": "🤖 机器人与具身智能",
    "社区": "🔗 社区与讨论",
}


def _editor_meta_comment(meta: dict) -> str:
    return f"<!-- REPORT_META: {json.dumps(meta, ensure_ascii=False)} -->"

# Load embodied AI keywords for strict filtering
def _load_embodied_kw() -> list[str]:
    path = os.path.join(CONFIG_DIR, "scoring.yaml")
    if os.path.exists(path):
        with open(path) as f:
            cfg = yaml.safe_load(f) or {}
        return [k.lower() for k in cfg.get("embodied_ai_keywords", [])]
    return []

_EMBODIED_KW = _load_embodied_kw()


def _is_embodied(item: dict) -> bool:
    """Strict embodied AI check — only title+description, NOT source-level tags."""
    title = (item.get("title") or "").lower()
    desc = (item.get("description") or item.get("summary") or "").lower()
    full_text = f"{title} {desc}"

    strong_kw = {
        "vla", "vision-language-action", "robot foundation model",
        "embodied ai", "humanoid robot", "dexterous manipulation",
        "sim-to-real", "imitation learning", "robot learning",
        "openvla", "groot", "pi0", "pi0.5", "π0",
        "droid", "aloha", "libero", "open x-embodiment",
        "isaac lab", "mujoco", "lerobot", "robot", "world model",
        "physical ai", "autonomous driving", "ads 5", "ads5", "自动驾驶", "智驾",
    }
    has_strong = any(kw in full_text for kw in strong_kw)
    match_count = sum(1 for kw in _EMBODIED_KW if kw.lower() in full_text)
    return has_strong or match_count >= 2


# ---- Chinese title & summary generation ----

# Known entity Chinese names
_CN_NAMES = {
    "gpt-5.5": "GPT-5.5", "gpt-5": "GPT-5", "gpt-4": "GPT-4",
    "claude": "Claude", "gemini": "Gemini", "llama": "Llama",
    "deepseek": "DeepSeek", "deepseek-v4": "DeepSeek-V4",
    "deepseek-v3": "DeepSeek-V3", "deepseek-r1": "DeepSeek-R1",
    "qwen": "Qwen", "grok": "Grok", "mistral": "Mistral",
    "mythos": "Mythos", "sam 3.1": "SAM 3.1", "sam 3": "SAM 3",
    "segment anything": "Segment Anything",
    "blackwell": "Blackwell", "mtia": "MTIA", "tpu": "TPU",
    "pi0": "π0", "openvla": "OpenVLA", "groot": "GR00T",
    "openai": "OpenAI", "anthropic": "Anthropic",
    "google deepmind": "Google DeepMind", "deepmind": "DeepMind",
    "meta": "Meta", "meta ai": "Meta AI", "nvidia": "NVIDIA",
    "xai": "xAI", "huggingface": "HuggingFace",
    "alibaba": "阿里巴巴", "qwen team": "Qwen团队",
    "physical intelligence": "Physical Intelligence",
}


def _generate_chinese_title(item: dict) -> str:
    """Generate a Chinese title from item metadata. Returns Chinese title."""
    title = item.get("title", "")
    title_lower = title.lower()
    source = item.get("source", "")
    stype = item.get("source_type", "web")
    desc = (item.get("description") or item.get("summary") or "")[:200]

    # ---- Papers ----
    if stype == "paper":
        area = _extract_research_area(title)
        # Try to extract method name from title
        method = _extract_method_name(title)
        if method:
            # Avoid double "方向" — area already contains "方向"
            if "方向" in area:
                return f"{method}：{area}新论文"
            return f"{method}：{area}方向新论文"
        if "方向" in area:
            return f"新论文：{area}研究"
        return f"新论文：{area}方向研究"

    # ---- Model releases ----
    model_name = _detect_model_name(title)
    # Skip model detection for non-model articles that mention company names in passing
    # e.g., "自动驾驶赛道DeepSeek" → about 轻舟智航, not DeepSeek model
    if model_name and model_name.lower() in ("deepseek",):
        if any(kw in title_lower for kw in ["自动驾驶", "赛道", "self-driving", "autonomous driving"]):
            model_name = None  # Don't treat as DeepSeek model news
    if model_name:
        if "preview" in title_lower:
            return f"{model_name} 发布预览版"
        if "release" in title_lower or "launch" in title_lower:
            return f"{model_name} 正式发布"
        if "connect" in title_lower:
            return f"{model_name} 推出应用连接功能"
        if "update" in title_lower:
            return f"{model_name} 获得重要更新"
        if "beat" in title_lower or "outperform" in title_lower:
            return f"{model_name} 基准测试表现亮眼"
        if "open" in title_lower and ("source" in title_lower or "weight" in title_lower):
            return f"{model_name} 开源发布"
        # Generic model news
        return f"{model_name} 新动态"

    # ---- Funding / M&A ----
    # Skip if title is a survey/report (not actual investment)
    if any(kw in title_lower for kw in ["survey", "report:", "quarterly", "earnings"]):
        pass  # skip funding check, will fall through to default
    else:
        for kw, cn in [("invest", "投资"), ("funding", "融资"), ("raise", "融资"),
                        ("acquisition", "收购"), ("merge", "合并"), ("merging", "合并"), ("ipo", "IPO"),
                        ("pour", "投资"), ("pledge", "投资"), ("commit", "投资"),
                        ("valuation", "估值"), ("buy ", "收购")]:
            if kw in title_lower:
                # Try to extract amounts
                amount = ""
                if kw == "buy ":
                    amount = title_lower.split("buy ", 1)[-1].strip()[:30]
                else:
                    for m in ["billion", "million"]:
                        idx = title_lower.find(m)
                        if idx > 0:
                            amount = title_lower[max(0,idx-8):idx+len(m)].strip()
                            break
                cn_amount = _translate_amount(amount)
                org = _extract_org_name(title, source)
                action_cn = cn
                # Avoid duplicate: if org name matches action (e.g., "收购" + "收购")
                if org == action_cn:
                    org = _extract_org_name(title.replace("acquisition", "").replace("Acquisition", ""), source)
                # For merger/buy, try to extract target company
                partner = ""
                if kw in ("merge", "merging", "acquisition", "buy ", "buy"):
                    m = re.search(r'(?:merge|merging|acquisition|buy)\s+(?:with|of)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)', title)
                    if m:
                        partner = m.group(1).strip()
                if cn_amount and partner:
                    return f"{org}{action_cn}{partner}：{cn_amount}"
                if partner:
                    return f"{org}与{partner}{action_cn}"
                if cn_amount:
                    return f"{org}{action_cn}{cn_amount}"
                return f"{org}{action_cn}"

    # ---- Policy / Regulation / Controversy ----
    for kw in ["ban", "regulation", "policy", "law", "lawsuit", "theft", "accuse", "apologize"]:
        if kw in title_lower:
            org = _extract_org_name(title, source)
            if "ban" in title_lower:
                return f"{org}发布AI相关禁令"
            if "theft" in title_lower or "accuse" in title_lower:
                return f"{org}AI技术争议事件"
            if "apologize" in title_lower:
                return f"{org} AI安全争议与公开道歉"
            return f"{org} AI政策新动态"

    # ---- Chips / Infra ----
    for kw in ["chip", "gpu", "tpu", "cpu", "blackwell", "mtia", "inference",
               "tco", "token cost", "cost per token", "token price",
               "ai factory", "power-flexible", "power flexible", "energy grid"]:
        if kw in title_lower:
            org = _extract_org_name(title, source)
            return f"{org}发布芯片/算力新进展"

    # ---- Robotics ----
    for kw in ["robot", "humanoid", "vla", "embodied", "manipulation"]:
        if kw in title_lower:
            if "humanoid" in title_lower:
                return "人形机器人新进展"
            if "vla" in title_lower:
                return "VLA 视觉语言动作模型新研究"
            return "具身智能/机器人新进展"

    # ---- Tutorial / How-to ----
    for kw in ["how to", "how-to", "guide to", "get started", "introducing"]:
        if kw in title_lower:
            company = _extract_org_name(title, source)
            topic = _extract_specific_topic(title)
            if topic:
                return f"{company}{topic}教程/指南"
            # Extract the subject after "how to use" / "how to build" etc
            m = re.search(r'(?:how|guide)\s+to\s+(?:use|build|deploy|run|train|create|get started with)\s+(.+)', title_lower)
            if m:
                subject = m.group(1).strip().rstrip(".").rstrip("?")[:30]
                return f"{company}{subject}使用教程"
            return f"{company}发布新教程/指南"

    # ---- Product / Feature ----
    for kw in ["launch", "announce", "new feature", "preview"]:
        if kw in title_lower:
            # Skip if "launch" is used in past tense context ("since X launched")
            if kw == "launch" and ("since" in title_lower or "after" in title_lower):
                continue
            company = _extract_org_name(title, source)
            return f"{company}推出新产品/功能"

    # ---- Community signals ----
    if item.get("is_community_signal"):
        # Try to extract better Chinese description first
        topic = _extract_specific_topic(title)
        if topic:
            return f"社区热议：{topic}"
        return f"社区热议：{title[:40]}"

    # ---- GitHub / HF repo names (e.g., "owner/repo" or "HF: owner/model") ----
    if "/" in title:
        parts = title.split("/")
        if len(parts) >= 2:
            repo_name = parts[-1].strip()[:40]
            # Clean up common suffixes
            for suffix in ["-GGUF", "-Unsloth", "-MagicQuant", "-Hybrid", ".git"]:
                repo_name = repo_name.replace(suffix, "")
            if len(repo_name) > 3:
                if source == "GitHub Trending":
                    return f"GitHub热门仓库：{repo_name}"
                elif "HuggingFace" in source:
                    return f"HF模型：{repo_name}"

    # ---- Default: use source + specific topic description ----
    company = _extract_org_name(title, source)
    # If the article is NOT actually about this company (e.g., "自动驾驶赛道DeepSeek"
    # is about 轻舟智航, not DeepSeek), suppress the company name
    if company and company.lower() in ("deepseek",):
        if any(kw in title_lower for kw in ["自动驾驶", "赛道", "self-driving", "autonomous driving"]):
            company = None
    # Try to extract a meaningful phrase (not just a single keyword)
    specific_topic = _extract_specific_topic(title)
    if specific_topic:
        # If company is a generic fallback or suppressed, just use the topic
        if company in ("AI行业", None, ""):
            return specific_topic
        # Some topics start with "：", others need a space separator
        sep = "" if specific_topic.startswith("：") else " "
        return f"{company}{sep}{specific_topic}"
    return title[:60] + ("..." if len(title) > 60 else "")


def _extract_specific_topic(title: str) -> str:
    """Extract a short, specific Chinese topic description from title.
    Returns empty string if nothing specific found."""
    title_lower = title.lower()
    # Normalize: replace hyphens with spaces for keyword matching
    title_normalized = title_lower.replace("-", " ")

    # Specific action/topic phrases → Chinese
    phrase_map = [
        ("cut better deals", "：更强AI模型在交易中占优"),
        ("ai agents trade", "：AI Agent交易实验"),
        ("ai progress has been", "：AI进展评估"),
        ("million token context", "：百万token上下文窗口"),
        ("agents can actually use", "：Agent实用化进展"),
        ("benchmark", "基准测试表现优异"),
        ("beat", "性能超越前代"),
        ("outperform", "性能领先"),
        ("programmer job", "编程岗位变化"),
        ("open source", "开源发布"),
        ("open weight", "开放权重"),
        ("ban", "禁令相关"),
        ("regulation", "监管动态"),
        ("safety", "安全研究"),
        ("alignment", "对齐研究"),
        ("embodied", "具身智能研究"),
        ("humanoid", "人形机器人"),
        ("autonomous ai agent", "AI Agent自治化"),
        ("ai coding", "AI编程"),
        ("scaling how we build", "AI构建与测试扩展方案"),
        ("build and test", "AI构建与测试方案"),
        ("most advanced ai", "最先进AI进展"),
        ("rethinking", "新思路与方案"),
        ("transformers.js", "Transformers.js浏览器端AI"),
        ("chrome extension", "Chrome扩展"),
        ("national robotics", "全国机器人周活动"),
        ("telecom", "电信行业AI方案"),
        ("autonomous ai at scale", "大规模AI Agent部署"),
        ("from rtx to spark", "本地Agent AI方案"),
        ("rtx to spark", "本地Agent AI方案"),
        ("survey reveals", "行业调查报告"),
        ("showcase the future", "未来愿景展示"),
        ("committed", "追加投资"),
        ("collaborate", "产业合作"),
        ("partner", "产业合作"),
        ("copying american ai", "AI技术争议"),
        ("mass surveillance", "监控争议"),
        ("pentagon", "国防相关争议"),
        ("chinese open", "中国AI开源"),
        ("western lab", "西方AI技术动态"),
        ("future of ai is open", "AI开源与专有模式之争"),
        ("open and proprietary", "AI开源与专有模式"),
        ("blowing off steam", "AI数据中心能源优化"),
        ("how powerful", "AI基础设施灵活性"),
        ("secure by design", "安全设计理念"),
        ("from simulation to production", "机器人AI构建指南"),
        ("cybersecurity", "AI网络安全"),
        ("openness matters", "AI开放与安全讨论"),
        ("arabic llm", "阿拉伯语LLM评测"),
        ("leaderboard", "LLM排行榜"),
        ("making sense of", "AI应用新探索"),
        ("early universe", "AI天文探索"),
        ("自动驾驶赛道", "自动驾驶与物理AI进展"),
        ("轻舟智航", "自动驾驶与物理AI新方案"),
        ("most important tech destination", "东京科技峰会动态"),
        ("why tokyo", "东京科技峰会深度报道"),
        ("tumbler ridge", "AI安全争议与公开道歉"),
        ("four mtia chips", "MTIA芯片两年四代迭代"),
        ("scaling ai experiences", "AI体验规模化扩展"),
        ("test our most advanced", "AI测试与构建体系"),
        ("wuphf", "AI驱动的Markdown知识库"),
        ("a karpathy-style llm wiki", "Karpathy风格LLM知识库"),
        ("karpathy-style", "Karpathy风格LLM知识库"),
        ("sponsio", "去中心化AI评估平台"),
    ]
    for kw, cn in phrase_map:
        # Check both original and normalized (hyphen→space) text
        if kw in title_lower or kw in title_normalized:
            return cn

    # Fallback: check if this is a comparison/benchmark
    if any(kw in title_lower for kw in ["vs.", " vs ", "versus", "compar"]):
        return "对比评测"

    return ""


def _extract_method_name(title: str) -> str:
    """Extract method/model name from paper/product title (acronyms like VLA, MCP, TEMA)."""
    import re
    _stop_words = {
        "from", "the", "a", "an", "and", "or", "to", "for", "in", "with",
        "on", "is", "are", "was", "were", "be", "been", "being", "have",
        "has", "had", "do", "does", "did", "will", "shall", "may", "might",
        "can", "could", "should", "would", "of", "at", "by", "as", "but",
        "not", "no", "nor", "so", "if", "than", "too", "very", "just",
        "into", "onto", "upon", "over", "under", "above", "below",
        "about", "after", "before", "between", "this", "that", "these",
        "those", "it", "its", "we", "you", "he", "she", "they",
        "all", "each", "both", "few", "more", "most", "other", "some",
        "such", "only", "own", "same", "new", "our",
    }
    # Match ALL-CAPS acronyms of 3-8 letters
    m = re.match(r'^([A-Z]{3,8}(?:\s*\+?\s*[A-Z]{2,8})*)[:\s\-]', title.strip())
    if m:
        name = m.group(1).strip()
        if len(name) >= 3 and name.lower() not in _stop_words:
            return name
    # Check for "X: Y" pattern — only return if X looks like an acronym/method name,
    # not a generic English phrase (which should be handled by topic mapping instead)
    m = re.match(r'^([^:]+):\s', title.strip())
    if m:
        prefix = m.group(1).strip()
        words = prefix.split()
        content_words = [w for w in words if w.lower() not in _stop_words]
        # Only accept if it looks like a method name (1-2 words, not a full English phrase)
        if len(content_words) <= 2 and len(prefix) <= 30 and len(prefix) >= 2:
            return " ".join(content_words[:3])
    return ""


def _extract_org_name(title: str, source: str) -> str:
    """Extract the main organization/company name for Chinese title.
    Prefers actual subject companies over media outlet names."""
    title_lower = title.lower()
    # Priority order: more specific first
    org_map = [
        ("openai", "OpenAI"), ("anthropic", "Anthropic"),
        ("google deepmind", "Google DeepMind"), ("deepmind", "DeepMind"),
        ("google", "Google"), ("meta ai", "Meta AI"), ("meta", "Meta"),
        ("nvidia", "NVIDIA"), ("xai", "xAI"),
        ("deepseek", "DeepSeek"), ("qwen", "Qwen/阿里"),
        ("alibaba", "阿里巴巴"), ("mistral", "Mistral"),
        ("huggingface", "HuggingFace"), ("samsung", "三星"),
        ("apple", "Apple"), ("microsoft", "微软"),
        ("amazon", "Amazon"), ("intel", "Intel"), ("amd", "AMD"),
        ("figure ai", "Figure AI"), ("figure", "Figure"),
        ("boston dynamics", "波士顿动力"),
        ("physical intelligence", "Physical Intelligence"),
        ("tesla", "特斯拉"), ("unitree", "宇树"),
        ("cohere", "Cohere"), ("stability ai", "Stability AI"),
    ]
    for kw, cn in org_map:
        if kw in title_lower:
            return cn
    # If no company found in title, use source (but NOT media outlet names)
    media_outlets = {"the decoder", "techcrunch ai", "the verge ai", "ars technica ai",
                     "venturebeat ai", "mit technology review ai"}
    src_clean = source.replace(" Blog", "").replace(" AI", "").replace("News", "").strip()
    if source.lower() in media_outlets:
        # Try to extract real subject from title (not the media outlet)
        # Use first entity-like word sequence, not a generic topic
        topic = _extract_key_topic(title)
        # Don't return topic if it's too generic (single word like "Agent", "模型")
        if topic and len(topic) >= 2:
            # Check if a specific company/product name exists in the title
            for kw, cn_name in [("uae", "阿联酋"), ("china", "中国"), ("us ", "美国"),
                                ("eu ", "欧盟"), ("uk ", "英国"), ("japan", "日本"),
                                ("federal reserve", "美联储"), ("fed ", "美联储")]:
                if kw in title_lower:
                    return cn_name
            return topic
        return "AI行业"
    return src_clean[:20]


def _extract_key_topic(title: str) -> str:
    """Extract key topic phrase from title for the Chinese title."""
    title_lower = title.lower()
    topic_map = [
        ("model", "模型"), ("agent", "Agent"), ("benchmark", "基准测试"),
        ("open source", "开源"), ("dataset", "数据集"), ("training", "训练"),
        ("inference", "推理"), ("multimodal", "多模态"), ("coding", "编程"),
        ("safety", "安全"), ("alignment", "对齐"), ("reasoning", "推理"),
        ("fine-tun", "微调"), ("post-training", "后训练"),
        ("embodied", "具身智能"), ("humanoid", "人形机器人"),
        ("gpu", "GPU"), ("chip", "芯片"), ("tpu", "TPU"),
        ("api", "API"), ("app", "应用"), ("tool", "工具"),
        ("invest", "投资"), ("funding", "融资"), ("acquisition", "收购"),
        ("regulation", "监管"), ("policy", "政策"),
    ]
    for kw, cn in topic_map:
        if kw in title_lower:
            return cn
    return ""


def _translate_amount(amount_str: str) -> str:
    """Translate dollar amount to Chinese (e.g. '$40 billion' → '400亿美元')."""
    import re
    m = re.search(r'(\d+)', amount_str)
    if not m:
        return amount_str
    num = int(m.group(1))
    if "billion" in amount_str.lower():
        return f"{num * 10}亿美元" if num < 100 else f"${num}亿"
    elif "million" in amount_str.lower():
        return f"{num / 100:.1f}亿美元" if num >= 100 else f"{num}00万美元"
    return f"${amount_str}"

_KNOWN_MODELS = {
    "gpt-5.5": "OpenAI GPT-5.5",
    "gpt-5": "OpenAI GPT-5",
    "gpt-4": "OpenAI GPT-4",
    "claude": "Anthropic Claude",
    "gemini": "Google Gemini",
    "llama": "Meta Llama",
    "deepseek": "DeepSeek",
    "qwen": "Qwen",
    "grok": "xAI Grok",
    "mistral": "Mistral",
    "sam": "Meta SAM",
    "segment anything": "Meta SAM",
    "mythos": "Anthropic Mythos",
    "blackwell": "NVIDIA Blackwell",
    "tpu": "Google TPU",
    "mtia": "Meta MTIA",
    "pi0": "Physical Intelligence π0",
    "openvla": "OpenVLA",
    "groot": "NVIDIA GR00T",
}

_SUMMARY_FALLBACK = "当前仅能确认标题与来源信息，建议人工查看原文。"


def _contains_summary_noise(text: str) -> bool:
    lower = text.lower()
    noise_tokens = [
        "published april", "published ", " apr ", "matthias bastian",
        "in brief posted", "image credits", "posted:", "view bio",
        "linkedin profile", "register now", "follow", "back to articles",
    ]
    return any(tok in lower for tok in noise_tokens)


def _looks_english_fragment(text: str) -> bool:
    lower = text.lower().strip()
    if not lower:
        return False
    if re.search(r'[a-z]{4,}.*[。！？]$', lower) and sum(1 for c in text if '一' <= c <= '鿿') < 8:
        return True
    if re.search(r'(published|posted|image credits|apr \d{1,2}|matthias bastian)', lower):
        return True
    if re.search(r'\b[a-z]{4,}(?:\s+[a-z]{2,}){4,}\b', lower) and sum(1 for c in text if '一' <= c <= '鿿') < 12:
        return True
    return False


def clean_summary(text: str, item: dict | None = None, max_chars: int = 150) -> str:
    """Normalize a raw summary into a clean Chinese sentence."""
    text = _clean_description(text or "")
    text = re.sub(r'\b(?:Published|Posted)\s+[A-Z][a-z]+\s+\d{1,2}(?:,\s*\d{4})?', '', text, flags=re.I)
    text = re.sub(r'\b[A-Z][a-z]+\s+\d{1,2}\b', '', text)
    text = re.sub(r'\b(?:Matthias Bastian|Maximilian Schreiner)\b', '', text, flags=re.I)
    text = re.sub(r'Image Credits?:[^.。]*', '', text, flags=re.I)
    text = re.sub(r'In Brief Posted:[^.。]*', '', text, flags=re.I)
    text = re.sub(r'\b(?:View Bio|Updated?|Share this story)\b[^.。]*', '', text, flags=re.I)
    text = re.sub(r'\s+', ' ', text).strip(' .;:，；')

    if not text:
        return _SUMMARY_FALLBACK

    cjk_count = sum(1 for c in text if '一' <= c <= '鿿')
    if cjk_count >= 8 and not _contains_summary_noise(text):
        return _compress_summary(text.rstrip('。') + '。', max_chars=max_chars)

    if item:
        translated = _translate_english_summary(item)
        if translated:
            return _compress_summary(translated.rstrip('。') + '。', max_chars=max_chars)

    if _looks_english_fragment(text) or _contains_summary_noise(text):
        return _SUMMARY_FALLBACK

    return _compress_summary(text.rstrip('。') + '。', max_chars=max_chars)


def _dedupe_sentences(sentences: list[str]) -> list[str]:
    seen = set()
    result = []
    for sentence in sentences:
        s = (sentence or "").strip().rstrip("。")
        if len(s) < 6:
            continue
        key = re.sub(r"\s+", "", s)
        if key in seen:
            continue
        seen.add(key)
        result.append(s + "。")
    return result


def _summary_observation(item: dict) -> str:
    title = (item.get("title") or "").lower()
    text = _item_text(item)
    event_type = item.get("event_type", "")
    if "deepseek" in title and "v4" in title:
        return "后续要看真实 API、开源节奏和国产算力适配是否同步落地。"
    if "gpt-5.5" in title and ("codex" in text or "nvidia" in text):
        return "仍需观察这类工作流自动化能力在真实工程环境中的稳定性与权限边界。"
    if "qwen3.6" in title:
        return "接下来要看公开 benchmark 优势能否稳定迁移到真实编码与低成本推理场景。"
    if "thinker cosmos" in title:
        return "关键不在单次演示，而在于平台能否持续吸引开发者和第三方应用进入。"
    if "the uae wants half its government run by autonomous ai agents" in title:
        return "真正挑战在于公共服务场景下的可靠性、责任归属和人工兜底机制。"
    if event_type == "major_policy_regulation":
        return "后续应关注政策细则、执行范围和对企业落地节奏的实际影响。"
    if event_type == "major_funding_or_acquisition":
        return "还要看交易完成后的整合进度，以及是否会改变原有产品路线。"
    if event_type == "major_robotics_release" or _is_embodied(item):
        return "后续重点是从演示验证走向真实部署时，开发门槛和系统稳定性是否同步改善。"
    if _is_strict_infra(item):
        return "后续应关注真实部署成本、供货节奏和可获得性，而不只是发布口径。"
    return ""


def _build_full_summary(item: dict, base_summary: str, top5: bool = False) -> str:
    title = (item.get("title") or "").lower()
    text = _item_text(item)
    event_type = item.get("event_type", "")
    custom_sentences: list[str] = []

    if "deepseek" in title and ("v4" in title or "million-token" in text or "million token" in text):
        custom_sentences = [
            "DeepSeek 预告 V4，核心卖点是百万 token 上下文，并明确指向长上下文 Agent 任务。",
            "这次讨论不只停留在模型参数或单项跑分，还把开源/API 可用性与国产算力适配放进同一条主线。",
            "这会直接影响企业私有部署、国内开发者选型，以及国产模型与国际头部模型的竞争节奏。",
            "后续需要观察正式开放节奏、真实调用成本和长上下文能力在生产场景中的稳定性。",
        ]
    elif "gpt-5.5" in title and ("codex" in text or "nvidia" in text):
        custom_sentences = [
            "OpenAI 相关更新把 GPT-5.5、Codex 工作流和 NVIDIA 推理基础设施放在同一个叙事里。",
            "它释放的信号不是单纯模型升级，而是代码 Agent 正在从补全工具走向工程工作流自动化。",
            "这也说明前沿模型能力与高端推理基础设施的绑定更紧，模型效果、成本和部署条件越来越难拆开看。",
            "后续要看这类能力在真实代码库中的稳定性、权限控制和交付效率是否能持续兑现。",
        ]
    elif "qwen3.6" in title:
        custom_sentences = [
            "Qwen3.6-27B 在多项代码 benchmark 中超过更大前代，重点不只是分数提升，而是小参数模型效率继续上探。",
            "这说明后训练、数据配比和推理效率优化，正在成为开源模型竞争中的关键变量。",
            "对开发者而言，这类进展会直接影响边缘部署、低成本推理和中型团队的开源模型选型。",
            "接下来要看 benchmark 优势能否稳定迁移到真实编码工作流与复杂任务场景。",
        ]
    elif "thinker cosmos" in title:
        custom_sentences = [
            "优必选发布 Thinker Cosmos，重点不是单个机器人演示，而是把人形机器人能力沉淀为开发者平台与生态接口。",
            "如果它能降低应用开发、调试和集成门槛，具身系统的价值就会从单机展示转向可复用的应用栈。",
            "这对机器人厂商、集成商和研究团队都很关键，因为真正的扩张瓶颈往往在开发门槛而不是单次展示效果。",
            "后续要看平台工具链、第三方接入情况，以及是否真的能形成持续的开发者生态。",
        ]
    elif "the uae wants half its government run by autonomous ai agents" in title:
        custom_sentences = [
            "阿联酋计划让自治型 AI Agent 参与大量政府流程，这已经不是普通产品更新，而是政府级自动化治理实验。",
            "其核心议题包括公共服务效率、责任划分、可靠性评估，以及高风险场景中的人工兜底机制。",
            "如果推进顺利，它可能成为国家级 Agent 治理与公共服务自动化的观察样本。",
            "真正值得跟踪的是试点范围、失败处置机制和公众服务场景中的风险控制设计。",
        ]

    if custom_sentences:
        max_chars = 250 if top5 else 180
        return clean_summary("".join(_dedupe_sentences(custom_sentences)), item, max_chars=max_chars)

    sentences = [base_summary]
    detail = ""
    if item.get("source_type") == "paper":
        area = _extract_research_area(item.get("title", ""))
        detail = f"它主要落在{area}方向，关注点更偏方法、实验结果和路线判断。"
    elif event_type in {"major_model_release", "open_weight_model_release", "api_model_update"} or _is_model_multimodal_item(item):
        detail = "关键信息通常落在模型能力、API 可用性、上下文长度、多模态能力或开源方式。"
    elif event_type == "major_agent_or_coding_update":
        detail = "它更像开发者工作流更新，重点要看工具链集成、自动化深度和可控性。"
    elif any(kw in text for kw in ["agent", "codex", "connector", "connect", "workflow", "developer", "coding"]):
        detail = "它更贴近开发者和自动化工作流，关注点在可接入性、工具链整合和真实使用门槛。"
    elif _is_strict_infra(item):
        detail = "这类信息的实际价值通常体现在训练或推理成本、供给能力和部署门槛上。"
    elif _is_strict_industry(item):
        detail = "它对产业面的意义通常不在单一产品，而在资本流向、监管边界或竞争格局变化。"
    elif _is_high_quality_open_source_item(item):
        detail = "对开发者而言，更需要关注其可复现性、部署成本和是否能真正进入现有工作流。"
    elif _is_embodied(item):
        detail = "它的重要性更多体现在机器人学习路线、系统集成难度和真实部署可行性上。"
    if detail:
        sentences.append(detail)
    observation = _summary_observation(item)
    if observation:
        sentences.append(observation)
    max_chars = 250 if top5 else 180
    return clean_summary("".join(_dedupe_sentences(sentences)), item, max_chars=max_chars)


def _is_low_value_product_noise(item: dict) -> bool:
    text = _item_text(item)
    weak_kw = [
        "photo contest", "what is a photo", "摄影", "照片真实性",
        "tokyo", "sushi tech", "summit", "strictlyvc", "活动预告",
        "mac mini", "ebay", "转售", "iclr时间检验奖",
    ]
    return any(kw in text for kw in weak_kw)


def _translate_english_summary(item: dict) -> str:
    """Heuristic English-to-Chinese condensation for common report items."""
    title = item.get("title", "")
    text = _item_text(item)
    event_type = item.get("event_type", "")
    title_lower = title.lower()

    if "deepseek" in title_lower and ("v4" in title_lower or "million-token" in text):
        return "DeepSeek 预告 V4，主打百万 token 上下文与 Agent 场景，且已进入开源与国产算力适配讨论。"
    if "gpt-5.5" in title_lower and ("codex" in text or "nvidia" in text):
        return "OpenAI 将 GPT-5.5 与 Codex 工作流及 NVIDIA 推理基础设施绑定，强化代码 Agent 的工程化落地。"
    if "qwen3.6" in title_lower or ("qwen" in title_lower and "benchmark" in text):
        return "Qwen3.6-27B 在多项代码基准上超过更大前代，显示小参数模型的效率与后训练路线仍在进步。"
    if "anthropic says stronger ai models cut better deals" in title_lower:
        return "Anthropic 让 69 个 AI Agent 在内部市场执行交易，结果显示更强模型能持续拿到更优成交条件。"
    if "claude is connecting directly" in title_lower or "connectors" in text:
        return "Claude 新增个人应用连接能力，可直接接入 Spotify、Uber Eats、TurboTax 等服务。"
    if "cohere" in title_lower and "aleph alpha" in title_lower:
        return "Cohere 计划整合 Aleph Alpha，主打主权 AI 与欧洲企业市场，交易仍待审批推进。"
    if "tokyo" in title_lower and "sushi tech" in text:
        return "这篇内容主要介绍东京 SusHi Tech 2026 的展区与议题安排，偏活动预告而非实质模型进展。"
    if "mac minis" in title_lower or "ebay" in title_lower:
        return "AI 带动高配 Mac mini 需求与缺货，二级市场出现明显溢价转售。"
    if "industrial-scale" in title_lower and "china" in title_lower:
        return "美国指控中国存在大规模 AI 技术窃取行为，中方回应为诽谤，事件指向 AI 产业竞争与安全摩擦。"
    if "photo contest" in title_lower or "what is a photo" in title_lower:
        return "该条围绕摄影真实性与图像边界争议展开，与模型能力更新关系较弱。"
    if "google invests in its first data center" in title_lower:
        return "Google 宣布在奥地利建设首个数据中心，继续扩展其在欧洲的 AI 与云基础设施布局。"
    if "block tech firms from taking us money" in title_lower:
        return "中国拟加强科技企业接受美国资本的审批要求，反映 AI 相关跨境投融资监管正在收紧。"
    if "musk vs. altman" in title_lower:
        return "围绕 OpenAI 与 xAI 的竞争和治理冲突持续升温，已从产品竞争外溢到舆论与制度层面。"
    if "comfyui hits $500m valuation" in title_lower:
        return "ComfyUI 估值升至 5 亿美元，反映生成式图像与视频工作流工具仍然受到资本关注。"
    if "sierra buys" in title_lower and "fragment" in title_lower:
        return "Sierra 收购 YC 孵化的 AI 初创 Fragment，交易金额未披露，延续企业 Agent 赛道整合趋势。"
    if "anthropic" in title_lower and "nec" in title_lower:
        return "Anthropic 与 NEC 合作扩展日本 AI 工程人才与企业落地体系，重点面向本地企业导入。"
    if "the uae wants half its government run by autonomous ai agents" in title_lower:
        return "阿联酋计划在两年内让半数政府流程由自治型 AI Agent 参与运行，属于国家级自动化治理实验。"
    if "thinker cosmos" in title_lower:
        return "优必选发布 Thinker Cosmos，试图把人形机器人开发从单机能力演示推进到开发者平台与生态建设。"

    model = _detect_model_name(title)
    if model and "benchmark" in text:
        return f"{model} 的最新进展主要围绕能力评测与模型效率提升。"
    if event_type == "major_funding_or_acquisition":
        return "当前可确认这是投融资或并购事件，具体条款仍建议结合原文核对。"
    if event_type == "major_policy_regulation":
        return "当前可确认这是政策或监管事件，重点影响相关市场准入与治理边界。"
    if event_type == "major_robotics_release":
        return "当前可确认这是具身或机器人方向更新，重点落在真实部署与平台化能力。"
    return ""


def _generate_chinese_summary(item: dict) -> str:
    """Generate a Chinese summary with key points extracted from the article body.

    Returns 2-3 bullet-style points in Chinese that capture the essential information:
    what happened, key details, and why it matters.
    """
    # Use LLM-generated Chinese summary if available
    cn_summary = item.get("_cn_summary", "")
    if cn_summary and len(cn_summary) > 10:
        return clean_summary(cn_summary, item, max_chars=150)

    title = item.get("title", "")
    source = item.get("source", "")
    stype = item.get("source_type", "web")
    desc = (item.get("description") or item.get("summary") or "").strip()
    url = item.get("url", "")
    bq = item.get("body_quality", "full")

    title_lower = title.lower()
    # Clean HTML/Markdown artifacts from description
    desc = _clean_description(desc)
    has_body = bool(desc) and desc.strip() != title.strip()

    # ---- Already-Chinese content: extract lead sentence ----
    cjk = sum(1 for c in desc if '一' <= c <= '鿿')
    if cjk > 30 and has_body:
        # Content is already Chinese (e.g., 量子位 RSS) — extract first informative segment
        # Build a summary from comma-separated phrases up to ~80 chars
        parts = re.split(r'[，,；;]', desc)
        result = ''
        for part in parts:
            part = part.strip()
            # Skip trivial parts and metadata fragments
            if len(part) < 5:
                continue
            if any(skip in part for skip in ['来源', '公众号', '发自', '扫码', '关注',
                                              '原文链接', '阅读原文', '查看原文']):
                continue
            combined = (result + '，' + part).strip('，')
            if len(combined) > 90:  # allow a bit more before truncation
                break
            result = combined
        if len(result) >= 20:
            return clean_summary(result + '。', item, max_chars=150)

        # Fallback: split on sentence-ending punctuation
        sentences = [s.strip() for s in re.split(r'[。！？\n]', desc) if len(s.strip()) > 10]
        for s in sentences:
            if any(skip in s for skip in ['来源', '公众号', '发自', '扫码', '关注',
                                           '原文链接', '阅读原文', '查看原文']):
                continue
            if len(s) >= 15:
                return clean_summary(s[:80].strip().rstrip('，,') + '。', item, max_chars=150)

        # Absolute fallback
        return clean_summary(desc[:80].strip().rstrip('，,') + '。', item, max_chars=150)

    # ---- Paper summary: extract method + result ----
    if stype == "paper" or "arxiv" in url.lower():
        parts = []
        area = _extract_research_area(title)
        parts.append(f"研究方向：{area}")
        if has_body and len(desc) > 50:
            # Extract key sentences from abstract
            key_info = _extract_key_sentences(desc, max_sentences=2)
            if key_info:
                parts.append(f"核心内容：{key_info}")
            else:
                parts.append(f"摘要：{desc[:120]}")
        else:
            parts.append("具体方法和实验结果详见原文")
        return clean_summary("。".join(parts) + "。", item, max_chars=150)

    # ---- Extract key sentences from body ----
    key_info = ""
    if has_body and len(desc) > 60:
        key_info = _extract_key_sentences(desc, max_sentences=2)
    if not key_info:
        key_info = desc[:150] if has_body else ""

    # ---- Build category-specific summary ----
    is_model = any(kw in title_lower for kw in
        ["gpt", "claude", "gemini", "llama", "deepseek", "qwen", "grok",
         "mistral", "mythos", "sam 3", "openvla", "diffusion", "transformer"])
    is_funding = any(kw in title_lower for kw in
        ["invest", "funding", "raise", "acquisition", "merge", "billion",
         "million", "valuation"])
    # Survey about investment trends ≠ actual investment news
    if is_funding and ("survey" in title_lower or "report:" in title_lower
                       or "quarterly" in title_lower or "earnings" in title_lower):
        is_funding = False
    is_chip = any(kw in title_lower for kw in
        ["chip", "gpu", "tpu", "cpu", "blackwell", "mtia", "inference server"])
    is_robot = any(kw in title_lower for kw in
        ["robot", "humanoid", "vla", "embodied", "manipulation", "groot", "pi0"])
    is_policy = any(kw in title_lower for kw in
        ["ban", "regulation", "policy", "law", "theft", "accuse", "antitrust"])
    is_product = any(kw in title_lower for kw in
        ["launch", "announce", "preview", "connect", "update", "release",
         "new feature", "app", "tool"])
    # Exclude: "since ChatGPT launched" → not a product launch
    if is_product and "launch" in title_lower and ("since" in title_lower or "after" in title_lower):
        is_product = False

    # Also fix: is_funding should check for non-model contexts
    if is_funding and ("outperform" in title_lower or "beat" in title_lower or "benchmark" in title_lower):
        is_funding = False
    # "billions" in chip/infra context (e.g., "Scaling for Billions") is about users, not money
    if is_funding and ("billion" in title_lower or "million" in title_lower):
        if any(kw in title_lower for kw in ["chip", "mtia", "gpu", "tpu", "cpu", "blackwell"]):
            is_funding = False
        if "$" not in title_lower and "dollar" not in title_lower:
            # "for Billions" without $ is likely users/scale, not investment
            if not any(kw in title_lower for kw in ["invest", "funding", "raise", "acquisition", "valuation"]):
                is_funding = False

    if is_model:
        if key_info:
            return clean_summary(key_info + "。", item, max_chars=150)
        model = _detect_model_name(title) or "模型"
        action = "新发布" if "release" in title_lower or "launch" in title_lower else \
                 "预览" if "preview" in title_lower else \
                 "更新" if "update" in title_lower else "动态"
        if bq == "title_only":
            return clean_summary(f"{model}{action}，当前仅能确认标题与来源信息，建议人工查看原文。", item, max_chars=150)
        return clean_summary(f"{model}{action}，当前仅能确认标题与来源信息，建议人工查看原文。", item, max_chars=150)

    if is_funding:
        parts = ["投融资动态"]
        if key_info:
            parts.append(key_info)
        return clean_summary("：".join(parts) + "。", item, max_chars=150)

    if is_chip:
        parts = ["芯片/算力进展"]
        if key_info:
            parts.append(key_info)
        return clean_summary("：".join(parts) + "。", item, max_chars=150)

    if is_robot:
        parts = ["具身智能/机器人新进展"]
        if key_info:
            parts.append(key_info)
        return clean_summary("：".join(parts) + "。", item, max_chars=150)

    if is_policy:
        parts = ["AI政策与监管动态"]
        if key_info:
            parts.append(key_info)
        return clean_summary("：".join(parts) + "。", item, max_chars=150)

    if is_product:
        parts = ["产品/功能更新"]
        if key_info:
            parts.append(key_info)
        return clean_summary("：".join(parts) + "。", item, max_chars=150)

    # Fallback: use extracted key info or raw description
    if key_info:
        return clean_summary(key_info + "。", item, max_chars=150)
    elif bq == "title_only" or not has_body:
        return _SUMMARY_FALLBACK
    else:
        return clean_summary(desc[:150] + ("..." if len(desc) > 150 else ""), item, max_chars=150)


def _render_summary(item: dict, mode: str = "brief", top5: bool = False) -> str:
    base_summary = (item.get("_cn_summary_full") or
                    item.get("_cn_summary_brief") or
                    item.get("_cn_summary", "") or
                    _generate_chinese_summary(item))
    if mode == "brief":
        return clean_summary(base_summary, item, max_chars=80)
    return _build_full_summary(item, base_summary, top5=top5)


def _clean_description(text: str) -> str:
    """Remove HTML tags, Markdown artifacts, and boilerplate from description text."""
    import re
    # Strip HTML tags
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'</?details[^>]*>', '', text)
    # Strip Markdown links: [text](url) → text
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    # Strip Markdown headers: ##, ###, etc.
    text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
    # Remove common boilerplate prefixes (The Decoder / media outlets)
    text = re.sub(r'(The\s+)?article\s+.*?\s+appeared\s+first\s+on\s+\S+\.?\s*', '', text, flags=re.IGNORECASE)
    text = re.sub(r'^This\s+(article|post|story)\s+.*?\.\s+', '', text, flags=re.IGNORECASE)
    # Remove "Back to Articles" prefix (HuggingFace)
    text = re.sub(r'^Back\s+to\s+Articles\s+', '', text, flags=re.IGNORECASE)
    # Remove dates: "Published April 25, 2026" or "Apr 25, 2026" or "April 25, 2026"
    _months = r'(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)'
    text = re.sub(rf'Published\s+{_months}\s+\d{{1,2}},\s+\d{{4}}', '', text, flags=re.IGNORECASE)
    text = re.sub(rf'{_months}\s+\d{{1,2}},\s+\d{{4}}', '', text, flags=re.IGNORECASE)
    # Remove HuggingFace engagement stats: "Update on GitHub Upvote XX +XX" or "Upvote XX +XX"
    text = re.sub(r'(?:Update\s+on\s+GitHub\s+)?Upvote\s+\d+\s+\+\d+', '', text, flags=re.IGNORECASE)
    # Remove "Community Article" badge
    text = re.sub(r'Community\s+Article\s*', '', text, flags=re.IGNORECASE)
    # Remove image captions: "| Image: Name / Source" or "| Image: ..."
    text = re.sub(r'\|\s*Image\s*:\s*[^.|]+[.]?\s*', '', text)
    # Remove author bylines: "Name Surname username Follow ..."
    text = re.sub(r'(?:\S+\s+\S+\s+)?\S+\s+Follow\s*', '', text)
    # Remove repeated short usernames (artifact of HF follower list cleanup):
    # sequences like "tiiuae tiiuae tiiuae" → single instance
    text = re.sub(r'\b(\S{3,15})\b(\s+\1\b){2,}', r'\1', text)
    # Remove LinkedIn byline: "Name View the LinkedIn Profile of Name"
    text = re.sub(r'View\s+the\s+LinkedIn\s+Profile\s+of\s+\S+\s+\S+', '', text, flags=re.IGNORECASE)
    # Remove GitHub release artifact lists
    text = re.sub(r'\*\*(?:macOS|Windows|Linux|Android|iOS)[^*]*(?:\*\*)?[\s\S]*?(\.tar\.gz|\.zip|\.apk|\.dmg|\.exe)\b', ' ', text)
    # Remove Markdown formatting: **bold**, *italic*, `code`
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)
    text = re.sub(r'\*([^*]+)\*', r'\1', text)
    # Remove GitHub artifact lists
    text = re.sub(r'-\s+\[[^\]]+\]\([^)]+\)', '', text)
    # Remove "Full Changelog" links
    text = re.sub(r'Full\s+Changelog[:\s]*\S*', '', text, flags=re.IGNORECASE)
    # ---- Chinese RSS metadata patterns (量子位, 机器之心, etc.) ----
    # Remove HTML img tags with Chinese content
    text = re.sub(r'<\s*img[^>]*>', '', text, flags=re.IGNORECASE)
    # Chinese reporter byline: "贾浩楠 2026-04-25 15:22:22 来源：量子位"
    text = re.sub(r'\S{1,4}\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+来源[：:]\s*\S+', '', text)
    # Chinese reporter credit: "一凡 发自 副驾寺" / "允中 发自 凹非寺"
    text = re.sub(r'\S{1,4}\s+发自\s+\S+', '', text)
    # "来源：量子位" / "来源：xxx" (standalone)
    text = re.sub(r'来源[：:]\s*\S+(?:\s*[|｜]\s*公众号\s*\S+)?', '', text)
    # "公众号 QbitAI" / "公众号 xxx"
    text = re.sub(r'公众号\s+\S+', '', text)
    # "智能车参考 | 公众号 AI4Auto"
    text = re.sub(r'\S+参考\s*[|｜]\s*公众号\s*\S+', '', text)
    # "量子位 | 公众号 QbitAI"
    text = re.sub(r'量子位\s*[|｜]\s*公众号\s*\S+', '', text)
    # Chinese timestamps: "2026-04-25 23:38:18" (standalone, not preceded by reporter name)
    text = re.sub(r'\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}', '', text)
    # Leading/trailing whitespace from removed patterns
    text = re.sub(r'^\s*[|｜]\s*', '', text)
    # Remove "发自 凹非寺" / "发自 副驾寺"
    text = re.sub(r'发自\s+\S+寺', '', text)

    # Collapse multiple newlines
    text = re.sub(r'\n{2,}', '\n', text)
    # Collapse multiple spaces
    text = re.sub(r'[ \t]{2,}', ' ', text)
    # Trim excessive whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def _extract_key_sentences(text: str, max_sentences: int = 2) -> str:
    """Extract the most informative sentences from a text.

    Prefers sentences with numbers, model names, or action verbs.
    Avoids sentences that are just context/background.
    """
    import re
    # Split into sentences
    sents = re.split(r'(?<=[.!?])\s+', text.strip())
    if not sents:
        return ""

    scored = []
    for s in sents:
        s = s.strip()
        if len(s) < 20:
            continue
        score = len(s) * 0.01  # base: longer = more info
        # Bonus for concrete information
        if re.search(r'\d+', s):
            score += 0.5  # numbers = concrete
        if re.search(r'\b(GPT|Claude|Gemini|Llama|DeepSeek|Qwen|Mistral|NVIDIA|OpenAI|Anthropic|Meta|Google)\b', s, re.I):
            score += 0.4  # named entity
        if re.search(r'\b(outperform|achieve|improve|reduce|increase|state-of-the-art|SOTA|first|new|launch|release)\b', s, re.I):
            score += 0.3  # action/significance
        if re.search(r'\b(we propose|we present|we introduce|we demonstrate|results show|experiments)\b', s, re.I):
            score += 0.3  # paper contribution
        # Penalty for low-info sentences
        if re.search(r'\b(however|nevertheless|furthermore|moreover|additionally|in this paper|in this work)\b', s, re.I):
            score -= 0.2  # filler/transition
        if len(s) > 200:
            score -= 0.3  # too long, less focused
        scored.append((score, s))

    scored.sort(key=lambda x: -x[0])
    top = [s for _, s in scored[:max_sentences]]
    return "；".join(top)


def _detect_model_name(title: str) -> Optional[str]:
    """Detect known model name from title."""
    title_lower = title.lower()
    for kw, name in sorted(_KNOWN_MODELS.items(), key=lambda x: -len(x[0])):
        if kw in title_lower:
            return name
    return None


def _extract_research_area(title: str) -> str:
    """Extract research area keywords from paper title."""
    areas = []
    area_kw = {
        "reasoning": "推理",
        "agent": "智能体",
        "multimodal": "多模态",
        "vision": "视觉",
        "video": "视频理解",
        "language": "语言",
        "generation": "生成",
        "retrieval": "检索",
        "detection": "检测",
        "segmentation": "分割",
        "tracking": "跟踪",
        "reinforcement": "强化学习",
        "supervised": "监督学习",
        "fine-tuning": "微调",
        "adaptation": "模型适配",
        "benchmark": "基准评测",
        "dataset": "数据集",
        "security": "安全",
        "safety": "安全",
        "alignment": "对齐",
        "attack": "攻击",
        "vulnerability": "漏洞",
        "quantization": "量化",
        "pruning": "剪枝",
        "distillation": "蒸馏",
        "inference": "推理",
        "training": "训练",
        "world model": "世界模型",
        "robot": "机器人",
        "embodied": "具身智能",
        "tool": "工具使用",
        "mcp": "MCP",
        "code": "代码",
    }
    title_lower = title.lower()
    for kw, cn in area_kw.items():
        if kw in title_lower:
            areas.append(cn)
    if areas:
        return "、".join(areas[:3])
    return "人工智能前沿方向"


def _item_text(item: dict) -> str:
    return f"{item.get('title', '')} {item.get('description') or item.get('summary') or ''}".lower()


def _has_model_name(text: str) -> bool:
    return any(kw in text for kw in [
        "gpt", "claude", "gemini", "deepseek", "qwen", "llama", "grok",
        "mistral", "sam 3", "segment anything", "openvla", "pi0", "diffusion",
    ])


def _is_robotics_paper(item: dict) -> bool:
    if item.get("source_type") != "paper":
        return False
    source = (item.get("source") or "").lower()
    text = _item_text(item)
    robotics_kw = [
        "robot", "robotics", "vla", "manipulation", "humanoid", "robot learning",
        "sim-to-real", "world model", "embodied", "openvla", "pi0", "mobile robot",
    ]
    return ("cs.ro" in source or "robot" in source) and any(kw in text for kw in robotics_kw)


def _is_model_multimodal_item(item: dict) -> bool:
    text = _item_text(item)
    title = (item.get("title") or "").lower()
    event_type = item.get("event_type", "")
    allowed_types = {
        "major_model_release", "open_weight_model_release", "api_model_update",
        "benchmark_breakthrough",
    }
    forbidden_kw = [
        "conference", "summit", "strictlyvc", "lineup", "lawsuit", "governance",
        "acquisition", "funding", "merge", "mac mini", "ebay", "photo contest",
        "photography", "camera", "auto show", "smart home", "aiot", "pet health",
        "home appliance", "anthropic and nec collaborate", "sierra buys",
        "uber cto", "tokyo", "sushi tech", "fragment", "cut better deals",
        "internal marketplace", "trade on behalf of employees",
    ]
    if any(kw in text for kw in forbidden_kw):
        return False
    if _is_robotics_paper(item):
        return False
    title_has_model_signal = _has_model_name(title) or any(kw in title for kw in [
        " model", "benchmark", "multimodal", "video generation", "image generation",
        "audio generation", "segment anything", "reasoning",
    ])
    if event_type in allowed_types and title_has_model_signal:
        return True
    if title_has_model_signal and any(kw in text for kw in [
        "model", "model card", "benchmark", "multimodal", "video generation",
        "image generation", "audio generation", "reasoning model",
    ]):
        return True
    return False


def _is_strict_infra(item: dict) -> bool:
    text = _item_text(item)
    if _is_model_multimodal_item(item) or _is_robotics_paper(item):
        return False
    if any(kw in text for kw in ["funding", "acquisition", "lawsuit", "conference", "mac mini", "ebay"]):
        return False
    infra_patterns = [
        r"\bgpu\b", r"\btpu\b", r"\bcpu\b", r"\bblackwell\b", r"\bmtia\b",
        r"datacenter", r"data center", r"inference server", r"training cluster",
        r"liquid cooling", r"interconnect", r"token cost", r"\bchip\b",
        r"semiconductor", r"\bgb200\b", r"\bgb300\b", r"\bh100\b", r"\bh200\b",
    ]
    return any(re.search(p, text) for p in infra_patterns)


def _is_strict_industry(item: dict) -> bool:
    text = _item_text(item)
    if _is_model_multimodal_item(item) or _is_robotics_paper(item) or _is_strict_infra(item):
        return False
    industry_patterns = [
        r"\bfunding\b", r"\bacquisition\b", r"\bmerge\b", r"\bvaluation\b", r"\binvest\b",
        r"\blawsuit\b", r"\bpolicy\b", r"\bregulation\b", r"\bgovernment\b", r"\bsovereign\b",
        r"\bprivacy\b", r"\bcopyright\b", r"\bcollaborate\b", r"\bpartnership\b",
        r"\bnec\b", r"\bfragment\b", r"\baltman\b", r"\bmusk\b",
    ]
    return any(re.search(p, text) for p in industry_patterns)


def _open_source_signals(item: dict) -> tuple[bool, int]:
    text = _item_text(item)
    title = (item.get("title") or "").lower()
    score = 0
    if any(kw in text for kw in ["ai", "llm", "agent", "model", "inference", "robot", "multimodal", "vla"]):
        score += 1
    if any(kw in text for kw in ["deploy", "deployment", "serving", "workflow", "toolchain", "fine-tun", "local model"]):
        score += 1
    if any(kw in title for kw in ["llama.cpp", "transformers", "vllm", "ollama", "lerobot", "openvla"]):
        score += 1
    m = re.search(r'star\s+(\d+(?:\.\d+)?)\s*([km]?)', text)
    stars = 0.0
    if m:
        stars = float(m.group(1))
        if m.group(2).lower() == "k":
            stars *= 1000
        elif m.group(2).lower() == "m":
            stars *= 1000000
    if stars >= 300 or any(kw in title for kw in ["llama.cpp", "transformers", "vllm", "ollama"]):
        score += 1
    return score >= 2, score


def _is_high_quality_open_source_item(item: dict) -> bool:
    text = _item_text(item)
    source = (item.get("source") or "").lower()
    title = (item.get("title") or "").lower()
    if any(kw in text for kw in ["zimaos", "mac mini", "ebay", "photo contest", "conference", "smart home", "aiot"]):
        return False
    if any(kw in text for kw in ["funding", "valuation", "acquisition", "merge", "lawsuit", "government"]):
        return False
    if "hacker news" in source:
        return False
    if not (
        "github" in source or "huggingface" in source or "github.com" in (item.get("url") or "").lower()
        or any(kw in title for kw in ["llama.cpp", "transformers", "vllm", "ollama", "lerobot"])
        or "open source" in text or "open-weight" in text or "open weight" in text
    ):
        return False
    return _open_source_signals(item)[0]


def _top5_reject_reason(item: dict) -> Optional[str]:
    event_type = item.get("event_type", "")
    allowed = {
        "major_model_release", "open_weight_model_release", "api_model_update",
        "major_agent_or_coding_update", "major_infra_chip_update",
        "major_funding_or_acquisition", "major_policy_regulation",
        "major_robotics_release", "major_open_source_release",
    }
    disallowed = {
        "smart_home_pr", "generic_aiot", "generic_event", "generic_conference",
        "generic_gadget", "generic_photo_media", "auto_show_marketing",
        "weak_company_pr",
    }
    if not item.get("is_merged_event") and not item.get("_from_event_merge"):
        return "not_merged_event"
    if item.get("major_event") is False:
        return "major_event_false"
    if event_type in disallowed:
        return f"disallowed_type:{event_type}"
    if event_type not in allowed:
        return f"non_major_type:{event_type or 'unknown'}"
    text = _item_text(item)
    if any(kw in text for kw in ["pet health", "smart home", "tuya", "conference", "photo contest", "mac mini", "ebay"]):
        return "weak_content_keyword"
    return None


# ---- "Why important" generation ----

_LOW_PRIORITY_MARKERS = [
    "当前仅能确认标题与来源信息",
    "暂未呈现足够多的新增细节",
    "建议结合原文判断",
    "信息价值有限",
]

def _why_important(item: dict) -> str:
    llm_why = item.get("why_important_cn") or item.get("why_important")
    if llm_why and not any(marker in llm_why for marker in _LOW_PRIORITY_MARKERS):
        return llm_why
    """Generate contextual importance justification."""
    text = _item_text(item)
    title = (item.get("title") or "").lower()
    event_type = item.get("event_type", "")
    if item.get("is_community_signal"):
        return "当前仅作为社区线索保留，尚不足以单独支撑稳定判断。"
    if "deepseek" in title and ("v4" in title or "million-token" in text):
        return "它把百万 token 上下文、开源/API 可用性和国产算力适配放在同一事件中，直接影响长上下文 Agent、企业私有部署和国内模型生态竞争。"
    if "gpt-5.5" in title and ("codex" in text or "nvidia" in text):
        return "这表明代码 Agent 正在从单点补全走向工程工作流自动化，同时也强化了前沿模型与高端推理基础设施的绑定关系。"
    if "qwen3.6" in title or ("qwen" in title and "benchmark" in text):
        return "小参数模型在代码基准上逼近或超过更大前代，说明模型效率和后训练路线正在成为开源模型竞争重点。"
    if "thinker cosmos" in title:
        return "如果其开发者平台能降低人形机器人应用开发门槛，将影响具身智能从单机演示走向生态化部署。"
    if "the uae wants half its government run by autonomous ai agents" in title:
        return "这是国家级 AI Agent 治理实验，值得观察其在可靠性、责任划分和公共服务自动化上的风险与收益。"
    if _is_robotics_paper(item) or event_type == "major_robotics_release" or _is_embodied(item):
        if "sim-to-real" in text:
            return "这条信息对应 sim-to-real 路线，直接关系机器人策略能否从仿真迁移到真实部署。"
        if "world model" in text:
            return "这条信息对应机器人世界模型路线，影响长时序规划与真实环境泛化能力。"
        if "vla" in text:
            return "这条信息对应 VLA 路线，影响机器人把视觉理解转换成可执行动作的能力上限。"
        return "这条信息关系机器人学习、真实部署与具身路线落地，不只是模型演示。"
    if item.get("source_type") == "paper":
        area = _extract_research_area(item.get("title", ""))
        if "benchmark" in text:
            return f"这篇论文落在{area}评测路线，会影响后续能力比较与复现实验基线。"
        if "reasoning" in text:
            return f"这篇论文聚焦{area}路线，直接对应模型推理能力如何稳定提升。"
        if "tool" in text or "mcp" in text or "code" in text:
            return f"这篇论文覆盖{area}路线，和开发者工具调用与代码工作流能力直接相关。"
        return f"这篇论文对应{area}路线，可用来判断该方向是否值得继续跟进。"
    if event_type in {"major_model_release", "open_weight_model_release", "api_model_update", "benchmark_breakthrough"} or _is_model_multimodal_item(item):
        if "context" in text or "token" in text:
            return "这会影响长上下文任务、Agent编排和开发者在模型选型上的成本收益判断。"
        if "open weight" in text or "open source" in text:
            return "这会影响开源生态可复现性，以及团队是否能自托管部署同等级能力。"
        if "benchmark" in text:
            return "这会改变模型能力排序和开发者对推理、编码、多模态能力的选型判断。"
        return "这会影响模型能力边界、API可用性以及开发者后续的模型选型。"
    if event_type == "major_agent_or_coding_update" or any(kw in text for kw in ["codex", "claude code", "cursor", "copilot", "agent"]):
        return "这会直接作用于开发者工作流、自动化程度和工具链整合方式。"
    if _is_strict_infra(item):
        return "这会影响训练与推理成本、部署上限以及算力供给是否继续收紧。"
    if _is_strict_industry(item):
        return "这会影响资本流向、监管预期、市场格局或数据主权相关判断。"
    if _is_high_quality_open_source_item(item):
        return "这会影响可复现性、本地部署效率以及开发者工具链生态的成熟度。"
    if any(kw in text for kw in ["connect", "connector", "integration", "app", "tool", "feature"]):
        return "这会影响产品化落地速度，以及团队把模型接入现有业务流程的方式。"
    return "这条信息暂未呈现足够多的新增细节，建议结合原文判断其真实业务影响。"


def _is_ai_community(title: str) -> bool:
    """Check if a community post is AI-related. Filters out non-AI HN posts."""
    text = title.lower()
    ai_kw = ["ai", "llm", "gpt", "claude", "gemini", "model", "agent", "robot",
             "deepseek", "qwen", "llama", "openai", "anthropic", "nvidia",
             "transformer", "reasoning", "inference", "training", "benchmark",
             "mcp", "rag", "coding", "copilot", "open source", "open weight",
             "diffusion", "multimodal", "embodied", "vla", "gpu", "tpu",
             "machine learning", "deep learning"]
    non_ai_kw = ["email", "x.400", "smtp", "car", "phone", "samsung", "apple watch",
                 "photography", "camera", "sports", "weather", "politics"]
    if any(kw in text for kw in non_ai_kw) and not any(kw in text for kw in ai_kw):
        return False
    return any(kw in text for kw in ai_kw)


def _compress_summary(text: str, max_chars: int = 80) -> str:
    """Compress a summary to fit within max_chars, preserving meaning.
    Uses Chinese punctuation to find natural break points.
    """
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    # Try to break at Chinese punctuation near the limit
    for punct in ['。', '！', '？', '；']:
        idx = text.rfind(punct, 0, max_chars)
        if idx > max_chars // 2:
            return text[:idx + 1]
    # Try comma break
    for punct in ['，', ',']:
        idx = text.rfind(punct, 0, max_chars)
        if idx > max_chars // 2:
            return text[:idx] + '。'
    # Hard truncate
    return text[:max_chars - 1] + '。'


def _generate_importance_from_content(item: dict) -> str:
    """Retained as fallback for compatibility."""
    return "当前信息价值有限，仅作为线索保留。"


def _is_low_priority_signal(item: dict, summary: str | None = None, importance: str | None = None) -> bool:
    summary = summary or _render_summary(item, mode="full")
    importance = importance or _why_important(item)
    joined = f"{summary}\n{importance}"
    return any(marker in joined for marker in _LOW_PRIORITY_MARKERS)


# ---- Trend synthesis ----

def _synthesize_trends(all_items: list[dict]) -> tuple[list[dict], int]:
    """Synthesize 1-2 trends from final rendered items only."""
    trends = []
    final_titles = {
        (_generate_chinese_title(i) or i.get("title", "")).strip()
        for i in all_items
    }
    invalid_reference_count = 0
    model_items = [i for i in all_items if _is_model_multimodal_item(i)]
    infra_items = [i for i in all_items if _is_strict_infra(i)]
    agent_items = [i for i in all_items if i.get("event_type") == "major_agent_or_coding_update"]
    robotics_items = [i for i in all_items if _is_robotics_paper(i) or _is_embodied(i)]

    if len(model_items) >= 2:
        titles = [(_generate_chinese_title(i) or i.get("title", ""))[:80] for i in model_items[:3]]
        trends.append({
            "title": "模型竞争加速：多家头部实验室密集发布新模型与能力更新",
            "evidence": titles,
            "judgment": "最终入选事件里，模型发布与能力刷新仍然占据最高权重，说明竞争重点继续落在能力边界和开发者选型上。",
            "why_care": "这会推动团队更频繁地重估 API、长上下文、多模态与开源替代方案。",
            "uncertainty": "这些能力提升能否稳定反映到真实工作流，还需要更多公开 benchmark 与用户反馈验证。",
        })

    if len(infra_items) >= 2:
        titles = [(_generate_chinese_title(i) or i.get("title", ""))[:80] for i in infra_items[:3]]
        trends.append({
            "title": "AI基础设施竞争从训练扩展到推理成本与Agentic workload",
            "evidence": titles,
            "judgment": "最终保留下来的基础设施事件，更集中在部署能力与成本结构，而不是泛硬件噱头。",
            "why_care": "这会影响推理成本、交付 SLA 和企业是否能承受更复杂的 Agent 负载。",
            "uncertainty": "公开信息通常偏产品口径，真实成本优势还需要生产环境验证。",
        })

    if len(agent_items) >= 1:
        titles = [(_generate_chinese_title(i) or i.get("title", ""))[:80] for i in agent_items[:3]]
        trends.append({
            "title": "AI Agent与工具生态从实验走向工程化",
            "evidence": titles,
            "judgment": "最终呈现的 Agent/Coding 事件更偏向可落地工具链，而不是概念性展示。",
            "why_care": "这会直接改变开发者自动化深度、代码评审方式和工具链集成成本。",
            "uncertainty": "可靠性与权限边界仍是 Agent 工程化的主要不确定项。",
        })
    elif len(robotics_items) >= 2 and len(trends) < 2:
        titles = [(_generate_chinese_title(i) or i.get("title", ""))[:80] for i in robotics_items[:3]]
        trends.append({
            "title": "具身路线继续围绕 VLA、世界模型与真实部署收敛",
            "evidence": titles,
            "judgment": "最终保留的机器人相关条目集中在 VLA、操作学习和真实部署，不是泛机器人营销。",
            "why_care": "这说明具身方向的核心竞争点仍是学习范式和落地效率，而非单次演示。",
            "uncertainty": "实验室结果距离稳定量产部署仍有明显工程鸿沟。",
        })

    for trend in trends:
        invalid_reference_count += sum(1 for t in trend["evidence"] if t.strip() not in final_titles)
    return trends[:2], invalid_reference_count


# ---- Item formatting ----

def _format_item_brief(item: dict, top5: bool = False) -> str:
    """Format a single item for the brief version: Chinese title + English subtitle + summary."""
    en_title = item.get("title", "Untitled")[:120]
    url = item.get("url", "")
    source = item.get("source", "Unknown")
    level = item.get("source_level", "B")
    confidence = "高" if level in ("S", "A") else ("中" if level == "B" else "低")
    is_community = item.get("is_community_signal", False)
    bq = item.get("body_quality", "full")
    cn_title = _generate_chinese_title(item)
    # Summary: strictly enforce length limit. Brief = 80 Chinese chars.
    summary = _render_summary(item, mode="brief", top5=top5)
    importance = _why_important(item)

    # Merged items display
    if item.get("_is_merged") or item.get("_from_event_merge"):
        merged_urls = item.get("_merged_urls") or item.get("evidence", {}).get("supporting_source_urls", [])
        url_line = " | ".join(merged_urls[:2]) if merged_urls else url
    else:
        url_line = url

    # Chinese title as header, English as subtitle
    lines = [f"**{cn_title}**"]
    if en_title.lower() != cn_title.lower() and en_title[:60] not in cn_title:
        lines.append(f"*{en_title}*")
    lines.append(f"> {summary}")
    lines.append(f"📌 {importance}")
    quality_note = ""
    if bq == "title_only":
        quality_note = " ⚠️正文不足"
    lines.append(f"来源: {source} | 可信度: {confidence}{quality_note}")
    if url_line:
        lines.append(f"🔗 {url_line}")
    if is_community or level == "C":
        lines.append("⚠️ 社区信号，未完全确认")

    return "\n".join(lines) + "\n"


def _format_item_full(item: dict, top5: bool = False) -> str:
    """Format a single item for the full version: Chinese title + English subtitle."""
    en_title = item.get("title", "Untitled")[:200]
    url = item.get("url", "")
    source = item.get("source", "Unknown")
    level = item.get("source_level", "B")
    confidence = {"S": "高", "A": "高", "B": "中", "C": "低"}.get(level, "中")
    stype = item.get("source_type", "web")
    stype_cn = {
        "official": "官方发布", "paper": "论文", "community": "社区信号",
        "web": "网络来源", "rss_freshrss": "RSS", "rss_miniflux": "RSS",
    }.get(stype, "网络来源")
    is_community = item.get("is_community_signal", False)
    published = (item.get("published_date") or item.get("published") or "")[:10]
    tags = item.get("tags", [])
    scores = item.get("_scores", {})
    cn_title = _generate_chinese_title(item)
    summary = _render_summary(item, mode="full", top5=top5)
    importance = _why_important(item)

    lines = [f"### {cn_title}"]
    if en_title.lower() != cn_title.lower() and en_title[:80] not in cn_title:
        lines.append(f"*{en_title}*")
    lines.append(f"- **来源**: {source} | **日期**: {published} | **类型**: {stype_cn} | **可信度**: {confidence}")
    lines.append(f"- **摘要**: {summary}")
    lines.append(f"- **为何重要**: {importance}")
    if scores:
        score_parts = []
        for k in ("impact", "freshness", "source", "novelty"):
            if k in scores:
                score_parts.append(f"{k}={scores[k]:.2f}")
        lines.append(f"- **评分**: {', '.join(score_parts)}")
    if item.get("_is_merged") or item.get("_from_event_merge"):
        lines.append(f"- **相关报道**: {'; '.join(item.get('_merged_sources', [])[:4])}")
    if is_community or level == "C":
        lines.append("- ⚠️ **社区信号，未完全确认**")
    if url:
        lines.append(f"- **链接**: {url}")
    lines.append("")
    return "\n".join(lines) + "\n"


def _format_low_priority_item(item: dict) -> str:
    cn_title = _generate_chinese_title(item)
    source = item.get("source", "Unknown")
    published = (item.get("published_date") or item.get("published") or "")[:10]
    url = item.get("url", "")
    lines = [f"### {cn_title}"]
    lines.append(f"- **来源**: {source} | **日期**: {published}")
    if url:
        lines.append(f"- **链接**: {url}")
    lines.append("")
    return "\n".join(lines) + "\n"


def _top5_hint_label(item: dict) -> str:
    title = (item.get("title") or "")
    lower = title.lower()
    if "deepseek" in lower and "v4" in lower:
        return "DeepSeek V4"
    if "gpt-5.5" in lower:
        return "OpenAI GPT-5.5"
    if "qwen3.6" in lower:
        return "Qwen3.6"
    if "thinker cosmos" in lower:
        return "优必选 Thinker Cosmos"
    if "autonomous ai agents" in lower and "uae" in lower:
        return "阿联酋 AI Agent"
    return _generate_chinese_title(item)


def _format_section(lines, section_title, items, is_brief, max_items=5, top5_hint_titles: list[str] | None = None):
    """Render a section with empty-state handling."""
    lines.append(section_title)
    lines.append("")
    if not items:
        if top5_hint_titles:
            lines.append(f"本栏目核心事件已在 Top 5 展示：{'、'.join(top5_hint_titles)}。")
        else:
            lines.append("今日暂无高质量条目。")
        lines.append("")
        return

    for item in items[:max_items]:
        fmt = _format_item_brief(item) if is_brief else _format_item_full(item)
        lines.append(fmt)
    lines.append("")


def _format_community_item(item: dict) -> str:
    """Format a community signal item with Chinese title."""
    platform = item.get("platform", item.get("source", "社区"))
    en_title = item.get("title", "")[:120]
    url = item.get("url", "")
    cn_title = _generate_chinese_title(item)
    summary = _generate_chinese_summary(item)
    level = item.get("source_level", "B")
    confidence = {"S": "高", "A": "高", "B": "中", "C": "低"}.get(level, "中")
    importance = _why_important(item)
    supporting = item.get("supporting_sources", [])

    lines = [f"- **社区平台**: {platform}"]
    lines.append(f"  **{cn_title}**")
    if en_title.lower() != cn_title.lower():
        lines.append(f"  *{en_title}*")
    lines.append(f"  **摘要**: {summary}")
    lines.append(f"  **为何重要**: {importance}")
    lines.append(f"  **可信度**: {confidence}")
    if supporting:
        lines.append(f"  **交叉验证来源**: {len(supporting)} 条")
    lines.append(f"  **链接**: {url}")
    lines.append(f"  ⚠️ **是否已被官方确认**: 否 — 未完全确认")
    return "\n".join(lines) + "\n\n"


def _summary_length_stats(top_items: list[dict], category_items: list[dict]) -> dict:
    brief_top = [_render_summary(i, mode="brief", top5=True) for i in top_items]
    full_top = [_render_summary(i, mode="full", top5=True) for i in top_items]
    brief_all = brief_top + [_render_summary(i, mode="brief") for i in category_items]
    full_all = full_top + [_render_summary(i, mode="full") for i in category_items]

    def _avg(items: list[str]) -> float:
        if not items:
            return 0.0
        return round(sum(len(x) for x in items) / len(items), 1)

    too_short = 0
    for text in full_top:
        if len(text) < 120:
            too_short += 1
    for text in full_all[len(full_top):]:
        if len(text) < 80:
            too_short += 1

    return {
        "brief_avg_summary_length": _avg(brief_all),
        "full_avg_summary_length": _avg(full_all),
        "full_top5_avg_summary_length": _avg(full_top),
        "full_summary_too_short_count": too_short,
    }


def _split_low_priority_items(items: list[dict]) -> tuple[list[dict], list[dict]]:
    kept = []
    low_priority = []
    for item in items:
        if _is_low_priority_signal(item):
            low_priority.append(item)
        else:
            kept.append(item)
    return kept, low_priority


def _render_editor_item(item: dict, is_brief: bool = False) -> str:
    title_cn = item.get("title_cn") or item.get("title") or item.get("title_original") or "Untitled"
    title_original = item.get("title_original", "")
    source = item.get("source_name", "")
    published = (item.get("published_date") or item.get("published") or "")[:10]
    confidence = item.get("confidence", "medium")
    summary = item.get("brief_summary", "") if is_brief else item.get("full_summary", "")
    why = item.get("why_important", "")
    url = item.get("url", "")
    if is_brief:
        lines = [f"**{title_cn}**"]
        if title_original and title_original.lower() != title_cn.lower():
            lines.append(f"*{title_original[:120]}*")
        if summary:
            lines.append(f"> {summary}")
        if why:
            lines.append(f"📌 {why}")
        lines.append(f"来源: {source} | 置信度: {confidence}")
        if url:
            lines.append(f"🔗 {url}")
        return "\n".join(lines) + "\n"

    lines = [f"### {title_cn}"]
    if title_original and title_original.lower() != title_cn.lower():
        lines.append(f"*{title_original[:180]}*")
    lines.append(f"- **来源**: {source} | **日期**: {published} | **置信度**: {confidence}")
    if summary:
        lines.append(f"- **摘要**: {summary}")
    if why:
        lines.append(f"- **为何重要**: {why}")
    if url:
        lines.append(f"- **链接**: {url}")
    lines.append("")
    return "\n".join(lines) + "\n"


def _render_editor_low_priority(item: dict) -> str:
    title_cn = item.get("title_cn") or item.get("title") or item.get("title_original") or "Untitled"
    source = item.get("source_name", "")
    published = (item.get("published_date") or item.get("published") or "")[:10]
    url = item.get("url", "")
    lines = [f"### {title_cn}", f"- **来源**: {source} | **日期**: {published}"]
    if url:
        lines.append(f"- **链接**: {url}")
    lines.append("")
    return "\n".join(lines) + "\n"


def _render_from_editor_output(editor_output: dict, mode: str, title: str,
                               start_display: str, end_display: str,
                               gen_display: str, tz_label: str,
                               full_path: str, fallback_report: bool = False) -> str:
    is_brief = mode == "brief"
    ranked_meta = editor_output.get("report_meta", {}) or {}
    meta = {}
    meta.update(ranked_meta)
    meta.update(editor_output.get("meta", {}) or {})
    lines = [_editor_meta_comment({
        "llm_editor_used": bool(meta.get("llm_enabled")),
        "llm_backend": meta.get("llm_backend", ""),
        "openclaw_editor_used": bool(meta.get("openclaw_editor_used", meta.get("llm_backend") == "openclaw")),
        "direct_deepseek_used": bool(meta.get("direct_deepseek_used", meta.get("llm_backend") == "direct-deepseek")),
        "editor_output_used": bool(meta.get("editor_output_used", True)),
        "editor_prompt_generated": bool(meta.get("editor_prompt_generated", False)),
        "llm_call_success": bool(meta.get("llm_call_success")),
        "fallback_report": bool(fallback_report),
        "llm_model": meta.get("llm_model", ""),
        "llm_error": meta.get("llm_error", ""),
    }), title, ""]
    lines.append(f"> 检索范围：{start_display} 至 {end_display}（{tz_label}）")
    lines.append(f"> 生成时间：{gen_display}（{tz_label}）")
    editor_meta = (editor_output.get("meta", {}) or {})
    editor_report_meta = editor_output.get("report_meta", {}) or {}
    if fallback_report:
        lines.append("> ⚠️ 本期简报使用规则排序（LLM编辑不可用），排名可能不够精准。")
    else:
        lines.append("> 说明：本报告由脚本完成采集与审计，由 DeepSeek 编辑阶段完成重要性判断、分类、摘要与趋势提炼。")
    lines.append("")

    top_events = [i for i in editor_output.get("top_events", []) if i.get("include_in_full", True) or i.get("include_in_brief", True)]
    lines.append("## 一、今日最重要的AI消息")
    lines.append("")
    if top_events:
        for item in top_events:
            if is_brief and not item.get("include_in_brief", True):
                continue
            lines.append(_render_editor_item(item, is_brief=is_brief))
    else:
        lines.append("今日暂无特别重大的AI事件。")
        lines.append("")

    section_map = [
        ("model_multimodal", "## 二、大模型与多模态模型" if not is_brief else "## 二、模型、产品与开发者工具"),
        ("product_application", "## 三、AI产品与应用" if not is_brief else None),
        ("open_source_dev", "## 四、开源模型与开发者生态" if not is_brief else "## 三、开源模型与开发者生态"),
        ("paper_research", "## 五、论文与技术路线" if not is_brief else "## 四、论文与技术路线"),
        ("infra_chip", "## 六、算力、芯片与基础设施" if not is_brief else "## 五、算力、芯片与基础设施"),
        ("industry_policy", "## 七、产业、融资与政策监管" if not is_brief else "## 六、产业、融资与政策监管"),
        ("community_signal", "## 八、社区信号与有趣讨论" if not is_brief else "## 七、社区信号与有趣讨论"),
        ("embodied_robotics", "## 九、具身智能与机器人专项" if not is_brief else "## 八、具身智能与机器人专项"),
    ]
    sections = editor_output.get("sections", {}) or {}
    for key, heading in section_map:
        if not heading:
            continue
        if is_brief and key in {"product_application"}:
            continue
        items = sections.get(key, []) or []
        if is_brief:
            items = [i for i in items if i.get("include_in_brief", False)]
        else:
            items = [i for i in items if i.get("include_in_full", True)]
        lines.append(heading)
        lines.append("")
        if items:
            for item in items:
                lines.append(_render_editor_item(item, is_brief=is_brief))
        else:
            lines.append("今日暂无高质量条目。")
            lines.append("")

    trend_heading = "## 十、顶尖趋势与研究启发" if not is_brief else "## 九、顶尖趋势与研究启发"
    lines.append(trend_heading)
    lines.append("")
    trends = editor_output.get("trends", []) or []
    if trends:
        event_map = {}
        for item in top_events:
            event_map[item.get("event_id")] = item.get("title_cn") or item.get("title")
        for sec_items in sections.values():
            for item in sec_items or []:
                event_map[item.get("event_id")] = item.get("title_cn") or item.get("title")
        for trend in trends[:2]:
            lines.append(f"**{trend.get('title','')}**")
            refs = [event_map.get(eid, eid) for eid in trend.get("evidence_event_ids", []) if event_map.get(eid, eid)]
            lines.append(f"- 今日依据：{'；'.join(refs)}")
            lines.append(f"- 判断：{trend.get('judgment','')}")
            lines.append(f"- 值得关注：{trend.get('why_watch','')}")
            lines.append(f"- 不确定性：{trend.get('uncertainty','')}")
            lines.append("")
    else:
        lines.append("今日暂无强趋势信号，不强行拔高。")
        lines.append("")

    if not is_brief:
        lines.append("## 十一、低优先级线索")
        lines.append("")
        lines.append("这些信息仅作为线索保留，不作为重点判断依据。")
        lines.append("")
        low_priority = editor_output.get("low_priority_signals", []) or []
        if low_priority:
            for item in low_priority:
                lines.append(_render_editor_low_priority(item))
        else:
            lines.append("今日暂无低优先级线索。")
            lines.append("")

    lines.append("---")
    lines.append(f"*日报由 OpenClaw ai-daily-brief skill 自动生成 | 生成时间 {gen_display} {tz_label}*")
    editor_llm_ranking = editor_report_meta.get("llm_ranking_used", bool(editor_meta.get("llm_enabled") or not fallback_report))
    lines.append(f"*llm_ranking_used: {str(editor_llm_ranking).lower()}*")
    if is_brief:
        lines.append(f"*推送建议：brief 版正文直接发送；full 版 Markdown 作为附件发送；若附件失败，可回退为该路径：`{full_path}`*")
    return "\n".join(lines)


# ---- Main render ----

def render_report(ranked: dict, mode: str = "brief", date_str: str = None,
                   lookback_hours: int = 24, time_ctx: dict = None,
                   debug: bool = False) -> str:
    """Render the full daily brief report as Markdown."""
    from datetime import timedelta as _td

    today = date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    is_brief = mode == "brief"

    # Use time_ctx if provided, otherwise build defaults
    if time_ctx:
        tz_label = time_ctx.get("timezone", "Asia/Tokyo")
        # Parse end time for display
        end_str = time_ctx.get("report_end_time", "")
        try:
            end_dt = datetime.fromisoformat(end_str)
            end_display = end_dt.strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError):
            end_display = today

        start_str = time_ctx.get("report_start_time", "")
        try:
            start_dt = datetime.fromisoformat(start_str)
            start_display = start_dt.strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError):
            start_display = today

        gen_str = time_ctx.get("generated_at", "")
        try:
            gen_dt = datetime.fromisoformat(gen_str)
            gen_display = gen_dt.strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError):
            gen_display = end_display

        report_mode = time_ctx.get("report_mode", "daily")
    else:
        tz_label = "Asia/Tokyo"
        end_display = today
        start_display = today
        gen_display = today
        report_mode = "daily"

    # Build title
    if report_mode == "lookback":
        if lookback_hours == 24:
            title = f"# AI 圈近 24 小时简报｜截至 {end_display} JST"
        elif lookback_hours == 72:
            title = f"# AI 圈近 72 小时回顾｜截至 {end_display} JST"
        elif lookback_hours == 168:
            title = f"# AI 圈近 7 天周报｜截至 {end_display} JST"
        else:
            title = f"# AI 圈近 {lookback_hours} 小时回顾｜截至 {end_display} JST"
    else:
        title = f"# AI 圈日报｜{today}"

    full_name = (f"{today}-ai-brief-last-24h-full.md" if lookback_hours == 24
                 else f"{today}-ai-daily-brief-full.md" if lookback_hours < 24
                 else f"{today}-ai-brief-last-72h-full.md" if lookback_hours == 72
                 else f"{today}-ai-brief-last-7d-full.md" if lookback_hours == 168
                 else f"{today}-ai-brief-last-{lookback_hours}h-full.md")
    full_path = os.path.join(REPORTS_DIR, full_name)

    editor_output = ranked.get("_editor_output")
    editor_meta = (editor_output or {}).get("meta", {})
    llm_ranking_used = ranked.get("_report_meta", {}).get("llm_ranking_used", False)
    if editor_output and editor_meta.get("llm_call_success") and not llm_ranking_used:
        return _render_from_editor_output(
            editor_output, mode, title, start_display, end_display, gen_display, tz_label, full_path, fallback_report=False
        )
    if ranked.get("_fallback_due_to_llm") and editor_output:
        report_meta = ranked.get("_report_meta", {})
        fallback_prefix = _editor_meta_comment({
            "llm_editor_used": bool(report_meta.get("llm_editor_used", editor_meta.get("llm_enabled"))),
            "llm_backend": report_meta.get("llm_backend", ""),
            "openclaw_editor_used": bool(report_meta.get("openclaw_editor_used", False)),
            "direct_deepseek_used": bool(report_meta.get("direct_deepseek_used", False)),
            "editor_output_used": bool(report_meta.get("editor_output_used", False)),
            "editor_prompt_generated": bool(report_meta.get("editor_prompt_generated", False)),
            "llm_call_success": False,
            "fallback_report": True,
            "llm_model": report_meta.get("llm_model", editor_meta.get("llm_model", "")),
            "llm_error": report_meta.get("llm_error", editor_meta.get("llm_error", "")),
        })
    else:
        fallback_prefix = ""

    lines = [fallback_prefix, title, ""] if fallback_prefix else [title, ""]

    # Retrieval range subtitle
    lines.append(f"> 检索范围：{start_display} 至 {end_display}（{tz_label}）")
    lines.append(f"> 生成时间：{gen_display}（{tz_label}）")
    report_meta = ranked.get("_report_meta", {})
    if report_meta.get("fallback_report"):
        lines.append("> ⚠️ 本期简报使用规则排序（LLM编辑不可用），排名可能不够精准。")
    elif ranked.get("_fallback_due_to_llm"):
        lines.append("> 说明：本次 LLM 编辑阶段失败，报告由规则 fallback 生成，建议人工复核。")
    else:
        lines.append(f"> 说明：本报告按发布时间筛选，覆盖上述滚动时间窗口内的 AI 资讯；发布时间不可靠的条目会降级处理。")
    lines.append("")

    raw_top = ranked.get("top_items", [])[:5]
    category_items = ranked.get("category_items", [])
    community_items = ranked.get("community_items", [])

    has_llm_sections = any(
        item.get("_llm_section") in _LLM_SECTION_TITLES
        for item in category_items
    )
    debug_meta = ranked.setdefault("debug", {})

    top = []
    top5_candidate_reject_reasons = []
    for item in raw_top:
        reason = _top5_reject_reason(item)
        if reason:
            top5_candidate_reject_reasons.append({
                "title": item.get("title", "")[:120],
                "reason": reason,
            })
            continue
        top.append(item)
    debug_meta["top5_weak_event_filtered_count"] = len(top5_candidate_reject_reasons)
    debug_meta["top5_candidate_reject_reasons"] = top5_candidate_reject_reasons
    debug_meta["top5_final_count"] = len(top)

    # Exclude Top 5 from category_items and dedup within category_items
    top_urls = {item.get("url", "") for item in top}
    seen_cat_urls = set(top_urls)
    deduped_cat = []
    for item in category_items:
        if item.get("_in_top5"):
            deduped_cat.append(item)
            continue
        url = item.get("url", "")
        if url and url in seen_cat_urls:
            continue
        seen_cat_urls.add(url)
        deduped_cat.append(item)
    category_items = deduped_cat
    debug_meta.update(_summary_length_stats(top, category_items))

    # ---- Section 1: Top News ----
    lines.append("## 一、今日最重要的AI消息")
    lines.append("")
    if top:
        for i, item in enumerate(top):
            fmt = _format_item_brief(item, top5=True) if is_brief else _format_item_full(item, top5=True)
            lines.append(fmt)
    else:
        lines.append("今日暂无特别重大的AI事件。")
    lines.append("")

    if has_llm_sections:
        _llm_section_order = list(_LLM_SECTION_TITLES.keys())
        llm_grouped: dict[str, list[dict]] = {k: [] for k in _llm_section_order}
        llm_community_items = []
        for item in category_items:
            sec = item.get("_llm_section", "")
            if sec in llm_grouped:
                llm_grouped[sec].append(item)
            elif sec == "community_signal" or sec == "社区":
                llm_community_items.append(item)
            else:
                llm_grouped.setdefault(sec, []).append(item)
        for sec in list(llm_grouped):
            if sec not in _llm_section_order:
                _llm_section_order.append(sec)
                _LLM_SECTION_TITLES[sec] = sec
            llm_grouped[sec].sort(
                key=lambda x: x.get("_cat_total", 0), reverse=True
            )
        section_num = 2
        for sec_key in _llm_section_order:
            items = llm_grouped.get(sec_key, [])
            if not items and sec_key not in _LLM_SECTION_TITLES:
                continue
            heading = _LLM_SECTION_TITLES.get(sec_key, sec_key)
            cn_num = "一二三四五六七八九十"[section_num - 1] if section_num <= 10 else str(section_num)
            section_lines = []
            for item in items:
                if item.get("_in_top5"):
                    title = item.get("title", "")
                    section_lines.append(f"- **{title}** — 详见一、今日最重要的AI消息")
                else:
                    section_lines.append(
                        _format_item_brief(item, top5=False) if is_brief
                        else _format_item_full(item, top5=False)
                    )
            if section_lines:
                lines.append(f"## {cn_num}、{heading}")
                lines.append("")
                lines.extend(section_lines)
            else:
                lines.append(f"## {cn_num}、{heading}")
                lines.append("")
                lines.append("今日暂无高质量条目。")
            lines.append("")
            section_num += 1
        community_items = community_items + llm_community_items
        debug_meta["llm_sections_used"] = list(_llm_section_order)
        debug_meta["llm_section_counts"] = {k: len(v) for k, v in llm_grouped.items() if v}

    else:
        robotics_papers = [i for i in category_items if _is_robotics_paper(i)]
        research_papers = [i for i in category_items if i.get("source_type") == "paper" and i not in robotics_papers]
        infra = [i for i in category_items if _is_strict_infra(i)]
        industry = [i for i in category_items if _is_strict_industry(i)]
        open_source_candidates = [i for i in category_items if _is_high_quality_open_source_item(i)]
        github_low_relevance = [
            i for i in category_items
            if "github" in (i.get("source") or "").lower() and not _is_high_quality_open_source_item(i)
        ]
        debug_meta["github_filtered_low_relevance_count"] = len(github_low_relevance)

        claimed_urls = {
            i.get("url", "") for group in (infra, industry, robotics_papers, research_papers, open_source_candidates)
            for i in group if i.get("url")
        }
        llm_items = [
            i for i in category_items
            if _is_model_multimodal_item(i) and i.get("url", "") not in claimed_urls
        ]
        claimed_urls.update(i.get("url", "") for i in llm_items if i.get("url"))
        product_items = [
            i for i in category_items
            if i.get("source_type") != "paper"
            and not _is_embodied(i)
            and not _is_model_multimodal_item(i)
            and not _is_strict_infra(i)
            and not _is_strict_industry(i)
            and not _is_high_quality_open_source_item(i)
            and not _is_low_value_product_noise(i)
            and i.get("url", "") not in claimed_urls
        ]
        embodied_nonpaper = [
            i for i in category_items
            if _is_embodied(i)
            and i.get("source_type") != "paper"
            and i.get("url", "") not in top_urls
            and not any(kw in _item_text(i) for kw in ["audi", "suv", "车主", "车展", "showroom"])
        ]
        embodied = embodied_nonpaper + robotics_papers

        low_priority_items: list[dict] = []
        if is_brief:
            llm_items, lp = _split_low_priority_items(llm_items)
            low_priority_items.extend(lp)
            product_items, lp = _split_low_priority_items(product_items)
            low_priority_items.extend(lp)
            industry, lp = _split_low_priority_items(industry)
            low_priority_items.extend(lp)
            embodied, lp = _split_low_priority_items(embodied)
            low_priority_items.extend(lp)
        else:
            llm_items, lp = _split_low_priority_items(llm_items)
            low_priority_items.extend(lp)
            product_items, lp = _split_low_priority_items(product_items)
            low_priority_items.extend(lp)
            industry, lp = _split_low_priority_items(industry)
            low_priority_items.extend(lp)
            embodied, lp = _split_low_priority_items(embodied)
            low_priority_items.extend(lp)
        debug_meta["low_priority_items_count"] = len(low_priority_items)

        top_llm_hints = [_top5_hint_label(i) for i in top if _is_model_multimodal_item(i) or i.get("event_type") in {"major_model_release", "open_weight_model_release", "api_model_update", "benchmark_breakthrough"}]
        top_embodied_hints = [_top5_hint_label(i) for i in top if _is_embodied(i) or i.get("event_type") == "major_robotics_release"]
        top_industry_hints = [_top5_hint_label(i) for i in top if _is_strict_industry(i) or i.get("event_type") in {"major_policy_regulation", "major_funding_or_acquisition"}]
        top_product_hints = [_top5_hint_label(i) for i in top if i.get("event_type") == "major_agent_or_coding_update" or any(kw in _item_text(i) for kw in ["codex", "agent", "connector", "tool", "workflow"])]

        for bucket in (llm_items, open_source_candidates, research_papers, infra, industry, product_items, embodied):
            bucket.sort(key=lambda x: (x.get("_paper_priority", 0), x.get("_cat_total", 0)), reverse=True)

        if is_brief:
            sec2 = llm_items + product_items
            sec2.sort(key=lambda x: x.get("_cat_total", 0), reverse=True)
            merged_hints = []
            for name in top_llm_hints + top_product_hints:
                if name not in merged_hints:
                    merged_hints.append(name)
            _format_section(lines, "## 二、模型、产品与开发者工具", sec2, is_brief, 5, merged_hints)

            brief_open_source = open_source_candidates[:3]
            debug_meta["open_source_items_final_count"] = len(brief_open_source if is_brief else open_source_candidates[:8])
            _format_section(lines, "## 三、开源模型与开发者生态", brief_open_source, is_brief, 4)

            _format_section(lines, "## 四、论文与技术路线", research_papers[:3], is_brief, 3)

            _format_section(lines, "## 五、算力、芯片与基础设施", infra, is_brief, 4)
            _format_section(lines, "## 六、产业、融资与政策监管", industry, is_brief, 4, top_industry_hints)

        else:
            debug_meta["open_source_items_final_count"] = len(open_source_candidates[:8])
            _format_section(lines, "## 二、大模型与多模态模型", llm_items, is_brief, 10, top_llm_hints)
            _format_section(lines, "## 三、AI产品与应用", product_items, is_brief, 8, top_product_hints)
            _format_section(lines, "## 四、开源模型与开发者生态", open_source_candidates[:8], is_brief, 8)
            _format_section(lines, "## 五、论文与技术路线", research_papers[:8], is_brief, 8)
            _format_section(lines, "## 六、算力、芯片与基础设施", infra, is_brief, 8)
            _format_section(lines, "## 七、产业、融资与政策监管", industry, is_brief, 8, top_industry_hints)

    # ---- Community Signals (skip if LLM sections already include 社区) ----
    _cn_nums = "一二三四五六七八九十十一十二十三十四十五"
    skip_community_section = has_llm_sections
    if not skip_community_section:
        section_count = sum(1 for l in lines if l.startswith("## "))
        next_num = _cn_nums[section_count] if section_count < len(_cn_nums) else str(section_count + 1)
        lines.append(f"## {next_num}、社区信号与有趣讨论")
        lines.append("")

        invalid_community_sources = []
        valid_community = []
        for item in community_items:
            stype = item.get("source_type", "")
            source = item.get("source", "")
            title = item.get("title", "")
            if stype != "community":
                invalid_community_sources.append(source)
                continue
            if not _is_ai_community(title):
                continue
            valid_community.append(item)

        if invalid_community_sources:
            print(f"[render] Invalid community sources filtered: {len(invalid_community_sources)}: "
                  f"{', '.join(set(invalid_community_sources)[:5])}", file=sys.stderr)

        if valid_community:
            for item in valid_community[:5]:
                lines.append(_format_community_item(item))
        else:
            lines.append("今日暂无高质量社区信号。")
        lines.append("")

    # ---- Embodied AI (rule-based only; skip if LLM sections already include 机器人) ----
    if not has_llm_sections:
        embodied = embodied[:5]
        debug_meta["embodied_robotics_final_count"] = len(embodied)
        debug_meta["paper_research_final_count"] = len((research_papers[:3] if is_brief else research_papers[:8]))
        section_count_emb = sum(1 for l in lines if l.startswith("## "))
        sec_num = _cn_nums[section_count_emb] if section_count_emb < len(_cn_nums) else str(section_count_emb + 1)
        lines.append(f"## {sec_num}、具身智能与机器人专项")
        lines.append("")
        if embodied:
            for item in embodied[:5]:
                fmt = _format_item_brief(item) if is_brief else _format_item_full(item)
                lines.append(fmt)
        else:
            if top_embodied_hints:
                lines.append(f"本栏目核心事件已在 Top 5 展示：{'、'.join(top_embodied_hints)}。")
            else:
                lines.append("今日暂无具身智能与机器人领域的重大更新。")
        lines.append("")

    # ---- Trends (both brief and full) ----
    section_count_trend = sum(1 for l in lines if l.startswith("## "))
    sec_num2 = _cn_nums[section_count_trend] if section_count_trend < len(_cn_nums) else str(section_count_trend + 1)
    lines.append(f"## {sec_num2}、顶尖趋势与研究启发")
    lines.append("")
    if has_llm_sections:
        final_rendered_events = top + [item for sec_items in llm_grouped.values() for item in sec_items[:5]]
    else:
        rendered_llm = llm_items[:5] if is_brief else llm_items[:10]
        rendered_product = product_items[:5] if is_brief else product_items[:8]
        rendered_open_source = open_source_candidates[:3] if is_brief else open_source_candidates[:8]
        rendered_papers = research_papers[:3] if is_brief else research_papers[:8]
        rendered_infra = infra[:4] if is_brief else infra[:8]
        rendered_industry = industry[:4] if is_brief else industry[:8]
        final_rendered_events = top + rendered_llm + rendered_product + rendered_open_source + rendered_papers + rendered_infra + rendered_industry + embodied
    trends, invalid_trend_refs = _synthesize_trends(final_rendered_events)
    debug_meta["trend_source_event_count"] = len(final_rendered_events)
    debug_meta["trend_invalid_reference_count"] = invalid_trend_refs
    debug_meta["trend_uses_low_priority_count"] = 0
    if trends:
        for t in trends:
            lines.append(f"**{t['title']}**")
            lines.append(f"- 今日依据：{'；'.join(t['evidence'])}")
            lines.append(f"- 判断：{t['judgment']}")
            lines.append(f"- 值得关注：{t['why_care']}")
            lines.append(f"- 不确定性：{t['uncertainty']}")
            lines.append("")
    else:
        lines.append("今日暂无强趋势信号，不强行拔高。")
    lines.append("")

    if not is_brief and not has_llm_sections:
        low_priority_heading_num = sum(1 for l in lines if l.startswith("## "))
        low_num = _cn_nums[low_priority_heading_num] if low_priority_heading_num < len(_cn_nums) else str(low_priority_heading_num + 1)
        lines.append(f"## {low_num}、低优先级线索")
        lines.append("")
        lines.append("这些信息仅作为线索保留，不作为重点判断依据。")
        lines.append("")
        if low_priority_items:
            for item in low_priority_items:
                lines.append(_format_low_priority_item(item))
        else:
            lines.append("今日暂无低优先级线索。")
            lines.append("")

    # ---- Footer ----
    lines.append("---")
    lines.append(f"*日报由 OpenClaw ai-daily-brief skill 自动生成 | 生成时间 {gen_display} {tz_label}*")
    lines.append("*社区来源内容均已标注可信度与确认状态，请以官方信息为准。*")
    llm_ranking = report_meta.get("llm_ranking_used", ranked.get("_report_meta", {}).get("llm_ranking_used", False))
    lines.append(f"*llm_ranking_used: {str(llm_ranking).lower()}*")
    # Build correct full path based on lookback_hours
    if lookback_hours == 24:
        full_name = f"{today}-ai-brief-last-24h-full.md"
    elif lookback_hours < 24:
        full_name = f"{today}-ai-daily-brief-full.md"
    elif lookback_hours == 72:
        full_name = f"{today}-ai-brief-last-72h-full.md"
    elif lookback_hours == 168:
        full_name = f"{today}-ai-brief-last-7d-full.md"
    else:
        full_name = f"{today}-ai-brief-last-{lookback_hours}h-full.md"
    full_path = os.path.join(REPORTS_DIR, full_name)
    if is_brief:
        lines.append(f"*推送建议：brief 版正文直接发送；full 版 Markdown 作为附件发送；若附件失败，可回退为该路径：`{full_path}`*")

    return "\n".join(lines)


def _category_for_item(item: dict) -> str:
    """Determine report category with priority-based routing and per-category validation.

    Priority order: community → paper → robotics → infra → industry → open_source → product → model → default
    Each category has VALIDATION GATES — an item must pass the gate to enter.
    Categories are checked in priority order, so infra beats open_source even if tags overlap.
    """
    tags = item.get("tags", [])
    stype = item.get("source_type", "web")
    source = item.get("source", "")
    title = (item.get("title") or "").lower()
    desc = (item.get("description") or item.get("summary") or "").lower()
    full_text = f"{title} {desc}"

    # ---- Gate 1: Community signals (highest priority — separate section) ----
    if item.get("is_community_signal"):
        return "community"

    # ---- Gate 2: Papers ----
    if stype == "paper":
        return "paper"

    # ---- Gate 3: Robotics / Embodied AI (must have strong keyword match) ----
    strong_robot_kw = [
        "robot", "robotics", "humanoid", "vla", "embodied",
        "manipulation", "mobile robot", "groot", "pi0", "openvla",
        "sim-to-real", "物理机器人", "具身", "dexterous",
    ]
    if any(kw in full_text for kw in strong_robot_kw):
        return "robotics"

    # ---- Gate 4: Infrastructure (ONLY explicit chip/hardware/datacenter tech) ----
    # Must have a HARDWARE keyword AND NO funding/model/policy signals.
    infra_hardware_kw = [
        "gpu", "tpu", "cpu", "blackwell", "mtia", "ai factory",
        "inference server", "inference engine", "token cost", "token price",
        "training cluster", "training infrastructure", "hpc",
        "liquid cooling", "interconnect", "nvl", "nvl72",
        "datacenter", "data center",
    ]
    infra_chip_kw = ["chip", "semiconductor", "ascend", "trainum", "gb200", "gb300",
                     "h100", "h200", "b100", "b200"]
    # Signals that rule out infra routing
    _non_infra_signals = [
        "funding", "valuation", "invest", "raise", "acquisition", "merge",
        "regulation", "policy", "ban", "law", "lawsuit",
        "model release", "new model", "benchmark",
    ]
    has_non_infra_signal = any(kw in full_text for kw in _non_infra_signals)
    has_hardware = any(kw in full_text for kw in infra_hardware_kw)
    has_chip = any(kw in full_text for kw in infra_chip_kw)

    if (has_hardware or has_chip) and not has_non_infra_signal:
        return "infra"

    # ---- Gate 5: Industry (funding/policy/regulation/cooperation/government) ----
    # Funding/M&A signals
    industry_funding_kw = [
        "invest", "funding", "raise", "acquisition", "acquired",
        "buy ", "deal", "merger", "ipo", "merge", "merging",
        "billion", "million", "valuation", " series ",
    ]
    # Policy/government/cooperation signals
    industry_policy_kw = [
        "regulation", "regulate", "policy", "ban", "banned",
        "antitrust", "privacy", "compliance", "law", "legal",
        "lawsuit", "sue", "copyright", "intellectual property",
        "data protection", "gdpr", "executive order",
        "theft", "accuses", "slander", "industrial-scale",
        "national security", "export control",
        "government", "government-run", "government approval",
        "collaborate", "partner", "partnership",
    ]
    # Model names that indicate this is a model article, not industry
    _model_names_for_industry_skip = [
        "gpt", "claude", "gemini", "llama", "deepseek", "qwen", "grok",
        "mistral", "mythos", "sam 3", "segment anything",
    ]
    _has_model_name_in_title = any(m in title for m in _model_names_for_industry_skip)
    _is_benchmark_comparison = any(kw in title for kw in ["beat", "beats", "outperform", "benchmark", "vs"])

    # Funding/M&A — check first
    for kw in industry_funding_kw:
        if kw in full_text:
            if kw == "valuation" and "evaluation" in full_text:
                continue
            if kw in ("million", "billion") and ("parameter" in full_text or "token" in full_text):
                continue
            if _is_benchmark_comparison and not any(k in full_text for k in ["$", "funding", "invest", "acquisition"]):
                continue
            return "industry"

    # Policy/regulation — check second
    for kw in industry_policy_kw:
        if kw in full_text:
            # Skip if it's a model article with only tangential policy mentions
            if _has_model_name_in_title and _is_benchmark_comparison:
                continue
            return "industry"
    # Company reports
    if any(kw in title for kw in ["earnings", "quarterly", "revenue", "q1 ", "q2 ", "q3 ", "q4 "]):
        return "industry"

    # ---- Gate 6: Model check BEFORE open_source — model benchmark/release articles ----
    # go to model even if they mention open-source aspects
    model_kw = [
        "gpt", "claude", "gemini", "llama", "deepseek", "qwen", "grok",
        "mistral", "mythos", "model", "large language", "llm",
        "transformer", "diffusion", "multimodal", "text-to",
        "chatbot", "assistant", "reasoning model",
    ]
    if any(kw in full_text for kw in model_kw):
        return "llm"

    # ---- Gate 7: Open Source (strict — must be about code/weights/repos) ----
    # Only classify as open_source if the item is PRIMARILY about open-source software/models.
    # Exclude items that matched infra/industry/model above first.
    open_source_strong_kw = [
        "open source", "open-source", "open weight", "open-weight",
        "github", "hugging face", "huggingface",
        "repository", "repo", "mit license", "apache license",
        "weights released", "model released", "code released",
        "fine-tune", "fine-tuned", "fine-tuning recipe",
        "local", "self-hosted", "ollama", "llama.cpp",
    ]
    is_from_gh_or_hf = source in ["GitHub Trending", "HuggingFace Models"]
    has_os_tag = "open-source" in tags or "github" in tags
    has_os_signal = any(kw in full_text for kw in open_source_strong_kw)

    if is_from_gh_or_hf:
        return "open_source"
    if has_os_tag and has_os_signal:
        # Must have BOTH tag AND strong signal (prevents tag-only misclassification)
        return "open_source"

    # ---- Gate 8: Product (launches/updates/features) ----
    product_kw = [
        "launch", "launches", "new feature", "announce", "preview",
        "connect", "update", "upgrade", "release",
        "app", "tool", "feature", "plugin", "extension",
        "integration", "api", "subscription", "pricing",
        "chatgpt", "copilot", "cursor", "claude code",
    ]
    if any(kw in full_text for kw in product_kw):
        return "product"

    # ---- Gate 9: Default catch-all → model (but log as unclassified) ----
    # Items reaching here don't match any specific category.
    # Default to "llm" but mark as unclassified for visibility.
    item["_unclassified"] = True
    return "llm"


def _get_paper_config() -> dict:
    path = os.path.join(CONFIG_DIR, "scoring.yaml")
    if os.path.exists(path):
        with open(path) as f:
            cfg = yaml.safe_load(f) or {}
        return cfg.get("thresholds", {})
    return {}


def render_brief(ranked: dict, date_str: str = None) -> str:
    return render_report(ranked, mode="brief", date_str=date_str)


def render_full(ranked: dict, date_str: str = None) -> str:
    return render_report(ranked, mode="full", date_str=date_str)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="Render daily brief report")
    p.add_argument("input", nargs="?", help="Input JSON from rank_items (or stdin)")
    p.add_argument("--mode", choices=["brief", "full"], default="brief")
    p.add_argument("--date", type=str, help="Date override (YYYY-MM-DD)")
    p.add_argument("--output", "-o", type=str, help="Output Markdown file")
    args = p.parse_args()

    if args.input:
        with open(args.input) as f:
            data = json.load(f)
    else:
        data = json.load(sys.stdin)

    report = render_report(data, mode=args.mode, date_str=args.date)

    if args.output:
        os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
        with open(args.output, "w") as f:
            f.write(report)
        print(f"[render_report] Saved to {args.output}", file=sys.stderr)
    else:
        print(report)
