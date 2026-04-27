# AI Daily Brief Skill

为 [OpenClaw](https://github.com/anomalyco/openclaw) 打造的**中文 AI 圈综合日报**生成 Skill。

[中文文档 →](./README.md)

## Quick Install

```bash
curl -sL https://raw.githubusercontent.com/hhman3097/ai-daily-brief/main/install.sh | bash
```

Or install manually:

```bash
# 1. Clone into OpenClaw skills directory
git clone https://github.com/hhman3097/ai-daily-brief.git ~/.openclaw/skills/ai-daily-brief

# 2. Install Python dependencies
cd ~/.openclaw/skills/ai-daily-brief
pip install pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil

# 3. Configure DeepSeek API Key
mkdir -p ~/.config/openclaw
echo 'DEEPSEEK_API_KEY=sk-your-key-here' > ~/.config/openclaw/deepseek.env
chmod 600 ~/.config/openclaw/deepseek.env

# 4. Test run
python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug
```

Once installed, OpenClaw automatically recognizes the skill. Say "生成AI日报" or "push weekly brief" to trigger it.

### Set Up Scheduled Delivery (Optional)

```bash
# Daily brief at 7:00 AM → Discord
openclaw cron add \
  --name "AI Daily Brief" \
  --cron "0 7 * * *" \
  --tz "Asia/Shanghai" \
  --session isolated \
  --agent main \
  --announce \
  --channel discord \
  --message "使用 ai-daily-brief skill 生成近 24 小时 AI 日报。使用 direct-deepseek 后端；brief 发 Discord，full 附件。"

# Weekly brief on Sunday 8:00 PM → Discord
openclaw cron add \
  --name "AI Weekly Brief" \
  --cron "0 20 * * 0" \
  --tz "Asia/Shanghai" \
  --session isolated \
  --agent main \
  --announce \
  --channel discord \
  --message "使用 ai-daily-brief skill 生成近 7 天 AI 周报。使用 direct-deepseek 后端；brief 发 Discord，full 附件。"
```

### Prerequisites

- Python 3.9+
- [OpenClaw](https://github.com/anomalyco/openclaw) installed and running
- DeepSeek API Key (for LLM editor stage)
- (Optional) Discord Bot config for auto-push
- (Optional) FreshRSS / Miniflux for RSS aggregation
- (Optional) GitHub Token for higher API rate limits

## Features

- **Multi-source collection**: RSS / Web / arXiv / GitHub / HuggingFace / community platforms
- **Source credibility tiers**: S (official blogs), A (trusted media), B (aggregators), C (community)
- **Multi-dimensional scoring**: impact, source credibility, freshness, novelty, community signal
- **LLM-assisted editing**: DeepSeek V4 Pro selects Top 5, categorizes, summarizes, and identifies trends
- **Bilingual output**: Chinese brief for Discord + local full Markdown report
- **Automatic push**: via OpenClaw cron to Discord (brief as message, full as attachment)
- **Audit gate**: auto-push only if rendered audit passes all quality checks
- **Embodied AI & Robotics**: dedicated section for VLA, humanoid robots, sim-to-real
- **RSS integration**: supports FreshRSS or Miniflux as aggregation source

## Architecture

```
┌─────────────┐    ┌──────────────┐    ┌───────────┐    ┌────────────┐    ┌──────────┐
│   Sources    │───▶│    Collect    │───▶│  Dedupe   │───▶│ Event Merge│───▶│  Rank    │
│ (RSS/Web/   │    │              │    │           │    │            │    │          │
│  arXiv/GH)  │    │              │    │           │    │            │    │          │
└─────────────┘    └──────────────┘    └───────────┘    └────────────┘    └──────────┘
                                                                            │
                                                                    ┌───────▼────────┐
                                                                    │  DeepSeek V4   │
                                                                    │  Editor Pass   │
                                                                    │  (Top 5, Cn    │
                                                                    │   summary,     │
                                                                    │   classify)    │
                                                                    └───────┬────────┘
                                                                            │
┌──────────┐    ┌──────────────┐    ┌───────────┐    ┌────────────┐    ┌───────▼────────┐
│  Discord  │◀───│    Audit      │◀───│  Render   │◀───│ Translate   │◀───│ Editor         │
│  Push     │    │  (auto gate) │    │  Brief +  │    │ (CN/EN)    │    │ Output         │
│          │    │              │    │  Full MD  │    │            │    │                │
└──────────┘    └──────────────┘    └───────────┘    └────────────┘    └────────────────┘
```

### Pipeline

1. **Collect**: Fetch from configured sources (RSS, web scraping, arXiv API, GitHub trending, HuggingFace papers, smol.ai)
2. **Deduplicate**: Remove duplicate entries across sources
3. **Event Merge**: Combine related items into coherent events with `major_event` flag
4. **Rank & Score**: Apply weighted scoring (impact 0.35, source 0.25, freshness 0.20, novelty 0.10, community 0.10)
5. **LLM Edit** (DeepSeek V4 Pro): Select Top 5, classify into 8 sections, generate Chinese summaries and `why_important`
6. **Translate**: Generate both Chinese and English summaries
7. **Render**: Output `brief.md` (Discord-friendly) and `full.md` (detailed report)
8. **Audit**: Automated quality gate — only auto-push if all checks pass

## Quick Start

### Dependencies

```bash
pip install pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil
```

### Run

```bash
cd ~/.openclaw/skills/ai-daily-brief

# Daily brief (24h)
python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug

# 72h retrospective
python3 scripts/run_daily_brief.py --lookback-hours 72 --full --llm-backend direct-deepseek --debug

# Weekly report (7d)
python3 scripts/run_daily_brief.py --lookback-hours 168 --full --llm-backend direct-deepseek --debug

# Audit latest report
python3 scripts/audit_rendered_report.py --latest --debug
```

The pipeline takes 3-5 minutes to complete. Do not interrupt or timeout.

### Output Files

- `reports/YYYY-MM-DD-ai-brief-last-24h-brief.md` — concise Discord-ready version
- `reports/YYYY-MM-DD-ai-brief-last-24h-full.md` — detailed local version
- `reports/intermediate/YYYY-MM-DD-candidate-pack.json`
- `reports/intermediate/YYYY-MM-DD-editor-output.json`
- `reports/usage/YYYY-MM-DD-usage.json`
- `reports/audit/YYYY-MM-DD-rendered-audit.json`

72h and 7d use `last-72h` and `last-7d` respectively.

## LLM Backends

| Backend | Flag | Description |
|---------|------|-------------|
| **direct-deepseek** (recommended) | `--llm-backend direct-deepseek` | Skill reads `~/.config/openclaw/deepseek.env` directly. No manual key config needed. |
| skill-managed-deepseek | `--llm-backend skill-managed-deepseek` | Compatible alias for direct-deepseek. |
| openclaw-handoff | `--llm-backend openclaw --prepare-editor` | Debug only: generates editor prompt, outputs JSON for manual review. |
| none | `--llm-backend none` | Rule fallback. **Never use for production push.** |

### Credential Resolution (direct-deepseek)

1. `~/.config/openclaw/deepseek.env`
2. `DEEPSEEK_API_KEY` environment variable
3. `ANTHROPIC_AUTH_TOKEN` environment variable
4. `ANTHROPIC_API_KEY` environment variable

Debug output shows `credential_source` and `key_detected yes/no`, never the full key.

## Configuration

### RSS Sources (FreshRSS / Miniflux)

```bash
# FreshRSS
export FRESHRSS_URL=https://your-freshrss.example.com
export FRESHRSS_USER=your_username
export FRESHRSS_API_PASSWORD=your_api_password

# Miniflux
export MINIFLUX_URL=https://your-miniflux.example.com
export MINIFLUX_API_KEY=your_api_key
```

### Source Tiers

- **S** — Official blogs (OpenAI, Anthropic, Google DeepMind, Meta AI, xAI, NVIDIA, HuggingFace, etc.)
- **A-EN** — Trusted English media (The Decoder, VentureBeat AI, TechCrunch AI, etc.)
- **A-CN** — Trusted Chinese media (机器之心, 量子位, InfoQ AI, 36kr AI, 新智元)
- **Papers** — arXiv (cs.AI, cs.CL, cs.CV, cs.LG, cs.RO) + HuggingFace Daily Papers
- **Aggregators** — smol.ai, Hacker News, GitHub Trending
- **Community** — Reddit (r/MachineLearning, r/LocalLLaMA, etc., requiring proxy)

### Environment Variables

| Variable | Description | Required |
|----------|-------------|----------|
| `FRESHRSS_URL` | FreshRSS URL | No |
| `FRESHRSS_USER` | FreshRSS username | No |
| `FRESHRSS_API_PASSWORD` | FreshRSS API password | No |
| `MINIFLUX_URL` | Miniflux URL | No |
| `MINIFLUX_API_KEY` | Miniflux API Key | No |
| `GITHUB_TOKEN` | GitHub token (higher rate limit) | No |
| `SEARCHENGINE_URL` | SearXNG instance URL | No |
| `REDDIT_PROXY_BASE_URL` | Redlib/libreddit proxy URL | No |
| `RSSBRIDGE_URL` | RSS-Bridge instance URL | No |
| `AI_BRIEF_DEBUG` | Set to `1` for debug mode | No |

## OpenClaw Cron

| Task | Schedule | Cron |
|------|----------|------|
| AI Daily Brief | Daily 7:00 AM | `0 7 * * *` (Asia/Shanghai) |
| AI Weekly Brief | Sunday 8:00 PM | `0 20 * * 0` (Asia/Shanghai) |

### Create Cron Jobs

```bash
# Daily
openclaw cron add \
  --name "AI Daily Brief" \
  --cron "0 7 * * *" \
  --tz "Asia/Shanghai" \
  --session isolated \
  --agent main \
  --announce \
  --channel discord \
  --message "使用 ai-daily-brief skill 生成近 24 小时 AI 日报。使用 skill-managed-deepseek 后端完成编辑判断；brief 直接发到本频道，full Markdown 作为附件发送。若审计不通过，只发送需人工复核提示和 audit 路径。"

# Weekly
openclaw cron add \
  --name "AI Weekly Brief" \
  --cron "0 20 * * 0" \
  --tz "Asia/Shanghai" \
  --session isolated \
  --agent main \
  --announce \
  --channel discord \
  --message "使用 ai-daily-brief skill 生成近 7 天 AI 周报。使用 skill-managed-deepseek 后端完成编辑判断；brief 直接发到本频道，full Markdown 作为附件发送。若审计不通过，只发送需人工复核提示和 audit 路径。"
```

## Discord Push Strategy

1. **Brief** sent directly to Discord channel as text
2. **Full Markdown** sent as file attachment
3. If attachment fails, append full file path to brief
4. If audit fails, send only a "manual review needed" notice with audit path
5. **Never paste the full report into Discord chat**

## Audit Gate

`report_ready_for_auto_push=true` requires ALL of:
- `llm_call_success=true`
- `fallback_report=false`
- `rendered_audit_passed=true`
- Zero forbidden phrases, duplicate events, invalid community, summary length violations, English fragments, noise, weak Top 5, or model category noise
- Zero trend references to events not in the report
- Zero low-priority items in main sections

If any check fails: `report_ready_for_auto_push=false` — do NOT auto-push.

## Diagnostic Commands

```bash
# Diagnose all sources
python3 scripts/diagnose_sources.py --debug

# Test RSS sources
python3 scripts/rss_fetch.py --direct-only --debug

# Test smol.ai
python3 scripts/smol_collect.py --date yesterday

# Search company news (requires SEARCHENGINE_URL)
python3 scripts/run_daily_brief.py search --company OpenAI --days 7

# Article extraction test
python3 scripts/article_extract.py https://example.com/ai-article
```

## Safety

- No reading of sensitive directories (~/.ssh, ~/.gnupg, browser configs)
- No remote script execution (curl | bash)
- No uploading local files to external services
- No API keys in logs or reports
- Debug output only shows `key_detected yes/no` and `credential_source`

## Directory Structure

```
ai-daily-brief/
├── SKILL.md                          # Skill definition & rules (for OpenClaw agent)
├── README.md                         # This file
├── RUNBOOK.md                        # Operations runbook
├── AGENTS.md                         # Maintenance rules for the agent
├── pyproject.toml                    # Python project config
├── config/
│   ├── sources.yaml                  # Source registry (S/A/B/C tiers)
│   ├── keywords.yaml                 # Keywords for filtering & categorization
│   ├── scoring.yaml                  # Scoring weights, gates, rubrics
│   └── major_events.yaml             # Known major events for dedup
├── scripts/
│   ├── run_daily_brief.py            # Main entry point (1200+ lines)
│   ├── deepseek_editor.py            # DeepSeek V4 Pro LLM call
│   ├── audit_rendered_report.py      # Post-render audit gate
│   ├── collect_sources.py            # Source collection dispatcher
│   ├── event_merge.py                # Event deduplication & merging
│   ├── render_report.py             # Markdown rendering
│   ├── translate_summary.py         # CN/EN translation
│   ├── article_extract.py           # Web article extraction
│   ├── diagnose_sources.py           # Source health diagnostics
│   └── ... (rss_fetch, github_collect, hf_collect, etc.)
├── prompts/
│   ├── cron_daily_message.md         # Cron trigger message (daily)
│   ├── cron_weekly_message.md        # Cron trigger message (weekly)
│   └── deepseek_editor_prompt.md     # LLM editor prompt
├── references/
│   ├── output-format.md              # Expected output format spec
│   ├── report-style.md               # Report style guide
│   └── source-quality.md             # Source quality rubric
├── examples/
│   ├── cron_example.md               # Example cron setup
│   └── sample_output.md             # Sample brief output
├── tests/
│   └── test_noise_filter.py          # Noise filter unit tests
└── reports/                          # Output directory (gitignored)
    ├── intermediate/                 # Pipeline intermediates
    ├── usage/                        # Token usage logs
    ├── audit/                        # Audit results
    └── ...
```

## Sample Output

Real output from the 2026-04-27 weekly run:

📄 [Full weekly report](./examples/sample-reports/2026-04-27-ai-brief-last-7d-full.md) ｜ 📄 [Brief weekly report](./examples/sample-reports/2026-04-27-ai-brief-last-7d-brief.md)

> **AI Weekly Brief | Week ending 2026-04-27**
>
> ### Top 5 Headlines
>
> **DeepSeek V4 Preview** — DeepSeek previews V4 with Pro (1.6T total / 49B active) and Flash (284B / 13B active) MoE architectures. First open-source model optimized for long-context Agent workloads with million-token context.
>
> **OpenAI GPT-5.5 + Codex on NVIDIA** — Codex upgraded to GPT-5.5, deployed on NVIDIA GB200 NVL72. Frontier model + hardware co-optimization driving enterprise coding Agent adoption.
>
> **Google TPU 8i / 8t Launch** — TPU 8i for multi-step Agent reasoning, TPU 8t for training. Purpose-built inference chips targeting Agent workloads.
>
> **Qwen3.6-27B Benchmarks** — Alibaba releases Qwen3.6-27B dense model, beats larger predecessors on SWE-bench Verified (77.2). Post-training efficiency over sheer scale.
>
> **UAE Agentic AI Strategy** — UAE aims for 50% of government domains run by autonomous AI agents within 2 years. First government-scale autonomous Agent deployment mandate.

<details>
<summary>📊 Full brief version</summary>

```markdown
# AI Weekly Brief | Week ending 2026-04-27

## Top 5
- DeepSeek V4 Preview (The Verge AI, S-tier)
- OpenAI GPT-5.5 + Codex on NVIDIA (NVIDIA Blog, S-tier)
- Google TPU 8i/8t Launch (Google DeepMind Blog, S-tier)
- Qwen3.6-27B Benchmarks (The Decoder, A-tier)
- UAE Agentic AI Strategy (The Decoder, A-tier)

## Sections
- Models: UniWorld vs GPT-Image-2
- Agents: GPT-5.5 + Codex + NVIDIA
- Research: 500 bankers find no AI client-ready; Agent economics; ICLR Test of Time
- Open Source: Qwen3.6-27B; Medical video understanding; Gemma 4 VLA
- Embodied AI: RedVLA safety testing; GazeVLA intent learning; Huawei ADS 5; Sony ping-pong robot Ace
- Trends: Model competition accelerating; VLA & world models converging toward deployment
```

</details>

## License

MIT