"""Top-level report aggregator for ai-wrapped.

Combines local adapter scan results, optional upstream imports, git analytics,
harness DNA, opt-in spend & category summaries, opt-in health overlay, and
labeled external anchors into a canonical ``WrappedReport``.

Defaults to privacy ON (``privacy_mode="public"``, ``anon_repos=True``), keeps
all 5 token buckets strictly separate with both ``fresh_io_tokens`` and
``gross_tokens`` surfaced, records exact per-source coverage windows, and keeps
external vendor/UI anchors cleanly separated from local daily telemetry.
"""

from __future__ import annotations

import datetime as _dt
from collections import defaultdict
from typing import Any, Sequence

from ai_wrapped.harness_dna import compute_harness_dna
from ai_wrapped.privacy import apply_privacy_gate
from ai_wrapped.schema import AdapterResult, TokenBucket, WrappedReport
from ai_wrapped.spend_categories import estimate_model_list_price


def _iso_week_key(day: _dt.date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _format_compact(n: float | int) -> str:
    val = float(n)
    if val >= 1_000_000_000_000:
        return f"{val / 1_000_000_000_000:.2f}T"
    if val >= 1_000_000_000:
        return f"{val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"{val / 1_000_000:.2f}M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}K"
    return f"{int(round(val)):,}"


_AGENT_SLUG_ALIASES: dict[str, str] = {
    "claude-code": "claude",
    "claude_code": "claude",
    "claudecode": "claude",
    "codex-cli": "codex",
    "codex_cli": "codex",
    "open-code": "opencode",
    "open_code": "opencode",
    "gemini": "gemini-cli",
    "gemini_cli": "gemini-cli",
    "roo": "roo-code",
    "roo_code": "roo-code",
    "roocode": "roo-code",
    "pi-agent": "pi",
    "pi_agent": "pi",
}


def _normalize_agent_slug(name: str) -> str:
    low = (name or "").strip().lower()
    return _AGENT_SLUG_ALIASES.get(low, low)


def _extract_adapter_rollups(
    res: AdapterResult,
    skip_agent_days: set[tuple[str, str]] | None = None,
) -> tuple[dict[str, TokenBucket], dict[int, int], dict[str, TokenBucket], int]:
    """Return ``(daily_tokens, hourly_tokens, models, deduped_days)`` with event fallback.

    When ``skip_agent_days`` is supplied (for ``source_type == "upstream"``),
    any day already covered by a native local adapter for the same agent is
    excluded to prevent double-counting.
    """
    deduped_days_set: set[tuple[str, str]] = set()
    daily: dict[str, TokenBucket] = {}
    hourly: dict[int, int] = {}
    models: dict[str, TokenBucket] = {}

    if skip_agent_days and res.events:
        # Event-level deduplication by (normalized agent, day) against native local adapters.
        ev_all_days: set[str] = set()
        for ev in res.events:
            if ev.day:
                ev_all_days.add(ev.day)
            ev_agent = _normalize_agent_slug(ev.agent or res.agent or "")
            if ev.day and (ev_agent, ev.day) in skip_agent_days:
                deduped_days_set.add((ev_agent, ev.day))
                continue
            if ev.day:
                tb = daily.setdefault(ev.day, TokenBucket())
                tb.add_counts(
                    input_tokens=ev.input_tokens,
                    output_tokens=ev.output_tokens,
                    cache_read_tokens=ev.cache_read_tokens,
                    cache_write_tokens=ev.cache_write_tokens,
                    reasoning_tokens=ev.reasoning_tokens,
                )
            if ev.hour is not None and 0 <= ev.hour <= 23:
                hourly[ev.hour] = hourly.get(ev.hour, 0) + ev.total_tokens
            m_key = (ev.model or "unknown").strip() or "unknown"
            mb = models.setdefault(m_key, TokenBucket())
            mb.add_counts(
                input_tokens=ev.input_tokens,
                output_tokens=ev.output_tokens,
                cache_read_tokens=ev.cache_read_tokens,
                cache_write_tokens=ev.cache_write_tokens,
                reasoning_tokens=ev.reasoning_tokens,
            )
        # Preserve any summary-only daily rollups not covered by res.events.
        if res.daily_tokens:
            agent_key = _normalize_agent_slug(res.agent or "")
            has_summary_only = False
            for d, b in res.daily_tokens.items():
                if not d or d in ev_all_days:
                    continue
                if (agent_key, d) in skip_agent_days:
                    deduped_days_set.add((agent_key, d))
                    continue
                tb = TokenBucket()
                tb.add(b)
                daily[d] = tb
                has_summary_only = True
            if has_summary_only:
                if res.hourly_tokens:
                    for h, tok in res.hourly_tokens.items():
                        hi = int(h)
                        if 0 <= hi <= 23 and tok > 0 and hi not in hourly:
                            hourly[hi] = int(tok)
                if res.models:
                    for m, b in res.models.items():
                        if m not in models and b.total_tokens > 0:
                            mb = TokenBucket()
                            mb.add(b)
                            models[m] = mb
        return daily, hourly, models, len(deduped_days_set)

    if res.daily_tokens:
        agent_key = _normalize_agent_slug(res.agent or "")
        for d, b in res.daily_tokens.items():
            if not d:
                continue
            if skip_agent_days and (agent_key, d) in skip_agent_days:
                deduped_days_set.add((agent_key, d))
                continue
            tb = TokenBucket()
            tb.add(b)
            daily[d] = tb
    elif res.events:
        for ev in res.events:
            if not ev.day:
                continue
            tb = daily.setdefault(ev.day, TokenBucket())
            tb.add_counts(
                input_tokens=ev.input_tokens,
                output_tokens=ev.output_tokens,
                cache_read_tokens=ev.cache_read_tokens,
                cache_write_tokens=ev.cache_write_tokens,
                reasoning_tokens=ev.reasoning_tokens,
            )

    if res.hourly_tokens:
        for h, tok in res.hourly_tokens.items():
            hi = int(h)
            if 0 <= hi <= 23 and tok > 0:
                hourly[hi] = hourly.get(hi, 0) + int(tok)
    elif res.events:
        for ev in res.events:
            if ev.hour is not None and 0 <= ev.hour <= 23:
                hourly[ev.hour] = hourly.get(ev.hour, 0) + ev.total_tokens

    if res.models:
        for m, b in res.models.items():
            mb = TokenBucket()
            mb.add(b)
            models[m] = mb
    elif res.events:
        for ev in res.events:
            m_key = (ev.model or "unknown").strip() or "unknown"
            mb = models.setdefault(m_key, TokenBucket())
            mb.add_counts(
                input_tokens=ev.input_tokens,
                output_tokens=ev.output_tokens,
                cache_read_tokens=ev.cache_read_tokens,
                cache_write_tokens=ev.cache_write_tokens,
                reasoning_tokens=ev.reasoning_tokens,
            )

    return daily, hourly, models, len(deduped_days_set)


