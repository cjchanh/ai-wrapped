"""Creator export pipeline for ai-wrapped (100% Python 3.10+ stdlib-only).

Generates share-ready, privacy-audited creator artifacts from a ``WrappedReport``:
- ``canva_bulk_create.csv``: RFC 4180 CSV ready for Canva Bulk Create or Canva MCP.
- ``share_digest.md``: Source-cited Markdown + X/LinkedIn/Substack post pack.
- ``video_storyboard.json``: 6-beat 9:16 motion storyboard for HyperFrames/Remotion/Canva.
- ``summary_og.svg`` & ``summary_story.svg``: Crisp summary cards.
- ``story_cards/*.svg``: Editable 1080x1920 Figma/Canva SVG story slides.
- ``wrapped_report.json``: Canonical JSON payload.

In ``public`` mode, every single artifact is built in memory and audited via
fail-closed ``audit_text_for_leaks`` BEFORE any directory or file is created.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from pathlib import Path
from typing import Any, Sequence

from ai_wrapped.privacy import PrivacyLeakError, audit_text_for_leaks
from ai_wrapped.render_card import render_summary_svg, xml_escape
from ai_wrapped.schema import WrappedReport

CANVA_CSV_COLUMNS: tuple[str, ...] = (
    "slide_num",
    "slide_id",
    "theme_bg",
    "theme_fg",
    "accent_hex",
    "eyebrow",
    "headline_big",
    "subheadline",
    "stat_1_label",
    "stat_1_value",
    "stat_2_label",
    "stat_2_value",
    "stat_3_label",
    "stat_3_value",
    "receipt_source",
    "receipt_window",
    "receipt_method",
)


def _to_dict(report: WrappedReport | dict[str, Any]) -> dict[str, Any]:
    if hasattr(report, "to_dict") and callable(report.to_dict):
        return report.to_dict()
    if isinstance(report, dict):
        return report
    raise TypeError(f"Expected WrappedReport or dict, got {type(report).__name__}")


def _num(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _first_num(mapping: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for k in keys:
        if k in mapping and mapping[k] is not None:
            return _num(mapping[k], default)
    return default


def _fmt_tokens(n: float) -> str:
    v = max(0.0, _num(n))
    if v >= 1e12:
        return f"{v / 1e12:.2f}T"
    if v >= 1e9:
        return f"{v / 1e9:.2f}B"
    if v >= 1e6:
        return f"{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{v / 1e3:.1f}K"
    return f"{int(round(v)):,}"


def _fmt_int(n: float) -> str:
    return f"{int(round(_num(n))):,}"


def _fmt_usd(n: float) -> str:
    v = max(0.0, _num(n))
    if v >= 1_000_000:
        return f"${v / 1e6:.2f}M"
    if v >= 10_000:
        return f"${v / 1e3:.1f}K"
    if v >= 100:
        return f"${v:,.0f}"
    return f"${v:,.2f}"


def _trunc(text: str, max_len: int) -> str:
    s = str(text or "").strip()
    if len(s) <= max_len:
        return s
    return s[: max(1, max_len - 1)].rstrip() + "..."


def _extract_metrics(data: dict[str, Any]) -> dict[str, Any]:
    headline = data.get("headline") if isinstance(data.get("headline"), dict) else {}
    tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
    git = data.get("git") if isinstance(data.get("git"), dict) else {}
    spend = data.get("spend") if isinstance(data.get("spend"), dict) else {}
    harness = data.get("harness_dna") if isinstance(data.get("harness_dna"), dict) else {}
    agents_raw = data.get("agents") if isinstance(data.get("agents"), list) else []
    models_raw = data.get("models") if isinstance(data.get("models"), list) else []
    windows_raw = data.get("source_windows") if isinstance(data.get("source_windows"), list) else []
    anchors_raw = data.get("anchors") if isinstance(data.get("anchors"), list) else []

    privacy_mode = str(data.get("privacy_mode") or "public").strip().lower()
    period_start = str(data.get("period_start") or "")
    period_end = str(data.get("period_end") or "")
    total_days = int(_num(data.get("total_days"), 365)) or 365
    period_window = (
        f"{period_start} to {period_end}"
        if period_start and period_end
        else f"{total_days}-day window"
    )

    input_tok = _first_num(tokens, "input_tokens", default=0.0) or _first_num(headline, "input_tokens", default=0.0)
    output_tok = _first_num(tokens, "output_tokens", default=0.0) or _first_num(headline, "output_tokens", default=0.0)
    reasoning_tok = _first_num(tokens, "reasoning_tokens", default=0.0) or _first_num(headline, "reasoning_tokens", default=0.0)
    cache_read = _first_num(tokens, "cache_read_tokens", default=0.0) or _first_num(headline, "cache_read_tokens", default=0.0)
    cache_write = _first_num(tokens, "cache_write_tokens", default=0.0) or _first_num(headline, "cache_write_tokens", default=0.0)

    gross_tokens = _first_num(tokens, "gross_tokens", "total_tokens", default=0.0)
    if gross_tokens <= 0:
        gross_tokens = _first_num(headline, "gross_tokens", "total_tokens", default=0.0)

    fresh_io = _first_num(tokens, "fresh_io_tokens", default=0.0)
    if fresh_io <= 0:
        fresh_io = _first_num(headline, "fresh_io_tokens", default=0.0)
    if fresh_io <= 0:
        fresh_io = input_tok + output_tok + reasoning_tok

    cache_share = _first_num(tokens, "cache_share", default=-1.0)
    if cache_share < 0:
        cache_share = _first_num(headline, "cache_share", "cache_share_pct", default=0.0)
    cache_pct = cache_share * 100.0 if 0.0 <= cache_share <= 1.0 else cache_share

    output_words = int(_first_num(tokens, "output_words_est", default=0.0) or round(output_tok * 0.75))
    novels_eq = _first_num(tokens, "novels_equivalent", default=0.0)
    if novels_eq <= 0 and output_words > 0:
        novels_eq = round(output_words / 80_000.0, 1)

    agents: list[dict[str, Any]] = []
    for a in agents_raw:
        if not isinstance(a, dict):
            continue
        tok_field = a.get("tokens")
        tok_gross = (
            _first_num(tok_field, "total_tokens", "gross_tokens", default=0.0)
            if isinstance(tok_field, dict)
            else _first_num(a, "total_tokens", "gross_tokens", "tokens", default=0.0)
        )
        tok_fresh = (
            _first_num(tok_field, "fresh_io_tokens", default=0.0)
            if isinstance(tok_field, dict)
            else _first_num(a, "fresh_io_tokens", default=0.0)
        )
        sessions = int(_first_num(a, "session_count", "sessions", default=0.0))
        if a.get("detected") is False and tok_gross <= 0 and sessions <= 0:
            continue
        agents.append(
            {
                "agent": str(a.get("agent") or "unknown"),
                "display_name": str(a.get("display_name") or a.get("agent") or "Agent"),
                "gross_tokens": tok_gross,
                "fresh_io_tokens": tok_fresh,
                "sessions": sessions,
                "span_days": int(_first_num(a, "span_days", default=0.0)),
                "active_days": int(_first_num(a, "active_days", default=0.0)),
                "first_day": str(a.get("first_day") or ""),
                "last_day": str(a.get("last_day") or ""),
                "token_share": _first_num(a, "token_share", default=0.0),
            }
        )
    agents.sort(key=lambda x: (x["gross_tokens"], x["sessions"]), reverse=True)

    models: list[dict[str, Any]] = []
    for m in models_raw:
        if not isinstance(m, dict):
            continue
        tok_field = m.get("tokens")
        tok_gross = (
            _first_num(tok_field, "total_tokens", "gross_tokens", default=0.0)
            if isinstance(tok_field, dict)
            else _first_num(m, "total_tokens", "gross_tokens", "tokens", default=0.0)
        )
        tok_fresh = (
            _first_num(tok_field, "fresh_io_tokens", default=0.0)
            if isinstance(tok_field, dict)
            else _first_num(m, "fresh_io_tokens", default=0.0)
        )
        name = str(m.get("model") or m.get("name") or "unknown")
        if tok_gross > 0 or name != "unknown":
            models.append(
                {
                    "model": name,
                    "gross_tokens": tok_gross,
                    "fresh_io_tokens": tok_fresh,
                    "token_share": _first_num(m, "token_share", default=0.0),
                }
            )
    models.sort(key=lambda x: x["gross_tokens"], reverse=True)

    total_commits = int(_first_num(git, "total_commits", "commits", default=0.0))
    if total_commits <= 0:
        total_commits = int(_first_num(headline, "total_commits", "commits", default=0.0))
    repo_count = int(_first_num(git, "repo_count", "total_repos", default=0.0))
    if repo_count <= 0:
        repo_count = int(_first_num(headline, "repo_count", "total_repos", default=0.0))
    net_loc = int(_first_num(git, "net_loc", default=0.0))
    if net_loc == 0:
        net_loc = int(_first_num(headline, "net_loc", default=0.0))
    lines_added = int(_first_num(git, "lines_added", default=0.0))
    lines_deleted = int(_first_num(git, "lines_deleted", default=0.0))
    top_language = str(git.get("top_language") or headline.get("top_language") or "N/A")

    active_days = int(_first_num(headline, "active_days", default=0.0))
    active_pct = _first_num(headline, "active_pct", "active_day_pct", default=-1.0)
    if active_pct < 0:
        active_pct = round((active_days / max(1, total_days)) * 100.0, 1)
    longest_streak = int(
        _first_num(
            headline,
            "longest_streak_days",
            "longest_streak",
            "commit_streak",
            default=0.0,
        )
    )

    total_sessions = int(_first_num(headline, "total_sessions", default=0.0))
    if total_sessions <= 0:
        total_sessions = sum(a["sessions"] for a in agents)
    total_tool_calls = int(
        _first_num(harness, "total_tool_calls", default=0.0)
        or _first_num(headline, "total_tool_calls", default=0.0)
    )
    chrono = harness.get("chronotype") if isinstance(harness.get("chronotype"), dict) else {}
    deleg = harness.get("delegation") if isinstance(harness.get("delegation"), dict) else {}
    peak_hour_label = str(chrono.get("peak_hour_label") or headline.get("peak_hour_label") or "N/A")
    subagent_ratio = _first_num(deleg, "subagent_ratio", default=0.0)

    # Strictly real cash spend only (never retail list-price hype)
    cash_usd = _first_num(
        spend,
        "ai_cash_spend_usd",
        "total_cash_spend_usd",
        "actual_cash_usd",
        "cash_spend_usd",
        default=0.0,
    )
    has_cash = bool(spend.get("has_cash_spend")) or cash_usd > 0
    usd_per_commit = _first_num(
        spend,
        "usd_per_commit",
        default=(cash_usd / total_commits if has_cash and total_commits > 0 else 0.0),
    )
    usd_per_1k_loc = _first_num(
        spend,
        "usd_per_1k_net_loc",
        default=(cash_usd / (net_loc / 1000.0) if has_cash and net_loc > 0 else 0.0),
    )
    usd_per_1m_fresh = _first_num(
        spend,
        "usd_per_1m_fresh_io",
        "usd_per_million_fresh_io",
        default=(cash_usd / (fresh_io / 1e6) if has_cash and fresh_io > 0 else 0.0),
    )

    archetype = str(
        headline.get("builder_archetype")
        or headline.get("archetype")
        or chrono.get("archetype")
        or ("Multi-Agent Architect" if len(agents) >= 3 else "Local-First AI Builder")
    )

    source_windows = [w for w in windows_raw if isinstance(w, dict)]
    anchors = [a for a in anchors_raw if isinstance(a, dict)]

    return {
        "title": str(data.get("title") or "Year in AI"),
        "subtitle": str(
            data.get("subtitle")
            or "100% Local · Tokens + Git Output + Real Cash · Every Number Sourced"
        ),
        "schema_version": str(data.get("schema_version") or "ai-wrapped/1.0"),
        "privacy_mode": privacy_mode,
        "period_start": period_start,
        "period_end": period_end,
        "period_window": period_window,
        "total_days": total_days,
        "archetype": archetype,
        "fresh_io": fresh_io,
        "gross_tokens": gross_tokens,
        "input_tokens": input_tok,
        "output_tokens": output_tok,
        "reasoning_tokens": reasoning_tok,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "cache_pct": cache_pct,
        "output_words": output_words,
        "novels_eq": novels_eq,
        "agents": agents,
        "agent_count": int(_first_num(headline, "agents_detected", default=0.0)) or len(agents),
        "models": models,
        "source_windows": source_windows,
        "anchors": anchors,
        "total_commits": total_commits,
        "repo_count": repo_count,
        "net_loc": net_loc,
        "lines_added": lines_added,
        "lines_deleted": lines_deleted,
        "top_language": top_language,
        "active_days": active_days,
        "active_pct": active_pct,
        "longest_streak": longest_streak,
        "total_sessions": total_sessions,
        "total_tool_calls": total_tool_calls,
        "peak_hour_label": peak_hour_label,
        "subagent_ratio": subagent_ratio,
        "has_cash": has_cash,
        "cash_usd": cash_usd,
        "usd_per_commit": usd_per_commit,
        "usd_per_1k_loc": usd_per_1k_loc,
        "usd_per_1m_fresh": usd_per_1m_fresh,
    }


def _build_slide_rows(m: dict[str, Any]) -> list[dict[str, str]]:
    """Construct the 6 canonical creator story slides shared by CSV, SVGs, and Storyboard."""
    top_agent = m["agents"][0]["display_name"] if m["agents"] else "Local Logs"
    top_agent_tok = _fmt_tokens(m["agents"][0]["gross_tokens"]) if m["agents"] else "0"
    second_agent = m["agents"][1]["display_name"] if len(m["agents"]) > 1 else "None"
    second_agent_tok = _fmt_tokens(m["agents"][1]["gross_tokens"]) if len(m["agents"]) > 1 else "0"

    top_model = m["models"][0]["model"] if m["models"] else "No models logged"
    top_model_tok = _fmt_tokens(m["models"][0]["gross_tokens"]) if m["models"] else "0"
    second_model = m["models"][1]["model"] if len(m["models"]) > 1 else "None"
    second_model_tok = _fmt_tokens(m["models"][1]["gross_tokens"]) if len(m["models"]) > 1 else "0"

    sources_label = f"{m['agent_count']} local/upstream source(s)"

    # Slide 6 adapts cleanly: Real Cash Unit Economics if supplied, otherwise Harness DNA
    if m["has_cash"] and m["cash_usd"] > 0:
        slide6 = {
            "slide_num": "06",
            "slide_id": "unit_economics",
            "theme_bg": "#F5F2EB",
            "theme_fg": "#111111",
            "accent_hex": "#16A34A",
            "eyebrow": "REAL CASH UNIT ECONOMICS",
            "headline_big": _fmt_usd(m["cash_usd"]),
            "subheadline": "Actual cash outlay joined to shipped code (zero list-price hype)",
            "stat_1_label": "Cost / Commit",
            "stat_1_value": f"${m['usd_per_commit']:.2f}" if m["usd_per_commit"] > 0 else "N/A",
            "stat_2_label": "Cost / 1K Net LOC",
            "stat_2_value": f"${m['usd_per_1k_loc']:.3f}" if m["usd_per_1k_loc"] > 0 else "N/A",
            "stat_3_label": "Cost / 1M Fresh I/O",
            "stat_3_value": f"${m['usd_per_1m_fresh']:.2f}" if m["usd_per_1m_fresh"] > 0 else "N/A",
            "receipt_source": "Opt-in real cash ledger",
            "receipt_window": m["period_window"],
            "receipt_method": "Aggregate cash only; vendor rows & list-price hype excluded",
        }
    else:
        slide6 = {
            "slide_num": "06",
            "slide_id": "harness_dna",
            "theme_bg": "#0D0B1A",
            "theme_fg": "#F3EEE3",
            "accent_hex": "#B983FF",
            "eyebrow": "HARNESS DNA & CADENCE",
            "headline_big": _fmt_int(m["total_tool_calls"]) if m["total_tool_calls"] > 0 else _fmt_int(m["total_sessions"]),
            "subheadline": "Tool invocations & multi-agent delegation across local sessions"
            if m["total_tool_calls"] > 0
            else "Recorded sessions across detected local AI coding tools",
            "stat_1_label": "Peak Hour",
            "stat_1_value": m["peak_hour_label"],
            "stat_2_label": "Subagent Share",
            "stat_2_value": f"{m['subagent_ratio'] * 100:.1f}%",
            "stat_3_label": "Total Sessions",
            "stat_3_value": _fmt_int(m["total_sessions"]),
            "receipt_source": sources_label,
            "receipt_window": m["period_window"],
            "receipt_method": "Local session & tool-call telemetry (zero raw prompts)",
        }

    return [
        {
            "slide_num": "01",
            "slide_id": "cover",
            "theme_bg": "#0D0B1A",
            "theme_fg": "#F3EEE3",
            "accent_hex": "#C8FF2E",
            "eyebrow": f"AI WRAPPED · {m['period_window'].upper()}",
            "headline_big": _trunc(m["title"], 32),
            "subheadline": m["archetype"],
            "stat_1_label": "Fresh I/O Tokens",
            "stat_1_value": _fmt_tokens(m["fresh_io"]),
            "stat_2_label": "Gross Total Tokens",
            "stat_2_value": _fmt_tokens(m["gross_tokens"]),
            "stat_3_label": "Detected Sources",
            "stat_3_value": f"{m['agent_count']} tools",
            "receipt_source": sources_label,
            "receipt_window": m["period_window"],
            "receipt_method": f"100% local scan · privacy_mode={m['privacy_mode']}",
        },
        {
            "slide_num": "02",
            "slide_id": "tokens",
            "theme_bg": "#F5F2EB",
            "theme_fg": "#111111",
            "accent_hex": "#1D4ED8",
            "eyebrow": "FRESH I/O VS GROSS VOLUME",
            "headline_big": _fmt_tokens(m["fresh_io"]),
            "subheadline": f"Fresh I/O tokens (input + output + reasoning) · Gross {_fmt_tokens(m['gross_tokens'])}",
            "stat_1_label": "Gross Total",
            "stat_1_value": _fmt_tokens(m["gross_tokens"]),
            "stat_2_label": "Prompt Cache Reuse",
            "stat_2_value": f"{m['cache_pct']:.1f}%",
            "stat_3_label": "Fresh Output",
            "stat_3_value": _fmt_tokens(m["output_tokens"]),
            "receipt_source": sources_label,
            "receipt_window": m["period_window"],
            "receipt_method": "5 token buckets kept strictly separate (Fresh != Gross)",
        },
        {
            "slide_num": "03",
            "slide_id": "sources",
            "theme_bg": "#0D0B1A",
            "theme_fg": "#F3EEE3",
            "accent_hex": "#22E5FF",
            "eyebrow": "TOP AI CODING TOOLS",
            "headline_big": _trunc(top_agent, 24),
            "subheadline": f"Led local telemetry across {m['agent_count']} detected source(s)",
            "stat_1_label": f"#1 {top_agent}",
            "stat_1_value": top_agent_tok,
            "stat_2_label": f"#2 {second_agent}",
            "stat_2_value": second_agent_tok,
            "stat_3_label": "Total Sessions",
            "stat_3_value": _fmt_int(m["total_sessions"]),
            "receipt_source": sources_label,
            "receipt_window": m["period_window"],
            "receipt_method": "Upstream overlap days deduplicated against native logs",
        },
        {
            "slide_num": "04",
            "slide_id": "models",
            "theme_bg": "#F5F2EB",
            "theme_fg": "#111111",
            "accent_hex": "#7C3AED",
            "eyebrow": "MODEL MIX & OUTPUT SCALE",
            "headline_big": _trunc(top_model, 24),
            "subheadline": f"~{_fmt_int(m['output_words'])} estimated output words ({m['novels_eq']:.1f} novels)",
            "stat_1_label": "#1 Model Gross",
            "stat_1_value": top_model_tok,
            "stat_2_label": f"#2 {_trunc(second_model, 18)}",
            "stat_2_value": second_model_tok,
            "stat_3_label": "Models Used",
            "stat_3_value": _fmt_int(len(m["models"])),
            "receipt_source": sources_label,
            "receipt_window": m["period_window"],
            "receipt_method": "Per-model token buckets aggregated in-window",
        },
        {
            "slide_num": "05",
            "slide_id": "shipping",
            "theme_bg": "#0D0B1A",
            "theme_fg": "#F3EEE3",
            "accent_hex": "#2EE59D",
            "eyebrow": "CODE SHIPPED & CONSISTENCY",
            "headline_big": f"{_fmt_int(m['total_commits'])} commits"
            if m["total_commits"] > 0
            else f"{m['active_days']} active days",
            "subheadline": f"Across {_fmt_int(m['repo_count'])} repo(s) · Top language: {m['top_language']}"
            if m["total_commits"] > 0
            else f"{m['active_pct']:.1f}% active cadence · {m['longest_streak']}d longest streak",
            "stat_1_label": "Net LOC",
            "stat_1_value": f"{_fmt_int(m['net_loc'])} net",
            "stat_2_label": "Active Days",
            "stat_2_value": f"{m['active_days']}/{m['total_days']}",
            "stat_3_label": "Longest Streak",
            "stat_3_value": f"{m['longest_streak']} days",
            "receipt_source": "Local git log + daily token series" if m["total_commits"] > 0 else sources_label,
            "receipt_window": m["period_window"],
            "receipt_method": "Repo names anonymized in public mode (Project-01..NN)",
        },
        slide6,
    ]


_SAFE_NEG_RE = re.compile(r"^-\d[\d,.]*(?:%|\s+[A-Za-z0-9/]+)?$")


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula injection (=, +, @, control chars, unsafe -)."""
    s = str(value if value is not None else "")
    if not s:
        return s
    first = s[0]
    stripped = s.lstrip(" \t\r\n")
    if first in ("=", "+", "@", "\t", "\r", "\n"):
        return "'" + s
    if stripped and stripped[0] in ("=", "+", "@"):
        return "'" + s
    if stripped and stripped[0] == "-" and not _SAFE_NEG_RE.fullmatch(stripped):
        return "'" + s
    return s


