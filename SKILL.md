---
name: ai-daily-brief
description: Generate AI daily or weekly briefs through an OpenClaw agent workflow. Use when the user asks for AI 日报, AI 周报, 近 24 小时 AI 回顾, 近 7 天 AI 总结, or scheduled Discord brief plus full Markdown attachment delivery.
---

# ai-daily-brief

## name
ai-daily-brief

## description
这是一个 OpenClaw Agent Workflow skill，用于生成可定时推送的中文 AI 日报/周报。脚本负责采集、去重、事件合并、时间窗口和最终审计；DeepSeek V4 Pro 负责编辑判断、Top 5、分类、摘要、why_important、趋势和低优先级线索。

## use cases
- 用户要求生成 AI 日报或 AI 周报
- 用户要求总结近 24 小时或近 7 天 AI 圈重要进展
- 用户要求把 brief 发到 Discord，把 full 作为附件发送
- 用户要求用 OpenClaw cron 定时自动推送 AI 资讯
- 用户说"推送日报"/"发周报"等主动触发推送

## recommended backend: direct-deepseek

这是推荐默认后端。含义：

- skill 内部自动读取 `~/.config/openclaw/deepseek.env`
- 不要求用户单独给 skill 配 key
- 不依赖 OpenClaw embedded agent provider/runtime 直接调用 deepseek-v4-pro
- OpenClaw agent/cron 只负责触发和推送
- `skill-managed-deepseek` 可以作为兼容别名
- `openclaw-handoff` 只作为调试模式保留
- `none` 是规则 fallback（**绝对不要用于正式推送**）

## workflow

推荐默认工作流（direct-deepseek，一步完成）：

```bash
python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug
```

脚本自动完成：采集 → 去重 → 事件合并 → DeepSeek 编辑 → 渲染 brief/full → 审计。

**重要：脚本运行需要 3-5 分钟（含采集、LLM编辑、翻译、渲染），必须等待脚本完全结束再继续下一步，不要提前中断或超时退出。**

Agent/cron 只需触发上述命令，然后：
1. 运行 `python3 scripts/audit_rendered_report.py --latest --debug`
2. 仅当 `report_ready_for_auto_push=true` 时，发送 brief 到 Discord，并附上 full Markdown
3. 如果审计不通过，只发送"需人工复核"通知和 audit 路径

## mode guidance

### 推荐模式：direct-deepseek（默认）

```bash
python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug
python3 scripts/run_daily_brief.py --lookback-hours 72 --full --llm-backend direct-deepseek --debug
python3 scripts/run_daily_brief.py --lookback-hours 168 --full --llm-backend direct-deepseek --debug
```

- skill 自动从 `~/.config/openclaw/deepseek.env` 读取凭据
- 直接调用 DeepSeek V4 Pro 做编辑判断和中文翻译
- 不需要 agent 手动读写中间文件
- **必须等待脚本完全结束再继续，不要提前中断或超时退出**

### 调试模式：openclaw-handoff

```bash
python3 scripts/run_daily_brief.py --lookback-hours 24 --llm-backend openclaw --prepare-editor --debug
# 仅调试时人工查看 editor-prompt.md 和 editor-output.json
python3 scripts/run_daily_brief.py --lookback-hours 24 --llm-backend openclaw --use-editor-output reports/intermediate/YYYY-MM-DD-editor-output.json --debug
```

- 仅用于调试
- 不是默认定时推送方式
- 不要把它作为推荐路径

### 兼容别名：skill-managed-deepseek

```bash
python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend skill-managed-deepseek --debug
```

- 与 direct-deepseek 使用相同的代码路径
- 作为兼容别名保留

### 规则 fallback：none

```bash
python3 scripts/run_daily_brief.py --lookback-hours 24 --llm-backend none --debug
```

- 不使用 LLM 编辑
- 报告由规则 fallback 生成

## hard rules
- 默认后端为 direct-deepseek（或兼容别名 skill-managed-deepseek）
- **绝对不要使用 --llm-backend none 用于正式推送**，会跳过 LLM 编辑和翻译，生成 fallback 低质量报告
- 不要求用户手动复制长 prompt 作为正常流程
- skill 自动从 `~/.config/openclaw/deepseek.env` 读取凭据
- 不把 openclaw-handoff 写成推荐模式
- 自动推送必须以 rendered audit 通过为准
- 没有 `editor-output.json` 且 LLM 调用失败时，不得声称 READY
- 不要扩源，不要改时间窗口，不要让 raw item 绕过 event_merge
- **脚本运行需要 3-5 分钟，必须等待完全结束再继续，不要提前中断或超时退出**

## output policy
- `brief`：正文直接发 Discord 频道
- `full`：Markdown 作为附件发送
- 如果附件发送失败，在 `brief` 末尾附 `full` 文件路径
- 如果审计不通过，只发送简短失败/需人工复核通知，并附 audit 路径
- 不要把 full 全文直接贴进 Discord 窗口

## safety boundary
- 不读取敏感目录或私钥目录
- 不打印任何 API key（debug 输出只显示 key_detected yes/no 和 credential_source）
- 不把 key 写入报告
- 不上传用户私有文件
- 不执行未知远程脚本
- usage.json 中记录 credential_source，但不记录 key

## required commands
- `python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug`
- `python3 scripts/run_daily_brief.py --lookback-hours 72 --full --llm-backend direct-deepseek --debug`
- `python3 scripts/run_daily_brief.py --lookback-hours 168 --full --llm-backend direct-deepseek --debug`
- `python3 scripts/audit_rendered_report.py --latest --debug`
- **所有命令必须等待完全结束再继续，不要提前中断或超时退出**
