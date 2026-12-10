# `ai-wrapped` v0.1 Release Checklist

Pre-release verification checklist for cutting a clean, honest, privacy-first `v0.1` open-source release.

## 1. Core Product Positioning & Honesty
- [x] Every headline metric is traceable to its source, date window, and calculation method via the per-slide Receipt Strip.
- [x] Token accounting keeps all 5 buckets strictly separate (`input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`) and displays **both** Fresh I/O (`input + output + reasoning`) and Gross (`total incl. cache`).
- [x] Source Coverage Windows clearly report the exact `first_day..last_day` span observed per local tool (including the Claude Code 30-day default transcript retention warning when local history spans `<= 35` days).
- [x] External vendor totals passed via `--anchor` are stored and rendered separately from measured local `daily_tokens` (never silently mixed).
- [x] Adapter stability is explicitly labeled (`supported` vs `experimental`) in code, `ai-wrapped adapters`, and `README.md`.
- [x] Interoperates cleanly with `ccusage`, `tokscale`, and `CodeBurn` JSON exports via `--import-upstream` (`UpstreamImportAdapter`, tagged `source_type="upstream"`).

## 2. Privacy-by-Default Guarantees
- [x] `privacy_mode="public"` and repository anonymization (`Project-01..Project-NN`) are **ON by default** on both `build_wrapped_report(...)` and `ai-wrapped build` (users explicitly opt out with `--private` and `--show-repos`).
- [x] Health overlays (`--health`), spend ledgers (`--spend`), and prompt metadata (`--include-prompts`) are strictly **opt-in**.
- [x] In `public` mode, raw spend transaction rows, raw prompt samples, emails, home paths, API keys/tokens, JWTs, phone numbers, and card suffixes are stripped/redacted and fail-closed audited by `audit_text_for_leaks`.
- [x] API list-price equivalent figures are never shown as public headline claims.
- [x] Embedded HTML JSON escapes `<` as `\u003c` to prevent `</script>` XSS breakouts; SVG cards XML-escape all text and attribute values including quotes.

## 3. Zero-Dependency & Offline Portability
- [x] Python 3.10+ stdlib only (`dependencies = []` in `pyproject.toml`; AST import check enforces zero unguarded third-party imports across `ai_wrapped/` and `examples/`).
- [x] Generated HTML decks have zero external CDN, font, CSS, or JS URLs (100% offline).
- [x] Fresh-clone 1-command offline smoke test (`python3 -m ai_wrapped demo`) exits `0`, produces valid HTML + SVG, and passes `audit-privacy`.
- [x] Read-only SQLite URI access (`?mode=ro`) on all user agent databases; user directories are never mutated.

## 4. Synthetic Demo & Clean-Room Hygiene
- [x] `examples/sample_wrapped.html` and `examples/sample_card.svg` contain synthetic data only: zero personal data, zero health overlay, zero prompt text, zero raw spend line items, zero list-price headline hype.
- [x] Full repo clean-room scan confirms zero personal usernames/paths, zero emails, zero API keys/tokens, and zero non-public internal references.

## 5. Verification Gates Before Tagging `v0.1.0`
- [x] Full automated test suite green (`pytest -v`: `163/163` passed, including 24-adapter coverage, `test_exporters_and_mcp.py` with MCP root confinement, `SECURITY.md` trust-boundary verification, fresh-clone 1-command offline demo test, and security hardening regression suite).
- [x] Python 3.10 runtime compatibility verified (`compileall`, `demo --export-pack`, `export-pack --demo`, `mcp --self-test`, and `audit-privacy` all green on Python `3.10`).
- [x] Creator pack & stdio MCP server verified (`canva_bulk_create.csv`, `share_digest.md`, `video_storyboard.json`, editable `1080x1920` `story_cards/*.svg`, fail-closed `PrivacyLeakError`, and `Content-Length` + newline JSON-RPC framing across all 4 MCP tools).
- [x] Bytecode compile clean (`python3 -m compileall -q ai_wrapped examples tests`).
- [x] Privacy audit green on all checked-in examples (`python3 -m ai_wrapped audit-privacy examples/sample_wrapped.html examples/sample_card.svg examples/sample_story.svg`: `0` findings).
- [x] Live browser visual QA verified (`0` JS/console errors, `Editorial` + `Midnight` themes, `16:9` Deck + `9:16` Vertical Story toggle, `14/14` slides with per-slide receipt strips, Fresh + Gross headlines, offline `1200x630` & `1080x1920` Canvas-to-PNG export, zero `NaN`/`undefined`).
- [ ] Maintainer review & explicit approval before tagging or publishing.