def build_canva_bulk_csv(report: WrappedReport | dict[str, Any]) -> str:
    """Emit a UTF-8 RFC 4180 CSV with 1 row per story slide for Canva Bulk Create / Canva MCP.

    Strictly separates Fresh I/O and Gross tokens and never emits list-price hype,
    raw prompts, or vendor line items.
    """
    data = _to_dict(report)
    metrics = _extract_metrics(data)
    rows = _build_slide_rows(metrics)

    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=list(CANVA_CSV_COLUMNS),
        extrasaction="ignore",
        quoting=csv.QUOTE_MINIMAL,
        lineterminator="\r\n",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({k: _csv_safe(v) for k, v in row.items()})
    return buf.getvalue()


def build_share_digest_md(report: WrappedReport | dict[str, Any]) -> str:
    """Emit a crisp, source-cited Markdown + X/LinkedIn/Substack post pack."""
    data = _to_dict(report)
    m = _extract_metrics(data)

    lines: list[str] = [
        f"# {m['title']} — Share Digest",
        "",
        f"> **{m['archetype']}** · Window: `{m['period_window']}` · Privacy Mode: `{m['privacy_mode']}` · 100% Local",
        "",
        "## Headline KPIs (Fresh I/O vs Gross Kept Separate)",
        "",
        "| Metric | Value | Notes |",
        "| --- | ---: | --- |",
        f"| Fresh I/O Tokens | **{_fmt_tokens(m['fresh_io'])}** | Input + output + reasoning (non-cached) |",
        f"| Gross Total Tokens | **{_fmt_tokens(m['gross_tokens'])}** | Includes {m['cache_pct']:.1f}% prompt cache reuse |",
        f"| Fresh Output Tokens | **{_fmt_tokens(m['output_tokens'])}** | ~{_fmt_int(m['output_words'])} words ({m['novels_eq']:.1f} novels) |",
        f"| Active Cadence | **{m['active_days']}/{m['total_days']} days** | {m['active_pct']:.1f}% active · {m['longest_streak']}d longest streak |",
        f"| Detected Sources | **{m['agent_count']} tools** | {_fmt_int(m['total_sessions'])} sessions |",
    ]

    if m["total_commits"] > 0:
        lines.append(
            f"| Code Output | **{_fmt_int(m['total_commits'])} commits** | {_fmt_int(m['repo_count'])} repos · {_fmt_int(m['net_loc'])} net LOC · Top: {m['top_language']} |"
        )

    if m["has_cash"] and m["cash_usd"] > 0:
        unit_bits: list[str] = []
        if m["usd_per_commit"] > 0:
            unit_bits.append(f"${m['usd_per_commit']:.2f}/commit")
        if m["usd_per_1k_loc"] > 0:
            unit_bits.append(f"${m['usd_per_1k_loc']:.3f}/1K net LOC")
        if m["usd_per_1m_fresh"] > 0:
            unit_bits.append(f"${m['usd_per_1m_fresh']:.2f}/1M fresh I/O")
        lines.append(
            f"| Real Cash Paid | **{_fmt_usd(m['cash_usd'])}** | {' · '.join(unit_bits) if unit_bits else 'Verified real cash only'} |"
        )

    lines.extend(["", "## Top Tools & Source Coverage Windows", ""])
    if m["source_windows"]:
        lines.extend(
            [
                "| Tool | Type | Coverage Window | Span | Fresh I/O | Gross Total |",
                "| --- | --- | --- | ---: | ---: | ---: |",
            ]
        )
        for sw in m["source_windows"][:10]:
            w_first = sw.get("first_day") or "-"
            w_last = sw.get("last_day") or "-"
            w_span = int(_num(sw.get("span_days"), 0))
            w_fresh = _fmt_tokens(_num(sw.get("fresh_io_tokens"), 0))
            w_gross = _fmt_tokens(_num(sw.get("gross_tokens", sw.get("total_tokens")), 0))
            lines.append(
                f"| {sw.get('display_name') or sw.get('agent')} | {sw.get('source_type') or 'local'} | {w_first} to {w_last} | {w_span}d | {w_fresh} | {w_gross} |"
            )
    elif m["agents"]:
        for ag in m["agents"][:8]:
            lines.append(
                f"- **{ag['display_name']}**: {_fmt_tokens(ag['fresh_io_tokens'])} fresh / {_fmt_tokens(ag['gross_tokens'])} gross ({_fmt_int(ag['sessions'])} sessions)"
            )
    else:
        lines.append("- No local tool logs detected in this window.")

    if m["models"]:
        lines.extend(["", "## Top Models", ""])
        for idx, mod in enumerate(m["models"][:6], start=1):
            share_pct = mod["token_share"] * 100.0 if mod["token_share"] <= 1.0 else mod["token_share"]
            lines.append(
                f"{idx}. **{mod['model']}** — {_fmt_tokens(mod['fresh_io_tokens'])} fresh / {_fmt_tokens(mod['gross_tokens'])} gross ({share_pct:.1f}%)"
            )

    if m["anchors"]:
        lines.extend(
            [
                "",
                "## External Vendor Anchors (Kept Separate from Local Sums)",
                "",
            ]
        )
        for anc in m["anchors"]:
            lines.append(
                f"- **{anc.get('label') or anc.get('agent')}**: {_fmt_tokens(_num(anc.get('total_tokens'), 0))} gross (as of {anc.get('as_of') or 'N/A'})"
            )

    # Ready-to-post social snippets
    top_tools_str = ", ".join(a["display_name"] for a in m["agents"][:3]) or "local AI tools"
    x_parts = [
        f"{m['title']} ({m['period_window']}):",
        f"- {_fmt_tokens(m['fresh_io'])} fresh I/O tokens ({_fmt_tokens(m['gross_tokens'])} gross, {m['cache_pct']:.1f}% cache reuse)",
    ]
    if m["total_commits"] > 0:
        x_parts.append(
            f"- {_fmt_int(m['total_commits'])} commits across {_fmt_int(m['repo_count'])} repos ({m['active_days']} active days)"
        )
    if m["has_cash"] and m["cash_usd"] > 0:
        x_parts.append(
            f"- {_fmt_usd(m['cash_usd'])} real cash paid"
            + (f" (${m['usd_per_commit']:.2f}/commit)" if m["usd_per_commit"] > 0 else "")
        )
    x_parts.append(f"- Top tools: {top_tools_str}")
    x_parts.append("Built 100% locally with ai-wrapped (every number sourced, zero prompts uploaded).")

    lines.extend(
        [
            "",
            "## Ready-to-Post: X / Bluesky",
            "",
            "```text",
            *x_parts,
            "```",
            "",
            "## Ready-to-Post: LinkedIn / Substack Notes",
            "",
            "```text",
            f"Ran a 100% local Year-in-AI audit ({m['period_window']}) across {m['agent_count']} coding tools ({top_tools_str}).",
            "",
            "What stood out when separating fresh I/O from prompt-cache volume:",
            f"- Fresh I/O: {_fmt_tokens(m['fresh_io'])} tokens ({_fmt_tokens(m['output_tokens'])} newly generated output)",
            f"- Gross volume: {_fmt_tokens(m['gross_tokens'])} tokens ({m['cache_pct']:.1f}% cache reuse)",
            f"- Consistency: {m['active_days']}/{m['total_days']} active days ({m['longest_streak']}d longest streak)",
        ]
    )
    if m["total_commits"] > 0:
        lines.append(
            f"- Shipped code: {_fmt_int(m['total_commits'])} commits across {_fmt_int(m['repo_count'])} repositories ({_fmt_int(m['net_loc'])} net LOC)"
        )
    if m["has_cash"] and m["cash_usd"] > 0:
        lines.append(
            f"- Real cash economics: {_fmt_usd(m['cash_usd'])} total"
            + (f" (${m['usd_per_commit']:.2f}/commit)" if m["usd_per_commit"] > 0 else "")
        )
    lines.extend(
        [
            "",
            "Every metric is backed by local logs and coverage windows — zero retail list-price hype, zero raw prompts.",
            "```",
            "",
            "## Source Receipts",
            "",
            f"- Schema: `{m['schema_version']}`",
            f"- Window: `{m['period_window']}` ({m['total_days']} days)",
            f"- Privacy mode: `{m['privacy_mode']}` (fail-closed leak audit applied)",
            "- Method: 5 token buckets kept strictly separate; upstream overlap days deduplicated.",
            "",
        ]
    )
    return "\n".join(lines)


