# AI Daily Brief Runbook

## 推荐后端：skill-managed-deepseek

这是默认后端。skill 内部自动读取 `~/.config/openclaw/deepseek.env`，直接调用 DeepSeek V4 Pro 做编辑判断。OpenClaw cron/agent 只负责触发和推送。

凭据读取顺序：
1. `~/.config/openclaw/deepseek.env`
2. `DEEPSEEK_API_KEY` 环境变量
3. `ANTHROPIC_AUTH_TOKEN` 环境变量
4. `ANTHROPIC_API_KEY` 环境变量

debug 输出会显示 `credential_source` 和 `key_detected yes/no`，不打印完整 key。

## 日报自动流程

用户或 cron 只需要说：

使用 ai-daily-brief skill 生成近 24 小时 AI 日报，brief 发到 Discord，full 作为附件。

Agent 执行（skill-managed-deepseek，一步）：

1. 运行 pipeline
   `python3 scripts/run_daily_brief.py --lookback-hours 24 --debug`
2. 运行 rendered audit
   `python3 scripts/audit_rendered_report.py --latest --debug`
3. 发送 brief + 附件 full
   只有 `report_ready_for_auto_push=true` 时才发送正式日报

如果审计不通过：
- 不要当作正式日报推送
- 只发送简短失败/需人工复核通知
- 附上 audit 文件路径

## 周报自动流程

用户或 cron 只需要说：

使用 ai-daily-brief skill 生成近 7 天 AI 周报，brief 发到 Discord，full 作为附件。

Agent 执行相同流程，但使用：

- `--lookback-hours 168 --full`

## 72 小时回顾

```bash
python3 scripts/run_daily_brief.py --lookback-hours 72 --full --debug
python3 scripts/audit_rendered_report.py --latest --debug
```

## 命令语义

| 命令 | 说明 |
|------|------|
| `python3 scripts/run_daily_brief.py --lookback-hours 24 --debug` | 默认日报，skill-managed-deepseek |
| `python3 scripts/run_daily_brief.py --lookback-hours 72 --full --debug` | 72 小时回顾 |
| `python3 scripts/run_daily_brief.py --lookback-hours 168 --full --debug` | 周报 |
| `python3 scripts/run_daily_brief.py --lookback-hours 24 --llm-backend skill-managed-deepseek --debug` | 显式指定后端 |
| `python3 scripts/run_daily_brief.py --lookback-hours 24 --llm-backend openclaw --prepare-editor --debug` | 调试 handoff |
| `python3 scripts/run_daily_brief.py --lookback-hours 24 --llm-backend none --debug` | 规则 fallback |

## 默认输出文件

- `reports/YYYY-MM-DD-ai-brief-last-24h-brief.md`
- `reports/YYYY-MM-DD-ai-brief-last-24h-full.md`
- `reports/intermediate/YYYY-MM-DD-candidate-pack.json`
- `reports/intermediate/YYYY-MM-DD-editor-output.json`
- `reports/usage/YYYY-MM-DD-usage.json`
- `reports/audit/YYYY-MM-DD-rendered-audit.json`

72 小时和 7 天对应使用 `last-72h` 和 `last-7d`。

## 审计规则

`audit_rendered_report.py` 以最终 Markdown 为准。

`report_ready_for_auto_push=true` 必须满足：
- `llm_call_success=true`
- `fallback_report=false`
- `rendered_audit_passed=true`
- `rendered_forbidden_phrase_count=0`
- `rendered_duplicate_event_count=0`
- `rendered_invalid_community_count=0`
- `rendered_summary_length_violation_count=0`
- `rendered_english_fragment_count=0`
- `rendered_summary_noise_count=0`
- `rendered_top5_weak_event_count=0`
- `rendered_model_category_noise_count=0`
- `rendered_trend_invalid_reference_count=0`
- `rendered_low_quality_github_count=0`
- `low_priority_in_main_sections_count=0`
- `trend_uses_low_priority_count=0`

如果任意关键项失败：
- `report_ready_for_auto_push=false`
- 不得自动推送正式日报
- 输出 audit 路径

## Discord 推送策略

1. **brief 版正文**直接发到 Discord 频道
2. **full Markdown 作为附件**发送
3. 如果附件发送失败，在 brief 末尾回退输出 full 文件路径
4. 如果 audit 不通过，只发送"需人工复核"提示和 audit 路径
5. **不要把 full 全文直接贴进 Discord 窗口**

### 发送方式

若 OpenClaw 支持文件附件（以 `openclaw --help` 和 `openclaw channels --help` 为准），使用项目内置的附件发送能力。

**Fallback 行为**（当附件发送不可用时）：
1. brief 正文正常发送到 Discord
2. 在 brief 末尾追加：
   ```
   ---
   📎 完整报告文件：reports/YYYY-MM-DD-ai-brief-last-XXh-full.md
   🔍 审计文件：reports/audit/YYYY-MM-DD-rendered-audit.json
   ```

## openclaw-handoff 仅调试

openclaw-handoff 仅用于调试：
1. 生成 `editor-prompt.md`
2. 让 agent 或人工生成 `editor-output.json`
3. 再用 `--use-editor-output` 渲染
4. 不是默认定时推送方案

不要把它作为推荐路径。

## Gateway / Discord 状态排查

当前还有两个外部运行时问题：
- gateway 有 user systemd session 问题
- Discord 当前可能显示 ON / SETUP / no token

这两个不是 ai-daily-brief 内容逻辑问题，但会影响定时推送。

### 排查命令

```bash
openclaw status
openclaw channels list
openclaw cron list
systemctl --user status openclaw-gateway
journalctl --user -u openclaw-gateway -n 100
```

### Discord 配置检查

- `~/.config/openclaw/discord.env` 是否存在
- `DISCORD_BOT_TOKEN` 是否存在
- Guild ID / Channel ID 是否配置
- `openclaw channels add --channel discord` 是否已执行

如果 Discord 未配置，日报仍可本地生成，但不能自动推送。

## Cron 设置

先运行 `openclaw cron add --help` 确认本机 CLI 参数是否一致。

### 日报

```bash
openclaw cron add \
  --name "AI Daily Brief" \
  --cron "0 9 * * *" \
  --tz "Asia/Tokyo" \
  --session isolated \
  --agent main \
  --deliver \
  --channel discord \
  --to channel:<YOUR_DISCORD_CHANNEL_ID> \
  --message "使用 ai-daily-brief skill 生成近 24 小时 AI 日报。使用 skill-managed-deepseek 后端完成编辑判断；brief 直接发到本频道，full Markdown 作为附件发送。若审计不通过，只发送需人工复核提示和 audit 路径。"
```

### 周报

```bash
openclaw cron add \
  --name "AI Weekly Brief" \
  --cron "0 9 * * 1" \
  --tz "Asia/Tokyo" \
  --session isolated \
  --agent main \
  --deliver \
  --channel discord \
  --to channel:<YOUR_DISCORD_CHANNEL_ID> \
  --message "使用 ai-daily-brief skill 生成近 7 天 AI 周报。使用 skill-managed-deepseek 后端完成编辑判断；brief 直接发到本频道，full Markdown 作为附件发送。若审计不通过，只发送需人工复核提示和 audit 路径。"
```

## 说明

- `editor-prompt.md` 是 agent 内部中间文件，正常流程不需要用户手动操作
- 正常定时任务不需要用户手动复制 prompt
- `openclaw-handoff` 仅用于显式调试
- `skill-managed-deepseek` 是默认推荐后端
