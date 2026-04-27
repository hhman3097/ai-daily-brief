# AI Daily Brief Maintenance Rules

## 项目目标

生成可定时推送的 AI 圈近 24/72 小时报告，要求可靠、少错、少漏、不过度扩写。

## 核心原则

- 宁可少写，不要写错。
- Top 5 不凑数。
- 最终 Markdown 审计是唯一自动推送依据。
- raw item 不得绕过 event_merge。
- 社区信号只允许真正社区来源。
- 不确定内容必须降级。
- why_important 不得模板化。

## 禁止事项

- 不要继续扩源，除非用户明确要求。
- 不要把普通 PR、活动、营销内容放进 Top 5。
- 不要把官方博客放进社区信号。
- 不要把低质量 GitHub Trending 放进开源栏目。
- 不要让趋势模块引用未渲染事件。
- 不要在 audit 不通过时声称可自动推送。

## 维护约束

- Top 5 只允许 major_event=true 的 merged event。
- 弱内容宁可删除，也不要补位。
- final Markdown 中出现的趋势依据，必须能在同一份报告正文里找到对应条目。
- paper_research 与 embodied_robotics 不得重复展示同一论文。
- 社区来源必须标明未完全确认，且不得冒充官方确认。

## 必跑命令

```bash
python3 scripts/run_daily_brief.py --lookback-hours 72 --brief --debug
python3 scripts/run_daily_brief.py --lookback-hours 72 --full --debug
python3 scripts/audit_rendered_report.py --latest --debug
```