def build_video_storyboard(
    report: WrappedReport | dict[str, Any],
    duration_sec: int = 24,
) -> dict[str, Any]:
    """Emit a 6-beat 9:16 motion storyboard JSON dict ready for HyperFrames, Remotion, or Canva Video."""
    data = _to_dict(report)
    m = _extract_metrics(data)
    slides = _build_slide_rows(m)

    total_dur = max(6, int(duration_sec))
    beat_count = len(slides)
    base_beat = round(total_dur / beat_count, 3)

    transitions = ["cut-in", "slide-up", "zoom-through", "wipe-left", "rack-focus", "fade-out"]
    scenes: list[dict[str, Any]] = []
    for idx, sl in enumerate(slides):
        start_s = round(idx * base_beat, 3)
        end_s = float(total_dur) if idx == beat_count - 1 else round((idx + 1) * base_beat, 3)
        scenes.append(
            {
                "index": idx + 1,
                "scene_id": sl["slide_id"],
                "start_sec": start_s,
                "end_sec": end_s,
                "duration_sec": round(end_s - start_s, 3),
                "theme_bg": sl["theme_bg"],
                "theme_fg": sl["theme_fg"],
                "accent_hex": sl["accent_hex"],
                "kicker": sl["eyebrow"],
                "hero_stat": sl["headline_big"],
                "caption": sl["subheadline"],
                "sub_stats": [
                    {"label": sl["stat_1_label"], "value": sl["stat_1_value"]},
                    {"label": sl["stat_2_label"], "value": sl["stat_2_value"]},
                    {"label": sl["stat_3_label"], "value": sl["stat_3_value"]},
                ],
                "transition": transitions[idx % len(transitions)],
                "receipt": {
                    "source": sl["receipt_source"],
                    "window": sl["receipt_window"],
                    "method": sl["receipt_method"],
                },
            }
        )

    return {
        "schema_version": "ai-wrapped-storyboard/1.0",
        "aspect": "9:16",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "duration_sec": total_dur,
        "title": m["title"],
        "period_window": m["period_window"],
        "privacy_mode": m["privacy_mode"],
        "palette": {
            "editorial_bg": "#F5F2EB",
            "editorial_fg": "#111111",
            "midnight_bg": "#0D0B1A",
            "midnight_fg": "#F3EEE3",
            "accent_lime": "#C8FF2E",
            "accent_cyan": "#22E5FF",
            "receipt_paper": "#F3EEE3",
        },
        "scenes": scenes,
    }


