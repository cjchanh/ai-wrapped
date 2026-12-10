# Contributing to `ai-wrapped`

Thank you for helping make `ai-wrapped` the cleanest, most honest, privacy-first offline AI usage Wrapped generator.

## Core Design Principles

Every contribution must follow these non-negotiable rules:

1. **Zero third-party runtime dependencies.** All production code under `ai_wrapped/` and `examples/` must use the Python 3.10+ standard library only (guarded optional acceleration imports inside `try/except` only).
2. **100% offline & read-only.** Never make network calls, never require API keys or browser logins, and never write to or lock live agent databases (always open SQLite via `open_sqlite_ro()`).
3. **Privacy ON by default.** Never commit real session transcripts, personal emails, usernames, home paths, API tokens, spend line items, or private repository names. Always verify public exports with `python3 -m ai_wrapped audit-privacy`.
4. **Honest token & stability accounting.** Always keep `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, and `reasoning_tokens` strictly separate, and tag adapters honestly as `stability = "supported"` (live-schema verified) or `stability = "experimental"`.
5. **Cross-platform path hygiene.** Always resolve paths relative to `(home or Path.home())` — never hardcode user home directories.
6. **Fail gracefully.** Missing directories, corrupt JSONL lines, locked databases, or missing optional binaries (`zstd`, `rsvg-convert`) must emit warnings or fall back cleanly without crashing.

## Development Setup

```bash
git clone <repo-url>
cd ai-wrapped
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

## Adding a New AI Agent Adapter

Adapters live in `ai_wrapped/adapters/` and inherit from `BaseAdapter` in `ai_wrapped/adapters/base.py`.

1. **Create or update an adapter module** under `ai_wrapped/adapters/`:
   ```python
   from pathlib import Path
   from ai_wrapped.adapters.base import BaseAdapter, accumulate_event, in_date_range, iter_jsonl, parse_timestamp
   from ai_wrapped.schema import AdapterResult, SessionRecord, TokenEvent

   class ExampleAgentAdapter(BaseAdapter):
       name = "example-agent"
       display_name = "Example Agent"
       category = "cli"  # "cli" | "ide" | "orchestrator" | "upstream" | "generic"
       stability = "experimental"  # "supported" once verified on real logs
       description = "Parses local Example Agent session logs."

       def default_paths(self, home: Path | None = None) -> list[Path]:
           root = home or Path.home()
           return [root / ".example-agent" / "sessions"]

       def scan(
           self,
           since: str | None = None,
           until: str | None = None,
           home: Path | None = None,
           extra_paths: list[Path] | None = None,
           include_prompts: bool = False,
       ) -> AdapterResult:
           paths = self.detect(home=home, extra_paths=extra_paths)
           result = AdapterResult(
               agent=self.name,
               display_name=self.display_name,
               category=self.category,
               stability=self.stability,
               source_type="local",
               detected=bool(paths),
               source_paths=[str(p) for p in paths],
           )
           if not paths:
               return result
           # Stream files with iter_jsonl() or open_sqlite_ro(), filter via in_date_range(),
           # keep all 5 token buckets strictly separate, and call accumulate_event(result, event).
           return result
   ```

2. **Register the adapter** in `ai_wrapped/adapters/__init__.py` inside `_ADAPTER_SPECS`.
3. **Avoid double-counting.** If an agent logs streaming chunks or both summary and per-model usage tables, deduplicate by request/message ID or prefer the canonical table with a clear fallback.
4. **Preserve prompt privacy.** Only populate `prompt_lengths` and coarse non-PII `prompt_topics` when `include_prompts=True` — never store or emit raw prompt text in public reports.
5. **Write synthetic unit tests** under `tests/` using `tmp_path` fixtures covering:
   - Missing paths (`detected=False`, zero crash)
   - Realistic synthetic token/session/tool data and 5-bucket separation
   - Date filtering (`since` / `until`)
   - Malformed or truncated input resilience

## Updating Renderers or Analytics

- **HTML Deck (`ai_wrapped/render_html.py`):**
  - Keep output 100% self-contained (zero external fonts, CSS, JS, or image URLs).
  - Include the torn-paper monospace Receipt Strip footer on every slide (`Source · Window · Method`).
  - Display Fresh I/O and Gross Total distinctly, and never surface list-price hype in public mode.
  - Escape embedded JSON safely (`<` -> `\u003c`, `\u2028`, `\u2029`) and HTML-escape every dynamic value rendered in DOM templates.
- **Social Cards (`ai_wrapped/render_card.py`) & Creator Pack (`ai_wrapped/exporters.py`):**
  - Escape all XML text and attribute quotes (`"`, `'`, `<`, `>`, `&`) so `ET.fromstring` always succeeds.
  - Support `variant="og"` (`1200×630`), `variant="story"` (`1080×1350`), and `variant="story-tall"` (`1080×1920`).
  - Keep `export_creator_pack()` fail-closed in public mode: audit every generated file in memory before writing anything to disk.
- **MCP Server (`ai_wrapped/mcp_server.py`):**
  - Pure Python stdlib JSON-RPC 2.0 over `stdio` (`Content-Length` and newline-delimited framing). Never print diagnostics to `stdout`.

## Pre-PR Verification Checklist

```bash
# 1. Run full test suite (including clean-room OPSEC & v0.1 hygiene checks)
pytest -v

# 2. Regenerate scrubbed demo artifacts
python3 examples/generate_demo.py

# 3. Verify zero privacy leaks in demo outputs
python3 -m ai_wrapped audit-privacy examples/sample_wrapped.html examples/sample_card.svg

# 4. Syntax-check every module
python3 -m compileall -q ai_wrapped examples
```
