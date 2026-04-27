# OpenClaw Cron — AI Daily Brief 示例

## 每日定时推送

每天 Asia/Tokyo 时间 09:00 生成并推送日报到 Discord 指定频道。

### 基本命令

```bash
openclaw cron add \
  --name "AI Daily Brief" \
  --cron "0 9 * * *" \
  --tz "Asia/Tokyo" \
  --session isolated \
  --agent main \
  --announce \
  --channel discord \
  --to channel:<YOUR_DISCORD_CHANNEL_ID> \
  --message "使用 ai-daily-brief skill 生成今日 AI 圈综合日报（精简版），中文输出。"
```

### 参数说明

| 参数 | 说明 |
|------|------|
| `--name` | cron 任务名称 |
| `--cron` | 5 字段 cron 表达式，这里表示每天 09:00 |
| `--tz` | 时区，根据你的需要调整 |
| `--session isolated` | 使用独立 session，避免污染当前对话 |
| `--agent main` | 使用 main agent |
| `--announce` | 将结果推送到指定频道 |
| `--to` | 推送目标，Discord 频道 ID 或用户 ID |

### 调整执行频率

如果需要更频繁执行：

```bash
# 每 8 小时执行一次
openclaw cron add \
  --name "AI Daily Brief 8h" \
  --every 8h \
  --tz "Asia/Tokyo" \
  --session isolated \
  --agent main \
  --announce \
  --channel discord \
  --to channel:<CHANNEL_ID> \
  --message "使用 ai-daily-brief skill 生成最近 8 小时的 AI 资讯简报，中文输出。"
```

### 管理 cron 任务

```bash
# 列出所有 cron 任务
openclaw cron list

# 查看任务状态
openclaw cron status

# 查看运行历史
openclaw cron runs

# 手动触发一次（调试用）
openclaw cron run <job-id>

# 删除任务
openclaw cron rm <job-id>

# 禁用任务
openclaw cron disable <job-id>
```

### 调试

如果 cron 任务执行失败：

1. 先手动测试 skill：
   ```bash
   cd ~/.openclaw/skills/ai-daily-brief
   python3 scripts/run_daily_brief.py --lookback-hours 24
   ```

2. 确认 openclaw gateway 正常运行：
   ```bash
   openclaw gateway status
   ```

3. 查看 cron 运行日志：
   ```bash
   openclaw cron runs
   ```

4. 检查 openclaw 日志：
   ```bash
   tail -100 /tmp/openclaw/openclaw-$(date +%Y-%m-%d).log | grep -i cron
   ```