def _render_fallback_story_slide_svgs(report: WrappedReport | dict[str, Any]) -> dict[str, str]:
    """Built-in editable 1080x1920 SVG story pack fallback if render_card lacks render_story_slide_svgs."""
    data = _to_dict(report)
    m = _extract_metrics(data)
    slides = _build_slide_rows(m)
    e = xml_escape
    out: dict[str, str] = {}

    for sl in slides:
        bg = sl["theme_bg"]
        fg = sl["theme_fg"]
        accent = sl["accent_hex"]
        is_dark = bg.upper() == "#0D0B1A"
        card_fill = "rgba(243,238,227,0.06)" if is_dark else "rgba(17,17,17,0.05)"
        card_stroke = "rgba(243,238,227,0.16)" if is_dark else "rgba(17,17,17,0.14)"
        muted = "#C2BCD3" if is_dark else "#5C584F"

        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1920" viewBox="0 0 1080 1920" role="img" aria-label="{e(sl["eyebrow"])}">
  <g id="layer-bg">
    <rect width="1080" height="1920" fill="{bg}"/>
    <rect x="64" y="64" width="952" height="1676" rx="36" fill="none" stroke="{card_stroke}" stroke-width="2"/>
  </g>
  <g id="layer-header">
    <circle cx="112" cy="144" r="9" fill="{accent}"/>
    <text x="138" y="152" fill="{accent}" font-size="22" font-weight="800" letter-spacing="2.4" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{e(sl["eyebrow"])}</text>
    <text x="968" y="152" text-anchor="end" fill="{muted}" font-size="22" font-weight="700" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{e(sl["slide_num"])}/06</text>
  </g>
  <g id="layer-hero">
    <text x="104" y="540" fill="{fg}" font-size="112" font-weight="900" letter-spacing="-3" font-family="-apple-system,BlinkMacSystemFont,SF Pro Display,Segoe UI,sans-serif">{e(_trunc(sl["headline_big"], 22))}</text>
    <text x="104" y="622" fill="{muted}" font-size="32" font-weight="600" font-family="-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">{e(_trunc(sl["subheadline"], 56))}</text>
    <rect x="104" y="672" width="160" height="8" rx="4" fill="{accent}"/>
  </g>
  <g id="layer-stats">
    <rect x="104" y="820" width="872" height="220" rx="28" fill="{card_fill}" stroke="{card_stroke}" stroke-width="2"/>
    <text x="148" y="886" fill="{muted}" font-size="22" font-weight="700" letter-spacing="1.6" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{e(sl["stat_1_label"].upper())}</text>
    <text x="148" y="982" fill="{accent}" font-size="68" font-weight="900" font-family="-apple-system,BlinkMacSystemFont,SF Pro Display,Segoe UI,sans-serif">{e(_trunc(sl["stat_1_value"], 24))}</text>

    <rect x="104" y="1076" width="872" height="220" rx="28" fill="{card_fill}" stroke="{card_stroke}" stroke-width="2"/>
    <text x="148" y="1142" fill="{muted}" font-size="22" font-weight="700" letter-spacing="1.6" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{e(sl["stat_2_label"].upper())}</text>
    <text x="148" y="1238" fill="{fg}" font-size="64" font-weight="900" font-family="-apple-system,BlinkMacSystemFont,SF Pro Display,Segoe UI,sans-serif">{e(_trunc(sl["stat_2_value"], 24))}</text>

    <rect x="104" y="1332" width="872" height="220" rx="28" fill="{card_fill}" stroke="{card_stroke}" stroke-width="2"/>
    <text x="148" y="1398" fill="{muted}" font-size="22" font-weight="700" letter-spacing="1.6" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{e(sl["stat_3_label"].upper())}</text>
    <text x="148" y="1494" fill="{fg}" font-size="64" font-weight="900" font-family="-apple-system,BlinkMacSystemFont,SF Pro Display,Segoe UI,sans-serif">{e(_trunc(sl["stat_3_value"], 24))}</text>
  </g>
  <g id="layer-receipt">
    <rect x="0" y="1780" width="1080" height="140" fill="#F3EEE3"/>
    <text x="64" y="1836" fill="#0D0B1A" font-size="20" font-weight="800" letter-spacing="1.2" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">RECEIPT · {e(_trunc(sl["receipt_source"].upper(), 44))}</text>
    <text x="64" y="1876" fill="#3F3B36" font-size="18" font-weight="600" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">{e(_trunc(sl["receipt_window"] + " · " + sl["receipt_method"], 76))}</text>
  </g>
