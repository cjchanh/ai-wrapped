"""Pure-stdlib SVG and optional PNG social summary & story card generator for ai-wrapped.

Studio Figma/Canva-editable SVG architecture:
- Clean semantic <g id="layer-..."> layer groups (`layer-background`, `layer-header`,
  `layer-hero-kpis`, `layer-sparkline`, `layer-sources`, `layer-receipt-footer`).
- Pure editable <text> nodes with zero clipped text and zero external font/CDN URLs.
- Editorial color-blocked palette: Obsidian (#0D0B1A), Acid Lime (#C8FF2E), Signal Coral
  (#FF5B47), Solar Amber (#FF9A1F), Emerald (#2EE59D), Electric Violet (#6E48FF), and
  Warm Archival Paper (#F3EEE3) with a torn-paper Receipt Strip on every card.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _raw_xml_escape

from ai_wrapped.schema import WrappedReport

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_FONT_DISPLAY = "-apple-system,BlinkMacSystemFont,SF Pro Display,Segoe UI,Helvetica Neue,sans-serif"
_FONT_SERIF = "Iowan Old Style,Palatino Linotype,Georgia,serif"
_FONT_MONO = "SF Mono,ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace"


def xml_escape(text: str) -> str:
    """Strip XML 1.0 illegal control chars and escape text/quotes so ET.fromstring always succeeds."""
    cleaned = _XML_ILLEGAL_RE.sub("", str(text))
    return _raw_xml_escape(cleaned, {'"': "&quot;", "'": "&apos;"})


_AGENT_COLORS: dict[str, str] = {
    "claude": "#C8FF2E",
    "codex": "#2EE59D",
    "antigravity": "#22E5FF",
    "gemini-cli": "#69B4FF",
    "opencode": "#69B4FF",
    "cursor": "#B983FF",
    "muse": "#FF7AD9",
    "hermes": "#FF9A1F",
    "pi": "#34D399",
    "devin": "#C084FC",
    "grok": "#FF9A1F",
    "cline": "#2DD4BF",
    "roo-code": "#FF5B47",
    "continue": "#818CF8",
    "aider": "#FBBF24",
    "goose": "#A3E635",
    "zed": "#22D3EE",
    "windsurf": "#67E8F9",
    "copilot": "#93C5FD",
    "kiro": "#C4B5FD",
    "crush": "#FDA4AF",
    "factory": "#FCD34D",
    "upstream": "#FF9A1F",
    "generic": "#94A3B8",
}

_PALETTE = [
    "#C8FF2E",
    "#22E5FF",
    "#B983FF",
    "#2EE59D",
    "#FF9A1F",
    "#FF5B47",
    "#69B4FF",
    "#FF7AD9",
]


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
    n = max(0.0, _num(n))
    if n >= 1e12:
        return f"{n / 1e12:.2f}T"
    if n >= 1e9:
        return f"{n / 1e9:.2f}B"
    if n >= 1e6:
        return f"{n / 1e6:.1f}M"
    if n >= 1e3:
        return f"{n / 1e3:.1f}K"
    return f"{int(round(n))}"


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
    return s[: max(1, max_len - 1)].rstrip() + "…"


def _extract_card_metrics(data: dict[str, Any]) -> dict[str, Any]:
    headline = data.get("headline") or {}
    tokens = data.get("tokens") or {}
    git = data.get("git") or {}
    spend = data.get("spend") or {}
    harness = data.get("harness_dna") or {}
    agents_raw = data.get("agents") or []
    models_raw = data.get("models") or []
    weekly_raw = data.get("weekly") or []
    hourly_raw = data.get("hourly_clock") or []

    privacy_mode = str(data.get("privacy_mode") or "public").strip().lower()
    is_public = privacy_mode == "public"

    input_tok = _first_num(tokens, "input_tokens", default=0.0) or _first_num(headline, "input_tokens", default=0.0)
    output_tokens = _first_num(tokens, "output_tokens", default=0.0) or _first_num(headline, "output_tokens", default=0.0)
    reasoning_tok = _first_num(tokens, "reasoning_tokens", default=0.0) or _first_num(headline, "reasoning_tokens", default=0.0)
    cache_read = _first_num(tokens, "cache_read_tokens", default=0.0) or _first_num(headline, "cache_read_tokens", default=0.0)
    cache_write = _first_num(tokens, "cache_write_tokens", default=0.0) or _first_num(headline, "cache_write_tokens", default=0.0)

    total_tokens = _first_num(
        tokens, "gross_tokens", "total_tokens", "measured_tokens", "reconstructed_tokens", default=0.0
    )
    if total_tokens <= 0:
        total_tokens = _first_num(
            headline, "gross_tokens", "total_tokens", "measured_tokens", default=0.0
        )

    fresh_io = _first_num(tokens, "fresh_io_tokens", default=0.0)
    if fresh_io <= 0:
        fresh_io = _first_num(headline, "fresh_io_tokens", default=0.0)
    if fresh_io <= 0:
        fresh_io = input_tok + output_tokens + reasoning_tok

    cache_share = _first_num(tokens, "cache_share", "cache_share_pct", default=-1.0)
    if cache_share < 0:
        cache_share = _first_num(headline, "cache_share_pct", "cache_share", default=0.0)
    cache_pct = cache_share * 100.0 if 0.0 <= cache_share <= 1.0 else cache_share

    total_commits = int(_first_num(git, "total_commits", "commits", default=0.0))
    if total_commits <= 0:
        total_commits = int(_first_num(headline, "total_commits", "commits", default=0.0))

    lines_added = int(_first_num(git, "lines_added", default=0.0))
    lines_deleted = int(_first_num(git, "lines_deleted", default=0.0))
    net_loc = int(_first_num(git, "net_loc", "net_lines", default=float(lines_added - lines_deleted)))

    total_repos = int(
        _first_num(git, "total_repos", "repos_touched", "repo_count", "repos", default=0.0)
    )
    if total_repos <= 0:
        total_repos = int(_first_num(headline, "total_repos", "repo_count", "repos", default=0.0))
    if total_repos <= 0 and isinstance(git.get("top_repos") or git.get("repos"), list):
        total_repos = len(git.get("top_repos") or git.get("repos"))

    total_days = int(_num(data.get("total_days"), 365)) or 365
    active_days = int(_first_num(headline, "active_days", default=0.0))
    if active_days <= 0 and isinstance(data.get("daily"), list):
        active_days = sum(
            1
            for d in data["daily"]
            if isinstance(d, dict)
            and (
                d.get("active")
                or _num(d.get("total_tokens", d.get("tokens", 0))) > 0
                or _num(d.get("commits", 0)) > 0
            )
        )
    active_pct = _first_num(headline, "active_pct", "active_day_pct", default=-1.0)
    if active_pct < 0:
        active_pct = (active_days / max(1, total_days)) * 100.0

    longest_streak = int(
        _first_num(
            headline,
            "longest_streak",
            "longest_streak_days",
            "active_streak",
            "longest_active_streak",
            "commit_streak",
            default=0.0,
        )
    )
    commit_streak = int(
        _first_num(
            git,
            "longest_commit_streak",
            "commit_streak",
            default=_first_num(headline, "commit_streak", default=0.0),
        )
    )

    agents: list[dict[str, Any]] = []
    for a in agents_raw:
        if not isinstance(a, dict):
            continue
        tok_field = a.get("tokens")
        tok_val = (
            _first_num(tok_field, "total_tokens", default=0.0)
            if isinstance(tok_field, dict)
            else _first_num(a, "total_tokens", "tokens", default=0.0)
        )
        sessions = int(_first_num(a, "session_count", "sessions", default=0.0))
        if a.get("detected") is False and tok_val <= 0 and sessions <= 0:
            continue
        key = str(a.get("agent") or a.get("name") or "agent").lower()
        agents.append(
            {
                "agent": key,
                "display_name": str(a.get("display_name") or a.get("name") or key.title()),
                "tokens": tok_val,
                "sessions": sessions,
                "stability": str(a.get("stability") or "supported"),
                "first_day": str(a.get("first_day") or ""),
                "last_day": str(a.get("last_day") or ""),
                "span_days": int(_first_num(a, "span_days", "active_days", default=0.0)),
                "color": _AGENT_COLORS.get(key, _PALETTE[len(agents) % len(_PALETTE)]),
            }
        )
    agents.sort(key=lambda x: (x["tokens"], x["sessions"]), reverse=True)
    agent_count = int(_first_num(headline, "agents_detected", "active_agents", default=0.0)) or len(agents)

    models: list[dict[str, Any]] = []
    for m in models_raw:
        if not isinstance(m, dict):
            continue
        tok_field = m.get("tokens")
        tok_val = (
            _first_num(tok_field, "total_tokens", default=0.0)
            if isinstance(tok_field, dict)
            else _first_num(m, "total_tokens", "tokens", default=0.0)
        )
        out_val = (
            _first_num(tok_field, "output_tokens", default=0.0)
            if isinstance(tok_field, dict)
            else _first_num(m, "output_tokens", "output", default=0.0)
        )
        name = str(m.get("model") or m.get("name") or "unknown")
        if tok_val > 0 or name != "unknown":
            models.append({"name": name, "tokens": tok_val, "output": out_val})
    models.sort(key=lambda x: x["tokens"], reverse=True)

    top_repos: list[dict[str, Any]] = []
    for r in (git.get("top_repos") or git.get("repos") or []):
        if not isinstance(r, dict):
            continue
        top_repos.append(
            {
                "repo": str(r.get("repo") or r.get("name") or "repo"),
                "commits": int(_first_num(r, "commits", "commit_count", default=0.0)),
            }
        )
    top_repos.sort(key=lambda x: x["commits"], reverse=True)

    languages: list[dict[str, Any]] = []
    for lang in (git.get("languages") or []):
        if not isinstance(lang, dict):
            continue
        languages.append(
            {
                "language": str(lang.get("language") or lang.get("name") or "Code"),
                "lines": int(_first_num(lang, "lines", "net_lines", "count", default=0.0)),
            }
        )
    languages.sort(key=lambda x: x["lines"], reverse=True)

    # Real cash spend ONLY (never emit retail list-price hype in public mode)
    cash_usd = _first_num(
        spend,
        "actual_cash_usd",
        "total_cash_spend_usd",
        "ai_cash_spend_usd",
        "cash_spend_usd",
        "total_cash_usd",
        "ai_cash_usd",
        "total_spend_usd",
        default=0.0,
    )
    usd_per_commit = _first_num(
        spend,
        "usd_per_commit",
        "cost_per_commit",
        default=(cash_usd / total_commits if cash_usd > 0 and total_commits > 0 else 0.0),
    )
    usd_per_1m_fresh = _first_num(
        spend,
        "usd_per_1m_fresh_io",
        "usd_per_million_fresh_io",
        default=(cash_usd / (fresh_io / 1e6) if cash_usd > 0 and fresh_io > 0 else 0.0),
    )

    weekly_vals: list[float] = []
    for w in weekly_raw:
        if not isinstance(w, dict):
            continue
        val = _first_num(w, "total_tokens", "tokens", "t", default=0.0)
        if val <= 0:
            val = _first_num(w, "commits", "c", default=0.0)
        weekly_vals.append(max(0.0, val))

    # Harness DNA & Chronotype
    chron = harness.get("chronotype") if isinstance(harness.get("chronotype"), dict) else {}
    peak_hour = int(_first_num(chron, "peak_hour", default=-1.0))
    if peak_hour < 0 and isinstance(hourly_raw, list) and hourly_raw:
        best_h, best_v = 0, -1.0
        for idx, entry in enumerate(hourly_raw[:24]):
            if isinstance(entry, dict):
                hv = _first_num(entry, "tokens", "total_tokens", "commits", "sessions", default=0.0)
                hr = int(_first_num(entry, "hour", "h", default=float(idx)))
            else:
                hv = _num(entry, 0.0)
                hr = idx
            if hv > best_v:
                best_v = hv
                best_h = hr
        peak_hour = best_h
    if peak_hour < 0:
        peak_hour = 14

    chronotype_label = str(
        chron.get("label")
        or chron.get("chronotype")
        or chron.get("archetype")
        or ("Night Owl" if (peak_hour >= 20 or peak_hour <= 2) else ("Early Bird" if peak_hour <= 11 else "Daytime Sprinter"))
    )

    tool_families_raw = harness.get("tool_families") if isinstance(harness.get("tool_families"), dict) else {}
    tool_families = sorted(
        [(str(k), int(_num(v, 0.0))) for k, v in tool_families_raw.items() if _num(v, 0.0) > 0],
        key=lambda kv: kv[1],
        reverse=True,
    )
    subagents_raw = harness.get("subagents") if isinstance(harness.get("subagents"), dict) else {}
    subagent_ratio = _first_num(subagents_raw, "subagent_ratio", default=0.0)
    subagent_pct = subagent_ratio * 100.0 if 0.0 <= subagent_ratio <= 1.0 else subagent_ratio
    subagent_sessions = int(_first_num(subagents_raw, "subagent_sessions", default=0.0))

    archetype = str(
        headline.get("archetype")
        or headline.get("builder_archetype")
        or chron.get("archetype")
        or harness.get("archetype")
        or ("MULTI-AGENT ARCHITECT" if agent_count >= 3 else "LOCAL-FIRST BUILDER")
    ).upper()

    period_start = str(data.get("period_start") or "")
    period_end = str(data.get("period_end") or "")
    period_label = (
        f"{period_start} → {period_end}"
        if period_start and period_end
        else f"{total_days}-DAY WINDOW"
    )

    total_sessions = int(_first_num(headline, "total_sessions", "sessions", default=0.0))
    if total_sessions <= 0:
        total_sessions = sum(a["sessions"] for a in agents)

    return {
        "title": str(data.get("title") or "Year in AI"),
        "subtitle": str(
            data.get("subtitle")
            or "100% Local · Tokens + Git Output + Real Cash · Every Number Sourced"
        ),
        "period_label": period_label,
        "privacy_mode": privacy_mode.upper(),
        "is_public": is_public,
        "archetype": archetype,
        "input_tokens": input_tok,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tok,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "total_tokens": total_tokens,
        "fresh_io": fresh_io,
        "cache_pct": cache_pct,
        "total_commits": total_commits,
        "lines_added": lines_added,
        "lines_deleted": lines_deleted,
        "net_loc": net_loc,
        "total_repos": total_repos,
        "total_sessions": total_sessions,
        "total_days": total_days,
        "active_days": active_days,
        "active_pct": active_pct,
        "longest_streak": longest_streak,
        "commit_streak": commit_streak,
        "agent_count": agent_count,
        "agents": agents,
        "models": models,
        "top_repos": top_repos,
        "languages": languages,
        "cash_usd": cash_usd,
        "usd_per_commit": usd_per_commit,
        "usd_per_1m_fresh": usd_per_1m_fresh,
        "weekly_vals": weekly_vals,
        "peak_hour": peak_hour,
        "chronotype_label": chronotype_label,
        "tool_families": tool_families,
        "subagent_pct": subagent_pct,
        "subagent_sessions": subagent_sessions,
    }


def _sparkline_paths(
    vals: list[float], x: float, y: float, w: float, h: float
) -> tuple[str, str]:
    if not vals:
        return ("", "")
    if len(vals) == 1:
        vals = [vals[0], vals[0]]
    max_v = max(vals) or 1.0
    n = len(vals)
    pts: list[tuple[float, float]] = []
    for i, v in enumerate(vals):
        px = x + (i / (n - 1)) * w
        py = y + h - max(0.03, (v / max_v)) * (h - 6)
        pts.append((px, py))
    line_d = "M " + " L ".join(f"{px:.1f} {py:.1f}" for px, py in pts)
    area_d = (
        line_d
        + f" L {pts[-1][0]:.1f} {y + h:.1f} L {pts[0][0]:.1f} {y + h:.1f} Z"
    )
    return (line_d, area_d)


def _render_og_svg(m: dict[str, Any]) -> str:
    w, h = 1200, 630
    e = xml_escape

    if m["cash_usd"] > 0:
        kpi4_label = "REAL CASH PAID"
        kpi4_val = _fmt_usd(m["cash_usd"])
        kpi4_sub = (
            f"${m['usd_per_commit']:.2f}/commit · {m['active_days']}d active"
            if m["usd_per_commit"] > 0
            else f"{m['active_days']}d active · {m['longest_streak']}d streak"
        )
    else:
        kpi4_label = "CONSISTENCY"
        kpi4_val = f"{m['active_days']}d"
        kpi4_sub = f"{m['active_pct']:.0f}% active · {m['longest_streak']}d streak"

    if m["total_commits"] > 0:
        kpi3_label = "CODE SHIPPED"
        kpi3_val = _fmt_int(m["total_commits"])
        kpi3_sub = f"commits across {_fmt_int(m['total_repos'])} repos"
    else:
        kpi3_label = "AGENT SESSIONS"
        kpi3_val = _fmt_int(m["total_sessions"])
        kpi3_sub = f"across {m['agent_count']} sources"

    models = m["models"][:4]
    max_mod = max((x["tokens"] for x in models), default=1.0) or 1.0
    model_rows: list[str] = []
    for i, mod in enumerate(models):
        ry = 368 + i * 42
        bar_w = max(8.0, (mod["tokens"] / max_mod) * 458.0)
        col = _PALETTE[i % len(_PALETTE)]
        model_rows.append(
            f'<text x="70" y="{ry}" fill="{col}" font-size="13" font-weight="800" font-family="{_FONT_MONO}">0{i + 1}</text>'
            f'<text x="100" y="{ry}" fill="#F3EEE3" font-size="15" font-weight="700" font-family="{_FONT_DISPLAY}">{e(_trunc(mod["name"], 30))}</text>'
            f'<text x="558" y="{ry}" text-anchor="end" fill="#F3EEE3" font-size="14" font-weight="700" font-family="{_FONT_MONO}">{e(_fmt_tokens(mod["tokens"]))}</text>'
            f'<rect x="100" y="{ry + 9}" width="458" height="6" rx="3" fill="rgba(243,238,227,0.09)"/>'
            f'<rect x="100" y="{ry + 9}" width="{bar_w:.1f}" height="6" rx="3" fill="{col}"/>'
        )
    if not model_rows:
        model_rows.append(
            f'<text x="70" y="395" fill="#C2BCD3" font-size="15" font-family="{_FONT_DISPLAY}">No model breakdown recorded in window</text>'
        )

    agent_chips: list[str] = []
    cx = 638
    for ag in m["agents"][:4]:
        label = _trunc(ag["display_name"], 13)
        chip_w = min(124, max(78, 28 + len(label) * 7.6))
        if cx + chip_w > 1138:
            break
        agent_chips.append(
            f'<rect x="{cx:.1f}" y="352" width="{chip_w:.1f}" height="28" rx="14" fill="rgba(243,238,227,0.08)" stroke="{ag["color"]}" stroke-opacity="0.6" stroke-width="1"/>'
            f'<circle cx="{cx + 13:.1f}" cy="366" r="4" fill="{ag["color"]}"/>'
            f'<text x="{cx + 24:.1f}" y="370.5" fill="#F3EEE3" font-size="12" font-weight="700" font-family="{_FONT_DISPLAY}">{e(label)}</text>'
        )
        cx += chip_w + 8

    line_d, area_d = _sparkline_paths(m["weekly_vals"], 638, 412, 490, 110)
    spark_svg = ""
    if line_d:
        spark_svg = (
            f'<text x="638" y="402" fill="#C2BCD3" font-size="11" font-weight="700" letter-spacing="1.2" font-family="{_FONT_MONO}">WEEKLY VELOCITY ARC</text>'
            f'<path d="{area_d}" fill="url(#sparkGrad)"/>'
            f'<path d="{line_d}" fill="none" stroke="#C8FF2E" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round"/>'
        )

    arch_text = _trunc(m["archetype"], 28)
    arch_w = max(170, len(arch_text) * 8.6 + 34)
    arch_x = w - 48 - arch_w

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{e(m["title"])} Summary Card">
  <defs>
    <radialGradient id="orbLime" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#C8FF2E" stop-opacity="0.20"/>
      <stop offset="100%" stop-color="#C8FF2E" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="orbCyan" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#22E5FF" stop-opacity="0.18"/>
      <stop offset="100%" stop-color="#22E5FF" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="sparkGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#C8FF2E" stop-opacity="0.32"/>
      <stop offset="100%" stop-color="#C8FF2E" stop-opacity="0.02"/>
    </linearGradient>
    <pattern id="zzOg" width="24" height="12" patternUnits="userSpaceOnUse">
      <path d="M0 12 L12 0 L24 12 Z" fill="#F3EEE3"/>
    </pattern>
  </defs>

  <g id="layer-background">
    <rect width="{w}" height="{h}" fill="#0D0B1A"/>
    <circle cx="1050" cy="95" r="260" fill="url(#orbLime)"/>
    <circle cx="160" cy="480" r="240" fill="url(#orbCyan)"/>
  </g>

  <g id="layer-header">
    <circle cx="58" cy="54" r="6" fill="#C8FF2E"/>
    <text x="74" y="59" fill="#C8FF2E" font-size="13" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">AI WRAPPED · {e(m["period_label"])}</text>
    <rect x="{arch_x:.1f}" y="36" width="{arch_w:.1f}" height="32" rx="16" fill="rgba(200,255,46,0.14)" stroke="#C8FF2E" stroke-opacity="0.55"/>
    <text x="{arch_x + arch_w / 2:.1f}" y="56.5" text-anchor="middle" fill="#C8FF2E" font-size="12" font-weight="800" letter-spacing="1.2" font-family="{_FONT_MONO}">{e(arch_text)}</text>
    <text x="48" y="114" fill="#F3EEE3" font-size="42" font-weight="900" letter-spacing="-1.2" font-family="{_FONT_DISPLAY}">{e(_trunc(m["title"], 42))}</text>
    <text x="48" y="140" fill="#C2BCD3" font-size="15" font-weight="500" font-family="{_FONT_DISPLAY}">{e(_trunc(m["subtitle"], 84))}</text>
  </g>

  <g id="layer-hero-kpis">
    <rect x="48" y="160" width="262" height="122" rx="17" fill="rgba(243,238,227,0.06)" stroke="rgba(200,255,46,0.42)"/>
    <text x="68" y="187" fill="#C2BCD3" font-size="11" font-weight="700" letter-spacing="1.3" font-family="{_FONT_MONO}">FRESH I/O TOKENS</text>
    <text x="68" y="236" fill="#C8FF2E" font-size="40" font-weight="900" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["fresh_io"]))}</text>
    <text x="68" y="264" fill="#C2BCD3" font-size="12.5" font-family="{_FONT_DISPLAY}">{e(f'{_fmt_tokens(m["output_tokens"])} output · non-cached')}</text>

    <rect x="328" y="160" width="262" height="122" rx="17" fill="rgba(243,238,227,0.06)" stroke="rgba(34,229,255,0.35)"/>
    <text x="348" y="187" fill="#C2BCD3" font-size="11" font-weight="700" letter-spacing="1.3" font-family="{_FONT_MONO}">GROSS TOTAL TOKENS</text>
    <text x="348" y="236" fill="#22E5FF" font-size="40" font-weight="900" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["total_tokens"]))}</text>
    <text x="348" y="264" fill="#C2BCD3" font-size="12.5" font-family="{_FONT_DISPLAY}">{e(f'{m["cache_pct"]:.1f}% prompt cache reuse')}</text>

    <rect x="608" y="160" width="262" height="122" rx="17" fill="rgba(243,238,227,0.06)" stroke="rgba(243,238,227,0.14)"/>
    <text x="628" y="187" fill="#C2BCD3" font-size="11" font-weight="700" letter-spacing="1.3" font-family="{_FONT_MONO}">{e(kpi3_label)}</text>
    <text x="628" y="236" fill="#2EE59D" font-size="40" font-weight="900" font-family="{_FONT_DISPLAY}">{e(kpi3_val)}</text>
    <text x="628" y="264" fill="#C2BCD3" font-size="12.5" font-family="{_FONT_DISPLAY}">{e(_trunc(kpi3_sub, 32))}</text>

    <rect x="888" y="160" width="264" height="122" rx="17" fill="rgba(243,238,227,0.06)" stroke="rgba(243,238,227,0.14)"/>
    <text x="908" y="187" fill="#C2BCD3" font-size="11" font-weight="700" letter-spacing="1.3" font-family="{_FONT_MONO}">{e(kpi4_label)}</text>
    <text x="908" y="236" fill="#FF9A1F" font-size="40" font-weight="900" font-family="{_FONT_DISPLAY}">{e(kpi4_val)}</text>
    <text x="908" y="264" fill="#C2BCD3" font-size="12.5" font-family="{_FONT_DISPLAY}">{e(_trunc(kpi4_sub, 34))}</text>
  </g>

  <g id="layer-sources">
    <rect x="48" y="300" width="540" height="248" rx="18" fill="rgba(243,238,227,0.05)" stroke="rgba(243,238,227,0.12)"/>
    <text x="70" y="330" fill="#C2BCD3" font-size="11.5" font-weight="800" letter-spacing="1.4" font-family="{_FONT_MONO}">TOP MODELS</text>
    {"".join(model_rows)}
    <rect x="612" y="300" width="540" height="248" rx="18" fill="rgba(243,238,227,0.05)" stroke="rgba(243,238,227,0.12)"/>
    <text x="638" y="330" fill="#C2BCD3" font-size="11.5" font-weight="800" letter-spacing="1.4" font-family="{_FONT_MONO}">DETECTED SOURCES ({m["agent_count"]})</text>
    {"".join(agent_chips)}
  </g>

  <g id="layer-sparkline">
    {spark_svg}
  </g>

  <g id="layer-receipt-footer">
    <rect x="0" y="566" width="{w}" height="12" fill="url(#zzOg)"/>
    <rect x="0" y="578" width="{w}" height="52" fill="#F3EEE3"/>
    <text x="48" y="610" fill="#0D0B1A" font-size="13" font-weight="800" letter-spacing="1" font-family="{_FONT_MONO}">RECEIPT · {m["agent_count"]} SOURCES · FRESH &amp; GROSS SEPARATE · EVERY NUMBER SOURCED</text>
    <text x="1152" y="610" text-anchor="end" fill="#0D0B1A" font-size="12.5" font-weight="700" font-family="{_FONT_MONO}">AI-WRAPPED · MODE: {e(m["privacy_mode"])}</text>
  </g>
</svg>
'''


def _render_story_svg(m: dict[str, Any], height: int = 1350) -> str:
    w, h = 1080, height
    e = xml_escape
    tall = height >= 1800

    if m["cash_usd"] > 0:
        kpi3_label = "REAL CASH PAID"
        kpi3_val = _fmt_usd(m["cash_usd"])
        kpi3_sub = (
            f"${m['usd_per_commit']:.2f}/commit"
            if m["usd_per_commit"] > 0
            else "Opt-in real cash"
        )
    else:
        kpi3_label = "FRESH OUTPUT"
        kpi3_val = _fmt_tokens(m["output_tokens"])
        kpi3_sub = "Newly generated tokens"

    if m["total_commits"] > 0:
        kpi1_label = "CODE SHIPPED"
        kpi1_val = _fmt_int(m["total_commits"])
        kpi1_sub = f"commits · {_fmt_int(m['total_repos'])} repos"
    else:
        kpi1_label = "SESSIONS"
        kpi1_val = _fmt_int(m["total_sessions"])
        kpi1_sub = f"across {m['agent_count']} sources"

    models_y = 920 if tall else 720
    models = m["models"][:5]
    max_mod = max((x["tokens"] for x in models), default=1.0) or 1.0
    model_rows: list[str] = []
    step_y = 62 if tall else 50
    for i, mod in enumerate(models):
        ry = models_y + 52 + i * step_y
        bar_w = max(12.0, (mod["tokens"] / max_mod) * 856.0)
        col = _PALETTE[i % len(_PALETTE)]
        model_rows.append(
            f'<text x="92" y="{ry}" fill="{col}" font-size="16" font-weight="900" font-family="{_FONT_MONO}">0{i + 1}</text>'
            f'<text x="132" y="{ry}" fill="#F3EEE3" font-size="20" font-weight="700" font-family="{_FONT_DISPLAY}">{e(_trunc(mod["name"], 34))}</text>'
            f'<text x="988" y="{ry}" text-anchor="end" fill="#F3EEE3" font-size="18" font-weight="800" font-family="{_FONT_MONO}">{e(_fmt_tokens(mod["tokens"]))}</text>'
            f'<rect x="132" y="{ry + 12}" width="856" height="8" rx="4" fill="rgba(243,238,227,0.09)"/>'
            f'<rect x="132" y="{ry + 12}" width="{bar_w:.1f}" height="8" rx="4" fill="{col}"/>'
        )
    if not model_rows:
        model_rows.append(
            f'<text x="92" y="{models_y + 72}" fill="#C2BCD3" font-size="18" font-family="{_FONT_DISPLAY}">No model breakdown recorded in window</text>'
        )

    spark_y = 1360 if tall else 1024
    spark_h = 280 if tall else 186
    line_d, area_d = _sparkline_paths(m["weekly_vals"], 92, spark_y + 52, 896, spark_h - 74)
    spark_section = ""
    if line_d:
        spark_section = (
            f'<path d="{area_d}" fill="url(#storySpark)"/>'
            f'<path d="{line_d}" fill="none" stroke="#C8FF2E" stroke-width="3.6" stroke-linejoin="round" stroke-linecap="round"/>'
        )

    receipt_y = h - 102
    fresh_bar_w = max(8.0, min(100.0, 100.0 - m["cache_pct"]) / 100.0 * 896.0)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{e(m["title"])} Story Card">
  <defs>
    <radialGradient id="sOrb1" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#C8FF2E" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="#C8FF2E" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="sOrb2" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#22E5FF" stop-opacity="0.20"/>
      <stop offset="100%" stop-color="#22E5FF" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="storySpark" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#C8FF2E" stop-opacity="0.34"/>
      <stop offset="100%" stop-color="#C8FF2E" stop-opacity="0.02"/>
    </linearGradient>
    <pattern id="zzStory" width="24" height="14" patternUnits="userSpaceOnUse">
      <path d="M0 14 L12 0 L24 14 Z" fill="#F3EEE3"/>
    </pattern>
  </defs>

  <g id="layer-background">
    <rect width="{w}" height="{h}" fill="#0D0B1A"/>
    <circle cx="920" cy="140" r="300" fill="url(#sOrb1)"/>
    <circle cx="150" cy="{h - 240}" r="280" fill="url(#sOrb2)"/>
  </g>

  <g id="layer-header">
    <circle cx="76" cy="76" r="7" fill="#C8FF2E"/>
    <text x="96" y="82" fill="#C8FF2E" font-size="16" font-weight="800" letter-spacing="2.2" font-family="{_FONT_MONO}">AI WRAPPED · {e(m["period_label"])}</text>
    <text x="64" y="162" fill="#F3EEE3" font-size="62" font-weight="900" letter-spacing="-2" font-family="{_FONT_DISPLAY}">{e(_trunc(m["title"], 26))}</text>
    <rect x="64" y="184" width="460" height="40" rx="20" fill="rgba(200,255,46,0.14)" stroke="#C8FF2E" stroke-opacity="0.55"/>
    <text x="294" y="210" text-anchor="middle" fill="#C8FF2E" font-size="15" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">{e(_trunc(m["archetype"], 30))}</text>
  </g>

  <g id="layer-hero-kpis">
    <rect x="64" y="248" width="952" height="204" rx="24" fill="rgba(243,238,227,0.06)" stroke="rgba(200,255,46,0.45)"/>
    <text x="92" y="284" fill="#C8FF2E" font-size="14" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">FRESH I/O (INPUT + OUTPUT + REASONING)</text>
    <text x="92" y="370" fill="#C8FF2E" font-size="88" font-weight="900" letter-spacing="-3" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["fresh_io"]))}</text>
    <text x="988" y="336" text-anchor="end" fill="#22E5FF" font-size="30" font-weight="800" font-family="{_FONT_MONO}">{e(f'GROSS {_fmt_tokens(m["total_tokens"])}')}</text>
    <text x="988" y="370" text-anchor="end" fill="#C2BCD3" font-size="18" font-family="{_FONT_DISPLAY}">{e(f'{m["cache_pct"]:.1f}% prompt cache · {_fmt_tokens(m["output_tokens"])} out')}</text>
    <rect x="92" y="406" width="896" height="12" rx="6" fill="rgba(34,229,255,0.28)"/>
    <rect x="92" y="406" width="{fresh_bar_w:.1f}" height="12" rx="6" fill="#C8FF2E"/>

    <rect x="64" y="476" width="464" height="104" rx="20" fill="rgba(243,238,227,0.055)" stroke="rgba(243,238,227,0.12)"/>
    <text x="92" y="506" fill="#C2BCD3" font-size="13" font-weight="700" letter-spacing="1.4" font-family="{_FONT_MONO}">{e(kpi1_label)}</text>
    <text x="92" y="558" fill="#22E5FF" font-size="42" font-weight="900" font-family="{_FONT_DISPLAY}">{e(kpi1_val)}</text>
    <text x="502" y="556" text-anchor="end" fill="#C2BCD3" font-size="15" font-family="{_FONT_DISPLAY}">{e(_trunc(kpi1_sub, 24))}</text>

    <rect x="552" y="476" width="464" height="104" rx="20" fill="rgba(243,238,227,0.055)" stroke="rgba(243,238,227,0.12)"/>
    <text x="580" y="506" fill="#C2BCD3" font-size="13" font-weight="700" letter-spacing="1.4" font-family="{_FONT_MONO}">ACTIVE CADENCE</text>
    <text x="580" y="558" fill="#2EE59D" font-size="42" font-weight="900" font-family="{_FONT_DISPLAY}">{e(f'{m["active_days"]}/{m["total_days"]}')}</text>
    <text x="990" y="556" text-anchor="end" fill="#C2BCD3" font-size="15" font-family="{_FONT_DISPLAY}">{e(f'{m["longest_streak"]}d streak')}</text>

    <rect x="64" y="598" width="464" height="96" rx="20" fill="rgba(243,238,227,0.055)" stroke="rgba(243,238,227,0.12)"/>
    <text x="92" y="626" fill="#C2BCD3" font-size="13" font-weight="700" letter-spacing="1.4" font-family="{_FONT_MONO}">{e(kpi3_label)}</text>
    <text x="92" y="674" fill="#FF9A1F" font-size="38" font-weight="900" font-family="{_FONT_DISPLAY}">{e(kpi3_val)}</text>
    <text x="502" y="672" text-anchor="end" fill="#C2BCD3" font-size="14" font-family="{_FONT_DISPLAY}">{e(_trunc(kpi3_sub, 28))}</text>

    <rect x="552" y="598" width="464" height="96" rx="20" fill="rgba(243,238,227,0.055)" stroke="rgba(243,238,227,0.12)"/>
    <text x="580" y="626" fill="#C2BCD3" font-size="13" font-weight="700" letter-spacing="1.4" font-family="{_FONT_MONO}">DETECTED SOURCES</text>
    <text x="580" y="674" fill="#B983FF" font-size="38" font-weight="900" font-family="{_FONT_DISPLAY}">{e(f'{m["agent_count"]} Tools')}</text>
    <text x="990" y="672" text-anchor="end" fill="#C2BCD3" font-size="14" font-family="{_FONT_DISPLAY}">{e(f'{_fmt_int(m["total_sessions"])} sessions')}</text>
  </g>

  <g id="layer-sources">
    <rect x="64" y="{models_y}" width="952" height="{356 if tall else 286}" rx="24" fill="rgba(243,238,227,0.05)" stroke="rgba(243,238,227,0.12)"/>
    <text x="92" y="{models_y + 30}" fill="#C2BCD3" font-size="13" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">TOP MODELS</text>
    {"".join(model_rows)}
  </g>

  <g id="layer-sparkline">
    <rect x="64" y="{spark_y}" width="952" height="{spark_h}" rx="24" fill="rgba(243,238,227,0.05)" stroke="rgba(243,238,227,0.12)"/>
    <text x="92" y="{spark_y + 32}" fill="#C2BCD3" font-size="13" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">WEEKLY TRAJECTORY</text>
    {spark_section}
  </g>

  <g id="layer-receipt-footer">
    <rect x="0" y="{receipt_y}" width="{w}" height="14" fill="url(#zzStory)"/>
    <rect x="0" y="{receipt_y + 14}" width="{w}" height="{h - receipt_y - 14}" fill="#F3EEE3"/>
    <text x="64" y="{receipt_y + 58}" fill="#0D0B1A" font-size="15" font-weight="800" letter-spacing="1" font-family="{_FONT_MONO}">RECEIPT · EVERY NUMBER CARRIES ITS SOURCE</text>
    <text x="1016" y="{receipt_y + 58}" text-anchor="end" fill="#0D0B1A" font-size="15" font-weight="700" font-family="{_FONT_MONO}">AI-WRAPPED · {e(m["privacy_mode"])}</text>
  </g>
</svg>
'''


def _story_frame(
    *,
    slide_id: str,
    bg: str,
    fg: str,
    muted: str,
    accent: str,
    eyebrow: str,
    headline: str,
    subhead: str,
    hero_kpis_svg: str,
    sources_svg: str,
    sparkline_svg: str,
    receipt_left: str,
    receipt_right: str,
    receipt_paper: str = "#F3EEE3",
    receipt_ink: str = "#0D0B1A",
    orb_color: str = "#C8FF2E",
) -> str:
    """Shared 1080x1920 Figma/Canva-editable story slide frame with semantic layer groups."""
    e = xml_escape
    zz_id = f"zz_{re.sub(r'[^a-zA-Z0-9_]', '_', slide_id)}"
    orb_id = f"orb_{re.sub(r'[^a-zA-Z0-9_]', '_', slide_id)}"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1920" viewBox="0 0 1080 1920" role="img" aria-label="{e(headline)}">
  <defs>
    <radialGradient id="{orb_id}" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="{orb_color}" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="{orb_color}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="{zz_id}" width="24" height="14" patternUnits="userSpaceOnUse">
      <path d="M0 14 L12 0 L24 14 Z" fill="{receipt_paper}"/>
    </pattern>
  </defs>

  <g id="layer-background">
    <rect width="1080" height="1920" fill="{bg}"/>
    <circle cx="920" cy="200" r="340" fill="url(#{orb_id})"/>
  </g>

  <g id="layer-header">
    <circle cx="80" cy="96" r="8" fill="{accent}"/>
    <text x="104" y="103" fill="{muted}" font-size="18" font-weight="800" letter-spacing="2.4" font-family="{_FONT_MONO}">{e(_trunc(eyebrow, 54))}</text>
    <text x="72" y="216" fill="{fg}" font-size="74" font-weight="900" letter-spacing="-2.2" font-family="{_FONT_DISPLAY}">{e(_trunc(headline, 24))}</text>
    <text x="72" y="274" fill="{muted}" font-size="26" font-style="italic" font-family="{_FONT_SERIF}">{e(_trunc(subhead, 62))}</text>
  </g>

  <g id="layer-hero-kpis">
    {hero_kpis_svg}
  </g>

  <g id="layer-sources">
    {sources_svg}
  </g>

  <g id="layer-sparkline">
    {sparkline_svg}
  </g>

  <g id="layer-receipt-footer">
    <rect x="0" y="1792" width="1080" height="14" fill="url(#{zz_id})"/>
    <rect x="0" y="1806" width="1080" height="114" fill="{receipt_paper}"/>
    <text x="72" y="1862" fill="{receipt_ink}" font-size="17" font-weight="800" letter-spacing="1.1" font-family="{_FONT_MONO}">{e(_trunc(receipt_left, 56))}</text>
    <text x="1008" y="1862" text-anchor="end" fill="{receipt_ink}" font-size="16" font-weight="700" font-family="{_FONT_MONO}">{e(_trunc(receipt_right, 26))}</text>
  </g>
</svg>
'''


def render_story_slide_svgs(
    report: WrappedReport | dict[str, Any],
) -> list[tuple[str, str]]:
    """Render a curated pack of 6-8 editable 1080x1920 Figma/Canva story SVGs.

    Returns a list of ``(filename, svg_text)`` tuples:
      - ``01_cover.svg``
      - ``02_tokens_fresh_vs_gross.svg``
      - ``03_cadence_streak.svg``
      - ``04_sources_coverage.svg``
      - ``05_code_shipped.svg`` (when git commits or repos are present)
      - ``06_spend_economics.svg`` (when real cash spend is present; zero list-price hype)
      - ``07_harness_dna.svg``
      - ``08_summary.svg``
    """
    data = _to_dict(report)
    m = _extract_card_metrics(data)
    e = xml_escape
    slides: list[tuple[str, str]] = []
    mode_tag = f"AI-WRAPPED · {m['privacy_mode']}"

    # 01. COVER (Obsidian + Acid Lime)
    cover_kpis = f'''
    <rect x="72" y="340" width="936" height="270" rx="28" fill="rgba(243,238,227,0.06)" stroke="#C8FF2E" stroke-opacity="0.55" stroke-width="2"/>
    <text x="112" y="396" fill="#C8FF2E" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">BUILDER ARCHETYPE</text>
    <text x="112" y="484" fill="#F3EEE3" font-size="56" font-weight="900" letter-spacing="-1.4" font-family="{_FONT_DISPLAY}">{e(_trunc(m["archetype"], 26))}</text>
    <text x="112" y="548" fill="#C2BCD3" font-size="24" font-family="{_FONT_DISPLAY}">{e(m["period_label"])} · {m["total_days"]} days · {m["agent_count"]} sources</text>

    <rect x="72" y="652" width="450" height="240" rx="26" fill="rgba(200,255,46,0.10)" stroke="rgba(200,255,46,0.45)"/>
    <text x="108" y="706" fill="#C8FF2E" font-size="16" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">FRESH I/O TOKENS</text>
    <text x="108" y="804" fill="#C8FF2E" font-size="76" font-weight="900" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["fresh_io"]))}</text>
    <text x="108" y="856" fill="#C2BCD3" font-size="20" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["output_tokens"]))} output · non-cached</text>

    <rect x="558" y="652" width="450" height="240" rx="26" fill="rgba(34,229,255,0.08)" stroke="rgba(34,229,255,0.40)"/>
    <text x="594" y="706" fill="#22E5FF" font-size="16" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">GROSS TOTAL TOKENS</text>
    <text x="594" y="804" fill="#22E5FF" font-size="76" font-weight="900" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["total_tokens"]))}</text>
    <text x="594" y="856" fill="#C2BCD3" font-size="20" font-family="{_FONT_DISPLAY}">{m["cache_pct"]:.1f}% prompt cache reuse</text>

    <rect x="72" y="932" width="450" height="230" rx="26" fill="rgba(243,238,227,0.05)" stroke="rgba(243,238,227,0.14)"/>
    <text x="108" y="986" fill="#C2BCD3" font-size="16" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">{"CODE SHIPPED" if m["total_commits"] > 0 else "SESSIONS"}</text>
    <text x="108" y="1080" fill="#2EE59D" font-size="72" font-weight="900" font-family="{_FONT_DISPLAY}">{e(_fmt_int(m["total_commits"] if m["total_commits"] > 0 else m["total_sessions"]))}</text>
    <text x="108" y="1130" fill="#C2BCD3" font-size="20" font-family="{_FONT_DISPLAY}">{e(f'{_fmt_int(m["total_repos"])} repos touched' if m["total_commits"] > 0 else f'across {m["agent_count"]} sources')}</text>

    <rect x="558" y="932" width="450" height="230" rx="26" fill="rgba(243,238,227,0.05)" stroke="rgba(243,238,227,0.14)"/>
    <text x="594" y="986" fill="#C2BCD3" font-size="16" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">ACTIVE CADENCE</text>
    <text x="594" y="1080" fill="#FF9A1F" font-size="72" font-weight="900" font-family="{_FONT_DISPLAY}">{m["active_days"]}/{m["total_days"]}</text>
    <text x="594" y="1130" fill="#C2BCD3" font-size="20" font-family="{_FONT_DISPLAY}">{m["longest_streak"]}d longest streak</text>
    '''
    cover_sources = f'''
    <rect x="72" y="1210" width="936" height="510" rx="28" fill="rgba(243,238,227,0.04)" stroke="rgba(243,238,227,0.12)"/>
    <text x="112" y="1266" fill="#C2BCD3" font-size="17" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">VERIFIED LOCAL TELEMETRY</text>
    <text x="112" y="1338" fill="#F3EEE3" font-size="34" font-weight="800" font-family="{_FONT_DISPLAY}">100% Offline. Zero Cloud Calls.</text>
    <text x="112" y="1396" fill="#C2BCD3" font-size="24" font-family="{_FONT_DISPLAY}">Fresh I/O and Gross tokens stay strictly separate.</text>
    <text x="112" y="1440" fill="#C2BCD3" font-size="24" font-family="{_FONT_DISPLAY}">Every chapter carries its exact source receipt strip.</text>
    <text x="112" y="1536" fill="#C8FF2E" font-size="24" font-weight="800" font-family="{_FONT_MONO}">TOP MODEL · {e(_trunc(m["models"][0]["name"] if m["models"] else "N/A", 36))}</text>
    <text x="112" y="1592" fill="#22E5FF" font-size="24" font-weight="800" font-family="{_FONT_MONO}">LEAD SOURCE · {e(_trunc(m["agents"][0]["display_name"] if m["agents"] else "Local", 36))}</text>
    <text x="112" y="1648" fill="#2EE59D" font-size="24" font-weight="800" font-family="{_FONT_MONO}">PRIVACY MODE · {e(m["privacy_mode"])}</text>
    '''
    slides.append((
        "01_cover.svg",
        _story_frame(
            slide_id="01_cover",
            bg="#0D0B1A",
            fg="#F3EEE3",
            muted="#C2BCD3",
            accent="#C8FF2E",
            eyebrow=f"01 · COVER · {m['period_label']}",
            headline=m["title"].upper(),
            subhead=m["subtitle"],
            hero_kpis_svg=cover_kpis,
            sources_svg=cover_sources,
            sparkline_svg="",
            receipt_left=f"RECEIPT · {m['agent_count']} SOURCES · FRESH & GROSS SEPARATE",
            receipt_right=mode_tag,
            orb_color="#C8FF2E",
        ),
    ))

    # 02. TOKENS: FRESH VS GROSS (Editorial Acid Lime #C8FF2E + Obsidian Ink #0D0B1A)
    gross = max(1.0, m["total_tokens"])
    buckets = [
        ("INPUT", m["input_tokens"], "#0D0B1A"),
        ("OUTPUT", m["output_tokens"], "#1E1A36"),
        ("REASONING", m["reasoning_tokens"], "#3B2878"),
        ("CACHE WRITE", m["cache_write_tokens"], "#134E4A"),
        ("CACHE READ", m["cache_read_tokens"], "#4A1D6B"),
    ]
    bucket_svg: list[str] = []
    for i, (lbl, val, col) in enumerate(buckets):
        by = 1090 + i * 118
        pct = (val / gross) * 100.0
        bw = max(16.0, min(856.0, (val / gross) * 856.0))
        bucket_svg.append(
            f'<text x="112" y="{by}" fill="#0D0B1A" font-size="20" font-weight="800" letter-spacing="1.4" font-family="{_FONT_MONO}">{lbl}</text>'
            f'<text x="968" y="{by}" text-anchor="end" fill="#0D0B1A" font-size="24" font-weight="900" font-family="{_FONT_MONO}">{e(_fmt_tokens(val))} ({pct:.1f}%)</text>'
            f'<rect x="112" y="{by + 16}" width="856" height="18" rx="9" fill="rgba(13,11,26,0.14)"/>'
            f'<rect x="112" y="{by + 16}" width="{bw:.1f}" height="18" rx="9" fill="{col}"/>'
        )
    tok_kpis = f'''
    <rect x="72" y="340" width="936" height="310" rx="28" fill="#0D0B1A"/>
    <text x="112" y="396" fill="#C8FF2E" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">FRESH I/O (INPUT + OUTPUT + REASONING)</text>
    <text x="112" y="528" fill="#C8FF2E" font-size="116" font-weight="900" letter-spacing="-3" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["fresh_io"]))}</text>
    <text x="112" y="596" fill="#F3EEE3" font-size="24" font-family="{_FONT_DISPLAY}">{(m["fresh_io"] / gross * 100):.1f}% of gross · {e(_fmt_tokens(m["output_tokens"]))} newly generated output</text>

    <rect x="72" y="688" width="936" height="270" rx="28" fill="rgba(13,11,26,0.09)" stroke="#0D0B1A" stroke-width="2.5"/>
    <text x="112" y="744" fill="#0D0B1A" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">GROSS TOTAL (INCL. PROMPT CACHE)</text>
    <text x="112" y="864" fill="#0D0B1A" font-size="104" font-weight="900" letter-spacing="-3" font-family="{_FONT_DISPLAY}">{e(_fmt_tokens(m["total_tokens"]))}</text>
    <text x="112" y="922" fill="#1E1A36" font-size="24" font-weight="600" font-family="{_FONT_DISPLAY}">{m["cache_pct"]:.1f}% prompt cache reuse — never conflated with fresh work</text>
    '''
    tok_sources = f'''
    <rect x="72" y="1002" width="936" height="716" rx="28" fill="rgba(13,11,26,0.07)" stroke="rgba(13,11,26,0.22)" stroke-width="2"/>
    <text x="112" y="1048" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">ALL 5 DISJOINT TOKEN BUCKETS</text>
    {"".join(bucket_svg)}
    '''
    slides.append((
        "02_tokens_fresh_vs_gross.svg",
        _story_frame(
            slide_id="02_tokens_fresh_vs_gross",
            bg="#C8FF2E",
            fg="#0D0B1A",
            muted="#241F3D",
            accent="#0D0B1A",
            eyebrow="02 · COMPUTE SCALE · FRESH VS GROSS",
            headline="TOKEN ANATOMY.",
            subhead="Five disjoint buckets. Prompt cache separated from fresh I/O.",
            hero_kpis_svg=tok_kpis,
            sources_svg=tok_sources,
            sparkline_svg="",
            receipt_left="RECEIPT · 5 DISJOINT BUCKETS · FRESH = IN + OUT + REAS",
            receipt_right=mode_tag,
            receipt_paper="#0D0B1A",
            receipt_ink="#F3EEE3",
            orb_color="#F3EEE3",
        ),
    ))

    # 03. CADENCE & STREAK (Editorial Emerald #2EE59D + Obsidian Ink #0D0B1A)
    cad_line, cad_area = _sparkline_paths(m["weekly_vals"], 112, 1180, 856, 440)
    cad_spark = ""
    if cad_line:
        cad_spark = (
            f'<rect x="72" y="1060" width="936" height="650" rx="28" fill="#0D0B1A"/>'
            f'<text x="112" y="1120" fill="#2EE59D" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">WEEKLY TRAJECTORY ({len(m["weekly_vals"])} WEEKS)</text>'
            f'<path d="{cad_area}" fill="rgba(46,229,157,0.22)"/>'
            f'<path d="{cad_line}" fill="none" stroke="#2EE59D" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/>'
        )
    else:
        cad_spark = (
            f'<rect x="72" y="1060" width="936" height="650" rx="28" fill="#0D0B1A"/>'
            f'<text x="112" y="1120" fill="#2EE59D" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">DAILY CADENCE SUMMARY</text>'
            f'<text x="112" y="1240" fill="#F3EEE3" font-size="40" font-weight="800" font-family="{_FONT_DISPLAY}">{m["active_days"]} active days recorded</text>'
        )
    cad_kpis = f'''
    <rect x="72" y="340" width="936" height="330" rx="28" fill="#0D0B1A"/>
    <text x="112" y="400" fill="#2EE59D" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">LONGEST ACTIVE STREAK</text>
    <text x="112" y="544" fill="#2EE59D" font-size="132" font-weight="900" letter-spacing="-4" font-family="{_FONT_DISPLAY}">{m["longest_streak"]} DAYS</text>
    <text x="112" y="618" fill="#F3EEE3" font-size="24" font-family="{_FONT_DISPLAY}">Active {m["active_days"]} of {m["total_days"]} days ({m["active_pct"]:.1f}% of window)</text>

    <rect x="72" y="716" width="450" height="292" rx="26" fill="rgba(13,11,26,0.09)" stroke="#0D0B1A" stroke-width="2.5"/>
    <text x="112" y="776" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">ACTIVE COVERAGE</text>
    <text x="112" y="886" fill="#0D0B1A" font-size="88" font-weight="900" font-family="{_FONT_DISPLAY}">{m["active_pct"]:.0f}%</text>
    <text x="112" y="952" fill="#11382B" font-size="22" font-weight="600" font-family="{_FONT_DISPLAY}">{m["active_days"]} active calendar days</text>

    <rect x="558" y="716" width="450" height="292" rx="26" fill="rgba(13,11,26,0.09)" stroke="#0D0B1A" stroke-width="2.5"/>
    <text x="598" y="776" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">COMMIT STREAK</text>
    <text x="598" y="886" fill="#0D0B1A" font-size="88" font-weight="900" font-family="{_FONT_DISPLAY}">{m["commit_streak"]}d</text>
    <text x="598" y="952" fill="#11382B" font-size="22" font-weight="600" font-family="{_FONT_DISPLAY}">Consecutive git ship days</text>
    '''
    slides.append((
        "03_cadence_streak.svg",
        _story_frame(
            slide_id="03_cadence_streak",
            bg="#2EE59D",
            fg="#0D0B1A",
            muted="#103628",
            accent="#0D0B1A",
            eyebrow="03 · CONSISTENCY & RHYTHM",
            headline="SHOWING UP.",
            subhead="Daily union of local adapter logs and git commit dates.",
            hero_kpis_svg=cad_kpis,
            sources_svg="",
            sparkline_svg=cad_spark,
            receipt_left=f"RECEIPT · {m['period_label']} · ACTIVE = >=1 TOKEN OR COMMIT",
            receipt_right=mode_tag,
            receipt_paper="#0D0B1A",
            receipt_ink="#F3EEE3",
            orb_color="#C8FF2E",
        ),
    ))

    # 04. SOURCES & COVERAGE (Editorial Electric Violet #6E48FF + Warm Paper #F3EEE3)
    src_rows: list[str] = []
    max_ag = max((a["tokens"] for a in m["agents"]), default=1.0) or 1.0
    for i, ag in enumerate(m["agents"][:6]):
        sy = 710 + i * 110
        bw = max(18.0, (ag["tokens"] / max_ag) * 856.0)
        span_note = f"{ag['first_day']} → {ag['last_day']}" if ag["first_day"] and ag["last_day"] else f"{ag['sessions']} sessions"
        src_rows.append(
            f'<text x="112" y="{sy}" fill="#C8FF2E" font-size="20" font-weight="900" font-family="{_FONT_MONO}">0{i + 1}</text>'
            f'<text x="160" y="{sy}" fill="#F3EEE3" font-size="28" font-weight="800" font-family="{_FONT_DISPLAY}">{e(_trunc(ag["display_name"], 24))}</text>'
            f'<text x="968" y="{sy}" text-anchor="end" fill="#F3EEE3" font-size="24" font-weight="800" font-family="{_FONT_MONO}">{e(_fmt_tokens(ag["tokens"]))}</text>'
            f'<text x="160" y="{sy + 30}" fill="#DDD6FF" font-size="16" font-family="{_FONT_MONO}">{e(_trunc(span_note, 42))} · {e(ag["stability"].upper())}</text>'
            f'<rect x="160" y="{sy + 44}" width="808" height="10" rx="5" fill="rgba(243,238,227,0.18)"/>'
            f'<rect x="160" y="{sy + 44}" width="{min(808.0, bw):.1f}" height="10" rx="5" fill="{ag["color"]}"/>'
        )
    if not src_rows:
        src_rows.append(
            f'<text x="112" y="740" fill="#F3EEE3" font-size="24" font-family="{_FONT_DISPLAY}">No local agent sources detected in window.</text>'
        )

    mod_rows: list[str] = []
    for i, mod in enumerate(m["models"][:3]):
        my = 1480 + i * 74
        mod_rows.append(
            f'<text x="112" y="{my}" fill="#C8FF2E" font-size="20" font-weight="900" font-family="{_FONT_MONO}">#{i + 1}</text>'
            f'<text x="160" y="{my}" fill="#F3EEE3" font-size="24" font-weight="700" font-family="{_FONT_DISPLAY}">{e(_trunc(mod["name"], 32))}</text>'
            f'<text x="968" y="{my}" text-anchor="end" fill="#F3EEE3" font-size="22" font-weight="800" font-family="{_FONT_MONO}">{e(_fmt_tokens(mod["tokens"]))}</text>'
        )
    src_kpis = f'''
    <rect x="72" y="340" width="450" height="236" rx="26" fill="#0D0B1A"/>
    <text x="112" y="396" fill="#C8FF2E" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">ACTIVE SOURCES</text>
    <text x="112" y="498" fill="#F3EEE3" font-size="88" font-weight="900" font-family="{_FONT_DISPLAY}">{m["agent_count"]}</text>
    <text x="112" y="544" fill="#C2BCD3" font-size="20" font-family="{_FONT_DISPLAY}">Detected local &amp; upstream tools</text>

    <rect x="558" y="340" width="450" height="236" rx="26" fill="#0D0B1A"/>
    <text x="598" y="396" fill="#22E5FF" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">SESSIONS LOGGED</text>
    <text x="598" y="498" fill="#F3EEE3" font-size="80" font-weight="900" font-family="{_FONT_DISPLAY}">{e(_fmt_int(m["total_sessions"]))}</text>
    <text x="598" y="544" fill="#C2BCD3" font-size="20" font-family="{_FONT_DISPLAY}">{len(m["models"])} distinct models invoked</text>
    '''
    src_body = f'''
    <rect x="72" y="616" width="936" height="752" rx="28" fill="rgba(13,11,26,0.28)" stroke="rgba(243,238,227,0.28)" stroke-width="2"/>
    <text x="112" y="662" fill="#C8FF2E" font-size="17" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">SOURCE ROSTER &amp; OBSERVED SPANS</text>
    {"".join(src_rows)}

    <rect x="72" y="1406" width="936" height="310" rx="28" fill="#0D0B1A"/>
    <text x="112" y="1442" fill="#C2BCD3" font-size="16" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">TOP MODELS</text>
    {"".join(mod_rows)}
    '''
    slides.append((
        "04_sources_coverage.svg",
        _story_frame(
            slide_id="04_sources_coverage",
            bg="#6E48FF",
            fg="#F3EEE3",
            muted="#E5DEFF",
            accent="#C8FF2E",
            eyebrow="04 · MULTI-AGENT FLEET & COVERAGE",
            headline="YOUR STACK.",
            subhead="Observed disk spans and model mix, never silently merged.",
            hero_kpis_svg=src_kpis,
            sources_svg=src_body,
            sparkline_svg="",
            receipt_left=f"RECEIPT · {m['agent_count']} SOURCES · OBSERVED DISK WINDOWS",
            receipt_right=mode_tag,
            orb_color="#C8FF2E",
        ),
    ))

    # 05. CODE SHIPPED (Editorial Signal Coral #FF5B47 + Obsidian Ink #0D0B1A) — when git data exists
    if m["total_commits"] > 0 or m["total_repos"] > 0:
        repo_rows: list[str] = []
        max_rc = max((r["commits"] for r in m["top_repos"]), default=1) or 1
        for i, rp in enumerate(m["top_repos"][:5]):
            ry = 1096 + i * 116
            bw = max(18.0, (rp["commits"] / max_rc) * 808.0)
            repo_rows.append(
                f'<text x="112" y="{ry}" fill="#0D0B1A" font-size="20" font-weight="900" font-family="{_FONT_MONO}">0{i + 1}</text>'
                f'<text x="160" y="{ry}" fill="#0D0B1A" font-size="28" font-weight="800" font-family="{_FONT_DISPLAY}">{e(_trunc(rp["repo"], 26))}</text>'
                f'<text x="968" y="{ry}" text-anchor="end" fill="#0D0B1A" font-size="24" font-weight="800" font-family="{_FONT_MONO}">{e(_fmt_int(rp["commits"]))} commits</text>'
                f'<rect x="160" y="{ry + 18}" width="808" height="14" rx="7" fill="rgba(13,11,26,0.16)"/>'
                f'<rect x="160" y="{ry + 18}" width="{bw:.1f}" height="14" rx="7" fill="#0D0B1A"/>'
            )
        if not repo_rows:
            repo_rows.append(
                f'<text x="112" y="1120" fill="#0D0B1A" font-size="24" font-family="{_FONT_DISPLAY}">Repository names anonymized in public mode.</text>'
            )
        code_kpis = f'''
        <rect x="72" y="340" width="936" height="316" rx="28" fill="#0D0B1A"/>
        <text x="112" y="398" fill="#FF5B47" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">SHIPPED GIT COMMITS</text>
        <text x="112" y="534" fill="#F3EEE3" font-size="128" font-weight="900" letter-spacing="-4" font-family="{_FONT_DISPLAY}">{e(_fmt_int(m["total_commits"]))}</text>
        <text x="112" y="606" fill="#C2BCD3" font-size="24" font-family="{_FONT_DISPLAY}">Across {_fmt_int(m["total_repos"])} repositories in {e(m["period_label"])}</text>

        <rect x="72" y="698" width="450" height="260" rx="26" fill="rgba(13,11,26,0.10)" stroke="#0D0B1A" stroke-width="2.5"/>
        <text x="112" y="756" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">LINES ADDED</text>
        <text x="112" y="856" fill="#0D0B1A" font-size="68" font-weight="900" font-family="{_FONT_DISPLAY}">+{e(_fmt_int(m["lines_added"]))}</text>
        <text x="112" y="914" fill="#3B110B" font-size="20" font-weight="600" font-family="{_FONT_DISPLAY}">-{e(_fmt_int(m["lines_deleted"]))} lines deleted</text>

        <rect x="558" y="698" width="450" height="260" rx="26" fill="rgba(13,11,26,0.10)" stroke="#0D0B1A" stroke-width="2.5"/>
        <text x="598" y="756" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">NET LOC DELTA</text>
        <text x="598" y="856" fill="#0D0B1A" font-size="68" font-weight="900" font-family="{_FONT_DISPLAY}">{e(("+" if m["net_loc"] >= 0 else "") + _fmt_int(m["net_loc"]))}</text>
        <text x="598" y="914" fill="#3B110B" font-size="20" font-weight="600" font-family="{_FONT_DISPLAY}">Verified via local git log</text>
        '''
        code_sources = f'''
        <rect x="72" y="1002" width="936" height="716" rx="28" fill="rgba(13,11,26,0.08)" stroke="rgba(13,11,26,0.24)" stroke-width="2"/>
        <text x="112" y="1048" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">TOP REPOSITORIES</text>
        {"".join(repo_rows)}
        '''
        slides.append((
            "05_code_shipped.svg",
            _story_frame(
                slide_id="05_code_shipped",
                bg="#FF5B47",
                fg="#0D0B1A",
                muted="#36100A",
                accent="#0D0B1A",
                eyebrow="05 · CODE OUTPUT · GIT LOG",
                headline="SHIPPED CODE.",
                subhead="Real commits and net lines of code verified from local git history.",
                hero_kpis_svg=code_kpis,
                sources_svg=code_sources,
                sparkline_svg="",
                receipt_left=f"RECEIPT · LOCAL GIT LOG · {_fmt_int(m['total_repos'])} REPOS",
                receipt_right=mode_tag,
                receipt_paper="#0D0B1A",
                receipt_ink="#F3EEE3",
                orb_color="#FF9A1F",
            ),
        ))

    # 06. SPEND ECONOMICS (Editorial Solar Amber #FF9A1F + Obsidian Ink #0D0B1A) — ONLY when real cash > 0
    if m["cash_usd"] > 0:
        spend_kpis = f'''
        <rect x="72" y="340" width="936" height="330" rx="28" fill="#0D0B1A"/>
        <text x="112" y="400" fill="#FF9A1F" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">REAL CASH PAID (OPT-IN LEDGER)</text>
        <text x="112" y="544" fill="#FF9A1F" font-size="126" font-weight="900" letter-spacing="-4" font-family="{_FONT_DISPLAY}">{e(_fmt_usd(m["cash_usd"]))}</text>
        <text x="112" y="618" fill="#F3EEE3" font-size="24" font-family="{_FONT_DISPLAY}">Actual cash outflows only — zero retail list-price estimates</text>

        <rect x="72" y="716" width="450" height="292" rx="26" fill="rgba(13,11,26,0.10)" stroke="#0D0B1A" stroke-width="2.5"/>
        <text x="112" y="776" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">COST PER COMMIT</text>
        <text x="112" y="886" fill="#0D0B1A" font-size="78" font-weight="900" font-family="{_FONT_DISPLAY}">{e(f"${m['usd_per_commit']:.2f}" if m["usd_per_commit"] > 0 else "—")}</text>
        <text x="112" y="952" fill="#3B2303" font-size="22" font-weight="600" font-family="{_FONT_DISPLAY}">Real cash / shipped commits</text>

        <rect x="558" y="716" width="450" height="292" rx="26" fill="rgba(13,11,26,0.10)" stroke="#0D0B1A" stroke-width="2.5"/>
        <text x="598" y="776" fill="#0D0B1A" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">PER 1M FRESH I/O</text>
        <text x="598" y="886" fill="#0D0B1A" font-size="78" font-weight="900" font-family="{_FONT_DISPLAY}">{e(f"${m['usd_per_1m_fresh']:.2f}" if m["usd_per_1m_fresh"] > 0 else "—")}</text>
        <text x="598" y="952" fill="#3B2303" font-size="22" font-weight="600" font-family="{_FONT_DISPLAY}">Cash per million fresh tokens</text>
        '''
        spend_sources = f'''
        <rect x="72" y="1060" width="936" height="650" rx="28" fill="#0D0B1A"/>
        <text x="112" y="1124" fill="#FF9A1F" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">HONEST UNIT ECONOMICS</text>
        <text x="112" y="1210" fill="#F3EEE3" font-size="36" font-weight="800" font-family="{_FONT_DISPLAY}">Real Cash Out. Real Code Out.</text>
        <text x="112" y="1276" fill="#C2BCD3" font-size="24" font-family="{_FONT_DISPLAY}">Refunds and credits netted cleanly from your CSV ledger.</text>
        <text x="112" y="1322" fill="#C2BCD3" font-size="24" font-family="{_FONT_DISPLAY}">Vendor line items are stripped in public mode by default.</text>
        <text x="112" y="1430" fill="#C8FF2E" font-size="26" font-weight="800" font-family="{_FONT_MONO}">ACTIVE DAYS · {m["active_days"]} ({e(_fmt_usd(m["cash_usd"] / max(1, m["active_days"])))}/active day)</text>
        <text x="112" y="1494" fill="#22E5FF" font-size="26" font-weight="800" font-family="{_FONT_MONO}">FRESH I/O · {e(_fmt_tokens(m["fresh_io"]))} TOKENS</text>
        '''
        slides.append((
            "06_spend_economics.svg",
            _story_frame(
                slide_id="06_spend_economics",
                bg="#FF9A1F",
                fg="#0D0B1A",
                muted="#3B2303",
                accent="#0D0B1A",
                eyebrow="06 · REAL CASH ECONOMICS",
                headline="UNIT ECONOMICS.",
                subhead="Netted real cash outflows paired against verified output.",
                hero_kpis_svg=spend_kpis,
                sources_svg=spend_sources,
                sparkline_svg="",
                receipt_left="RECEIPT · OPT-IN REAL CASH LEDGER · ZERO LIST-PRICE HYPE",
                receipt_right=mode_tag,
                receipt_paper="#0D0B1A",
                receipt_ink="#F3EEE3",
                orb_color="#F3EEE3",
            ),
        ))

    # 07. HARNESS DNA & CHRONOTYPE (Obsidian #0D0B1A + Electric Violet / Cyan)
    tf_rows: list[str] = []
    max_tf = max((v for _, v in m["tool_families"]), default=1) or 1
    for i, (fam, cnt) in enumerate(m["tool_families"][:5]):
        fy = 1096 + i * 114
        bw = max(18.0, (cnt / max_tf) * 808.0)
        col = _PALETTE[i % len(_PALETTE)]
        tf_rows.append(
            f'<text x="112" y="{fy}" fill="{col}" font-size="20" font-weight="900" font-family="{_FONT_MONO}">0{i + 1}</text>'
            f'<text x="160" y="{fy}" fill="#F3EEE3" font-size="26" font-weight="800" font-family="{_FONT_DISPLAY}">{e(_trunc(fam, 26))}</text>'
            f'<text x="968" y="{fy}" text-anchor="end" fill="#F3EEE3" font-size="24" font-weight="800" font-family="{_FONT_MONO}">{e(_fmt_int(cnt))} calls</text>'
            f'<rect x="160" y="{fy + 18}" width="808" height="12" rx="6" fill="rgba(243,238,227,0.10)"/>'
            f'<rect x="160" y="{fy + 18}" width="{bw:.1f}" height="12" rx="6" fill="{col}"/>'
        )
    if not tf_rows:
        tf_rows.append(
            f'<text x="112" y="1136" fill="#C2BCD3" font-size="24" font-family="{_FONT_DISPLAY}">Tool-family breakdown recorded when harness logs include tool calls.</text>'
        )
    dna_kpis = f'''
    <rect x="72" y="340" width="450" height="292" rx="26" fill="rgba(34,229,255,0.08)" stroke="rgba(34,229,255,0.45)"/>
    <text x="112" y="400" fill="#22E5FF" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">PEAK LOCAL HOUR</text>
    <text x="112" y="510" fill="#F3EEE3" font-size="92" font-weight="900" font-family="{_FONT_DISPLAY}">{m["peak_hour"]:02d}:00</text>
    <text x="112" y="574" fill="#C2BCD3" font-size="22" font-family="{_FONT_DISPLAY}">{e(_trunc(m["chronotype_label"], 26))}</text>

    <rect x="558" y="340" width="450" height="292" rx="26" fill="rgba(185,131,255,0.10)" stroke="rgba(185,131,255,0.45)"/>
    <text x="598" y="400" fill="#B983FF" font-size="17" font-weight="800" letter-spacing="1.6" font-family="{_FONT_MONO}">SUBAGENT SHARE</text>
    <text x="598" y="510" fill="#F3EEE3" font-size="92" font-weight="900" font-family="{_FONT_DISPLAY}">{m["subagent_pct"]:.1f}%</text>
    <text x="598" y="574" fill="#C2BCD3" font-size="22" font-family="{_FONT_DISPLAY}">{e(_fmt_int(m["subagent_sessions"]))} delegated sessions</text>

    <rect x="72" y="676" width="936" height="270" rx="28" fill="rgba(243,238,227,0.05)" stroke="rgba(200,255,46,0.35)"/>
    <text x="112" y="732" fill="#C8FF2E" font-size="18" font-weight="800" letter-spacing="2" font-family="{_FONT_MONO}">WORKFLOW SIGNATURE</text>
    <text x="112" y="822" fill="#F3EEE3" font-size="48" font-weight="900" font-family="{_FONT_DISPLAY}">{e(_trunc(m["archetype"], 28))}</text>
    <text x="112" y="886" fill="#C2BCD3" font-size="22" font-family="{_FONT_DISPLAY}">{e(_fmt_int(m["total_sessions"]))} sessions across {m["agent_count"]} tools · {m["cache_pct"]:.1f}% cache reuse</text>
    '''
    dna_sources = f'''
    <rect x="72" y="998" width="936" height="718" rx="28" fill="rgba(243,238,227,0.04)" stroke="rgba(243,238,227,0.14)"/>
    <text x="112" y="1046" fill="#B983FF" font-size="17" font-weight="800" letter-spacing="1.8" font-family="{_FONT_MONO}">TOP TOOL FAMILIES</text>
    {"".join(tf_rows)}
    '''
    slides.append((
        "07_harness_dna.svg",
        _story_frame(
            slide_id="07_harness_dna",
            bg="#0D0B1A",
            fg="#F3EEE3",
            muted="#C2BCD3",
            accent="#B983FF",
            eyebrow="07 · HARNESS DNA & CHRONOTYPE",
            headline="HOW YOU BUILD.",
            subhead="Tool-call distribution, delegation ratio, and local clock rhythm.",
            hero_kpis_svg=dna_kpis,
            sources_svg=dna_sources,
            sparkline_svg="",
            receipt_left="RECEIPT · HARNESS TOOL LOGS + LOCAL TIMESTAMPS",
            receipt_right=mode_tag,
            orb_color="#6E48FF",
        ),
    ))

    # 08. SUMMARY POSTER (1080x1920)
    slides.append(("08_summary.svg", _render_story_svg(m, height=1920)))
    return slides


def render_summary_svg(
    report: WrappedReport | dict[str, Any], variant: str = "og"
) -> str:
    """Render a crisp pure-SVG summary card ('og' 1200x630, 'story' 1080x1350, or 'story-tall' 1080x1920)."""
    norm = variant.strip().lower()
    if norm not in {"og", "story", "story-tall"}:
        raise ValueError(
            f"Unsupported card variant {variant!r}; expected 'og', 'story', or 'story-tall'"
        )
    data = _to_dict(report)
    metrics = _extract_card_metrics(data)
    if norm == "story":
        return _render_story_svg(metrics, height=1350)
    if norm == "story-tall":
        return _render_story_svg(metrics, height=1920)
    return _render_og_svg(metrics)


def _is_valid_png(path: Path) -> bool:
    try:
        if not path.exists() or path.stat().st_size < 100:
            return False
        with path.open("rb") as fh:
            return fh.read(8) == _PNG_MAGIC
    except OSError:
        return False


def render_summary_png(
    svg_or_report: str | WrappedReport | dict[str, Any],
    out_path: str | Path,
    variant: str = "og",
) -> bool:
    """Best-effort local SVG-to-PNG conversion using optional local tools."""
    if isinstance(svg_or_report, str) and (
        "<svg" in svg_or_report[:200] or svg_or_report.lstrip().startswith("<?xml")
    ):
        svg_text = svg_or_report
    else:
        svg_text = render_summary_svg(svg_or_report, variant=variant)  # type: ignore[arg-type]

    target = Path(out_path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False

    try:
        import cairosvg  # type: ignore[import-not-found]

        cairosvg.svg2png(bytestring=svg_text.encode("utf-8"), write_to=str(target))
        if _is_valid_png(target):
            return True
    except Exception:
        pass

    with tempfile.TemporaryDirectory(prefix="ai_wrapped_card_") as tmpdir:
        tmp = Path(tmpdir).resolve()
        svg_file = tmp / "card.svg"
        svg_file.write_text(svg_text, encoding="utf-8")
        tmp_png = tmp / "card.png"

        rsvg = shutil.which("rsvg-convert")
        if rsvg:
            try:
                subprocess.run(
                    [rsvg, "-o", str(tmp_png), "--", str(svg_file)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
                if _is_valid_png(tmp_png):
                    shutil.copyfile(tmp_png, target)
                    return True
            except Exception:
                pass

        resvg = shutil.which("resvg")
        if resvg:
            try:
                subprocess.run(
                    [resvg, "--", str(svg_file), str(tmp_png)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
                if _is_valid_png(tmp_png):
                    shutil.copyfile(tmp_png, target)
                    return True
            except Exception:
                pass

        inkscape = shutil.which("inkscape")
        if inkscape:
            try:
                subprocess.run(
                    [
                        inkscape,
                        str(svg_file),
                        "--export-type=png",
                        f"--export-filename={tmp_png}",
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
                if _is_valid_png(tmp_png):
                    shutil.copyfile(tmp_png, target)
                    return True
            except Exception:
                pass

        qlmanage = shutil.which("qlmanage")
        if qlmanage:
            try:
                max_dim = "1920" if variant == "story-tall" else ("1350" if variant == "story" else "1200")
                subprocess.run(
                    [qlmanage, "-t", "-s", max_dim, "-o", str(tmp), str(svg_file)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
                ql_out = tmp / "card.svg.png"
                if _is_valid_png(ql_out):
                    shutil.copyfile(ql_out, target)
                    return True
            except Exception:
                pass

        sips = shutil.which("sips")
        if sips:
            try:
                subprocess.run(
                    [sips, "-s", "format", "png", str(svg_file), "--out", str(tmp_png)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
                if _is_valid_png(tmp_png):
                    shutil.copyfile(tmp_png, target)
                    return True
            except Exception:
                pass

    return False
