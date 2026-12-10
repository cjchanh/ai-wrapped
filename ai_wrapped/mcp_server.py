"""Zero-dependency Python 3.10+ stdlib JSON-RPC 2.0 stdio MCP server for ai-wrapped.

Supports BOTH LSP-style ``Content-Length: N\\r\\n\\r\\n{...}`` framing AND
newline-delimited JSON-RPC framing so Claude Code, Codex, Cursor, Windsurf,
and Antigravity connect seamlessly.

Exposes 4 strictly local, privacy-first tools:
- ``ai_wrapped_adapters``
- ``ai_wrapped_summary``
- ``ai_wrapped_export_pack``
- ``ai_wrapped_audit_privacy``

Never prints non-JSON output to ``stdout`` (all diagnostics go to ``stderr``).
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

from ai_wrapped import __version__
from ai_wrapped.adapters import load_adapters, scan_all_adapters
from ai_wrapped.aggregator import build_wrapped_report, deduplicate_upstream_results
from ai_wrapped.exporters import export_creator_pack
from ai_wrapped.git_scanner import collect_git_commits, summarize_commits
from ai_wrapped.privacy import (
    PrivacyLeakError,
    _collect_repo_names,
    assert_public_safe,
    audit_text_for_leaks,
)
from ai_wrapped.schema import TokenBucket, WrappedReport
from ai_wrapped.spend_categories import classify_work, compute_spend_summary, load_spend_records

MCP_PROTOCOL_VERSION = "2024-11-05"
MAX_AUDIT_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB cap for ai_wrapped_audit_privacy file reads
MCP_ROOTS_ENV_VAR = "AI_WRAPPED_MCP_ROOTS"

_CONFIGURED_ALLOWED_ROOTS: tuple[str, ...] | None = None


def _normalize_root_path(raw: str | Path) -> str:
    expanded = os.path.expanduser(str(raw).strip())
    return os.path.realpath(expanded)


def configure_allowed_roots(roots: Sequence[str | Path] | None) -> tuple[str, ...] | None:
    """Configure explicit allowed roots for MCP read and write confinement.

    When set to a non-empty sequence, BOTH read and write operations are strictly
    confined to those roots (no implicit ``cwd`` or ``home`` fallback). Passing
    ``None`` or an empty sequence clears the explicit override so
    ``AI_WRAPPED_MCP_ROOTS`` or the default policy applies.
    """
    global _CONFIGURED_ALLOWED_ROOTS
    if not roots:
        _CONFIGURED_ALLOWED_ROOTS = None
        return None
    normalized: list[str] = []
    for item in roots:
        s = str(item or "").strip()
        if not s:
            continue
        real = _normalize_root_path(s)
        if real not in normalized:
            normalized.append(real)
    _CONFIGURED_ALLOWED_ROOTS = tuple(normalized) if normalized else None
    return _CONFIGURED_ALLOWED_ROOTS


def _get_configured_roots() -> tuple[str, ...] | None:
    if _CONFIGURED_ALLOWED_ROOTS is not None:
        return _CONFIGURED_ALLOWED_ROOTS
    env_raw = os.environ.get(MCP_ROOTS_ENV_VAR, "")
    if not env_raw.strip():
        return None
    normalized: list[str] = []
    for part in env_raw.split(os.pathsep):
        s = part.strip()
        if not s:
            continue
        real = _normalize_root_path(s)
        if real not in normalized:
            normalized.append(real)
    return tuple(normalized) if normalized else None


def _get_allowed_roots(mode: str) -> tuple[str, ...]:
    configured = _get_configured_roots()
    if configured is not None:
        return configured
    cwd_real = os.path.realpath(str(Path.cwd()))
    if mode == "write":
        return (cwd_real,)
    home_real = os.path.realpath(str(Path.home()))
    if home_real == cwd_real:
        return (cwd_real,)
    return (cwd_real, home_real)


def _is_within_root(target_real: str, root_real: str) -> bool:
    if target_real == root_real:
        return True
    prefix = root_real if root_real.endswith(os.sep) else root_real + os.sep
    return target_real.startswith(prefix)


def _resolve_confined_path(
    raw_path: str | Path,
    *,
    mode: str,
    field: str,
) -> Path:
    """Resolve ``raw_path`` via ``os.path.realpath`` and enforce MCP root confinement.

    For non-existent targets (such as a new ``out_dir``), walks up to the nearest
    existing ancestor (using ``os.path.lexists`` so dangling symlinks are resolved
    too) and verifies containment via ``os.path.realpath``.
    """
    raw_str = str(raw_path or "").strip()
    if not raw_str:
        raise ValueError(f"{field} must be a non-empty path.")
    if "\x00" in raw_str:
        raise ValueError(f"{field} contains an invalid null byte.")

    expanded = os.path.expanduser(raw_str)
    if not os.path.isabs(expanded):
        expanded = os.path.join(os.getcwd(), expanded)

    roots = _get_allowed_roots(mode)
    real_full = os.path.realpath(expanded)
    if not any(_is_within_root(real_full, root) for root in roots):
        raise ValueError(
            f"Access denied: {field} is outside allowed MCP {mode} roots. "
            "Configure --allow-root or AI_WRAPPED_MCP_ROOTS to permit this path."
        )

    if not os.path.lexists(expanded):
        probe = expanded.rstrip(os.sep) or expanded
        tail: list[str] = []
        while probe and not os.path.lexists(probe):
            parent, name = os.path.split(probe)
            if parent == probe:
                break
            if name:
                tail.append(name)
            probe = parent
        ancestor_real = os.path.realpath(probe)
        rebuilt = (
            os.path.normpath(os.path.join(ancestor_real, *reversed(tail)))
            if tail
            else ancestor_real
        )
        if not any(_is_within_root(rebuilt, root) for root in roots):
            raise ValueError(
                f"Access denied: {field} resolves outside allowed MCP {mode} roots. "
                "Configure --allow-root or AI_WRAPPED_MCP_ROOTS to permit this path."
            )

    return Path(real_full)

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "ai_wrapped_adapters",
        "description": (
            "List all 24 registered ai-wrapped adapters with stability tier "
            "(supported/experimental) and local detection status. Strictly local, "
            "read-only, and never exposes filesystem paths."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "home": {
                    "type": "string",
                    "description": "Optional home directory override for local adapter detection.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "ai_wrapped_summary",
        "description": (
            "Scan local AI coding agent logs and return a privacy-audited public "
            "WrappedReport summary JSON (Fresh I/O and Gross tokens kept separate). "
            "Always runs in public privacy mode with fail-closed leak checking, "
            "ready to pipe directly into Canva MCP or content tools."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "demo": {
                    "type": "boolean",
                    "description": "If true, return the scrubbed synthetic demo summary instead of scanning disk.",
                },
                "seed": {
                    "type": "integer",
                    "description": "Deterministic seed when demo=true (default: 2026).",
                },
                "since": {
                    "type": "string",
                    "description": "Start date inclusive (YYYY-MM-DD).",
                },
                "until": {
                    "type": "string",
                    "description": "End date inclusive (YYYY-MM-DD).",
                },
                "only": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of adapter names to scan.",
                },
                "repos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of local git repository roots to include.",
                },
                "author": {
                    "type": "string",
                    "description": "Optional git author filter.",
                },
                "import_upstream": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional paths to ccusage/tokscale/codeburn JSON exports.",
                },
                "anchors": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional external vendor anchors in AGENT=TOKENS[:LABEL] format.",
                },
                "spend": {
                    "type": "string",
                    "description": "Optional path to real cash spend CSV/JSON file.",
                },
                "forbid": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional extra forbidden strings to redact/block.",
                },
                "home": {
                    "type": "string",
                    "description": "Optional home directory override for local scanning.",
                },
                "title": {
                    "type": "string",
                    "description": "Optional report title.",
                },
                "subtitle": {
                    "type": "string",
                    "description": "Optional report subtitle.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "ai_wrapped_export_pack",
        "description": (
            "Build and export the full creator pack (Canva Bulk Create CSV, "
            "editable 1080x1920 SVG story cards, summary SVGs, Markdown share "
            "digest, 9:16 video storyboard JSON, and report JSON) into out_dir. "
            "Always runs fail-closed public privacy audit before writing any file."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["out_dir"],
            "properties": {
                "out_dir": {
                    "type": "string",
                    "description": "Target directory to write the creator pack files into.",
                },
                "demo": {
                    "type": "boolean",
                    "description": "If true, export from the scrubbed synthetic demo report.",
                },
                "seed": {
                    "type": "integer",
                    "description": "Deterministic seed when demo=true (default: 2026).",
                },
                "since": {"type": "string", "description": "Start date inclusive (YYYY-MM-DD)."},
                "until": {"type": "string", "description": "End date inclusive (YYYY-MM-DD)."},
                "only": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of adapter names to scan.",
                },
                "repos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of local git repository roots.",
                },
                "author": {"type": "string", "description": "Optional git author filter."},
                "import_upstream": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional paths to ccusage/tokscale/codeburn JSON exports.",
                },
                "anchors": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional external vendor anchors in AGENT=TOKENS[:LABEL] format.",
                },
                "spend": {"type": "string", "description": "Optional path to real cash spend CSV/JSON file."},
                "forbid": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional extra forbidden strings to redact/block.",
                },
                "home": {"type": "string", "description": "Optional home directory override."},
                "title": {"type": "string", "description": "Optional report title."},
                "subtitle": {"type": "string", "description": "Optional report subtitle."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "ai_wrapped_audit_privacy",
        "description": (
            "Audit supplied text or a local file for PII, emails, home paths, "
            "API keys, JWTs, phone numbers, card suffixes, and custom forbidden terms."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Raw text content to audit for privacy leaks.",
                },
                "file_path": {
                    "type": "string",
                    "description": "Optional local file path to read and audit.",
                },
                "forbid": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional extra forbidden literal strings.",
                },
                "forbidden_patterns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional extra forbidden regex patterns.",
                },
            },
            "additionalProperties": False,
        },
    },
]


def _coerce_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [s.strip() for s in val.split(",") if s.strip()]
    if isinstance(val, list):
        out: list[str] = []
        for item in val:
            s = str(item or "").strip()
            if s:
                out.append(s)
        return out
    return []


def _build_public_report_from_args(args: dict[str, Any]) -> tuple[WrappedReport, list[str], list[str] | None]:
    """Build a strictly public-mode WrappedReport (or demo report) from MCP tool arguments."""
    from ai_wrapped.cli import (
        _parse_anchors,
        _parse_extra_paths,
        _validate_iso_date,
        build_demo_report,
    )

    forbid = _coerce_str_list(args.get("forbid"))
    if args.get("home"):
        _resolve_confined_path(str(args["home"]), mode="read", field="home")
    if bool(args.get("demo")):
        seed = int(args.get("seed", 2026))
        report = build_demo_report(seed=seed)
        return report, forbid, None

    since = _validate_iso_date("since", args.get("since"))
    until = _validate_iso_date("until", args.get("until"))
    if since and until and since > until:
        raise ValueError(f"since ({since}) must be on or before until ({until}).")

    anchors_arg = args.get("anchors")
    anchors: list[dict[str, Any]] = []
    if isinstance(anchors_arg, list) and anchors_arg:
        if all(isinstance(a, dict) for a in anchors_arg):
            anchors = list(anchors_arg)
        else:
            anchors = _parse_anchors([str(a) for a in anchors_arg], default_as_of=until)

    home_raw = args.get("home") if args.get("home") else Path.home()
    home = _resolve_confined_path(home_raw, mode="read", field="home")
    only = _coerce_str_list(args.get("only")) or None
    import_upstream_raw = _coerce_str_list(args.get("import_upstream"))
    import_upstream = [
        str(_resolve_confined_path(p, mode="read", field="import_upstream"))
        for p in import_upstream_raw
    ]
    extras = _parse_extra_paths(None, import_upstream)
    if only is not None and extras.get("upstream") and "upstream" not in {o.lower() for o in only}:
        only = list(only) + ["upstream"]

    raw_results = scan_all_adapters(
        since=since,
        until=until,
        only=only,
        home=home,
        extra_paths_by_agent=extras,
        include_prompts=False,
    )
    adapter_results = deduplicate_upstream_results(raw_results, since=since, until=until)

    merged_daily: dict[str, TokenBucket] = defaultdict(TokenBucket)
    merged_models: dict[str, TokenBucket] = defaultdict(TokenBucket)
    total_tokens = 0
    for res in adapter_results:
        for day, b in res.daily_tokens.items():
            merged_daily[day].add(b)
            total_tokens += b.total_tokens
        for m_name, mb in res.models.items():
            merged_models[m_name].add(mb)

    commits = []
    git_summary: dict[str, Any] | None = None
    repo_roots_raw = _coerce_str_list(args.get("repos"))
    if repo_roots_raw:
        confined_repos = [
            _resolve_confined_path(p, mode="read", field="repos")
            for p in repo_roots_raw
        ]
        commits, git_warnings = collect_git_commits(
            roots=confined_repos,
            since=since,
            until=until,
            author=str(args["author"]).strip() if args.get("author") else None,
        )
        git_summary = summarize_commits(commits, warnings=git_warnings)

    spend_records = []
    spend_summary: dict[str, Any] | None = None
    if args.get("spend"):
        confined_spend = _resolve_confined_path(str(args["spend"]), mode="read", field="spend")
        spend_records = load_spend_records(str(confined_spend), since=since, until=until)
        spend_summary = compute_spend_summary(
            spend_records=spend_records,
            models=dict(merged_models),
            total_tokens=total_tokens,
            total_commits=int((git_summary or {}).get("total_commits", 0) or 0),
            daily_tokens=dict(merged_daily),
            net_loc=int((git_summary or {}).get("net_loc", 0) or 0),
        )

    categories_data: dict[str, Any] | None = None
    if commits or spend_records:
        categories_data = classify_work(
            commits=commits,
            daily_tokens=dict(merged_daily),
            spend_records=spend_records,
        )

    pre_report = WrappedReport(
        git=git_summary or {},
        categories=categories_data or {},
    )
    raw_repo_names = _collect_repo_names(pre_report)
    repo_patterns = [
        rf"(?<![A-Za-z0-9_]){re.escape(r)}(?![A-Za-z0-9_])"
        for r in raw_repo_names
        if len(r) >= 4 or "-" in r or "_" in r
    ] or None

    report = build_wrapped_report(
        adapter_results=adapter_results,
        git_summary=git_summary,
        spend_summary=spend_summary,
        categories=categories_data,
        since=since,
        until=until,
        privacy_mode="public",
        anon_repos=True,
        title=str(args.get("title") or "Year in AI"),
        subtitle=str(
            args.get("subtitle")
            or "100% Local · Tokens + Git Output + Real Cash · Every Number Sourced"
        ),
        extra_forbidden=forbid or None,
        anchors=anchors or None,
    )
    return report, forbid, repo_patterns


def _tool_adapters(args: dict[str, Any]) -> dict[str, Any]:
    home_raw = args.get("home") if args.get("home") else Path.home()
    home = _resolve_confined_path(home_raw, mode="read", field="home")
    adapters = load_adapters()
    rows: list[dict[str, Any]] = []
    for ad in adapters:
        detected_paths = ad.detect(home=home)
        rows.append(
            {
                "name": ad.name,
                "display_name": ad.display_name,
                "category": ad.category,
                "stability": getattr(ad, "stability", "experimental"),
                "detected": bool(detected_paths),
                "paths_found": len(detected_paths),
                "description": ad.description,
            }
        )
    supported_cnt = sum(1 for r in rows if r["stability"] == "supported")
    detected_cnt = sum(1 for r in rows if r["detected"])
    return {
        "count": len(rows),
        "detected_count": detected_cnt,
        "supported_count": supported_cnt,
        "experimental_count": len(rows) - supported_cnt,
        "adapters": rows,
    }


def _tool_summary(args: dict[str, Any]) -> dict[str, Any]:
    report, forbid, repo_patterns = _build_public_report_from_args(args)
    summary_payload: dict[str, Any] = {
        "schema_version": report.schema_version,
        "period_start": report.period_start,
        "period_end": report.period_end,
        "total_days": report.total_days,
        "privacy_mode": "public",
        "title": report.title,
        "subtitle": report.subtitle,
        "headline": report.headline,
        "tokens": report.tokens,
        "source_windows": report.source_windows,
        "anchors": report.anchors,
        "agents": report.agents,
        "models": report.models[:10],
        "git": {
            k: v
            for k, v in (report.git or {}).items()
            if k != "daily"
        },
        "spend": report.spend,
        "highlights": report.highlights,
        "privacy_audit": report.privacy_audit,
    }
    serialized = json.dumps(summary_payload, ensure_ascii=False, allow_nan=False)
    assert_public_safe(
        serialized,
        extra_forbidden=forbid or None,
        forbidden_patterns=repo_patterns,
        context="MCP ai_wrapped_summary",
    )
    return summary_payload


def _tool_export_pack(args: dict[str, Any]) -> dict[str, Any]:
    out_dir_raw = str(args.get("out_dir") or "").strip()
    if not out_dir_raw:
        raise ValueError("out_dir is required for ai_wrapped_export_pack.")
    out_dir_safe = _resolve_confined_path(out_dir_raw, mode="write", field="out_dir")
    report, forbid, repo_patterns = _build_public_report_from_args(args)
    return export_creator_pack(
        report,
        out_dir=out_dir_safe,
        extra_forbidden=forbid or None,
        forbidden_patterns=repo_patterns,
    )


def _tool_audit_privacy(args: dict[str, Any]) -> dict[str, Any]:
    text = args.get("text")
    file_path = args.get("file_path")
    if text is None and not file_path:
        raise ValueError("Provide either 'text' or 'file_path' to ai_wrapped_audit_privacy.")
    if text is not None:
        content = str(text)
    else:
        p = _resolve_confined_path(str(file_path), mode="read", field="file_path")
        if not p.exists() or not p.is_file():
            raise FileNotFoundError(f"File not found: {p.name}")
        with p.open("rb") as fh:
            raw = fh.read(MAX_AUDIT_FILE_BYTES + 1)
        if len(raw) > MAX_AUDIT_FILE_BYTES:
            raise ValueError(
                f"File exceeds maximum audit size of {MAX_AUDIT_FILE_BYTES} bytes."
            )
        content = raw.decode("utf-8", errors="replace")

    forbid = _coerce_str_list(args.get("forbid")) or None
    patterns = _coerce_str_list(args.get("forbidden_patterns")) or None
    audit = audit_text_for_leaks(
        content,
        extra_forbidden=forbid,
        forbidden_patterns=patterns,
    )
    return {
        "passed": audit["passed"],
        "finding_count": audit["finding_count"],
        "findings": audit["findings"],
        "rules_checked": audit["rules_checked"],
    }


_TOOL_HANDLERS = {
    "ai_wrapped_adapters": _tool_adapters,
    "ai_wrapped_summary": _tool_summary,
    "ai_wrapped_export_pack": _tool_export_pack,
    "ai_wrapped_audit_privacy": _tool_audit_privacy,
}


def handle_jsonrpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request/notification and return a response dict (or None)."""
    method = msg.get("method")
    msg_id = msg.get("id")
    is_notification = "id" not in msg

    if not isinstance(method, str) or not method:
        if is_notification:
            return None
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32600, "message": "Invalid Request: missing method"},
        }

    # Notifications require no response
    if method == "notifications/initialized" or (is_notification and method.startswith("notifications/")):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "ai-wrapped",
                    "version": __version__,
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS_SPEC}}

    if method == "tools/call":
        params = msg.get("params")
        if not isinstance(params, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Invalid params: expected object"},
            }
        tool_name = params.get("name")
        tool_args = params.get("arguments")
        if tool_args is None:
            tool_args = {}
        if not isinstance(tool_name, str) or tool_name not in _TOOL_HANDLERS:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name!r}"},
            }
        if not isinstance(tool_args, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Invalid params: arguments must be an object"},
            }
        try:
            result_obj = _TOOL_HANDLERS[tool_name](tool_args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result_obj, indent=2, ensure_ascii=False),
                        }
                    ],
                    "structuredContent": result_obj,
                    "isError": False,
                },
            }
        except (PrivacyLeakError, ValueError, FileNotFoundError, OSError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"ERROR: {exc}"}],
                    "isError": True,
                },
            }
        except Exception as exc:
            print(f"[ai-wrapped-mcp] tool {tool_name} error: {exc}", file=sys.stderr)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"ERROR: internal error ({type(exc).__name__})"}],
                    "isError": True,
                },
            }

    if is_notification:
        return None
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


