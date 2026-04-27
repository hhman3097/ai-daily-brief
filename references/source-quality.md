# AI Daily Brief — Source Quality Reference

## Source Levels

| Level | Description | Examples | Trust |
|-------|-------------|----------|-------|
| S | Official/primary source | OpenAI Blog, Meta AI Blog, NVIDIA Blog, arXiv, DeepMind Blog | 高 |
| A | Trusted media/research | TechCrunch AI, The Verge AI, Ars Technica AI, The Decoder, MIT TR AI | 高 |
| B | Community/aggregator | GitHub Trending, HF Models, Hacker News, Reddit | 中 |
| A | High-quality aggregator | smol.ai (community-curated AI news aggregator) | 中-高 |
| C | Rumor/leak/single account | Single tweet, unverified leak | 低 |

## Community Signal Qualification

真正的社区信号必须满足：
1. 来自社区平台（Reddit, HN, GitHub issues, HF discussion, X/Twitter, Bilibili/知乎/小红书等）
2. 不接受 TechCrunch、Verge、Ars Technica、The Decoder 等媒体作为社区信号
3. 不接受单个0下载0赞HF模型
4. 至少满足一个条件：
   - 多平台讨论（≥2个独立来源）
   - 高互动量（score>50 或 comments>30）
   - 有开发者实测/issue/PR/benchmark支撑
   - 与新模型/新产品/新工具/新价格变化有关

## GitHub Project Quality Gates

- stars ≥ 10 (minimum)
- 有 README 完整说明
- 与 AI 基础设施/模型/Agent/多模态/机器人相关
- 有 recent commit/release

## HF Model Quality Gates

- downloads > 0 或 likes > 0
- 有 pipeline_tag
- 最近30天内更新
- 过滤：sentence-transformers 旧模型、bert-base 等经典模型（若未近期更新）

## Embodied AI Strict Rules

"具身智能与机器人专项"只收录命中以下关键词的内容：
- robot, robotics, embodied AI, humanoid
- manipulation, mobile manipulation, dexterous
- VLA, vision-language-action
- sim-to-real, robot learning, imitation learning
- Isaac Lab, MuJoCo, LeRobot, OpenVLA, GR00T
- π0/pi0/pi0.5, DROID, ALOHA, LIBERO
- physical robot（不能只写 physical AI）

"Physical AI" 不单独作为入选依据（NVIDIA营销泛化使用）。