</svg>
'''
        filename = f"{sl['slide_num']}_{sl['slide_id']}.svg"
        out[filename] = svg
    return out


def _collect_story_slide_svgs(report: WrappedReport | dict[str, Any]) -> dict[str, str]:
    """Use ``render_card.render_story_slide_svgs`` when available, else built-in editable fallback."""
    try:
        from ai_wrapped import render_card as _rc

        fn = getattr(_rc, "render_story_slide_svgs", None)
        if callable(fn):
            raw = fn(report)
            if isinstance(raw, dict) and raw:
                normalized: dict[str, str] = {}
                for k, v in raw.items():
                    name = str(k).strip()
                    if not name.endswith(".svg"):
                        name = f"{name}.svg"
                    normalized[name] = str(v)
                return normalized
            if isinstance(raw, list) and raw:
                normalized = {}
                for idx, item in enumerate(raw, start=1):
                    if isinstance(item, tuple) and len(item) == 2:
                        name, svg = str(item[0]).strip(), str(item[1])
                    elif isinstance(item, dict) and "svg" in item:
                        name = str(item.get("filename") or item.get("id") or f"{idx:02d}_slide").strip()
                        svg = str(item["svg"])
                    else:
                        name, svg = f"{idx:02d}_slide.svg", str(item)
                    if not name.endswith(".svg"):
                        name = f"{name}.svg"
                    normalized[name] = svg
                return normalized
    except Exception:
        pass
    return _render_fallback_story_slide_svgs(report)


def export_creator_pack(
    report: WrappedReport | dict[str, Any],
    out_dir: Path | str,
    *,
    extra_forbidden: Sequence[str] | None = None,
    forbidden_patterns: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build and write the complete creator pack (Canva CSV, SVGs, Digest, Storyboard, JSON).

    In ``public`` mode, ALL artifacts are constructed in memory and audited via
    fail-closed ``audit_text_for_leaks`` BEFORE creating ``out_dir`` or writing
    any file on disk. Raises ``PrivacyLeakError`` on any finding.
    """
    report_dict = _to_dict(report)
    privacy_mode = str(report_dict.get("privacy_mode") or "public").strip().lower()

    # 1. Build every artifact strictly in memory first.
    artifacts: dict[str, str] = {
        "canva_bulk_create.csv": build_canva_bulk_csv(report_dict),
        "share_digest.md": build_share_digest_md(report_dict),
        "video_storyboard.json": json.dumps(
            build_video_storyboard(report_dict),
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n",
        "summary_og.svg": render_summary_svg(report_dict, variant="og"),
        "summary_story.svg": render_summary_svg(report_dict, variant="story"),
        "wrapped_report.json": json.dumps(
            report_dict,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n",
    }

    story_svgs = _collect_story_slide_svgs(report)
    for fname, svg_text in sorted(story_svgs.items()):
        safe_name = Path(fname).name
        artifacts[f"story_cards/{safe_name}"] = svg_text

    # 2. Fail-closed privacy audit in public mode BEFORE touching the filesystem!
    audit_passed: bool | None = None
    if privacy_mode == "public":
        for rel_path, content in artifacts.items():
            audit = audit_text_for_leaks(
                content,
                extra_forbidden=extra_forbidden,
                forbidden_patterns=forbidden_patterns,
            )
            if not audit["passed"]:
                rule_counts: dict[str, int] = {}
                for f in audit["findings"]:
                    rule_counts[f["rule"]] = rule_counts.get(f["rule"], 0) + 1
                summary = ", ".join(f"{rule}={cnt}" for rule, cnt in sorted(rule_counts.items()))
                raise PrivacyLeakError(
                    f"Creator pack privacy audit FAILED for {rel_path}: "
                    f"{audit['finding_count']} leak(s) detected ({summary}). Zero files written."
                )
        audit_passed = True

    # 3. All checks passed — create directories and write all artifacts cleanly.
    out_path = Path(out_dir).expanduser()
    written_files: list[str] = []
    for rel_path in sorted(artifacts.keys()):
        target = out_path / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(artifacts[rel_path], encoding="utf-8")
        written_files.append(rel_path)

    return {
        "schema_version": "ai-wrapped-creator-pack/1.0",
        "out_dir": str(out_path),
        "privacy_mode": privacy_mode,
        "audit_passed": audit_passed,
        "file_count": len(written_files),
        "files": written_files,
    }