MAX_CONTENT_LENGTH_BYTES = 10 * 1024 * 1024  # 10 MiB cap against OOM DoS
MAX_HEADER_LINES = 64


def _read_message(stream: Any) -> tuple[dict[str, Any] | None, str, bool]:
    """Read one JSON-RPC message in either Content-Length or newline-delimited framing.

    Returns ``(parsed_dict_or_None, framing_mode, is_eof)``.
    """
    is_bytes = not isinstance(stream, io.TextIOBase)

    while True:
        raw_line = stream.readline(MAX_CONTENT_LENGTH_BYTES + 1)
        if not raw_line:
            return None, "newline", True
        line_bytes = raw_line if is_bytes else raw_line.encode("utf-8")
        if len(line_bytes) > MAX_CONTENT_LENGTH_BYTES:
            return None, "newline", True
        stripped = line_bytes.strip()
        if not stripped:
            continue

        # Newline-delimited JSON-RPC framing
        if stripped.startswith(b"{") or stripped.startswith(b"["):
            try:
                obj = json.loads(stripped.decode("utf-8"))
                return obj, "newline", False
            except json.JSONDecodeError:
                return None, "newline", False

        # LSP-style Content-Length framing
        headers: dict[str, str] = {}
        first_line = stripped.decode("ascii", errors="replace")
        if ":" in first_line:
            k, v = first_line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

        header_count = 0
        while True:
            hdr_line = stream.readline(8192)
            if not hdr_line:
                return None, "content-length", True
            header_count += 1
            if header_count > MAX_HEADER_LINES:
                return None, "content-length", True
            hdr_bytes = hdr_line if is_bytes else hdr_line.encode("utf-8")
            if hdr_bytes in (b"\r\n", b"\n") or not hdr_bytes.strip():
                break
            hdr_text = hdr_bytes.decode("ascii", errors="replace").strip()
            if ":" in hdr_text:
                k, v = hdr_text.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if "content-length" not in headers:
            return None, "content-length", False
        try:
            length = int(headers["content-length"])
        except ValueError:
            return None, "content-length", False
        if length < 0 or length > MAX_CONTENT_LENGTH_BYTES:
            return None, "content-length", True

        body_raw = stream.read(length)
        if not body_raw:
            return None, "content-length", True
        body_bytes = body_raw if is_bytes else body_raw.encode("utf-8")
        try:
            obj = json.loads(body_bytes.decode("utf-8"))
            return obj, "content-length", False
        except json.JSONDecodeError:
            return None, "content-length", False


