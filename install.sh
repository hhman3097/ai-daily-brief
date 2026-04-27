#!/usr/bin/env bash
set -euo pipefail

SKILL_NAME="ai-daily-brief"
SKILL_DIR="${HOME}/.openclaw/skills/${SKILL_NAME}"
REPO_URL="https://github.com/hhman3097/ai-daily-brief.git"

echo "🦞 AI Daily Brief Skill — One-Click Installer"
echo ""

# Step 1: Clone
if [ -d "${SKILL_DIR}/.git" ]; then
    echo "✓ Skill already installed at ${SKILL_DIR}"
    echo "  Updating..."
    git -C "${SKILL_DIR}" pull --rebase
else
    echo "⬇ Cloning skill..."
    mkdir -p "${HOME}/.openclaw/skills"
    git clone "${REPO_URL}" "${SKILL_DIR}"
    echo "✓ Cloned to ${SKILL_DIR}"
fi

# Step 2: Install Python dependencies
echo ""
echo "📦 Installing Python dependencies..."
cd "${SKILL_DIR}"
if command -v pip3 &>/dev/null; then
    pip3 install -q pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil 2>/dev/null || \
    pip install -q pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil 2>/dev/null || \
    echo "⚠ pip install failed. Install manually: pip install pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil"
    echo "✓ Python dependencies installed"
else
    echo "⚠ pip3 not found. Install manually: pip install pyyaml anthropic requests feedparser beautifulsoup4 python-dateutil"
fi

# Step 3: DeepSeek credentials
echo ""
echo "🔑 DeepSeek API Key Setup"
echo "   The skill needs a DeepSeek API key for the LLM editor."
echo "   You can set it up in one of these ways:"
echo ""
echo "   Option A: Create a credential file (recommended)"
echo "     echo 'DEEPSEEK_API_KEY=sk-your-key-here' > ~/.config/openclaw/deepseek.env"
echo ""
echo "   Option B: Set environment variable"
echo "     export DEEPSEEK_API_KEY=sk-your-key-here"
echo ""

if [ ! -f "${HOME}/.config/openclaw/deepseek.env" ]; then
    echo "⚠ No DeepSeek credential file found at ~/.config/openclaw/deepseek.env"
    read -p "  Enter your DeepSeek API key (or press Enter to skip): " API_KEY
    if [ -n "${API_KEY}" ]; then
        mkdir -p "${HOME}/.config/openclaw"
        echo "DEEPSEEK_API_KEY=${API_KEY}" > "${HOME}/.config/openclaw/deepseek.env"
        chmod 600 "${HOME}/.config/openclaw/deepseek.env"
        echo "✓ Credential saved to ~/.config/openclaw/deepseek.env"
    else
        echo "  Skipped. Set it up later with:"
        echo "    echo 'DEEPSEEK_API_KEY=sk-xxx' > ~/.config/openclaw/deepseek.env"
    fi
else
    echo "✓ DeepSeek credential file found"
fi

# Step 4: Test run
echo ""
echo "🧪 Test Run"
read -p "  Run a quick test? (24h brief, ~3 min) [y/N]: " DO_TEST
if [ "${DO_TEST}" = "y" ] || [ "${DO_TEST}" = "Y" ]; then
    echo "  Running: python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug"
    python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug || \
    echo "⚠ Test run failed. Check the error output above."
else
    echo "  Skipped. Run manually with:"
    echo "    cd ${SKILL_DIR}"
    echo "    python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug"
fi

# Step 5: OpenClaw cron (optional)
echo ""
echo "⏰ OpenClaw Cron Setup (Optional)"
echo "   To auto-generate daily/weekly briefs, add cron jobs:"
echo ""
echo "   # Daily brief at 7:00 AM"
echo "   openclaw cron add \\"
echo "     --name 'AI Daily Brief' \\"
echo "     --cron '0 7 * * *' \\"
echo "     --tz 'Asia/Shanghai' \\"
echo "     --session isolated \\"
echo "     --agent main \\"
echo "     --announce \\"
echo "     --channel discord \\"
echo "     --message '使用 ai-daily-brief skill 生成近 24 小时 AI 日报。使用 direct-deepseek 后端；brief 发 Discord，full 附件。'"
echo ""
echo "   # Weekly brief on Sunday 8:00 PM"
echo "   openclaw cron add \\"
echo "     --name 'AI Weekly Brief' \\"
echo "     --cron '0 20 * * 0' \\"
echo "     --tz 'Asia/Shanghai' \\"
echo "     --session isolated \\"
echo "     --agent main \\"
echo "     --announce \\"
echo "     --channel discord \\"
echo "     --message '使用 ai-daily-brief skill 生成近 7 天 AI 周报。使用 direct-deepseek 后端；brief 发 Discord，full 附件。'"
echo ""

echo "✅ Installation complete!"
echo "   Skill location: ${SKILL_DIR}"
echo "   Docs: ${SKILL_DIR}/README.md"
echo "   Quick start: cd ${SKILL_DIR} && python3 scripts/run_daily_brief.py --lookback-hours 24 --full --llm-backend direct-deepseek --debug"