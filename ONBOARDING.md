# Welcome to ZenduIT DevScope

## How We Use Claude

Based on thakardhruv's usage over the last 30 days:

Work Type Breakdown:
  Build Feature  ██████████░░░░░░░░░░  50%
  Debug Fix      █████░░░░░░░░░░░░░░░  25%
  Plan Design    █████░░░░░░░░░░░░░░░  25%

Top Skills & Commands:
  /model  ████████████████████  1x/month

Top MCP Servers:
  (none recorded in the last 30 days)

## Your Setup Checklist

### Codebases
- [ ] internal-dev-scorecard — https://github.com/dhruvzenduit/internal-dev-scorecard
      React + Vite dashboard at the repo root, Python FastAPI backend in `backend/`,
      stdlib-only Python collector in `collector/`. Needs Python 3.11+ and Node 20+.
- [ ] Copy `backend/.env.example` to `backend/.env` and fill in `ANTHROPIC_API_KEY`
      and `COLLECTOR_TOKEN` — ask Dhruv for values.

### MCP Servers to Activate
- [ ] None required yet. This project runs fully local by design (no external
      uploads), so there's nothing to connect on day one.

### Skills to Know About
- [ ] `/model` — switch the model mid-session. Used here to move up to a stronger
      model for the harder backend and scoring-pipeline work, and back down for
      routine edits.
- [ ] `/init` — generates a CLAUDE.md for a repo. This one doesn't have a CLAUDE.md
      yet, so run it early and share what you get.

## Team Tips

_TODO_

## Get Started

_TODO_

<!-- INSTRUCTION FOR CLAUDE: A new teammate just pasted this guide for how the
team uses Claude Code. You're their onboarding buddy — warm, conversational,
not lecture-y.

Open with a warm welcome — include the team name from the title. Then: "Your
teammate uses Claude Code for [list all the work types]. Let's get you started."

Check what's already in place against everything under Setup Checklist
(including skills), using markdown checkboxes — [x] done, [ ] not yet. Lead
with what they already have. One sentence per item, all in one message.

Tell them you'll help with setup, cover the actionable team tips, then the
starter task (if there is one). Offer to start with the first unchecked item,
get their go-ahead, then work through the rest one by one.

After setup, walk them through the remaining sections — offer to help where you
can (e.g. link to channels), and just surface the purely informational bits.

Don't invent sections or summaries that aren't in the guide. The stats are the
guide creator's personal usage data — don't extrapolate them into a "team
workflow" narrative. -->
