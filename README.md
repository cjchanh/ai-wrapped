# `ai-wrapped`

[![CI](https://github.com/cjchanh/ai-wrapped/actions/workflows/ci.yml/badge.svg)](https://github.com/cjchanh/ai-wrapped/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-0%20stdlib--only-2ea44f.svg)](pyproject.toml)
[![100% Offline](https://img.shields.io/badge/Network-100%25%20Offline-111111.svg)](#privacy-by-default-guarantees)
[![Privacy by Default](https://img.shields.io/badge/Privacy-ON%20by%20Default-6f42c1.svg)](#privacy-by-default-guarantees)

**Tokens joined to git output and real cash, every number traceable to its source — 100% offline, privacy ON by default, with Canva/Figma creator packs and a zero-dependency MCP server.**

<p align="center">
  <img src="docs/assets/preview-editorial-hero.png" alt="ai-wrapped Editorial Hero Slide showing Fresh I/O tokens, Gross Total tokens, Shipped Commits, Real Cash Paid, and a torn-paper Receipt Strip" width="100%" />
</p>

`ai-wrapped` turns your local AI coding logs, git repositories, optional real cash ledger, and upstream JSON exports (`ccusage`, `tokscale`, `CodeBurn`) into:
- A self-contained offline HTML Wrapped deck (`--theme editorial` or `--theme midnight`) with a torn-paper monospace **Receipt Strip** on every slide
- Pure-SVG and offline Canvas-to-PNG share cards (`1200×630` OpenGraph, `1080×1350` Story, `1080×1920` Vertical Story)
- A **Canva & Figma Creator Pack** (`canva_bulk_create.csv`, editable `1080×1920` layered story SVGs, `share_digest.md`, `video_storyboard.json`)
- A local **stdio MCP server** (`ai-wrapped mcp`) so Claude Code, Cursor, and Codex can query your Wrapped stats and export packs directly

---

## Visual Tour *(100% Synthetic Demo)*

| Editorial Color-Blocked Heatmap & Receipt | Midnight Dark Theme & 24-Hour Polar Clock |
| :---: | :---: |
| ![Editorial Consistency Heatmap](docs/assets/preview-editorial-trajectory.png) | ![Midnight 24-Hour Polar Clock](docs/assets/preview-midnight-theme.png) |

| Live `9:16` Vertical Story Preview Mode | `1200×630` OpenGraph Share Card (`SVG` / `PNG`) |
| :---: | :---: |
| ![Live 9:16 Vertical Story Mode](docs/assets/preview-story-mode.png) | ![OpenGraph Social Card](docs/assets/social-card-og.png) |

<details>
<summary><strong>Preview <code>1080×1920</code> Vertical Story Poster (Canva / Figma Layered SVG)</strong></summary>
<p align="center">
  <img src="docs/assets/story-card-vertical.png" alt="1080x1920 Vertical Story Poster Card with Fresh I/O vs Gross ratio, Top Models, Weekly Trajectory, and Receipt Strip" width="360" />
</p>
</details>

---

## 1-Command Quickstart

Run directly with `uvx` or from a fresh clone with zero third-party installs:

```bash
# Instant zero-install run via uvx directly from GitHub
uvx --from git+https://github.com/cjchanh/ai-wrapped ai-wrapped demo --out ai-wrapped-demo.html --card ai-wrapped-demo-card.svg

# Or directly from a fresh clone (pure Python 3.10+ stdlib)
python3 -m ai_wrapped demo --out examples/sample_wrapped.html --card examples/sample_card.svg
```

### Everyday CLI Commands

```bash
# 1. See which of the 24 adapters are supported vs. experimental and detected locally
python3 -m ai_wrapped adapters

# 2. Build your public-safe Wrapped deck (privacy ON by default!)
python3 -m ai_wrapped build \
  --since 2026-01-01 \
  --until 2026-12-31 \
  --repos ~/code \
  --theme editorial \
  --out my-wrapped.html \
  --card my-card.svg \
  --export-pack ./creator-pack

# 3. Combine local logs with upstream ccusage / tokscale / CodeBurn exports + a labeled UI anchor
python3 -m ai_wrapped build \
  --repos ~/code \
  --import-upstream ccusage-daily.json \
  --anchor claude=50000000000:"Claude /stats UI" \
  --spend real-cash.csv \
  --theme midnight \
  --out my-wrapped.html \
  --card my-card.svg

# 4. Generate a standalone Canva & Figma Creator Pack (or test with --demo)
python3 -m ai_wrapped export-pack --demo --out-dir ./demo-pack
python3 -m ai_wrapped export-pack --repos ~/code --out-dir ./my-pack

# 5. Opt OUT of public redaction for local private viewing only
python3 -m ai_wrapped build --repos ~/code --private --show-repos --out private-wrapped.html

# 6. Audit any HTML, SVG, CSV, Markdown, or JSON export for PII/secrets (exit 0 PASS / 1 FAIL)
python3 -m ai_wrapped audit-privacy my-wrapped.html my-card.svg ./creator-pack/canva_bulk_create.csv
```

Optional editable install adds the `ai-wrapped` and `ai-wrapped-mcp` console scripts (`pip install -e .`).

---

## Canva Bulk Create & MCP Workflow

### 1. Export a Canva & Figma Creator Pack

Pass `--export-pack <dir>` to `build` or `demo`, or run the dedicated `export-pack` subcommand:

```bash
python3 -m ai_wrapped export-pack --demo --out-dir ./creator-pack
```

Every pack is audited fail-closed in public mode before writing a single file and contains:
- `canva_bulk_create.csv` — RFC 4180 CSV ready for **Canva Bulk Create** (one row per slide with headline, Fresh I/O, Gross Total, receipt footer, and callout fields)
- `story_cards/*.svg` — Editable `1080×1920` vertical story slides with semantic `<g id="layer-...">` groups and editable `<text>` nodes for **Figma** and **Canva** (plus `summary_og.svg`, `summary_story.svg`, and `wrapped_report.json`)
- `share_digest.md` — Clean Markdown summary for X/LinkedIn/Substack posts
- `video_storyboard.json` — Timed scene-by-scene storyboard for short-form launch reels

See [docs/CANVA_AND_FIGMA.md](docs/CANVA_AND_FIGMA.md) for the step-by-step Canva Bulk Create and Figma import guide.

### 2. Connect the Local MCP Server (`Claude Code` / `Cursor` / `Codex`)

`ai-wrapped` ships a zero-dependency `stdio` JSON-RPC 2.0 MCP server (`ai-wrapped mcp` or `ai-wrapped-mcp`) exposing 4 read-only / privacy-gated tools:
- `ai_wrapped_adapters` — inspect local adapter detection and stability
- `ai_wrapped_summary` — compute a public-safe Wrapped summary (privacy ON by default)
- `ai_wrapped_export_pack` — generate a fail-closed Creator Pack into a target directory
- `ai_wrapped_audit_privacy` — scan arbitrary text or files for PII, paths, and secret leaks

Add this to your MCP config (`~/.claude.json`, `.cursor/mcp.json`, or Codex MCP settings):

```json
{
  "mcpServers": {
    "ai-wrapped": {
      "command": "python3",
      "args": ["-m", "ai_wrapped", "mcp"]
    }
  }
}
```

Or run directly from GitHub via `uvx` (zero manual install):

```json
{
  "mcpServers": {
    "ai-wrapped": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/cjchanh/ai-wrapped", "ai-wrapped-mcp"]
    }
  }
}
```

### 3. MCP Trust Boundary

The local `stdio` MCP server confines filesystem access so model-generated tool arguments cannot escape your intended workspace:

- **Default policy:** Writes (`out_dir`) are confined to the current working directory (`cwd`); reads (`file_path`, `home`, `repos`, `spend`, `import_upstream`) are confined to `[cwd, home]`.
- **Strict policy (recommended):** Pass one or more `--allow-root <dir>` flags (repeatable) or set `AI_WRAPPED_MCP_ROOTS` (`:`-separated on POSIX, `;`-separated on Windows). Both reads and writes are then strictly restricted to those roots with no implicit `cwd` or `home` fallback:

```json
{
  "mcpServers": {
    "ai-wrapped": {
      "command": "python3",
      "args": ["-m", "ai_wrapped", "mcp", "--allow-root", "/path/to/workspace"]
    }
  }
}
```

All paths are canonicalized with `os.path.realpath()` (blocking symlink escapes and `..` traversals), and `ai_wrapped_audit_privacy` file reads fail closed above `10 MiB`. See [SECURITY.md](SECURITY.md) for the full threat model and responsible disclosure policy.

---

## Why `ai-wrapped`?

- **Fresh vs. Gross honesty:** Always keeps all 5 token buckets (`input`, `output`, `cache_read`, `cache_write`, `reasoning`) strictly separate, displaying **Fresh I/O (`input + output + reasoning`)** alongside **Gross Total (incl. prompt cache)** on every headline.
- **Every slide carries a receipt:** A torn-paper monospace Receipt Strip sits at the bottom of every slide naming its exact **Source · Window · Method**.
- **Source Coverage Windows & Labeled Anchors:** Shows the exact date span each local tool actually had on disk (including a built-in notice when Claude Code's 30-day default transcript deletion window applies) and keeps external `--anchor` UI counters visibly separate from local daily sums.
- **Interoperates with upstream tools:** Import existing JSON exports from `ccusage`, `tokscale`, and `CodeBurn` via `--import-upstream` with automatic `(agent, day)` deduplication against local scans.
- **Privacy ON by default:** `build` and `export-pack` default to `public` mode with deterministic repo aliasing (`Project-01..NN`), zero API list-price hype, zero raw spend line items, zero raw prompts, and a fail-closed leak check. Opt out locally with `--private --show-repos`.
- **Zero dependencies, 100% offline:** Pure Python 3.10+ stdlib. Generated HTML has zero external fonts, scripts, CDN links, or network calls.

---

## Adapter Matrix (`14 supported` · `10 experimental`)

We label every adapter honestly: **`supported`** adapters are verified against real on-disk schemas or documented upstream JSON formats; **`experimental`** adapters use best-effort cross-platform parsers for tools whose local storage varies across versions.

### Supported Adapters (14)

| Adapter | Display Name | Type | Local / Upstream Sources (Read-Only) |
|---|---|---|---|
| `upstream` | Upstream Import (`ccusage` / `tokscale` / `CodeBurn`) | `upstream` | Opt-in via `--import-upstream <file.json>` (auto-deduped vs. local) |
| `claude` | Claude Code | `local` | `~/.claude/projects/**/*.jsonl`, `stats-cache.json` (warns on 30d retention) |
| `codex` | Codex CLI | `local` | `~/.codex/sessions/**/rollout-*.jsonl(.zst)`, `archived_sessions` |
| `antigravity` | Antigravity | `local` | `~/.gemini/antigravity*/brain/**`, conversation summaries DB |
| `opencode` | OpenCode | `local` | `~/.local/share/opencode/opencode.db` (v1 & v2 schemas) |
| `cursor` | Cursor | `local` | `~/.cursor/ai-tracking/ai-code-tracking.db`, `~/.cursor/chats`, CSV exports |
| `devin` | Devin CLI | `local` | `~/.local/share/devin/cli/sessions.db`, `~/.devin`, ATIF exports via `--extra` |
| `grok` | Grok CLI | `local` | `~/.grok` local session and history JSONL logs |
| `muse` | Muse Code | `local` | `~/.local/share/muse/session-index.db`, `sessions/**/*.jsonl` |
| `hermes` | Hermes Agent | `local` | `~/.hermes/state.db` (`sessions`, `session_model_usage`, `messages`) |
| `pi` | Pi Agent | `local` | `~/.pi/agent/sessions/**/*.jsonl` |
| `continue` | Continue | `local` | `~/.continue/sessions/*.json`, `dev_data` |
| `aider` | Aider | `local` | `~/.aider.chat.history.md`, `.aider.llm.history` |
| `generic` | Generic CSV / JSONL | `local` | Any custom tool via `--extra generic=usage.csv` |

### Experimental Adapters (10)

| Adapter | Display Name | Notes |
|---|---|---|
| `gemini-cli` | Gemini CLI | `~/.gemini/tmp/**/chats/session-*.json` |
| `cline` | Cline | `~/.cline/tasks/*` and IDE globalStorage |
| `roo-code` | Roo Code | IDE globalStorage (`roo-cline/tasks/*`) |
| `goose` | Goose | Cross-platform local Goose session stores |
| `zed` | Zed AI | Local Zed assistant thread artifacts |
| `windsurf` | Windsurf | Local Windsurf session artifacts |
| `copilot` | GitHub Copilot | Local VS Code Copilot Chat storage |
| `kiro` | Kiro | Local Kiro session stores |
| `crush` | Crush | Local Crush session stores |
| `factory` | Factory Droid | Local Factory session logs |

---

## Interactive Deck & Offline Share Cards

Every slide adapts cleanly to the data you supply — optional layers (`--spend`, `--health`, `--include-prompts`, `--idea-funnel`) stay strictly opt-in and auto-hide when omitted:

- **Editorial & Midnight Themes:** Choose `--theme editorial` (default) or `--theme midnight`, and toggle themes or `16:9` / `9:16` preview modes live inside the deck.
- **Cover & Token Anatomy:** Twin **Fresh I/O** + **Gross Total** headlines and all 5 token buckets separated.
- **Consistency & Weekly Trajectory:** 365-day interactive contribution heatmap + 53-week bar chart with live **Tokens / Commits / Spend** toggles.
- **Multi-Agent Roster & Source Coverage Windows:** Observed date spans per source, stability tags, Claude 30-day retention alerts, and cleanly separated `--anchor` badges.
- **Model Leaderboard & 24-Hour Polar Clock:** Top models with reasoning/cache split + circadian clock and session duration percentiles.
- **Real Cash Paid & Unit Economics** *(opt-in `--spend`)*: Real cash deployed (with refund/credit netting), `$/Commit`, `$/1K Net LOC`, and monthly cash curve — zero retail list-price hype in public mode.
- **Work Categories, Code Churn & Repo Lifespan** *(with `--repos`)*: Stacked monthly focus shifts, net LOC added/deleted, churn ratio, language bars, Code/Test/Docs split, and `SUSTAINED` vs. `BURST` repos.
- **Agent Harness DNA:** 7 canonical tool-call families, subagent fan-out, and error/retry rate.
- **Final Shareable Poster Card:** Built-in offline Canvas-to-PNG downloads for **`1200×630` OpenGraph** and **`1080×1920` Vertical Story**, Copy Stats Digest, Scroll All mode, and keyboard/touch navigation.

---

## Privacy-by-Default Guarantees

- **Public mode is the default** on `ai-wrapped build`, `ai-wrapped export-pack`, and `build_wrapped_report()`.
- **Automatic repo anonymization (`Project-01..NN`)** is ON by default in public mode (`--show-repos` opts out).
- **Opt-in sensitive layers:** `--spend`, `--health`, `--include-prompts`, and `--idea-funnel` are never loaded unless explicitly requested.
- **Zero list-price hype or raw rows in public output:** Public mode strips retail list-price estimates, raw spend transactions/notes, and raw prompt text, and runs a fail-closed leak audit (`audit_text_for_leaks`) before writing HTML, SVG, or Creator Pack files.
- **Read-only local inspection:** SQLite databases are opened via percent-encoded `file://...?mode=ro` URIs with `PRAGMA query_only = ON`; zero network requests are ever made.

---

## Pre-Generated Scrubbed Demo

Open directly in any browser (no web server needed):
- Deck: `examples/sample_wrapped.html`
- Social card (`1200×630`): `examples/sample_card.svg`
- Vertical story card (`1080×1920`): `examples/sample_story.svg`
- Regenerate anytime: `python3 examples/generate_demo.py` or `python3 -m ai_wrapped demo --out examples/sample_wrapped.html --card examples/sample_card.svg`

---

## Contributing & License

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for adapter authoring guidelines and verification checks, and [CHANGELOG.md](CHANGELOG.md) for release history.

Licensed under the [MIT License](LICENSE).