def _resolve_date_window(
    since: str | None,
    until: str | None,
    observed_days: set[str],
) -> tuple[_dt.date, _dt.date]:
    valid_observed: list[_dt.date] = []
    for d in observed_days:
        try:
            valid_observed.append(_dt.date.fromisoformat(d[:10]))
        except ValueError:
            continue

    if since and until:
        start = _dt.date.fromisoformat(since[:10])
        end = _dt.date.fromisoformat(until[:10])
        if end < start:
            start, end = end, start
        return start, end

    if until and not since:
        end = _dt.date.fromisoformat(until[:10])
        start = end - _dt.timedelta(days=364)
        return start, end

    if since and not until:
        start = _dt.date.fromisoformat(since[:10])
        today = _dt.date.today()
        max_obs = max(valid_observed) if valid_observed else today
        end = min(max_obs, start + _dt.timedelta(days=364))
        if end < start:
            end = start
        return start, end

    # Neither since nor until provided: infer 365-day window ending at latest observed day (or today)
    if valid_observed:
        min_obs = min(valid_observed)
        max_obs = max(valid_observed)
        span = (max_obs - min_obs).days
        if span > 3660:
            return max_obs - _dt.timedelta(days=3659), max_obs
        if span > 364:
            return min_obs, max_obs
        return max_obs - _dt.timedelta(days=364), max_obs

    today = _dt.date.today()
    return today - _dt.timedelta(days=364), today


