# AI Daily Brief Skill | AI 日报 Skill

为 [OpenClaw](https://github.com/anomalyco/openclaw) 打造的**中文 AI 圈综合日报**自动生成系统。

自动采集 → 去重 → 编辑 → 审计 → 推送，覆盖全球 AI 领域重要进展，兼顾官方发布与社区早期信号。

[English Documentation →](./README_EN.md)

## 一键安装

```bash
curl -sL https://raw.githubusercontent.com/hhman3097/ai-daily-brief/main/install.sh | bash
```

或手动安装：

```bash
# 1. Clone 到 OpenClaw skills 目录
git clone https://github.com/hhman3097/ai-daily-brief.git ~/.openclaw/skills/ai-daily-brief

# 2. 安装 Python 依赖
cd ~/.openclaw/skills/ai-daily-brief
pip install pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil

# 3. 配置 DeepSeek API Key
mkdir -p ~/.config/openclaw
echo 'DEEPSEEK_API_KEY=sk-your-key-here' > ~/.config/openclaw/deepseek.env
chmod 600 ~/.config/openclaw/deepseek.env

# 4. 测试运行
python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug
```

安装完成后 OpenClaw 会自动识别 skill，对龙虾说"生成AI日报"或"推送周报"即可触发。

### 设置定时推送（可选）

```bash
# 每天早 7 点自动生成日报推送到 Discord
openclaw cron add \
  --name "AI Daily Brief" \
  --cron "0 7 * * *" \
  --tz "Asia/Shanghai" \
  --session isolated \
  --agent main \
  --announce \
  --channel discord \
  --message "使用 ai-daily-brief skill 生成近 24 小时 AI 日报。使用 direct-deepseek 后端；brief 发 Discord，full 附件。"

# 每周日 8 点自动生成周报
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

### 前置条件

- Python 3.9+
- [OpenClaw](https://github.com/anomalyco/openclaw) 已安装并运行
- DeepSeek API Key（用于 LLM 编辑阶段）
- （可选）Discord Bot 配置，用于自动推送
- （可选）FreshRSS / Miniflux，用于 RSS 聚合
- （可选）GitHub Token，用于提升 API 频率限制

## 核心功能

- **多源采集**：RSS / Web / arXiv / GitHub / HuggingFace / 社区平台
- **来源分级**：S（官方）、A（可信媒体）、B（聚合）、C（社区）四级可信度标注
- **多维评分**：影响（0.35）、来源（0.25）、时效（0.20）、新颖（0.10）、社区信号（0.10）
- **LLM 编辑**：DeepSeek V4 Pro 负责 Top 5 选取、分类、中文摘要、趋势判断
- **双语输出**：Discord 友好的中文精简版 + 本地完整 Markdown 版
- **审计门控**：只有通过全部质量检查才能自动推送
- **具身智能**：VLA、人形机器人、Sim-to-Real 等专项栏目
- **RSS 集成**：支持 FreshRSS / Miniflux 作为聚合信息源

## 架构

```
采集 → 去重 → 事件合并 → 评分排序 → DeepSeek编辑 → 翻译 → 渲染 → 审计 → 推送
```

详情见 [架构图](./README_EN.md#architecture)。

## 快速开始

### 安装依赖

```bash
pip install pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil
```

### 运行

```bash
cd ~/.openclaw/skills/ai-daily-brief

# 24 小时日报
python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug

# 72 小时回顾
python3 scripts/run_daily_brief.py --lookback-hours 72 --full --llm-backend direct-deepseek --debug

# 7 天周报
python3 scripts/run_daily_brief.py --lookback-hours 168 --full --llm-backend direct-deepseek --debug

# 审计最新报告
python3 scripts/audit_rendered_report.py --latest --debug
```

整个 pipeline 需要 3-5 分钟，**必须等待完全结束，不要提前中断**。

### 输出文件

| 文件 | 说明 |
|------|------|
| `reports/YYYY-MM-DD-ai-brief-last-24h-brief.md` | Discord 精简版 |
| `reports/YYYY-MM-DD-ai-brief-last-24h-full.md` | 完整版 |
| `reports/intermediate/YYYY-MM-DD-candidate-pack.json` | 候选新闻包 |
| `reports/intermediate/YYYY-MM-DD-editor-output.json` | LLM 编辑输出 |
| `reports/usage/YYYY-MM-DD-usage.json` | Token 用量 |
| `reports/audit/YYYY-MM-DD-rendered-audit.json` | 审计结果 |

72 小时用 `last-72h`，7 天用 `last-7d`。

## LLM 后端

| 后端 | 参数 | 说明 |
|------|------|------|
| **direct-deepseek**（推荐） | `--llm-backend direct-deepseek` | 自动读取 `~/.config/openclaw/deepseek.env`，无需手动配 key |
| skill-managed-deepseek | `--llm-backend skill-managed-deepseek` | direct-deepseek 的兼容别名 |
| openclaw-handoff | `--llm-backend openclaw --prepare-editor` | 仅调试用 |
| none | `--llm-backend none` | 规则 fallback，**绝对不要用于正式推送** |

## 配置

### RSS 信息源

```bash
# FreshRSS
export FRESHRSS_URL=https://your-freshrss.example.com
export FRESHRSS_USER=your_username
export FRESHRSS_API_PASSWORD=your_api_password

# Miniflux
export MINIFLUX_URL=https://your-miniflux.example.com
export MINIFLUX_API_KEY=your_api_key
```

### 来源分级

- **S 级**：官方博客（OpenAI、Anthropic、Google DeepMind、Meta AI、xAI、NVIDIA、HuggingFace 等）
- **A-EN**：英文可信媒体（The Decoder、VentureBeat AI、TechCrunch AI 等）
- **A-CN**：中文可信媒体（机器之心、量子位、InfoQ AI、36kr AI、新智元）
- **Papers**：arXiv（cs.AI/CL/CV/LG/RO）+ HuggingFace Daily Papers
- **Aggregators**：smol.ai、Hacker News、GitHub Trending
- **Community**：Reddit（r/MachineLearning、r/LocalLLaMA 等，需代理）

### 环境变量

| 变量 | 说明 | 必填 |
|------|------|------|
| `FRESHRSS_URL` / `USER` / `API_PASSWORD` | FreshRSS | 否 |
| `MINIFLUX_URL` / `API_KEY` | Miniflux | 否 |
| `GITHUB_TOKEN` | GitHub token（提升 API 频率限制） | 否 |
| `SEARCHENGINE_URL` | SearXNG 实例 | 否 |
| `REDDIT_PROXY_BASE_URL` | Reddit 代理 | 否 |
| `RSSBRIDGE_URL` | RSS-Bridge 实例 | 否 |
| `AI_BRIEF_DEBUG` | 调试模式 | 否 |

## OpenClaw Cron

| 任务 | 时间 | cron |
|------|------|------|
| AI Daily Brief | 每天 7:00 AM | `0 7 * * *` (Asia/Shanghai) |
| AI Weekly Brief | 每周日 8:00 PM | `0 20 * * 0` (Asia/Shanghai) |

手动触发：对 OpenClaw 说"推送日报"或"发周报到 Discord"。

## Discord 推送策略

1. **brief 版**直接发频道正文
2. **full Markdown** 作为附件发送
3. 附件失败则附上文件路径
4. **审计不通过时仅发送警告和 audit 路径，绝不自动推送**

## 审计门控

`report_ready_for_auto_push=true` 必须满足：
- `llm_call_success=true`
- `fallback_report=false`
- `rendered_audit_passed=true`
- 零违规：禁止短语、重复事件、无效社区来源、摘要超长、英文碎片、噪声、弱 Top5、模型分类噪声、趋势引用缺失事件、低质量 GitHub

## 诊断命令

```bash
python3 scripts/diagnose_sources.py --debug           # 诊断所有信息源
python3 scripts/rss_fetch.py --direct-only --debug     # 测试 RSS
python3 scripts/smol_collect.py --date yesterday        # 测试 smol.ai
python3 scripts/run_daily_brief.py search --company OpenAI --days 7  # 搜索公司新闻
python3 scripts/article_extract.py https://example.com/ai-article    # 正文抽取
```

## 安全

- 禁止读取敏感目录（~/.ssh、~/.gnupg 等）
- 禁止执行远程脚本
- 禁止上传本地文件到外部服务
- 禁止在日志或报告中输出 API key
- Debug 输出只显示 `key_detected yes/no` 和 `credential_source`

## 目录结构

```
ai-daily-brief/
├── SKILL.md                          # OpenClaw skill 定义与规则
├── README.md                         # 中文说明（本文件）
├── README_EN.md                      # English documentation
├── RUNBOOK.md                        # 运行手册
├── AGENTS.md                         # Agent 维护规则
├── pyproject.toml                    # Python 项目配置
├── config/
│   ├── sources.yaml                  # 信息源注册（S/A/B/C 级别）
│   ├── keywords.yaml                 # 关键词过滤与分类
│   ├── scoring.yaml                  # 评分权重、门控、标准
│   └── major_events.yaml             # 已知重大事件（去重用）
├── scripts/
│   ├── run_daily_brief.py            # 主入口（1200+ 行）
│   ├── deepseek_editor.py            # DeepSeek 编辑调用
│   ├── audit_rendered_report.py      # 渲染后审计
│   ├── collect_sources.py            # 采集调度
│   ├── event_merge.py                # 事件合并
│   ├── render_report.py              # Markdown 渲染
│   ├── translate_summary.py          # 中英翻译
│   └── ... (更多脚本)
├── prompts/
│   ├── cron_daily_message.md         # 日报 cron 触发消息
│   ├── cron_weekly_message.md        # 周报 cron 触发消息
│   └── deepseek_editor_prompt.md     # LLM 编辑 prompt
├── references/
│   ├── output-format.md              # 输出格式规范
│   ├── report-style.md               # 报告风格指南
│   └── source-quality.md             # 来源质量标准
├── examples/
│   └── sample_output.md              # 示例输出
└── tests/
    └── test_noise_filter.py          # 噪声过滤单元测试
```

## 示例输出

以下是 2026-04-27 周报的真实输出：

📄 [完整周报 (full)](./examples/sample-reports/2026-04-27-ai-brief-last-7d-full.md) ｜ 📄 [精简周报 (brief)](./examples/sample-reports/2026-04-27-ai-brief-last-7d-brief.md)

> **AI 圈近 7 天周报｜截至 2026-04-27**
>
> ### 今日最重要的AI消息
>
> **DeepSeek 发布预览版** — DeepSeek 发布 V4 预览版，提供 Pro（1.6T 总参/49B 活跃）和 Flash（284B/13B 活跃）两种 MoE 架构。开源社区首次获得专为 Agent 长期运行优化的百万 token 模型。
>
> **OpenAI GPT-5.5 新动态** — OpenAI 的编码 Agent 应用 Codex 升级至 GPT-5.5 模型，并部署在 NVIDIA GB200 NVL72 系统上。前沿模型与硬件联合优化推动编码 Agent 实际采用。
>
> **Google TPU 正式发布** — Google 发布 TPU 8i 和 TPU 8t 芯片，8i 专为 Agent 多步推理和规划设计，8t 面向训练。专用推理芯片直接瞄准 Agent 工作负载。
>
> **Qwen 基准测试表现亮眼** — 阿里巴巴发布 Qwen3.6-27B，SWE-bench Verified 77.2，小参数模型在核心编码基准上超越大参数前代。
>
> **阿联酋 AI Agent 自治化** — 阿联酋政府发布"Agentic AI"战略，目标两年内让 50% 政府领域由自主 AI Agent 驱动。

<details>
<summary>📊 查看完整 brief 版</summary>

```markdown
# AI 圈近 7 天周报｜截至 2026-04-27

## 一、今日最重要的AI消息
- DeepSeek 发布预览版 (The Verge AI, S级)
- OpenAI GPT-5.5 新动态 (NVIDIA Blog, S级)
- Google TPU 正式发布 (Google DeepMind Blog, S级)
- Qwen 基准测试表现亮眼 (The Decoder, A级)
- 阿联酋 AI Agent 自治化 (The Decoder, A级)

## 二、大模型与基础模型
- 兔展智能 UniWorld 硬刚 GPT-Image-2

## 三、智能体与编码助手
- GPT-5.5 + Codex + NVIDIA（详见 Top 5）

## 四、研究与基准
- 500 投行人士评估 AI 均不可交付客户
- AI Agent 扩展而非取代软件工程
- Shapley 基准审计、Token 消耗预测
- ICLR 时间检验奖

## 七、开源与社区项目
- Qwen3.6-27B 开源（详见 Top 5）
- 全球首个医疗视频理解大模型开源
- Gemma 4 VLA Demo on Jetson Orin Nano

## 八、机器人与具身智能
- RedVLA 物理红队测试框架
- GazeVLA 学习人类意图
- 破壳机器人：两年内中国将有可用家庭机器人
- 华为 ADS 5 强化世界模型路线
- 索尼乒乓球机器人 Ace

## 十、趋势
- 模型竞争加速：多家头部密集发布新模型
- 具身路线围绕 VLA、世界模型与真实部署收敛
```

</details>

## 许可证

MIT