def _write_message(stream: Any, payload: dict[str, Any], framing: str) -> None:
    body_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    body_bytes = body_str.encode("utf-8")
    is_bytes = not isinstance(stream, io.TextIOBase)

    if framing == "content-length":
        frame_bytes = f"Content-Length: {len(body_bytes)}\r\n\r\n".encode("ascii") + body_bytes
        if is_bytes:
            stream.write(frame_bytes)
        else:
            stream.write(frame_bytes.decode("utf-8"))
    else:
        if is_bytes:
            stream.write(body_bytes + b"\n")
        else:
            stream.write(body_str + "\n")
    stream.flush()


def serve_stdio(stdin: Any = None, stdout: Any = None) -> int:
    """Run the JSON-RPC 2.0 MCP server loop over stdio streams."""
    in_stream = stdin if stdin is not None else getattr(sys.stdin, "buffer", sys.stdin)
    out_stream = stdout if stdout is not None else getattr(sys.stdout, "buffer", sys.stdout)

    while True:
        msg, framing, is_eof = _read_message(in_stream)
        if is_eof:
            break
        if msg is None or not isinstance(msg, dict):
            _write_message(
                out_stream,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                },
                framing,
            )
            continue

        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            _write_message(out_stream, resp, framing)

    return 0


def _run_self_test() -> int:
    """Run a fast in-memory self-test covering both Content-Length and newline framing."""
    configured = _get_configured_roots()
    adapter_args = {"home": configured[0]} if configured else {}
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "ai_wrapped_adapters", "arguments": adapter_args},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_audit_privacy",
                "arguments": {"text": "clean summary 1.2B tokens"},
            },
        },
    ]

    # 1. Test Content-Length framing
    cl_in = io.BytesIO()
    for req in requests:
        raw = json.dumps(req).encode("utf-8")
        cl_in.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
    cl_in.seek(0)
    cl_out = io.BytesIO()
    serve_stdio(stdin=cl_in, stdout=cl_out)
    cl_out.seek(0)
    cl_responses = []
    while True:
        msg, framing, eof = _read_message(cl_out)
        if eof:
            break
        assert framing == "content-length" and isinstance(msg, dict)
        cl_responses.append(msg)
    assert len(cl_responses) == 5, f"Expected 5 CL responses, got {len(cl_responses)}"
    assert cl_responses[0]["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert len(cl_responses[2]["result"]["tools"]) == 4

    # 2. Test newline-delimited framing
    nl_in = io.BytesIO(
        b"\n".join(json.dumps(req).encode("utf-8") for req in requests) + b"\n"
    )
    nl_out = io.BytesIO()
    serve_stdio(stdin=nl_in, stdout=nl_out)
    nl_lines = [ln for ln in nl_out.getvalue().decode("utf-8").splitlines() if ln.strip()]
    assert len(nl_lines) == 5, f"Expected 5 newline responses, got {len(nl_lines)}"
    parsed_audit = json.loads(nl_lines[4])["result"]["structuredContent"]
    assert parsed_audit["passed"] is True

    print("ai-wrapped MCP server self-test PASSED (Content-Length + newline framing, 4 tools).", file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ai-wrapped-mcp",
        description="Zero-dependency local stdio MCP server for ai-wrapped.",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run an in-memory protocol self-test (writes diagnostics to stderr only).",
    )
    parser.add_argument(
        "--allow-root",
        action="append",
        dest="allow_roots",
        help=(
            "Explicit allowed root directory for MCP read/write confinement (repeatable). "
            "When set (or when AI_WRAPPED_MCP_ROOTS is set), BOTH read and write access "
            "are strictly restricted to these roots."
        ),
    )
    args = parser.parse_args(argv)
    configure_allowed_roots(args.allow_roots if args.allow_roots else None)
    if args.self_test:
        return _run_self_test()
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