def deduplicate_upstream_results(
    adapter_results: Sequence[AdapterResult],
    since: str | None = None,
    until: str | None = None,
) -> list[AdapterResult]:
    """Return a copy of adapter_results with overlapping upstream (agent, day) entries removed.

    Ensures CLI rollups (spend, categories, health, scan), Harness DNA, and
    build_wrapped_report all operate on the exact same deduplicated token view.
    """
    results = list(adapter_results or [])
    local_agent_days: set[tuple[str, str]] = set()
    for res in results:
        if (getattr(res, "source_type", "local") or "local") == "upstream":
            continue
        slug = _normalize_agent_slug(res.agent or "")
        for d, tb in (res.daily_tokens or {}).items():
            if d and tb.total_tokens > 0:
                local_agent_days.add((slug, d))
        for ev in res.events:
            if ev.day and ev.total_tokens > 0:
                local_agent_days.add((_normalize_agent_slug(ev.agent or res.agent or ""), ev.day))

    out: list[AdapterResult] = []
    for res in results:
        is_up = (getattr(res, "source_type", "local") or "local") == "upstream"
        if not is_up and not since and not until:
            out.append(res)
            continue

        skip = local_agent_days if is_up else set()
        d_map, h_map, m_map, deduped_days = _extract_adapter_rollups(res, skip_agent_days=skip)
        if since or until:
            d_map = {
                d: tb for d, tb in d_map.items() if (not since or d >= since) and (not until or d <= until)
            }
        kept_events = []
        dropped_events = []
        for ev in res.events:
            ev_slug = _normalize_agent_slug(ev.agent or res.agent or "")
            if is_up and ev.day and (ev_slug, ev.day) in skip:
                dropped_events.append(ev)
                continue
            if since and ev.day and ev.day < since:
                dropped_events.append(ev)
                continue
            if until and ev.day and ev.day > until:
                dropped_events.append(ev)
                continue
            kept_events.append(ev)

        if kept_events:
            event_days = {ev.day for ev in kept_events if ev.day}
            summary_only_days = set(d_map.keys()) - event_days
            ev_hourly: dict[int, int] = {}
            ev_models: dict[str, TokenBucket] = {}
            for ev in kept_events:
                if ev.hour is not None and 0 <= ev.hour <= 23:
                    ev_hourly[ev.hour] = ev_hourly.get(ev.hour, 0) + ev.total_tokens
                m_key = (ev.model or "unknown").strip() or "unknown"
                mb = ev_models.setdefault(m_key, TokenBucket())
                mb.add_counts(
                    input_tokens=ev.input_tokens,
                    output_tokens=ev.output_tokens,
                    cache_read_tokens=ev.cache_read_tokens,
                    cache_write_tokens=ev.cache_write_tokens,
                    reasoning_tokens=ev.reasoning_tokens,
                )

            if not summary_only_days and ev_hourly:
                h_map = ev_hourly
            else:
                orig_h: dict[int, int] = {
                    int(h): int(tok)
                    for h, tok in h_map.items()
                    if 0 <= int(h) <= 23 and int(tok) > 0
                }
                if not orig_h and res.hourly_tokens:
                    for h, tok in res.hourly_tokens.items():
                        hi = int(h)
                        if 0 <= hi <= 23 and int(tok) > 0:
                            orig_h[hi] = int(tok)
                if orig_h:
                    dropped_h: dict[int, int] = {}
                    for ev in dropped_events:
                        if ev.hour is not None and 0 <= ev.hour <= 23 and ev.total_tokens > 0:
                            dropped_h[ev.hour] = dropped_h.get(ev.hour, 0) + ev.total_tokens
                    if dropped_h:
                        all_ev_h = dict(ev_hourly)
                        for hr, tok in dropped_h.items():
                            all_ev_h[hr] = all_ev_h.get(hr, 0) + tok
                        if all(orig_h.get(hr, 0) >= tot for hr, tot in all_ev_h.items()):
                            for hr, tok in dropped_h.items():
                                rem = orig_h.get(hr, 0) - tok
                                if rem > 0:
                                    orig_h[hr] = rem
                                else:
                                    orig_h.pop(hr, None)
                    for hr, tok in ev_hourly.items():
                        if hr not in orig_h or tok > orig_h[hr]:
                            orig_h[hr] = tok
                    h_map = orig_h
                else:
                    h_map = ev_hourly

            if not summary_only_days:
                m_map = ev_models
            else:
                merged_m: dict[str, TokenBucket] = {}
                for m_key, mb in ev_models.items():
                    tb = TokenBucket()
                    tb.add(mb)
                    merged_m[m_key] = tb
                source_models = m_map or res.models
                if source_models:
                    dropped_model_totals: dict[str, int] = {}
                    for ev in dropped_events:
                        dm_key = (ev.model or "unknown").strip() or "unknown"
                        dropped_model_totals[dm_key] = (
                            dropped_model_totals.get(dm_key, 0) + ev.total_tokens
                        )
                    for m_key, mb in source_models.items():
                        if m_key not in merged_m and mb.total_tokens > 0:
                            if (
                                m_key in dropped_model_totals
                                and mb.total_tokens <= dropped_model_totals[m_key]
                            ):
                                continue
                            tb = TokenBucket()
                            tb.add(mb)
                            merged_m[m_key] = tb
                m_map = merged_m
        elif not d_map:
            h_map = {}
            m_map = {}

        kept_sessions = [
            s
            for s in res.sessions
            if (not since or not s.day or s.day >= since)
            and (not until or not s.day or s.day <= until)
            and not (is_up and s.day and (_normalize_agent_slug(s.agent or res.agent or ""), s.day) in skip)
        ]

        extra = dict(res.extra_metrics)
        if deduped_days > 0:
            extra["deduped_overlap_days"] = deduped_days

        out.append(
            AdapterResult(
                agent=res.agent,
                display_name=res.display_name,
                category=res.category,
                stability=res.stability,
                source_type=res.source_type,
                detected=res.detected,
                source_paths=list(res.source_paths),
                events=kept_events,
                sessions=kept_sessions,
                daily_tokens=d_map,
                hourly_tokens=h_map,
                models=m_map,
                tool_counts=dict(res.tool_counts),
                warnings=list(res.warnings),
                extra_metrics=extra,
            )
        )
    return out


def _compute_streak_stats(daily_rows: Sequence[dict[str, Any]], key_fn: Any) -> dict[str, Any]:
    longest = 0
    longest_start: str | None = None
    longest_end: str | None = None

    cur = 0
    cur_start: str | None = None
    for row in daily_rows:
        if key_fn(row):
            if cur == 0:
                cur_start = row["day"]
            cur += 1
            if cur > longest:
                longest = cur
                longest_start = cur_start
                longest_end = row["day"]
        else:
            cur = 0
            cur_start = None

    # Trailing current streak ending at the final day of the period
    current = 0
    current_start: str | None = None
    current_end: str | None = None
    for row in reversed(daily_rows):
        if key_fn(row):
            if current == 0:
                current_end = row["day"]
            current += 1
            current_start = row["day"]
        else:
            break

    return {
        "longest_days": longest,
        "longest_start": longest_start,
        "longest_end": longest_end,
        "current_days": current,
        "current_start": current_start,
        "current_end": current_end,
    }


def _infer_builder_archetype(
    agents_detected: int,
    subagent_ratio: float,
    chronotype: str,
    total_commits: int,
    cache_share: float,
) -> str:
    if agents_detected >= 4 and subagent_ratio >= 0.15:
        return "Multi-Agent Fleet Commander"
    if agents_detected >= 4:
        return "Polyglot Multi-Agent Builder"
    if subagent_ratio >= 0.25:
        return "Swarm Orchestrator"
    if total_commits >= 500 and chronotype in {"Night Owl", "Midnight Sprinter"}:
        return "Nocturnal Ship Machine"
    if cache_share >= 0.75:
        return "Context-Cache Architect"
    if chronotype == "Early Bird":
        return "Dawn Systems Engineer"
    if total_commits >= 200:
        return "High-Velocity Shipper"
    return "Local-First AI Builder"


def _compute_span_days(first_day: str | None, last_day: str | None) -> int:
    if not first_day or not last_day:
        return 0
    try:
        d0 = _dt.date.fromisoformat(first_day[:10])
        d1 = _dt.date.fromisoformat(last_day[:10])
        return max(1, (d1 - d0).days + 1)
    except ValueError:
        return 0


