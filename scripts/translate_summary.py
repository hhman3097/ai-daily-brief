#!/usr/bin/env python3
"""
Generate Chinese summaries from English article content using Claude API.
Processes items in batches to minimize API calls.

Memory-optimized: small batches, short prompts, checkpoint after each batch,
explicit GC between batches to survive tight memory environments.
"""
import gc
import os
import re
import sys
import json

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
            os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def _bootstrap_text_model_env() -> None:
    if os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("DEEPSEEK_API_KEY"):
        return
    _load_env_file(os.environ.get("AI_DAILY_BRIEF_ENV_FILE", ""))
    _load_env_file(STANDARD_DEEPSEEK_ENV)


def _build_summary_prompt(items: list[dict]) -> str:
    """Build a compact batch prompt for Chinese summary generation."""
    parts = []
    for i, item in enumerate(items):
        title = item.get("title", "")[:120]
        etf = (item.get("extracted_text_full") or "")[:500]
        desc = (item.get("description") or item.get("summary") or "")[:250]
        body_excerpt = (item.get("body_excerpt") or item.get("body") or "")[:400]
        stype = item.get("source_type", "web")
        etf = etf.replace("\n", " ").strip()
        desc = desc.replace("\n", " ").strip()
        body_excerpt = body_excerpt.replace("\n", " ").strip()

        # Use the shorter of etf/desc to keep prompt compact
        if stype == "paper":
            parts.append(f"{i+1}. {title}\n摘要: {desc[:200]}")
        else:
            content = (etf or desc)[:600]
            entry = f"{i+1}. {title}\n内容: {content[:600]}"
            if body_excerpt and body_excerpt != content[:len(body_excerpt)]:
                entry += f"\n+ {body_excerpt[:200]}"
            parts.append(entry)

    items_text = "\n\n".join(parts)

    return f"""翻译以下文章为简洁中文摘要（每条1-2句，30-80字，含关键数字/人名/公司名）。

{items_text}

格式: 编号: 中文摘要"""


_CHECKPOINT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports", "intermediate")


