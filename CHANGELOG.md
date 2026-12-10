# Changelog

All notable changes to `ai-wrapped` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.1] - 2026-12-09

### Security & Hardening
- **MCP root confinement (`--allow-root` / `AI_WRAPPED_MCP_ROOTS`):** Confined `ai-wrapped mcp` read/write paths via `os.path.realpath()` (macOS `/var` -> `/private/var` safe, symlink-escape resistant) and enforced a fail-closed `10 MiB` (`MAX_AUDIT_FILE_BYTES`) cap in `ai_wrapped_audit_privacy`.
- **Webhook & labeled secret redaction:** Extended `privacy.py` to redact Slack, Discord, Zapier, and Microsoft Teams webhook URLs (`[REDACTED_WEBHOOK]`) and explicit labeled secret assignments (`[REDACTED_SECRET]`) while preserving 40-char git commit SHAs with zero false positives.
- **Security policy:** Added `SECURITY.md` documenting the local-only threat model, MCP stdio trust boundary, `--allow-root` / `AI_WRAPPED_MCP_ROOTS` configuration, read-only SQLite posture, and responsible disclosure.
- **SQL identifier quoting & schema safety:** Standardized `quote_sqlite_ident` across `devin` and `goose` SQLite queries and clamped negative token counts to `0` in `TokenBucket.add()`.

### Fixed
- **Upstream deduplication rollup preservation:** Fixed `deduplicate_upstream_results` in `aggregator.py` so mixed fixtures containing both summary rollups (`daily_tokens`, `hourly_tokens`, `models`) and partial `events` preserve non-event hourly and model totals without dropping or double-counting.

### Added & Improved
- **24-adapter test suite & hardening regressions:** Added dedicated real-schema unit tests across all 24 adapters (`tests/test_adapter_coverage_all24.py`, including all 10 experimental adapters) verifying clean/populated `detect()`, `scan()`, corrupt-file resilience, and read-only guarantees, plus `tests/test_audit_v011_hardening.py`.
- **CI hygiene & lint gates:** Upgraded `.github/workflows/ci.yml` with a deterministic pure-Python clean-room & secret pattern scan and critical `ruff` checks (`E9,F63,F7,F82`) alongside the 8-job Python `3.10`–`3.13` Ubuntu/macOS matrix.
- **README visuals & trust docs:** Updated `README.md` with visual previews and an MCP Trust Boundary section.

## [0.1.0] - 2026-12-09

### Added
- **24 read-only AI agent adapters** (`14 supported`, `10 experimental`) covering Claude Code, Codex CLI, Antigravity, OpenCode, Cursor, Devin CLI, Grok CLI, Muse Code, Hermes Agent, Pi Agent, Continue, Aider, Generic CSV/JSONL, and upstream imports (`ccusage`, `tokscale`, `CodeBurn`) with automatic `(agent, day)` deduplication.
- **5-bucket token honesty:** Strict separation of `input`, `output`, `cache_read`, `cache_write`, and `reasoning` tokens, displaying **Fresh I/O (`input + output + reasoning`)** alongside **Gross Total** on every headline.
- **Self-contained offline HTML Wrapped deck** (`--theme editorial` and `--theme midnight`) with torn-paper monospace Receipt Strips (`Source · Window · Method`), Source Coverage Windows, labeled `--anchor` UI counters, 365-day contribution heatmap, 53-week trajectory, 24-hour polar clock, Agent Harness DNA, and offline Canvas-to-PNG downloads (`1200×630` OpenGraph & `1080×1920` Vertical Story).
- **Canva & Figma Creator Pack** (`ai-wrapped export-pack` and `--export-pack <dir>` on `build`/`demo`): generates `canva_bulk_create.csv`, editable `1080×1920` layered story SVGs, `share_digest.md`, and `video_storyboard.json` — strictly fail-closed in public mode.
- **Zero-dependency stdio MCP server** (`ai-wrapped mcp` / `ai-wrapped-mcp`) exposing `ai_wrapped_adapters`, `ai_wrapped_summary`, `ai_wrapped_export_pack`, and `ai_wrapped_audit_privacy` for Claude Code, Cursor, and Codex.
- **Privacy-by-Default gate & standalone auditor** (`ai-wrapped audit-privacy`): public mode ON by default, deterministic repo aliasing (`Project-01..NN`), opt-in `--spend`/`--health`/`--include-prompts`/`--idea-funnel`, and fail-closed leak detection before writing any output.
- **GitHub Actions CI** across Python `3.10`–`3.13` on Ubuntu and macOS with zero-dependency AST verification.