def _build_retention_note(
    res: AdapterResult,
    first_day: str | None,
    last_day: str | None,
    span_days: int,
    active_days: int,
    total_days: int,
    deduped_overlap_days: int = 0,
) -> str:
    # Surface adapter-supplied retention warnings verbatim if present.
    for warn in res.warnings:
        w_low = str(warn).lower()
        if any(tok in w_low for tok in ("retention", "30 days", "deletes local", "anchor", "ccusage")):
            return str(warn)

    source_type = getattr(res, "source_type", "local") or "local"
    if source_type == "upstream":
        if deduped_overlap_days > 0:
            return (
                f"Upstream export ({active_days}d imported; {deduped_overlap_days} "
                "overlapping local day(s) skipped to prevent double-counting)."
            )
        return f"Upstream export ({active_days} active day(s) across {span_days}d span)."

    if res.agent == "claude" and 0 < span_days <= 35 and total_days > 60:
        return (
            "Claude Code deletes local transcripts older than 30 days by default — "
            "pass --anchor or a ccusage export for full-year totals."
        )

    if span_days == 0:
        return "Detected on disk; no timestamped token events in selected window."

    if total_days > 0 and span_days < int(total_days * 0.5):
        return f"Local logs cover {span_days}d ({first_day} to {last_day}) of {total_days}d window."

    return f"Local logs cover {span_days}d span ({active_days} active days)."


def _normalize_anchors(
    anchors: Sequence[dict[str, Any]] | None,
    default_as_of: str,
) -> list[dict[str, Any]]:
    """Normalize external vendor/UI anchor records cleanly without mixing into local sums."""
    if not anchors:
        return []
    out: list[dict[str, Any]] = []
    for raw in anchors:
        if not isinstance(raw, dict):
            continue
        agent = str(raw.get("agent") or raw.get("source") or "unknown").strip()
        total_tok = max(0, int(raw.get("total_tokens", raw.get("gross_tokens", 0)) or 0))
        if total_tok <= 0 and not raw.get("label"):
            continue
        label = str(raw.get("label") or f"{agent.title()} UI Anchor").strip()
        as_of = str(raw.get("as_of") or default_as_of).strip() or None
        entry: dict[str, Any] = {
            "agent": agent,
            "label": label,
            "total_tokens": total_tok,
            "gross_tokens": total_tok,
            "as_of": as_of,
            "source_type": "anchor",
            "provenance_note": str(
                raw.get("provenance_note")
                or raw.get("retention_note")
                or raw.get("description")
                or "External vendor/UI anchor — kept strictly separate from local daily telemetry."
            ),
        }
        for optional_key in (
            "fresh_io_tokens",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "reasoning_tokens",
            "window_start",
            "window_end",
        ):
            if raw.get(optional_key) is not None:
                entry[optional_key] = raw[optional_key]
        out.append(entry)
    out.sort(key=lambda a: (-a["total_tokens"], a["agent"], a["label"]))
    return out