def generate_chinese_summaries(items: list[dict], model: str = None,
                                max_items_per_batch: int = 10) -> list[dict]:
    """Generate Chinese summaries for items using Claude-compatible API.

    Returns items with '_cn_summary' field added. Items that already have good
    summaries or fail to translate keep their original content.

    Saves a checkpoint after each batch so partial progress survives OOM kills.
    On restart, checkpoint entries are restored so we skip already-translated items.
    """
    if not HAS_ANTHROPIC:
        print("[translate] Anthropic SDK not available, skipping", file=sys.stderr)
        return items

    _bootstrap_text_model_env()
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
    print(f"[translate] credential_source={credential_source}", file=sys.stderr)
    print(f"[translate] key_detected={'yes' if key_detected else 'no'}", file=sys.stderr)
    if not api_key:
        print("[translate] No API key, skipping", file=sys.stderr)
        return items

    base_url = os.environ.get("ANTHROPIC_BASE_URL", "https://api.deepseek.com/anthropic")
    client = Anthropic(api_key=api_key, base_url=base_url)
    model = model or os.environ.get("TRANSLATE_MODEL") or os.environ.get("ANTHROPIC_MODEL") or os.environ.get("DEEPSEEK_MODEL") or "deepseek-v4-pro"

    # Determine report date for checkpoint file
    report_date = os.environ.get("REPORT_DATE", "")
    if not report_date:
        from datetime import timezone, timedelta
        report_date = str(datetime.now(timezone(timedelta(hours=9)))[:10])

    checkpoint_path = os.path.join(_CHECKPOINT_DIR, f"{report_date}-translate-checkpoint.json")
    checkpoint = {}
    if os.path.isfile(checkpoint_path):
        try:
            with open(checkpoint_path) as f:
                checkpoint = json.load(f)
            print(f"[translate] Loaded checkpoint with {len(checkpoint)} entries", file=sys.stderr)
        except Exception:
            checkpoint = {}

    # Restore from checkpoint & collect items still needing translation
    to_translate = []
    for item in items:
        item_url = item.get("url", "")
        if item_url and item_url in checkpoint:
            saved = checkpoint.get(item_url, {})
            for field in ("_cn_summary", "_cn_summary_brief", "_cn_summary_full", "summary"):
                if field in saved and saved[field] and not item.get(field):
                    item[field] = saved[field]
            if item.get("_cn_summary"):
                continue
        # Skip items that already have an LLM-generated summary
        if item.get("_cn_summary_full") or item.get("_cn_summary_brief") or item.get("_cn_summary"):
            continue
        bq = item.get("body_quality", "none")
        desc = (item.get("description") or item.get("summary") or "").strip()
        title = item.get("title", "")
        # Skip if already Chinese-rich
        cjk = sum(1 for c in desc if '\u4e00' <= c <= '\u9fff')
        if len(desc) > 20 and cjk / max(len(desc), 1) > 0.3:
            continue
        # Skip title_only items
        if bq in ("title_only", "none") and len(desc) < 100:
            item["_cn_summary"] = None
            continue
        # Skip title-repeat items
        if desc.strip().rstrip(".") == title.strip().rstrip("."):
            item["_cn_summary"] = None
            continue
        to_translate.append(item)

    if not to_translate:
        return items

    total = len(to_translate)
    print(f"[translate] Generating Chinese summaries for {total} items (batch size={max_items_per_batch})...", file=sys.stderr)

    # Process in small batches
    for batch_start in range(0, total, max_items_per_batch):
        batch = to_translate[batch_start:batch_start + max_items_per_batch]
        batch_num = batch_start // max_items_per_batch + 1
        total_batches = (total + max_items_per_batch - 1) // max_items_per_batch
        try:
            prompt = _build_summary_prompt(batch)
            max_out = min(len(batch) * 200, 4000)
            resp = client.messages.create(
                model=model,
                max_tokens=max_out,
                system="You are a professional Chinese AI news editor. Write concise, factual summaries.",
                messages=[{"role": "user", "content": prompt}],
            )
            text_blocks = [b.text for b in resp.content if hasattr(b, 'text')]
            content = "".join(text_blocks).strip()

            parsed_in_batch = 0
            for line in content.strip().split("\n"):
                match = re.match(r'^(\d+)[：:.\s]\s*(.+)', line.strip())
                if match:
                    idx = int(match.group(1)) - 1
                    cn_summary = match.group(2).strip()
                    if 0 <= idx < len(batch):
                        batch[idx]["_cn_summary"] = cn_summary
                        batch[idx]["summary"] = cn_summary[:300]
                        batch[idx]["_cn_summary_brief"] = cn_summary[:80]
                        batch[idx]["_cn_summary_full"] = cn_summary[:150]
                        parsed_in_batch += 1

            # Save checkpoint after each successful batch
            for item in batch:
                url = item.get("url", "")
                if url and item.get("_cn_summary"):
                    checkpoint[url] = {
                        "_cn_summary": item["_cn_summary"],
                        "_cn_summary_brief": item.get("_cn_summary_brief", ""),
                        "_cn_summary_full": item.get("_cn_summary_full", ""),
                        "summary": item.get("summary", ""),
                    }
            try:
                os.makedirs(_CHECKPOINT_DIR, exist_ok=True)
                with open(checkpoint_path, "w") as f:
                    json.dump(checkpoint, f, ensure_ascii=False)
            except Exception:
                pass

            tokens_in = resp.usage.input_tokens if hasattr(resp, 'usage') and resp.usage else '?'
            tokens_out = resp.usage.output_tokens if hasattr(resp, 'usage') and resp.usage else '?'
            print(f"[translate] Batch {batch_num}/{total_batches}: "
                  f"parsed {parsed_in_batch}/{len(batch)}, "
                  f"stop={resp.stop_reason}, "
                  f"tokens_in={tokens_in}, tokens_out={tokens_out}",
                  file=sys.stderr)

            # Free response memory before next batch
            del resp
            del content
            del text_blocks
            gc.collect()

        except Exception as e:
            print(f"[translate] Batch {batch_num}/{total_batches} error: {e}",
                  file=sys.stderr)
            try:
                os.makedirs(_CHECKPOINT_DIR, exist_ok=True)
                with open(checkpoint_path, "w") as f:
                    json.dump(checkpoint, f, ensure_ascii=False)
            except Exception:
                pass
            gc.collect()
            continue

    translated = sum(1 for i in to_translate if i.get("_cn_summary"))
    print(f"[translate] Successfully translated {translated}/{total} items", file=sys.stderr)
    return items


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Generate Chinese summaries via Claude API")
    p.add_argument("input", nargs="?", help="Input JSON file with items")
    p.add_argument("--output", "-o", help="Output JSON file")
    p.add_argument("--batch-size", type=int, default=10)
    args = p.parse_args()

    if args.input:
        with open(args.input) as f:
            items = json.load(f)
    else:
        items = json.load(sys.stdin)

    result = generate_chinese_summaries(items, max_items_per_batch=args.batch_size)

    if args.output:
        with open(args.output, "w") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"[translate] Saved to {args.output}", file=sys.stderr)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))