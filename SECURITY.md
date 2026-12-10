# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `0.1.x` | Yes |

`ai-wrapped` targets Python 3.10+ using the Python standard library only (zero third-party runtime dependencies).

---

## Threat Model (100% Local-Only)

`ai-wrapped` is designed as an offline, single-user local analytics tool:

- **Zero network I/O:** The CLI, adapters, exporters, and MCP server make no outbound HTTP, DNS, telemetry, or analytics requests.
- **Self-contained output:** Generated HTML decks contain zero external scripts, fonts, stylesheets, or CDN references.
- **Primary security boundaries:**
  1. Preventing accidental publication of PII, filesystem paths, repository names, or secrets in exported decks, SVG cards, CSVs, and digests.
  2. Never mutating or locking local coding-agent log stores or SQLite databases.
  3. Confining filesystem reads and writes when invoked by an LLM client over the local `stdio` MCP server.

---

## MCP `stdio` Trust Boundary

The local JSON-RPC 2.0 `stdio` MCP server (`ai-wrapped mcp` / `ai-wrapped-mcp`) accepts tool arguments that may be model-generated or influenced by untrusted prompt context. It enforces strict path confinement and memory caps:

### Root Allowlist Policy

- **Default policy** (when neither `--allow-root` nor `AI_WRAPPED_MCP_ROOTS` is set):
  - **Write roots** (`out_dir` in `ai_wrapped_export_pack`): confined strictly to the current working directory (`cwd`).
  - **Read roots** (`file_path` in `ai_wrapped_audit_privacy`, and `home`, `repos`, `spend`, `import_upstream` across `ai_wrapped_adapters`, `ai_wrapped_summary`, and `ai_wrapped_export_pack`): confined to `[cwd, home]`.
- **Strict policy** (recommended for autonomous MCP clients):
  - Pass one or more repeatable `--allow-root <dir>` flags to `ai-wrapped mcp` / `ai-wrapped-mcp`, or set the `AI_WRAPPED_MCP_ROOTS` environment variable (`os.pathsep`-separated: `:` on POSIX, `;` on Windows).
  - When explicit roots are configured, **both read and write access are strictly restricted to those roots** with no implicit `cwd` or `home` fallback.

### Symlink, Traversal, and Resource Defenses

- **Canonical path checks:** Every path argument is expanded and canonicalized with `os.path.realpath()` (safe across OS-level symlinks such as `/var -> /private/var`) and verified against allowed roots using exact boundary matching (`target == root` or `target.startswith(root + os.sep)`).
- **Non-existent target defense:** For directories that do not yet exist (such as a new `out_dir`), the server walks up to the nearest existing ancestor (using `os.path.lexists` so dangling symlinks are caught too) and resolves it with `os.path.realpath()` before checking confinement.
- **Bounded reads & framing caps:**
  - `ai_wrapped_audit_privacy` reads files in binary mode bounded to `10 MiB` (`MAX_AUDIT_FILE_BYTES = 10 * 1024 * 1024`) and fails closed with an error if the file exceeds that limit.
  - JSON-RPC `Content-Length` frames are capped at `10 MiB` (`MAX_CONTENT_LENGTH_BYTES`) and header blocks at `64` lines (`MAX_HEADER_LINES`) to prevent OOM denial of service.

---

## Fail-Closed Privacy Guarantees

- **Public mode by default:** `ai-wrapped build`, `ai-wrapped export-pack`, `ai_wrapped_summary`, and `ai_wrapped_export_pack` default to `public` mode. MCP tools always run in `public` mode with repository aliasing enabled (`Project-01..NN`).
- **Opt-in sensitive layers:** `--spend`, `--health`, `--include-prompts`, and `--idea-funnel` are never read unless explicitly supplied.
- **In-memory audit before disk write:** In `public` mode, all HTML, SVG, CSV, Markdown, and JSON artifacts are built in memory and audited by `audit_text_for_leaks()` for emails, home paths, API keys, JWTs, phone numbers, card suffixes, raw repository names, and custom `--forbid` strings before any directory or file is created. If any leak is detected, `PrivacyLeakError` aborts the operation with zero files written.
- **CSV formula neutralization:** Canva Bulk Create CSV exports neutralize leading spreadsheet formula characters (`=`, `+`, `-`, `@`, and leading whitespace/tabs before formulas).

---

## Read-Only SQLite Posture

All adapters that inspect local SQLite databases (such as OpenCode, Cursor, Devin, Muse, Hermes, or opt-in health stores) open databases exclusively via percent-encoded read-only file URIs (`file://...?mode=ro`, `uri=True`) and immediately execute `PRAGMA query_only = ON`. `ai-wrapped` never writes to, migrates, or alters local agent databases.

---

## Responsible Disclosure

If you discover a security vulnerability, path-confinement bypass, or privacy-gate leak:

1. **Do not** open a public GitHub issue or post exploit payloads publicly.
2. Submit a private report via GitHub Security Advisories:
   `https://github.com/cjchanh/ai-wrapped/security/advisories/new`
3. Include the affected version, clear reproduction steps, and synthetic proof-of-concept inputs only (never include real API keys, tokens, or personal logs).

We aim to acknowledge reports within 72 hours and coordinate a fix before public disclosure.