def build_wrapped_report(
    adapter_results: Sequence[AdapterResult],
    git_summary: dict[str, Any] | None = None,
    spend_summary: dict[str, Any] | None = None,
    categories: dict[str, Any] | None = None,
    health_overlay: dict[str, Any] | None = None,
    idea_funnel: dict[str, Any] | None = None,
    since: str | None = None,
    until: str | None = None,
    privacy_mode: str = "public",
    anon_repos: bool = True,
    title: str = "Year in AI",
    subtitle: str = "100% Local · Tokens + Git Output + Real Cash · Every Number Sourced",
    extra_forbidden: Sequence[str] | None = None,
    anchors: Sequence[dict[str, Any]] | None = None,
) -> WrappedReport:
    """Aggregate all local telemetry layers into a canonical ``WrappedReport``.

    Privacy is ON by default (``privacy_mode="public"``, ``anon_repos=True``).
    Spend, health overlay, and prompts are strictly opt-in and stay empty when
    not supplied. External ``anchors`` are stored in ``report.anchors`` and
    never silently merged into local token totals.
    """
    results = list(adapter_results or [])
    norm_mode = (privacy_mode or "public").strip().lower()
    if norm_mode not in {"public", "private"}:
        raise ValueError(f"Unsupported privacy_mode {privacy_mode!r}; expected 'public' or 'private'.")
    is_public = norm_mode == "public"

    git_data = dict(git_summary) if isinstance(git_summary, dict) else {}
    cat_data = dict(categories) if isinstance(categories, dict) else {}
    funnel_data = dict(idea_funnel) if isinstance(idea_funnel, dict) else {}

    # Health overlay is strictly opt-in
    if isinstance(health_overlay, dict) and health_overlay and health_overlay.get("enabled", True) is not False:
        health_data = dict(health_overlay)
    else:
        health_data = {}

    # 1. Extract local adapter rollups first, then deduplicate upstream imports against local days
    local_agent_days: set[tuple[str, str]] = set()
    adapter_rollups: list[
        tuple[AdapterResult, dict[str, TokenBucket], dict[int, int], dict[str, TokenBucket], int]
    ] = []
    observed_days: set[str] = set()

    local_results = [r for r in results if (getattr(r, "source_type", "local") or "local") != "upstream"]
    upstream_results = [r for r in results if (getattr(r, "source_type", "local") or "local") == "upstream"]

    for res in local_results:
        d_map, h_map, m_map, deduped = _extract_adapter_rollups(res)
        adapter_rollups.append((res, d_map, h_map, m_map, deduped))
        agent_key = _normalize_agent_slug(res.agent or "")
        for day_k, tb in d_map.items():
            observed_days.add(day_k)
            if tb.total_tokens > 0:
                local_agent_days.add((agent_key, day_k))
        for sess in res.sessions:
            if sess.day:
                observed_days.add(sess.day)

    for res in upstream_results:
        d_map, h_map, m_map, deduped = _extract_adapter_rollups(res, skip_agent_days=local_agent_days)
        adapter_rollups.append((res, d_map, h_map, m_map, deduped))
        observed_days.update(d_map.keys())
        for sess in res.sessions:
            if sess.day:
                observed_days.add(sess.day)

    git_daily_raw = git_data.get("daily") if isinstance(git_data.get("daily"), dict) else {}
    observed_days.update(str(k) for k in git_daily_raw.keys())

    spend_daily_raw = (
        spend_summary.get("daily_spend")
        if isinstance(spend_summary, dict) and isinstance(spend_summary.get("daily_spend"), dict)
        else {}
    )
    observed_days.update(str(k) for k in spend_daily_raw.keys())

    start_dt, end_dt = _resolve_date_window(since, until, observed_days)
    period_start = start_dt.isoformat()
    period_end = end_dt.isoformat()
    total_days = (end_dt - start_dt).days + 1

    # 2. Merge tokens, hourly distribution, models, agents, and source_windows inside window
    merged_daily: dict[str, TokenBucket] = defaultdict(TokenBucket)
    merged_daily_agents: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    merged_hourly_tokens: dict[int, int] = {h: 0 for h in range(24)}
    merged_hourly_sessions: dict[int, int] = {h: 0 for h in range(24)}
    merged_models: dict[str, TokenBucket] = defaultdict(TokenBucket)
    total_bucket = TokenBucket()

    agents_list: list[dict[str, Any]] = []
    source_windows: list[dict[str, Any]] = []

    for res, d_map, h_map, m_map, deduped_days in adapter_rollups:
        agent_window_bucket = TokenBucket()
        window_days_set: set[str] = set()
        for day, tb in d_map.items():
            if period_start <= day <= period_end:
                merged_daily[day].add(tb)
                agent_window_bucket.add(tb)
                if tb.total_tokens > 0:
                    merged_daily_agents[day][res.agent] += tb.total_tokens
                    window_days_set.add(day)

        total_bucket.add(agent_window_bucket)

        if res.events:
            is_up = (getattr(res, "source_type", "local") or "local") == "upstream"
            for ev in res.events:
                ev_slug = _normalize_agent_slug(ev.agent or res.agent or "")
                if is_up and ev.day and (ev_slug, ev.day) in local_agent_days:
                    continue
                if ev.day and not (period_start <= ev.day <= period_end):
                    continue
                if ev.hour is not None and 0 <= ev.hour <= 23:
                    merged_hourly_tokens[ev.hour] += ev.total_tokens
                m_key = (ev.model or "unknown").strip() or "unknown"
                merged_models[m_key].add_counts(
                    input_tokens=ev.input_tokens,
                    output_tokens=ev.output_tokens,
                    cache_read_tokens=ev.cache_read_tokens,
                    cache_write_tokens=ev.cache_write_tokens,
                    reasoning_tokens=ev.reasoning_tokens,
                )
        elif agent_window_bucket.total_tokens > 0:
            for h, tok in h_map.items():
                if 0 <= h <= 23:
                    merged_hourly_tokens[h] += tok
            for m_name, mb in m_map.items():
                merged_models[m_name].add(mb)

        for sess in res.sessions:
            if sess.hour is not None and 0 <= sess.hour <= 23:
                if not sess.day or (period_start <= sess.day <= period_end):
                    merged_hourly_sessions[sess.hour] += 1
            if sess.day and (period_start <= sess.day <= period_end):
                window_days_set.add(sess.day)

        if res.detected or agent_window_bucket.total_tokens > 0 or res.sessions:
            summary = res.summarize()
            if d_map:
                summary["tokens"] = agent_window_bucket.to_dict()
            agents_list.append(summary)

            sorted_w_days = sorted(window_days_set)
            first_day = sorted_w_days[0] if sorted_w_days else summary.get("first_day")
            last_day = sorted_w_days[-1] if sorted_w_days else summary.get("last_day")
            span_days = _compute_span_days(first_day, last_day)
            active_days = len(sorted_w_days)
            coverage_pct = round(min(100.0, (span_days / max(1, total_days)) * 100.0), 1)
            retention_note = _build_retention_note(
                res=res,
                first_day=first_day,
                last_day=last_day,
                span_days=span_days,
                active_days=active_days,
                total_days=total_days,
                deduped_overlap_days=deduped_days,
            )
            source_windows.append(
                {
                    "agent": res.agent,
                    "display_name": res.display_name,
                    "stability": getattr(res, "stability", "experimental"),
                    "source_type": getattr(res, "source_type", "local"),
                    "first_day": first_day,
                    "last_day": last_day,
                    "span_days": span_days,
                    "active_days": active_days,
                    "coverage_pct": coverage_pct,
                    "total_tokens": agent_window_bucket.total_tokens,
                    "gross_tokens": agent_window_bucket.total_tokens,
                    "fresh_io_tokens": agent_window_bucket.fresh_io_tokens,
                    "retention_note": retention_note,
                }
            )

    grand_total_tokens = total_bucket.total_tokens
    for a in agents_list:
        a_tok = int(a.get("tokens", {}).get("total_tokens", 0) or 0)
        a["token_share"] = round(a_tok / grand_total_tokens, 4) if grand_total_tokens > 0 else 0.0
    agents_list.sort(
        key=lambda a: (
            -int(a.get("tokens", {}).get("total_tokens", 0) or 0),
            -int(a.get("session_count", 0) or 0),
            str(a.get("agent", "")),
        )
    )
    source_windows.sort(key=lambda w: (-w["gross_tokens"], -w["active_days"], w["agent"]))

    models_list: list[dict[str, Any]] = []
    for m_name, mb in sorted(merged_models.items(), key=lambda kv: kv[1].total_tokens, reverse=True):
        m_dict = mb.to_dict()
        m_tok = m_dict["total_tokens"]
        m_entry: dict[str, Any] = {
            "model": m_name,
            **m_dict,
            "gross_tokens": m_tok,
            "token_share": round(m_tok / grand_total_tokens, 4) if grand_total_tokens > 0 else 0.0,
        }
        if not is_public:
            m_entry["estimated_list_price_usd"] = round(estimate_model_list_price(m_name, mb), 2)
        models_list.append(m_entry)

    # 3. Compute Harness DNA on deduplicated window-filtered results
    deduped_for_dna = deduplicate_upstream_results(results, since=period_start, until=period_end)
    harness_dna = compute_harness_dna(deduped_for_dna)
    raw_prompts = dict(harness_dna.get("prompt_evolution", {}))
    has_prompt_metadata = (
        int(raw_prompts.get("prompt_count", 0) or 0) > 0
        or bool(raw_prompts.get("top_topics"))
        or bool(raw_prompts.get("by_quarter"))
    )
    prompts_data = raw_prompts if has_prompt_metadata else {}
    if not has_prompt_metadata:
        harness_dna["prompt_evolution"] = {}

    # 4. Spend summary is strictly opt-in (empty unless caller explicitly supplies real spend)
    total_commits = int(git_data.get("total_commits", 0) or 0)
    net_loc = int(git_data.get("net_loc", 0) or 0)
    if spend_summary is None or not isinstance(spend_summary, dict) or not spend_summary:
        spend_data: dict[str, Any] = {}
    else:
        spend_data = dict(spend_summary)
        basis_cash = float(
            spend_data.get("ai_cash_spend_usd") or spend_data.get("total_cash_spend_usd") or 0.0
        )
        if basis_cash > 0 and net_loc > 0 and not spend_data.get("usd_per_1k_net_loc"):
            spend_data["usd_per_1k_net_loc"] = round(basis_cash / (net_loc / 1000.0), 3)
        if basis_cash > 0 and total_commits > 0 and not spend_data.get("usd_per_commit"):
            spend_data["usd_per_commit"] = round(basis_cash / total_commits, 2)

    # 5. Labeled external anchors (kept strictly separate from local token totals)
    anchors_list = _normalize_anchors(anchors, default_as_of=period_end)

    # 6. Build exact daily & ISO weekly series across [start_dt .. end_dt]
    daily_series: list[dict[str, Any]] = []
    weekly_acc: dict[str, dict[str, Any]] = {}
    weekly_order: list[str] = []

    for offset in range(total_days):
        cur_dt = start_dt + _dt.timedelta(days=offset)
        day_s = cur_dt.isoformat()
        iso_wk = _iso_week_key(cur_dt)

        tb = merged_daily.get(day_s, TokenBucket())
        g_day = git_daily_raw.get(day_s) if isinstance(git_daily_raw, dict) else None
        commits = int(g_day.get("commits", 0) or 0) if isinstance(g_day, dict) else 0
        loc_add = int(g_day.get("lines_added", 0) or 0) if isinstance(g_day, dict) else 0
        loc_del = int(g_day.get("lines_deleted", 0) or 0) if isinstance(g_day, dict) else 0
        day_spend = round(float(spend_daily_raw.get(day_s, 0.0) or 0.0), 2) if spend_data else 0.0
        active = tb.total_tokens > 0 or commits > 0

        daily_series.append(
            {
                "day": day_s,
                "weekday": cur_dt.weekday(),
                "iso_week": iso_wk,
                "tokens": tb.total_tokens,
                "gross_tokens": tb.total_tokens,
                "input_tokens": tb.input_tokens,
                "output_tokens": tb.output_tokens,
                "cache_read_tokens": tb.cache_read_tokens,
                "cache_write_tokens": tb.cache_write_tokens,
                "reasoning_tokens": tb.reasoning_tokens,
                "fresh_io_tokens": tb.fresh_io_tokens,
                "commits": commits,
                "lines_added": loc_add,
                "lines_deleted": loc_del,
                "spend_usd": day_spend,
                "active": active,
                "agents": dict(merged_daily_agents.get(day_s, {})),
            }
        )

        if iso_wk not in weekly_acc:
            weekly_order.append(iso_wk)
            weekly_acc[iso_wk] = {
                "week": iso_wk,
                "week_start": day_s,
                "week_end": day_s,
                "days": 0,
                "active_days": 0,
                "tokens": 0,
                "gross_tokens": 0,
                "fresh_io_tokens": 0,
                "output_tokens": 0,
                "commits": 0,
                "lines_added": 0,
                "lines_deleted": 0,
                "spend_usd": 0.0,
            }
        wk = weekly_acc[iso_wk]
        wk["week_end"] = day_s
        wk["days"] += 1
        if active:
            wk["active_days"] += 1
        wk["tokens"] += tb.total_tokens
        wk["gross_tokens"] += tb.total_tokens
        wk["fresh_io_tokens"] += tb.fresh_io_tokens
        wk["output_tokens"] += tb.output_tokens
        wk["commits"] += commits
        wk["lines_added"] += loc_add
        wk["lines_deleted"] += loc_del
        wk["spend_usd"] = round(wk["spend_usd"] + day_spend, 2)

    weekly_series = [weekly_acc[wk] for wk in weekly_order]

    # 7. 24-hour polar clock combining AI tokens, sessions, and git commits
    git_hourly_raw = git_data.get("hourly") if isinstance(git_data.get("hourly"), dict) else {}
    total_hourly_tokens = sum(merged_hourly_tokens.values())
    hourly_clock = [
        {
            "hour": h,
            "label": f"{h:02d}:00",
            "tokens": merged_hourly_tokens.get(h, 0),
            "token_share": round(merged_hourly_tokens.get(h, 0) / total_hourly_tokens, 4)
            if total_hourly_tokens > 0
            else 0.0,
            "sessions": merged_hourly_sessions.get(h, 0),
            "commits": int(git_hourly_raw.get(h, git_hourly_raw.get(str(h), 0)) or 0),
        }
        for h in range(24)
    ]

    # 8. Streaks & activity counts
    active_streaks = _compute_streak_stats(daily_series, lambda r: bool(r["active"]))
    ai_streaks = _compute_streak_stats(daily_series, lambda r: r["tokens"] > 0)
    commit_streaks = _compute_streak_stats(daily_series, lambda r: r["commits"] > 0)

    active_days_count = sum(1 for r in daily_series if r["active"])
    ai_active_days_count = sum(1 for r in daily_series if r["tokens"] > 0)
    commit_active_days_count = sum(1 for r in daily_series if r["commits"] > 0)

    # 9. Tokens summary (all 5 buckets separate + fresh_io_tokens & gross_tokens)
    output_words_est = int(round(total_bucket.output_tokens * 0.75))
    novels_equivalent = round(output_words_est / 80_000.0, 1) if output_words_est > 0 else 0.0
    cache_tokens = total_bucket.cache_read_tokens + total_bucket.cache_write_tokens
    tokens_summary = {
        **total_bucket.to_dict(),
        "gross_tokens": grand_total_tokens,
        "cache_tokens": cache_tokens,
        "output_words_est": output_words_est,
        "novels_equivalent": novels_equivalent,
        "avg_tokens_per_active_day": int(round(grand_total_tokens / ai_active_days_count))
        if ai_active_days_count > 0
        else 0,
        "avg_fresh_io_per_active_day": int(round(total_bucket.fresh_io_tokens / ai_active_days_count))
        if ai_active_days_count > 0
        else 0,
        "streaks": {
            "active": active_streaks,
            "ai": ai_streaks,
            "commits": commit_streaks,
        },
    }

    # 10. Headline KPIs & builder archetype (no retail list-price hype in headline!)
    chrono = harness_dna.get("chronotype", {})
    deleg = harness_dna.get("delegation", {})
    top_agent_name = agents_list[0]["display_name"] if agents_list else None
    top_model_name = models_list[0]["model"] if models_list else None
    builder_archetype = _infer_builder_archetype(
        agents_detected=len(agents_list),
        subagent_ratio=float(deleg.get("subagent_ratio", 0.0) or 0.0),
        chronotype=str(chrono.get("archetype", "Unmeasured")),
        total_commits=total_commits,
        cache_share=total_bucket.cache_share,
    )

    fresh_io_per_commit = (
        round(total_bucket.fresh_io_tokens / total_commits, 1) if total_commits > 0 else None
    )
    fresh_io_per_1k_net_loc = (
        round(total_bucket.fresh_io_tokens / (net_loc / 1000.0), 1) if net_loc > 0 else None
    )

    has_real_cash = bool(
        spend_data
        and (
            spend_data.get("has_cash_spend")
            or float(spend_data.get("total_cash_spend_usd", 0.0) or 0.0) > 0
            or float(spend_data.get("ai_cash_spend_usd", 0.0) or 0.0) > 0
        )
    )

    headline: dict[str, Any] = {
        "builder_archetype": builder_archetype,
        "chronotype_archetype": chrono.get("archetype", "Unmeasured"),
        "peak_hour": chrono.get("peak_hour", 0),
        "peak_hour_label": chrono.get("peak_hour_label", "00:00"),
        "gross_tokens": grand_total_tokens,
        "total_tokens": grand_total_tokens,
        "fresh_io_tokens": total_bucket.fresh_io_tokens,
        "input_tokens": total_bucket.input_tokens,
        "output_tokens": total_bucket.output_tokens,
        "cache_read_tokens": total_bucket.cache_read_tokens,
        "cache_write_tokens": total_bucket.cache_write_tokens,
        "cache_tokens": cache_tokens,
        "reasoning_tokens": total_bucket.reasoning_tokens,
        "cache_share": round(total_bucket.cache_share, 4),
        "output_words_est": output_words_est,
        "novels_equivalent": novels_equivalent,
        "adapters_scanned": len(results),
        "agents_detected": len(agents_list),
        "top_agent": top_agent_name,
        "top_model": top_model_name,
        "total_sessions": int(deleg.get("total_sessions", 0) or 0),
        "total_tool_calls": int(harness_dna.get("total_tool_calls", 0) or 0),
        "subagent_sessions": int(deleg.get("subagent_sessions", 0) or 0),
        "subagent_ratio": float(deleg.get("subagent_ratio", 0.0) or 0.0),
        "active_days": active_days_count,
        "ai_active_days": ai_active_days_count,
        "commit_active_days": commit_active_days_count,
        "active_day_pct": round((active_days_count / total_days) * 100.0, 1) if total_days > 0 else 0.0,
        "longest_streak_days": active_streaks["longest_days"],
        "current_streak_days": active_streaks["current_days"],
        "total_commits": total_commits,
        "repo_count": int(git_data.get("repo_count", 0) or 0),
        "lines_added": int(git_data.get("lines_added", 0) or 0),
        "lines_deleted": int(git_data.get("lines_deleted", 0) or 0),
        "net_loc": net_loc,
        "churn_ratio": float(git_data.get("churn_ratio", 0.0) or 0.0),
        "top_language": git_data.get("top_language"),
        "fresh_io_per_commit": fresh_io_per_commit,
        "fresh_io_per_1k_net_loc": fresh_io_per_1k_net_loc,
        "anchor_count": len(anchors_list),
    }

    if has_real_cash:
        headline["cash_spend_usd"] = spend_data.get("total_cash_spend_usd", 0.0)
        headline["ai_cash_spend_usd"] = spend_data.get("ai_cash_spend_usd", 0.0)
        headline["usd_per_commit"] = spend_data.get("usd_per_commit")
        headline["usd_per_1k_net_loc"] = spend_data.get("usd_per_1k_net_loc")
        headline["usd_per_billion_tokens"] = spend_data.get("usd_per_billion_tokens")

    if anchors_list:
        headline["anchor_total_tokens"] = sum(a["total_tokens"] for a in anchors_list)

    # 11. Auto-generate milestone / highlight cards (honest sourced facts, no retail list-price hype)
    highlights: list[dict[str, Any]] = []

    if daily_series:
        peak_tok_row = max(daily_series, key=lambda r: r["tokens"])
        if peak_tok_row["tokens"] > 0:
            highlights.append(
                {
                    "id": "peak_token_day",
                    "category": "scale",
                    "title": "Biggest AI Day",
                    "value": f"{_format_compact(peak_tok_row['fresh_io_tokens'])} fresh / {_format_compact(peak_tok_row['tokens'])} gross",
                    "detail": f"Recorded on {peak_tok_row['day']} ({peak_tok_row['commits']} commits).",
                }
            )
        peak_commit_row = max(daily_series, key=lambda r: (r["commits"], r["lines_added"]))
        if peak_commit_row["commits"] > 0:
            highlights.append(
                {
                    "id": "peak_commit_day",
                    "category": "git",
                    "title": "Busiest Shipping Day",
                    "value": f"{peak_commit_row['commits']} commits",
                    "detail": f"Landed on {peak_commit_row['day']} (+{peak_commit_row['lines_added']:,} / -{peak_commit_row['lines_deleted']:,} LOC).",
                }
            )

    if active_streaks["longest_days"] > 0:
        highlights.append(
            {
                "id": "longest_streak",
                "category": "consistency",
                "title": "Longest Active Streak",
                "value": f"{active_streaks['longest_days']} days",
                "detail": f"Unbroken run from {active_streaks['longest_start']} through {active_streaks['longest_end']}.",
            }
        )

    if top_agent_name:
        highlights.append(
            {
                "id": "top_agent",
                "category": "agents",
                "title": "Primary AI Harness",
                "value": top_agent_name,
                "detail": f"{round(agents_list[0]['token_share'] * 100, 1)}% of local tokens across {len(agents_list)} detected source(s).",
            }
        )

    if grand_total_tokens > 0:
        highlights.append(
            {
                "id": "cache_efficiency",
                "category": "harness",
                "title": "Fresh I/O vs Prompt Cache",
                "value": f"{_format_compact(total_bucket.fresh_io_tokens)} fresh",
                "detail": f"{round(total_bucket.cache_share * 100, 1)}% cache share ({_format_compact(total_bucket.cache_read_tokens)} cache-read, {_format_compact(total_bucket.output_tokens)} output).",
            }
        )

    if has_real_cash:
        cash_total = float(spend_data.get("ai_cash_spend_usd") or spend_data.get("total_cash_spend_usd") or 0.0)
        parts: list[str] = []
        if spend_data.get("usd_per_commit") is not None:
            parts.append(f"${spend_data['usd_per_commit']:.2f}/commit")
        if spend_data.get("usd_per_1k_net_loc") is not None:
            parts.append(f"${spend_data['usd_per_1k_net_loc']:.3f}/1K net LOC")
        highlights.append(
            {
                "id": "real_cash_spend",
                "category": "spend",
                "title": "Real Cash Paid",
                "value": f"${cash_total:,.2f}",
                "detail": " · ".join(parts) if parts else "Verified actual cash outlay.",
            }
        )

    if cat_data.get("primary_inflection"):
        infl = cat_data["primary_inflection"]
        highlights.append(
            {
                "id": "category_inflection",
                "category": "categories",
                "title": "Work Focus Shift",
                "value": f"{infl['from_category']} -> {infl['to_category']}",
                "detail": f"#1 work category flipped in {infl['month']} ({round(infl['to_share'] * 100, 1)}% share).",
            }
        )

    if chrono.get("archetype") and chrono.get("archetype") != "Unmeasured":
        highlights.append(
            {
                "id": "chronotype",
                "category": "chronotype",
                "title": f"Chronotype: {chrono['archetype']}",
                "value": f"Peak {chrono['peak_hour_label']}",
                "detail": str(chrono.get("archetype_reason", "")),
            }
        )

    if health_data.get("insights"):
        highlights.append(
            {
                "id": "health_overlay",
                "category": "health",
                "title": "Body vs Code Signal",
                "value": f"{health_data.get('days_with_health', 0)} days aligned",
                "detail": str(health_data["insights"][0]),
            }
        )

    # 12. Assemble WrappedReport and apply privacy gate when in public mode (default!)
    report = WrappedReport(
        schema_version="ai-wrapped/1.0",
        generated_at=_dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat(),
        period_start=period_start,
        period_end=period_end,
        total_days=total_days,
        privacy_mode=norm_mode,
        title=title,
        subtitle=subtitle,
        headline=headline,
        tokens=tokens_summary,
        source_windows=source_windows,
        anchors=anchors_list,
        agents=agents_list,
        models=models_list,
        daily=daily_series,
        weekly=weekly_series,
        hourly_clock=hourly_clock,
        git=git_data,
        harness_dna=harness_dna,
        spend=spend_data,
        categories=cat_data,
        prompts=prompts_data,
        idea_funnel=funnel_data,
        health_overlay=health_data,
        highlights=highlights,
        privacy_audit={
            "mode": norm_mode,
            "passed": True,
            "finding_count": 0,
            "findings": [],
            "redacted": False,
        },
    )

    if is_public:
        return apply_privacy_gate(
            report,
            mode="public",
            anon_repos=anon_repos,
            extra_forbidden=extra_forbidden,
        )

    return report
