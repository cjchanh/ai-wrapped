"""Zero-dependency CLI entry point for ai-wrapped.

Privacy is ON by default on `build` (`--private` and `--show-repos` opt out).
Supports upstream exports (`--import-upstream` for ccusage/tokscale/codeburn),
labeled external anchors (`--anchor agent=tokens[:label]`), and strictly opt-in
spend, health, and prompt metadata layers.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import random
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
from ai_wrapped.health_overlay import compute_health_overlay, load_health_with_meta
from ai_wrapped.privacy import (
    PrivacyLeakError,
    _collect_repo_names,
    apply_privacy_gate,
    audit_text_for_leaks,
)
from ai_wrapped.render_card import render_summary_png, render_summary_svg
from ai_wrapped.render_html import render_wrapped_html
from ai_wrapped.schema import TokenBucket, WrappedReport
from ai_wrapped.spend_categories import (
    classify_work,
    compute_spend_summary,
    load_spend_records,
)

_COMPACT_NUM_RE = re.compile(r"^\s*([0-9][0-9_,]*(?:\.[0-9]+)?)\s*([kKmMbBtT]?)\s*$")
_SUFFIX_MULT = {"": 1, "k": 1_000, "m": 1_000_000, "b": 1_000_000_000, "t": 1_000_000_000_000}


def _split_csv_args(values: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    for item in values or []:
        for part in str(item).split(","):
            s = part.strip()
            if s:
                out.append(s)
    return out


def _parse_extra_paths(
    extra_values: Sequence[str] | None,
    upstream_values: Sequence[str] | None = None,
) -> dict[str, list[Path]]:
    mapping: dict[str, list[Path]] = defaultdict(list)
    for item in extra_values or []:
        if "=" in item:
            agent, raw_path = item.split("=", 1)
            agent_key = agent.strip().lower()
            path_str = raw_path.strip()
        else:
            agent_key = "generic"
            path_str = item.strip()
        if agent_key and path_str:
            mapping[agent_key].append(Path(path_str).expanduser())
    for raw_up in upstream_values or []:
        s = str(raw_up).strip()
        if s:
            mapping["upstream"].append(Path(s).expanduser())
    return dict(mapping)


def _parse_compact_int(raw: str) -> int:
    m = _COMPACT_NUM_RE.match(raw)
    if not m:
        raise ValueError(f"Invalid token count in --anchor: {raw!r}")
    num_str = m.group(1).replace(",", "").replace("_", "")
    suffix = m.group(2).lower()
    return int(round(float(num_str) * _SUFFIX_MULT[suffix]))


def _parse_anchors(
    values: Sequence[str] | None, default_as_of: str | None = None
) -> list[dict[str, Any]]:
    anchors: list[dict[str, Any]] = []
    as_of = default_as_of or _dt.date.today().isoformat()
    for raw in values or []:
        text = str(raw).strip()
        if not text:
            continue
        if "=" not in text:
            raise ValueError(
                f"Invalid --anchor value {raw!r}; expected AGENT=TOKENS[:LABEL]"
            )
        agent_part, rhs = text.split("=", 1)
        agent = agent_part.strip().lower()
        if ":" in rhs:
            tok_part, label_part = rhs.split(":", 1)
            label = label_part.strip().strip('"').strip("'")
        else:
            tok_part = rhs
            label = f"{agent.title()} UI Anchor"
        total_tok = _parse_compact_int(tok_part)
        anchors.append(
            {
                "agent": agent,
                "label": label or f"{agent.title()} UI Anchor",
                "total_tokens": total_tok,
                "as_of": as_of,
            }
        )
    return anchors


def build_demo_report(seed: int = 2026) -> WrappedReport:
    """Construct a 100% synthetic, scrubbed v0.1 demo WrappedReport.

    Strictly clean-room demo hygiene:
    - ZERO health data (`health_overlay = {}`)
    - ZERO prompt text or prompt fields (`prompts = {}`)
    - ZERO spend line items / vendor rows / retail list-price hype
    - ZERO personal paths, emails, or real repository names
    - Explicit Fresh I/O + Gross separation, Source Coverage Windows, and
      a cleanly labeled external anchor kept separate from local daily sums.
    """
    rng = random.Random(seed)
    end_dt = _dt.date(2026, 12, 31)
    start_dt = end_dt - _dt.timedelta(days=364)

    demo_repos = [
        ("orbit-engine", "Python", "AI/ML Infra", "sustained", 295, 192),
        ("beacon-ui", "TypeScript", "Applications/Products", "sustained", 240, 148),
        ("ledger-store", "Rust", "Data/Memory", "sustained", 215, 124),
        ("shield-lint", "Go", "Security/Governance", "sustained", 180, 96),
        ("forge-cli", "Python", "DevOps/Tooling", "sustained", 155, 82),
        ("synth-notes", "TypeScript", "Docs/Research", "burst", 42, 34),
        ("pulse-mobile", "Swift", "Applications/Products", "burst", 28, 31),
        ("mesh-bench", "Rust", "AI/ML Infra", "burst", 19, 25),
    ]

    agent_specs = [
        ("claude", "Claude Code", "cli", "supported", "local", 0.36, 320, 0.89, 29, "Claude Code deletes local transcripts older than 30 days by default — pass --anchor or a ccusage export for full-year totals."),
        ("upstream", "Upstream Import (ccusage)", "upstream", "supported", "upstream", 0.22, 190, 0.87, 290, "Imported historical daily JSON; overlapping local days deduplicated automatically."),
        ("codex", "Codex CLI", "cli", "supported", "local", 0.19, 210, 0.84, 240, ""),
        ("antigravity", "Antigravity", "ide", "supported", "local", 0.11, 145, 0.86, 120, ""),
        ("opencode", "OpenCode", "cli", "supported", "local", 0.06, 130, 0.78, 160, ""),
        ("cursor", "Cursor", "ide", "supported", "local", 0.035, 95, 0.74, 180, ""),
        ("muse", "Muse Code", "cli", "supported", "local", 0.015, 44, 0.81, 45, ""),
        ("hermes", "Hermes Agent", "orchestrator", "supported", "local", 0.01, 32, 0.76, 90, ""),
    ]

    daily: list[dict[str, Any]] = []
    weekly_acc: dict[str, dict[str, Any]] = {}
    weekly_order: list[str] = []

    total_tokens = 0
    total_fresh = 0
    total_commits = 0
    active_days = 0
    longest_streak = 0
    cur_streak = 0
    longest_commit_streak = 0
    cur_commit_streak = 0

    for offset in range(365):
        day_dt = start_dt + _dt.timedelta(days=offset)
        day_s = day_dt.isoformat()
        iso = day_dt.isocalendar()
        wk_key = f"{iso.year}-W{iso.week:02d}"

        progress = offset / 364.0
        is_weekend = day_dt.weekday() >= 5
        rest_prob = 0.08 if offset < 70 else (0.04 if is_weekend else 0.015)
        active = rng.random() > rest_prob

        if active:
            base_tok = int((14_000_000 + progress * 90_000_000) * (0.72 if is_weekend else 1.0))
            burst_mult = 2.4 if rng.random() < 0.06 else rng.uniform(0.55, 1.45)
            d_tok = int(base_tok * burst_mult)
            d_fresh = int(d_tok * 0.14)
            d_com = max(0, int((1.5 + progress * 5.8) * rng.uniform(0.3, 1.9)))
            if d_com == 0 and rng.random() < 0.75:
                d_com = 1
            d_repos = min(len(demo_repos), max(1, int(1 + d_com // 3))) if d_com else 0
            top_repo = demo_repos[int(rng.random() * min(5, len(demo_repos)))][0] if d_com else ""
            d_spend = round((9.5 + progress * 10.0) if day_dt.day in (1, 15) else 0.0, 2)
            active_days += 1
            cur_streak += 1
            longest_streak = max(longest_streak, cur_streak)
            if d_com > 0:
                cur_commit_streak += 1
                longest_commit_streak = max(longest_commit_streak, cur_commit_streak)
            else:
                cur_commit_streak = 0
        else:
            d_tok = 0
            d_fresh = 0
            d_com = 0
            d_repos = 0
            top_repo = ""
            d_spend = 0.0
            cur_streak = 0
            cur_commit_streak = 0

        total_tokens += d_tok
        total_fresh += d_fresh
        total_commits += d_com

        daily.append(
            {
                "day": day_s,
                "weekday": day_dt.weekday(),
                "iso_week": wk_key,
                "tokens": d_tok,
                "fresh_io_tokens": d_fresh,
                "commits": d_com,
                "repos": d_repos,
                "top_repo": top_repo,
                "spend_usd": d_spend,
                "active": active,
            }
        )

        if wk_key not in weekly_acc:
            weekly_order.append(wk_key)
            weekly_acc[wk_key] = {
                "week": wk_key,
                "week_start": day_s,
                "week_end": day_s,
                "days": 0,
                "active_days": 0,
                "tokens": 0,
                "fresh_io_tokens": 0,
                "commits": 0,
                "spend_usd": 0.0,
                "repos": 0,
            }
        wk = weekly_acc[wk_key]
        wk["week_end"] = day_s
        wk["days"] += 1
        if active:
            wk["active_days"] += 1
        wk["tokens"] += d_tok
        wk["fresh_io_tokens"] += d_fresh
        wk["commits"] += d_com
        wk["spend_usd"] = round(wk["spend_usd"] + d_spend, 2)
        wk["repos"] = max(wk["repos"], d_repos)

    weekly = [weekly_acc[k] for k in weekly_order]

    # Strictly separate 5 token buckets (fresh = input + output + reasoning)
    cache_read = int(total_tokens * 0.79)
    cache_write = int(total_tokens * 0.07)
    input_tok = int(total_tokens * 0.085)
    output_tok = int(total_tokens * 0.043)
    reasoning_tok = max(0, total_tokens - cache_read - cache_write - input_tok - output_tok)
    fresh_io = input_tok + output_tok + reasoning_tok
    cache_share = round((cache_read + cache_write) / max(1, total_tokens), 4)

    agents: list[dict[str, Any]] = []
    source_windows: list[dict[str, Any]] = []
    for key, disp, cat, stab, src_type, share, sess_cnt, c_share, span_d, r_note in agent_specs:
        a_tok = int(total_tokens * share)
        a_out = int(a_tok * 0.043)
        a_in = int(a_tok * 0.085)
        a_reas = int(a_tok * 0.012)
        a_fresh = a_in + a_out + a_reas
        first_d = (end_dt - _dt.timedelta(days=max(0, span_d - 1))).isoformat()
        act_d = max(10, int(span_d * 0.78))
        agents.append(
            {
                "agent": key,
                "display_name": disp,
                "category": cat,
                "stability": stab,
                "source_type": src_type,
                "detected": True,
                "session_count": sess_cnt,
                "active_days": act_d,
                "span_days": span_d,
                "first_day": first_d,
                "last_day": end_dt.isoformat(),
                "token_share": share,
                "tokens": {
                    "input_tokens": a_in,
                    "output_tokens": a_out,
                    "reasoning_tokens": a_reas,
                    "fresh_io_tokens": a_fresh,
                    "total_tokens": a_tok,
                    "cache_share": c_share,
                },
            }
        )
        source_windows.append(
            {
                "agent": key,
                "display_name": disp,
                "stability": stab,
                "source_type": src_type,
                "first_day": first_d,
                "last_day": end_dt.isoformat(),
                "span_days": span_d,
                "active_days": act_d,
                "coverage_pct": round((span_d / 365.0) * 100.0, 1),
                "total_tokens": a_tok,
                "gross_tokens": a_tok,
                "fresh_io_tokens": a_fresh,
                "retention_note": r_note,
            }
        )

    anchors = [
        {
            "agent": "claude",
            "label": "Vendor UI Counter (Sample Anchor)",
            "total_tokens": int(total_tokens * 0.62),
            "gross_tokens": int(total_tokens * 0.62),
            "as_of": end_dt.isoformat(),
            "source_type": "anchor",
            "provenance_note": "External UI anchor kept strictly separate from local daily logs.",
        }
    ]

    model_specs = [
        ("claude-sonnet-4-6", "Claude Code", 0.34, 0.085, 0.042, 0.008, 0.865),
        ("claude-opus-4-6", "Claude Code", 0.21, 0.075, 0.038, 0.015, 0.872),
        ("gpt-5.3-codex", "Codex CLI", 0.17, 0.090, 0.046, 0.019, 0.845),
        ("gemini-3.1-pro", "Antigravity", 0.13, 0.082, 0.048, 0.014, 0.856),
        ("deepseek-v4", "OpenCode", 0.08, 0.110, 0.052, 0.011, 0.827),
        ("qwen3-coder-plus", "Muse Code", 0.045, 0.120, 0.049, 0.004, 0.827),
        ("o4-mini", "Hermes Agent", 0.025, 0.130, 0.055, 0.028, 0.787),
    ]
    models = [
        {
            "model": name,
            "agent": lane,
            "input_tokens": int(total_tokens * sh * in_r),
            "output_tokens": int(total_tokens * sh * out_r),
            "reasoning_tokens": int(total_tokens * sh * reas_r),
            "fresh_io_tokens": int(total_tokens * sh * (in_r + out_r + reas_r)),
            "total_tokens": int(total_tokens * sh),
            "cache_share": c_sh,
            "token_share": sh,
        }
        for name, lane, sh, in_r, out_r, reas_r, c_sh in model_specs
    ]

    hour_weights = [
        0.52, 0.36, 0.22, 0.12, 0.06, 0.04, 0.05, 0.10,
        0.28, 0.56, 0.74, 0.82, 0.76, 0.84, 0.90, 0.88,
        0.82, 0.72, 0.68, 0.78, 0.92, 1.00, 0.94, 0.76,
    ]
    w_sum = sum(hour_weights)
    hourly_clock = [
        {
            "hour": h,
            "label": f"{h:02d}:00",
            "tokens": int(total_tokens * (hour_weights[h] / w_sum)),
            "commits": int(total_commits * (hour_weights[h] / w_sum)),
            "sessions": int(1166 * (hour_weights[h] / w_sum)),
        }
        for h in range(24)
    ]

    repo_commit_sum = sum(r[5] for r in demo_repos)
    scale_c = total_commits / max(1, repo_commit_sum)
    repos_list = []
    for name, lang, _cat, status, span, base_c in demo_repos:
        rc = max(12, int(round(base_c * scale_c)))
        added = rc * rng.randint(95, 175)
        deleted = int(added * rng.uniform(0.30, 0.48))
        f_dt = end_dt - _dt.timedelta(days=span)
        repos_list.append(
            {
                "repo": name,
                "commits": rc,
                "active_days": max(8, int(span * 0.42)),
                "active_weeks": max(2, int(span / 10)),
                "first_commit": f_dt.isoformat(),
                "last_commit": end_dt.isoformat(),
                "lifespan_days": span,
                "lines_added": added,
                "lines_deleted": deleted,
                "net_loc": added - deleted,
                "churn_ratio": round(deleted / max(1, added), 4),
                "top_language": lang,
                "status": status,
            }
        )
    lines_added = sum(r["lines_added"] for r in repos_list)
    lines_deleted = sum(r["lines_deleted"] for r in repos_list)
    net_loc = lines_added - lines_deleted
    git_summary = {
        "total_commits": total_commits,
        "repo_count": len(repos_list),
        "active_commit_days": int(active_days * 0.91),
        "longest_commit_streak": longest_commit_streak,
        "lines_added": lines_added,
        "lines_deleted": lines_deleted,
        "net_loc": net_loc,
        "churn_ratio": round(lines_deleted / max(1, lines_added), 4),
        "top_language": "Python",
        "languages": [
            {"language": "Python", "lines": int((lines_added + lines_deleted) * 0.41)},
            {"language": "TypeScript", "lines": int((lines_added + lines_deleted) * 0.25)},
            {"language": "Rust", "lines": int((lines_added + lines_deleted) * 0.16)},
            {"language": "Go", "lines": int((lines_added + lines_deleted) * 0.09)},
            {"language": "Swift", "lines": int((lines_added + lines_deleted) * 0.05)},
            {"language": "Markdown", "lines": int((lines_added + lines_deleted) * 0.04)},
        ],
        "work_split": {
            "code_lines": int((lines_added + lines_deleted) * 0.62),
            "test_lines": int((lines_added + lines_deleted) * 0.21),
            "docs_lines": int((lines_added + lines_deleted) * 0.11),
            "config_lines": int((lines_added + lines_deleted) * 0.06),
        },
        "commit_size_histogram": {
            "micro": {"count": int(total_commits * 0.22), "share": 0.22},
            "small": {"count": int(total_commits * 0.38), "share": 0.38},
            "medium": {"count": int(total_commits * 0.24), "share": 0.24},
            "large": {"count": int(total_commits * 0.12), "share": 0.12},
            "mega": {"count": int(total_commits * 0.04), "share": 0.04},
        },
        "sustained_repo_count": 5,
        "burst_repo_count": 3,
        "repos": repos_list,
    }

    # Aggregate-only real cash summary (ZERO line items, ZERO vendor rows, ZERO list-price hype)
    monthly_cash_vals = [140, 160, 180, 210, 240, 280, 310, 340, 320, 290, 230, 190]
    total_cash = float(sum(monthly_cash_vals))
    spend_summary = {
        "has_cash_spend": True,
        "total_cash_spend_usd": total_cash,
        "ai_cash_spend_usd": total_cash,
        "usd_per_commit": round(total_cash / max(1, total_commits), 2),
        "usd_per_1k_net_loc": round(total_cash / max(0.001, net_loc / 1000.0), 3),
        "usd_per_1m_fresh_io": round(total_cash / max(0.001, fresh_io / 1e6), 3),
        "current_monthly_run_rate_usd": 190.0,
        "peak_vs_current_drop_pct": round(((340.0 - 190.0) / 340.0) * 100.0, 1),
        "monthly": [
            {"month": f"2026-{m:02d}", "total_usd": float(v)}
            for m, v in enumerate(monthly_cash_vals, start=1)
        ],
    }

    cat_monthly = []
    for m in range(1, 13):
        t_frac = (m - 1) / 11.0
        infra = max(0.18, 0.50 - 0.24 * t_frac)
        prod = 0.16 + 0.30 * t_frac
        data_m = 0.14
        sec = 0.10
        devops = max(0.05, 1.0 - infra - prod - data_m - sec)
        cat_monthly.append(
            {
                "month": f"2026-{m:02d}",
                "top_category": "Applications/Products" if prod > infra else "AI/ML Infra",
                "breakdown": {
                    "AI/ML Infra": {"share": round(infra, 3)},
                    "Applications/Products": {"share": round(prod, 3)},
                    "Data/Memory": {"share": round(data_m, 3)},
                    "Security/Governance": {"share": round(sec, 3)},
                    "DevOps/Tooling": {"share": round(devops, 3)},
                },
            }
        )
    categories_data = {
        "categories": [
            {"name": "AI/ML Infra", "commit_share": 0.36, "commits": int(total_commits * 0.36), "tokens": int(total_tokens * 0.39)},
            {"name": "Applications/Products", "commit_share": 0.31, "commits": int(total_commits * 0.31), "tokens": int(total_tokens * 0.29)},
            {"name": "Data/Memory", "commit_share": 0.14, "commits": int(total_commits * 0.14), "tokens": int(total_tokens * 0.14)},
            {"name": "Security/Governance", "commit_share": 0.11, "commits": int(total_commits * 0.11), "tokens": int(total_tokens * 0.10)},
            {"name": "DevOps/Tooling", "commit_share": 0.08, "commits": int(total_commits * 0.08), "tokens": int(total_tokens * 0.08)},
        ],
        "monthly": cat_monthly,
        "primary_inflection": {
            "month": "2026-08",
            "from_category": "AI/ML Infra",
            "to_category": "Applications/Products",
            "from_share": 0.347,
            "to_share": 0.351,
            "summary": "In August, product shipping overtook core infrastructure as the #1 engineering track.",
        },
    }

    harness_dna = {
        "total_tool_calls": 42_860,
        "tool_families": [
            {"family": "Read/Search", "count": 16_420, "share": 0.383},
            {"family": "Edit/Write", "count": 11_310, "share": 0.264},
            {"family": "Shell/Bash", "count": 7_840, "share": 0.183},
            {"family": "Git/Test", "count": 3_120, "share": 0.073},
            {"family": "Subagent/Delegate", "count": 2_210, "share": 0.052},
            {"family": "Web/MCP", "count": 1_510, "share": 0.035},
            {"family": "Other", "count": 450, "share": 0.010},
        ],
        "top_tools": [
            {"tool": "Read", "count": 9_420},
            {"tool": "Edit", "count": 7_810},
            {"tool": "Bash", "count": 7_110},
            {"tool": "Grep", "count": 4_680},
            {"tool": "Write", "count": 3_180},
            {"tool": "Agent", "count": 1_940},
            {"tool": "Glob", "count": 1_890},
            {"tool": "WebSearch", "count": 1_120},
        ],
        "delegation": {
            "total_sessions": 1166,
            "root_sessions": 921,
            "subagent_sessions": 245,
            "subagent_ratio": 0.2101,
            "max_fan_out": 6,
            "avg_fan_out": 2.8,
        },
        "retry_and_errors": {
            "total_errors": 792,
            "errors_per_100_tool_calls": 1.85,
            "errors_per_100_sessions": 67.9,
        },
        "chronotype": {
            "archetype": "Night Owl Architect",
            "peak_hour": 21,
            "peak_hour_label": "21:00",
            "overnight_pct": 14.8,
        },
        "session_shape": {
            "median_duration_sec": 1340.0,
            "p90_duration_sec": 5820.0,
            "max_duration_sec": 29_400.0,
        },
    }

    idea_funnel = {
        "stages": [
            {"label": "Ideas Logged", "count": 64},
            {"label": "Prototyped", "count": 31},
            {"label": "Active Builds", "count": 16},
            {"label": "Shipped Releases", "count": 11},
        ],
        "ship_rate_pct": 17.2,
        "highlights": ["orbit-engine v2", "beacon-ui", "ledger-store", "shield-lint", "forge-cli"],
    }

    peak_day = max(daily, key=lambda d: d["tokens"])
    report = WrappedReport(
        schema_version="ai-wrapped/1.0",
        generated_at="2026-12-31T23:59:00+00:00",
        period_start=start_dt.isoformat(),
        period_end=end_dt.isoformat(),
        total_days=365,
        privacy_mode="public",
        title="Year in AI 2026",
        subtitle="100% Local · Tokens + Git Output + Real Cash · Synthetic Demo",
        headline={
            "archetype": "MULTI-AGENT ARCHITECT",
            "builder_archetype": "Multi-Agent Architect",
            "gross_tokens": total_tokens,
            "total_tokens": total_tokens,
            "fresh_io_tokens": fresh_io,
            "input_tokens": input_tok,
            "output_tokens": output_tok,
            "cache_read_tokens": cache_read,
            "cache_write_tokens": cache_write,
            "reasoning_tokens": reasoning_tok,
            "cache_share": cache_share,
            "cache_share_pct": round(cache_share * 100.0, 1),
            "total_commits": total_commits,
            "total_repos": len(repos_list),
            "net_loc": net_loc,
            "cash_spend_usd": total_cash,
            "usd_per_commit": spend_summary["usd_per_commit"],
            "usd_per_1k_net_loc": spend_summary["usd_per_1k_net_loc"],
            "active_days": active_days,
            "active_pct": round(active_days / 365.0 * 100.0, 1),
            "longest_streak": longest_streak,
            "current_streak": cur_streak,
            "commit_streak": longest_commit_streak,
            "agents_detected": len(agents),
            "total_sessions": sum(a["session_count"] for a in agents),
            "peak_day": peak_day["day"],
            "peak_day_tokens": peak_day["tokens"],
        },
        tokens={
            "input_tokens": input_tok,
            "output_tokens": output_tok,
            "cache_read_tokens": cache_read,
            "cache_write_tokens": cache_write,
            "reasoning_tokens": reasoning_tok,
            "fresh_io_tokens": fresh_io,
            "gross_tokens": total_tokens,
            "total_tokens": total_tokens,
            "cache_share": cache_share,
        },
        source_windows=source_windows,
        anchors=anchors,
        agents=agents,
        models=models,
        daily=daily,
        weekly=weekly,
        hourly_clock=hourly_clock,
        git=git_summary,
        harness_dna=harness_dna,
        spend=spend_summary,
        categories=categories_data,
        prompts={},  # Zero prompt text / opt-in only
        idea_funnel=idea_funnel,
        health_overlay={},  # Zero health data in synthetic demo
        highlights=[
            {"label": "Peak Day", "value": f"{peak_day['tokens'] / 1e6:.1f}M gross ({peak_day['day']})"},
            {"label": "Real Cash", "value": f"${spend_summary['usd_per_commit']:.2f}/commit · ${spend_summary['usd_per_1k_net_loc']:.3f}/1K net LOC"},
            {"label": "Inflection", "value": "Infra -> Products (Sep)"},
            {"label": "Sources", "value": f"{len(agents)} local/upstream + 1 labeled anchor"},
        ],
    )
    return apply_privacy_gate(report, mode="public", anon_repos=False)


def _cmd_adapters(args: argparse.Namespace) -> int:
    home = Path(args.home).expanduser() if args.home else None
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

    if args.json:
        print(json.dumps({"count": len(rows), "adapters": rows}, indent=2))
        return 0

    detected_cnt = sum(1 for r in rows if r["detected"])
    supported_cnt = sum(1 for r in rows if r["stability"] == "supported")
    print(
        f"ai-wrapped adapters ({detected_cnt}/{len(rows)} detected locally · "
        f"{supported_cnt} supported, {len(rows) - supported_cnt} experimental)\n"
    )
    print(
        f"{'ADAPTER':<13} {'DISPLAY NAME':<22} {'STABILITY':<13} {'STATUS':<10} DESCRIPTION"
    )
    print("-" * 96)
    for r in rows:
        status = "DETECTED" if r["detected"] else "absent"
        print(
            f"{r['name']:<13} {r['display_name']:<22} {r['stability']:<13} "
            f"{status:<10} {r['description']}"
        )
    return 0


def _validate_iso_date(label: str, value: str | None) -> str | None:
    if value is None or value == "":
        return None
    s = str(value).strip()
    if len(s) != 10:
        raise ValueError(f"Invalid {label} date {value!r} (expected YYYY-MM-DD).")
    try:
        _dt.date.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"Invalid {label} date {value!r} (expected YYYY-MM-DD).") from exc
    return s


def _cmd_scan(args: argparse.Namespace) -> int:
    try:
        since = _validate_iso_date("--since", args.since)
        until = _validate_iso_date("--until", args.until)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    home = Path(args.home).expanduser() if args.home else None
    only = _split_csv_args(args.only) or None
    extras = _parse_extra_paths(args.extra, args.import_upstream)
    if only is not None and extras.get("upstream") and "upstream" not in {o.lower() for o in only}:
        only = list(only) + ["upstream"]
    raw_results = scan_all_adapters(
        since=since,
        until=until,
        only=only,
        home=home,
        extra_paths_by_agent=extras,
        include_prompts=bool(args.include_prompts),
    )
    results = deduplicate_upstream_results(raw_results, since=since, until=until)

    total_bucket = TokenBucket()
    summaries = []
    for res in results:
        for b in res.daily_tokens.values():
            total_bucket.add(b)
        summaries.append(res.summarize())

    payload = {
        "schema_version": "ai-wrapped-scan/1.0",
        "since": args.since,
        "until": args.until,
        "adapters_scanned": len(results),
        "adapters_detected": sum(1 for r in results if r.detected),
        "totals": total_bucket.to_dict(),
        "adapters": summaries,
    }
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


def _write_card_output(
    report: WrappedReport,
    card_path: Path,
    variant: str = "og",
    svg_override: str | None = None,
) -> tuple[bool, str]:
    card_path.parent.mkdir(parents=True, exist_ok=True)
    svg = svg_override if svg_override is not None else render_summary_svg(report, variant=variant)
    if card_path.suffix.lower() == ".png":
        ok = render_summary_png(svg, card_path, variant=variant)
        if not ok:
            fallback_svg = card_path.with_suffix(".svg")
            fallback_svg.write_text(svg, encoding="utf-8")
            return (False, f"PNG rasterizer unavailable; wrote SVG fallback to {fallback_svg}")
        return (True, str(card_path))
    card_path.write_text(svg, encoding="utf-8")
    return (True, str(card_path))


def _render_html_with_theme(report: WrappedReport, theme: str = "editorial") -> str:
    try:
        return render_wrapped_html(report, theme=theme)
    except TypeError:
        return render_wrapped_html(report)


def _build_report_from_args(
    args: argparse.Namespace,
) -> tuple[int, WrappedReport | None, str, bool, list[str], list[str] | None]:
    """Shared report-building pipeline for `build` and `export-pack`."""
    try:
        since = _validate_iso_date("--since", args.since)
        until = _validate_iso_date("--until", args.until)
        if since and until and since > until:
            raise ValueError(f"--since ({since}) must be on or before --until ({until}).")
        anchors = _parse_anchors(args.anchor, default_as_of=until)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2, None, "public", True, [], None

    home = Path(args.home).expanduser() if args.home else None
    only = _split_csv_args(args.only) or None
    extras = _parse_extra_paths(args.extra, args.import_upstream)
    if only is not None and extras.get("upstream") and "upstream" not in {o.lower() for o in only}:
        only = list(only) + ["upstream"]

    raw_adapter_results = scan_all_adapters(
        since=since,
        until=until,
        only=only,
        home=home,
        extra_paths_by_agent=extras,
        include_prompts=bool(args.include_prompts),
    )
    adapter_results = deduplicate_upstream_results(
        raw_adapter_results, since=since, until=until
    )

    merged_daily: dict[str, TokenBucket] = defaultdict(TokenBucket)
    merged_models: dict[str, TokenBucket] = defaultdict(TokenBucket)
    total_tokens = 0
    for res in adapter_results:
        for day, b in res.daily_tokens.items():
            merged_daily[day].add(b)
            total_tokens += b.total_tokens
        for m_name, mb in res.models.items():
            merged_models[m_name].add(mb)

    # Optional git scan
    commits = []
    git_summary: dict[str, Any] | None = None
    repo_roots = _split_csv_args(args.repos)
    if repo_roots:
        commits, git_warnings = collect_git_commits(
            roots=[Path(p).expanduser() for p in repo_roots],
            since=args.since,
            until=args.until,
            author=args.author,
        )
        git_summary = summarize_commits(commits, warnings=git_warnings)

    # Strictly opt-in real cash spend
    spend_records = []
    spend_summary: dict[str, Any] | None = None
    if args.spend:
        try:
            spend_records = load_spend_records(
                args.spend, since=since, until=until
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: Failed to load --spend {args.spend!r}: {exc}", file=sys.stderr)
            return 2, None, "public", True, [], None
        spend_summary = compute_spend_summary(
            spend_records=spend_records,
            models=dict(merged_models),
            total_tokens=total_tokens,
            total_commits=int((git_summary or {}).get("total_commits", 0) or 0),
            daily_tokens=dict(merged_daily),
            net_loc=int((git_summary or {}).get("net_loc", 0) or 0),
        )

    # Optional work categories
    categories_data: dict[str, Any] | None = None
    if args.categories or commits or spend_records:
        try:
            categories_data = classify_work(
                commits=commits,
                daily_tokens=dict(merged_daily),
                spend_records=spend_records,
                rules_path=args.categories,
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: Failed to load --categories {args.categories!r}: {exc}", file=sys.stderr)
            return 2, None, "public", True, [], None

    # Strictly opt-in health overlay
    health_data: dict[str, Any] | None = None
    if args.health:
        try:
            h_records, h_meta = load_health_with_meta(
                args.health, since=since, until=until
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: Failed to load --health {args.health!r}: {exc}", file=sys.stderr)
            return 2, None, "public", True, [], None
        health_data = compute_health_overlay(
            health_records=h_records,
            daily_commits=(git_summary or {}).get("daily"),
            daily_tokens=dict(merged_daily),
            source_meta=h_meta,
        )

    # Strictly opt-in idea funnel JSON
    idea_funnel: dict[str, Any] | None = None
    if args.idea_funnel:
        try:
            raw_funnel = json.loads(
                Path(args.idea_funnel).expanduser().read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError) as exc:
            print(f"ERROR: Failed to load --idea-funnel {args.idea_funnel!r}: {exc}", file=sys.stderr)
            return 2, None, "public", True, [], None
        if not isinstance(raw_funnel, dict):
            print(f"ERROR: --idea-funnel {args.idea_funnel!r} must contain a JSON object.", file=sys.stderr)
            return 2, None, "public", True, [], None
        idea_funnel = raw_funnel

    # Privacy is ON by default; --private and --show-repos opt out
    if args.private:
        privacy_mode = "private"
    else:
        privacy_mode = "public"

    if args.show_repos:
        anon_repos = False
    elif args.anon_repos:
        anon_repos = True
    else:
        anon_repos = privacy_mode == "public"

    forbidden = list(args.forbid or [])

    raw_repo_names: list[str] = []
    if anon_repos:
        pre_report = WrappedReport(
            git=git_summary or {},
            categories=categories_data or {},
            idea_funnel=idea_funnel or {},
        )
        raw_repo_names = _collect_repo_names(pre_report)

    report = build_wrapped_report(
        adapter_results=adapter_results,
        git_summary=git_summary,
        spend_summary=spend_summary,
        categories=categories_data,
        health_overlay=health_data,
        idea_funnel=idea_funnel,
        since=args.since,
        until=args.until,
        privacy_mode=privacy_mode,
        anon_repos=anon_repos,
        title=args.title,
        subtitle=args.subtitle,
        extra_forbidden=forbidden or None,
        anchors=anchors or None,
    )

    repo_patterns = [
        rf"(?<![A-Za-z0-9_]){re.escape(r)}(?![A-Za-z0-9_])"
        for r in raw_repo_names
        if len(r) >= 4 or "-" in r or "_" in r
    ] or None
    return 0, report, privacy_mode, anon_repos, forbidden, repo_patterns


def _cmd_build(args: argparse.Namespace) -> int:
    rc, report, privacy_mode, anon_repos, forbidden, repo_patterns = _build_report_from_args(args)
    if rc != 0 or report is None:
        return rc

    html = _render_html_with_theme(report, theme=args.theme)
    json_text = (
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if args.json_out
        else None
    )
    svg_preview = (
        render_summary_svg(report, variant=args.card_variant) if args.card else None
    )

    if privacy_mode == "public":
        if report.privacy_audit.get("passed") is not True:
            print(
                f"ERROR: Public report failed privacy audit ({report.privacy_audit.get('finding_count', 'unknown')} finding(s)). Refusing to write.",
                file=sys.stderr,
            )
            return 1
        html_audit = audit_text_for_leaks(
            html, extra_forbidden=forbidden or None, forbidden_patterns=repo_patterns
        )
        if not html_audit["passed"]:
            print(
                f"ERROR: Public HTML failed privacy audit ({html_audit['finding_count']} finding(s)). Refusing to write.",
                file=sys.stderr,
            )
            return 1
        if json_text is not None:
            json_audit = audit_text_for_leaks(
                json_text, extra_forbidden=forbidden or None, forbidden_patterns=repo_patterns
            )
            if not json_audit["passed"]:
                print(
                    f"ERROR: Public JSON failed privacy audit ({json_audit['finding_count']} finding(s)). Refusing to write.",
                    file=sys.stderr,
                )
                return 1
        if svg_preview is not None:
            card_audit = audit_text_for_leaks(
                svg_preview, extra_forbidden=forbidden or None, forbidden_patterns=repo_patterns
            )
            if not card_audit["passed"]:
                print(
                    f"ERROR: Public card failed privacy audit ({card_audit['finding_count']} finding(s)). Refusing to write.",
                    file=sys.stderr,
                )
                return 1

    # Fail-closed creator pack export BEFORE writing HTML/JSON/card outputs.
    if args.export_pack:
        try:
            pack_dir = Path(args.export_pack).expanduser()
            export_creator_pack(
                report,
                pack_dir,
                extra_forbidden=forbidden or None,
                forbidden_patterns=repo_patterns if privacy_mode == "public" else None,
            )
        except PrivacyLeakError as exc:
            print(
                f"ERROR: Public creator pack failed privacy audit: {exc}",
                file=sys.stderr,
            )
            return 1

    # Write outputs ONLY after every requested artifact passes fail-closed privacy checks.
    out_html = Path(args.out).expanduser()
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")

    if args.json_out and json_text is not None:
        out_json = Path(args.json_out).expanduser()
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json_text, encoding="utf-8")

    if args.card and svg_preview is not None:
        card_path = Path(args.card).expanduser()
        ok, msg = _write_card_output(
            report, card_path, variant=args.card_variant, svg_override=svg_preview
        )
        if not ok:
            print(f"NOTE: {msg}", file=sys.stderr)

    print(f"Built AI Wrapped deck: {out_html} (mode={privacy_mode}, anon_repos={anon_repos})")
    return 0


def _cmd_export_pack(args: argparse.Namespace) -> int:
    if args.demo:
        report = build_demo_report(seed=args.seed)
        privacy_mode = "public"
        forbidden = list(args.forbid or [])
        repo_patterns = None
    else:
        rc, built, privacy_mode, _anon, forbidden, repo_patterns = _build_report_from_args(args)
        if rc != 0 or built is None:
            return rc
        report = built

    if privacy_mode == "public" and report.privacy_audit.get("passed") is not True:
        print(
            f"ERROR: Public report failed privacy audit ({report.privacy_audit.get('finding_count', 'unknown')} finding(s)). Refusing to write.",
            file=sys.stderr,
        )
        return 1

    out_dir = Path(args.out_dir).expanduser()
    try:
        manifest = export_creator_pack(
            report,
            out_dir,
            extra_forbidden=forbidden or None,
            forbidden_patterns=repo_patterns if privacy_mode == "public" else None,
        )
    except PrivacyLeakError as exc:
        print(
            f"ERROR: Creator pack failed privacy audit: {exc}",
            file=sys.stderr,
        )
        return 1

    file_count = len(manifest.get("files", []))
    print(f"Exported AI Wrapped creator pack ({file_count} files): {out_dir}")
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    from ai_wrapped.mcp_server import main as mcp_main

    mcp_argv: list[str] = []
    if getattr(args, "self_test", False):
        mcp_argv.append("--self-test")
    for root in getattr(args, "allow_roots", None) or []:
        mcp_argv.extend(["--allow-root", str(root)])
    return int(mcp_main(mcp_argv))


def _cmd_demo(args: argparse.Namespace) -> int:
    report = build_demo_report(seed=args.seed)
    html = _render_html_with_theme(report, theme=args.theme)
    svg = render_summary_svg(report, variant=args.card_variant)

    for label, text in (("demo HTML", html), ("demo SVG", svg)):
        audit = audit_text_for_leaks(text)
        if not audit["passed"]:
            print(
                f"ERROR: {label} failed privacy audit ({audit['finding_count']} finding(s)).",
                file=sys.stderr,
            )
            return 1

    if args.export_pack:
        try:
            pack_dir = Path(args.export_pack).expanduser()
            export_creator_pack(report, pack_dir)
        except PrivacyLeakError as exc:
            print(
                f"ERROR: Demo creator pack failed privacy audit: {exc}",
                file=sys.stderr,
            )
            return 1

    out_html = Path(args.out).expanduser()
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")

    out_card = Path(args.card).expanduser()
    ok, msg = _write_card_output(report, out_card, variant=args.card_variant)
    if not ok:
        print(f"NOTE: {msg}", file=sys.stderr)

    if args.json_out:
        out_json = Path(args.json_out).expanduser()
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    print(f"Generated scrubbed demo deck: {out_html}")
    print(f"Generated scrubbed demo card: {out_card}")
    if args.export_pack:
        print(f"Generated scrubbed creator pack: {Path(args.export_pack).expanduser()}")
    return 0


def _cmd_audit_privacy(args: argparse.Namespace) -> int:
    forbidden = list(args.forbid or [])
    all_passed = True
    results: list[dict[str, Any]] = []

    for raw_path in args.files:
        path = Path(raw_path).expanduser()
        if not path.exists() or not path.is_file():
            all_passed = False
            results.append(
                {
                    "file": str(path),
                    "passed": False,
                    "error": "file_not_found",
                    "finding_count": 1,
                    "findings": [],
                }
            )
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        audit = audit_text_for_leaks(text, extra_forbidden=forbidden or None)
        if not audit["passed"]:
            all_passed = False
        results.append({"file": str(path), **audit})

    if args.json:
        print(json.dumps({"passed": all_passed, "results": results}, indent=2))
    else:
        for r in results:
            status = "PASS" if r["passed"] else "FAIL"
            print(f"[{status}] {r['file']} ({r['finding_count']} finding(s))")
            for f in r.get("findings", [])[:20]:
                print(
                    f"  - rule={f['rule']} pos={f['position']} preview={f['masked_match']}"
                )
    return 0 if all_passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-wrapped",
        description="100% offline, privacy-by-default AI usage Wrapped: tokens joined to git output and real cash.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # adapters
    p_ad = sub.add_parser("adapters", help="List all registered adapters with stability and local detection status.")
    p_ad.add_argument("--json", action="store_true", help="Emit adapter list as JSON.")
    p_ad.add_argument("--home", help="Override home directory when probing local agent paths.")
    p_ad.set_defaults(func=_cmd_adapters)

    # scan
    p_sc = sub.add_parser("scan", help="Scan local AI agent logs and emit normalized JSON.")
    p_sc.add_argument("--since", help="Start date inclusive (YYYY-MM-DD).")
    p_sc.add_argument("--until", help="End date inclusive (YYYY-MM-DD).")
    p_sc.add_argument("--only", action="append", help="Filter to specific adapter name(s), comma-separated or repeatable.")
    p_sc.add_argument("--extra", action="append", help="Extra path mapping (AGENT=PATH or PATH for generic).")
    p_sc.add_argument("--import-upstream", action="append", help="Import ccusage/tokscale/codeburn JSON export (repeatable).")
    p_sc.add_argument("--home", help="Override home directory.")
    p_sc.add_argument("--include-prompts", action="store_true", help="Opt-in aggregate prompt length/topic metadata.")
    p_sc.add_argument("--out", help="Optional JSON output file path (defaults to stdout).")
    p_sc.set_defaults(func=_cmd_scan)

    # build
    p_bd = sub.add_parser("build", help="Build a self-contained HTML Wrapped deck (privacy ON by default).")
    p_bd.add_argument("--since", help="Start date inclusive (YYYY-MM-DD).")
    p_bd.add_argument("--until", help="End date inclusive (YYYY-MM-DD).")
    p_bd.add_argument("--only", action="append", help="Filter to specific adapter name(s).")
    p_bd.add_argument("--extra", action="append", help="Extra path mapping (AGENT=PATH or PATH for generic).")
    p_bd.add_argument("--import-upstream", action="append", help="Import ccusage/tokscale/codeburn JSON export (repeatable).")
    p_bd.add_argument("--anchor", action="append", help="Add labeled external vendor anchor AGENT=TOKENS[:LABEL] (repeatable; never mixed into local daily totals).")
    p_bd.add_argument("--repos", action="append", help="Git root directory to scan (repeatable or comma-separated).")
    p_bd.add_argument("--author", help="Optional git author filter.")
    p_bd.add_argument("--spend", help="Opt-in real cash spend CSV or JSON file.")
    p_bd.add_argument("--categories", help="Optional custom work category rules JSON or TOML file.")
    p_bd.add_argument("--health", help="Opt-in local biometrics CSV, JSON, or SQLite file.")
    p_bd.add_argument("--idea-funnel", help="Opt-in idea-to-ship funnel JSON file.")
    mode_group = p_bd.add_mutually_exclusive_group()
    mode_group.add_argument("--public", action="store_true", help="Explicit public mode (already ON by default).")
    mode_group.add_argument("--private", action="store_true", help="Opt OUT of public redaction for local private viewing.")
    repo_group = p_bd.add_mutually_exclusive_group()
    repo_group.add_argument("--anon-repos", action="store_true", help="Explicitly alias repository names to Project-01..NN (default ON in public mode).")
    repo_group.add_argument("--show-repos", action="store_true", help="Opt OUT of repository name aliasing.")
    p_bd.add_argument("--forbid", action="append", help="Extra sensitive string to redact/block in public mode.")
    p_bd.add_argument("--title", default="Year in AI", help="Deck title.")
    p_bd.add_argument("--subtitle", default="100% Local · Tokens + Git Output + Real Cash · Every Number Sourced", help="Deck subtitle.")
    p_bd.add_argument("--include-prompts", action="store_true", help="Opt-in aggregate prompt length/topic metadata.")
    p_bd.add_argument("--home", help="Override home directory.")
    p_bd.add_argument("--theme", choices=("editorial", "midnight"), default="editorial", help="Deck visual theme (editorial or midnight).")
    p_bd.add_argument("--out", default="ai-wrapped.html", help="Output HTML deck path.")
    p_bd.add_argument("--card", help="Optional output SVG or PNG summary card path.")
    p_bd.add_argument("--card-variant", choices=("og", "story", "story-tall"), default="og", help="Card aspect ratio (og=1200x630, story=1080x1350, story-tall=1080x1920).")
    p_bd.add_argument("--json-out", help="Optional serialized WrappedReport JSON output path.")
    p_bd.add_argument("--export-pack", help="Optional output directory for the Canva/Figma Creator Pack.")
    p_bd.set_defaults(func=_cmd_build)

    # export-pack
    p_ep = sub.add_parser("export-pack", help="Export Canva Bulk Create CSV, editable 1080x1920 story SVGs, digest, and storyboard (privacy ON by default).")
    p_ep.add_argument("--out-dir", default="ai-wrapped-pack", help="Output directory for the creator pack.")
    p_ep.add_argument("--demo", action="store_true", help="Generate creator pack from the scrubbed synthetic demo report.")
    p_ep.add_argument("--seed", type=int, default=2026, help="Deterministic RNG seed when --demo is set.")
    p_ep.add_argument("--since", help="Start date inclusive (YYYY-MM-DD).")
    p_ep.add_argument("--until", help="End date inclusive (YYYY-MM-DD).")
    p_ep.add_argument("--only", action="append", help="Filter to specific adapter name(s).")
    p_ep.add_argument("--extra", action="append", help="Extra path mapping (AGENT=PATH or PATH for generic).")
    p_ep.add_argument("--import-upstream", action="append", help="Import ccusage/tokscale/codeburn JSON export (repeatable).")
    p_ep.add_argument("--anchor", action="append", help="Add labeled external vendor anchor AGENT=TOKENS[:LABEL] (repeatable).")
    p_ep.add_argument("--repos", action="append", help="Git root directory to scan (repeatable or comma-separated).")
    p_ep.add_argument("--author", help="Optional git author filter.")
    p_ep.add_argument("--spend", help="Opt-in real cash spend CSV or JSON file.")
    p_ep.add_argument("--categories", help="Optional custom work category rules JSON or TOML file.")
    p_ep.add_argument("--health", help="Opt-in local biometrics CSV, JSON, or SQLite file.")
    p_ep.add_argument("--idea-funnel", help="Opt-in idea-to-ship funnel JSON file.")
    ep_mode = p_ep.add_mutually_exclusive_group()
    ep_mode.add_argument("--public", action="store_true", help="Explicit public mode (already ON by default).")
    ep_mode.add_argument("--private", action="store_true", help="Opt OUT of public redaction for local private viewing.")
    ep_repo = p_ep.add_mutually_exclusive_group()
    ep_repo.add_argument("--anon-repos", action="store_true", help="Explicitly alias repository names to Project-01..NN (default ON in public mode).")
    ep_repo.add_argument("--show-repos", action="store_true", help="Opt OUT of repository name aliasing.")
    p_ep.add_argument("--forbid", action="append", help="Extra sensitive string to redact/block in public mode.")
    p_ep.add_argument("--title", default="Year in AI", help="Deck title.")
    p_ep.add_argument("--subtitle", default="100% Local · Tokens + Git Output + Real Cash · Every Number Sourced", help="Deck subtitle.")
    p_ep.add_argument("--include-prompts", action="store_true", help="Opt-in aggregate prompt length/topic metadata.")
    p_ep.add_argument("--home", help="Override home directory.")
    p_ep.set_defaults(func=_cmd_export_pack)

    # mcp
    p_mcp = sub.add_parser("mcp", help="Run the zero-dependency stdio JSON-RPC 2.0 MCP server.")
    p_mcp.add_argument("--self-test", action="store_true", help="Run built-in stdio MCP self-test and exit.")
    p_mcp.add_argument(
        "--allow-root",
        action="append",
        dest="allow_roots",
        help=(
            "Explicit allowed root directory for MCP read/write confinement (repeatable). "
            "When set (or when AI_WRAPPED_MCP_ROOTS is set), BOTH read and write access "
            "are strictly restricted to these roots."
        ),
    )
    p_mcp.set_defaults(func=_cmd_mcp)

    # demo
    p_dm = sub.add_parser("demo", help="Generate a scrubbed synthetic demo deck and card offline.")
    p_dm.add_argument("--theme", choices=("editorial", "midnight"), default="editorial", help="Deck visual theme (editorial or midnight).")
    p_dm.add_argument("--out", default="ai-wrapped-demo.html", help="Output demo HTML path.")
    p_dm.add_argument("--card", default="ai-wrapped-demo-card.svg", help="Output demo SVG/PNG card path.")
    p_dm.add_argument("--card-variant", choices=("og", "story", "story-tall"), default="og", help="Card variant.")
    p_dm.add_argument("--json-out", help="Optional demo JSON output path.")
    p_dm.add_argument("--export-pack", help="Optional output directory for the Canva/Figma Creator Pack.")
    p_dm.add_argument("--seed", type=int, default=2026, help="Deterministic RNG seed.")
    p_dm.set_defaults(func=_cmd_demo)

    # audit-privacy
    p_ap = sub.add_parser("audit-privacy", help="Scan output files for PII, paths, and secret leaks (exit 0 PASS / 1 FAIL).")
    p_ap.add_argument("files", nargs="+", help="File path(s) to audit.")
    p_ap.add_argument("--forbid", action="append", help="Extra forbidden string(s) to flag.")
    p_ap.add_argument("--json", action="store_true", help="Emit audit result as JSON.")
    p_ap.set_defaults(func=_cmd_audit_privacy)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
