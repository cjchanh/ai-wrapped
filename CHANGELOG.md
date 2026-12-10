# Changelog

All notable changes to `ai-wrapped` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-09

### Added
- **24 read-only AI agent adapters** (`14 supported`, `10 experimental`) covering Claude Code, Codex CLI, Antigravity, OpenCode, Cursor, Devin CLI, Grok CLI, Muse Code, Hermes Agent, Pi Agent, Continue, Aider, Generic CSV/JSONL, and upstream imports (`ccusage`, `tokscale`, `CodeBurn`) with automatic `(agent, day)` deduplication.
- **5-bucket token honesty:** Strict separation of `input`, `output`, `cache_read`, `cache_write`, and `reasoning` tokens, displaying **Fresh I/O (`input + output + reasoning`)** alongside **Gross Total** on every headline.
- **Self-contained offline HTML Wrapped deck** (`--theme editorial` and `--theme midnight`) with torn-paper monospace Receipt Strips (`Source · Window · Method`), Source Coverage Windows, labeled `--anchor` UI counters, 365-day contribution heatmap, 53-week trajectory, 24-hour polar clock, Agent Harness DNA, and offline Canvas-to-PNG downloads (`1200×630` OpenGraph & `1080×1920` Vertical Story).
- **Canva & Figma Creator Pack** (`ai-wrapped export-pack` and `--export-pack <dir>` on `build`/`demo`): generates `canva_bulk_create.csv`, editable `1080×1920` layered story SVGs, `share_digest.md`, and `video_storyboard.json` — strictly fail-closed in public mode.
- **Zero-dependency stdio MCP server** (`ai-wrapped mcp` / `ai-wrapped-mcp`) exposing `ai_wrapped_adapters`, `ai_wrapped_summary`, `ai_wrapped_export_pack`, and `ai_wrapped_audit_privacy` for Claude Code, Cursor, and Codex.
- **Privacy-by-Default gate & standalone auditor** (`ai-wrapped audit-privacy`): public mode ON by default, deterministic repo aliasing (`Project-01..NN`), opt-in `--spend`/`--health`/`--include-prompts`/`--idea-funnel`, and fail-closed leak detection before writing any output.
- **GitHub Actions CI** across Python `3.10`–`3.13` on Ubuntu and macOS with zero-dependency AST verification.
