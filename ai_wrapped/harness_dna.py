"""Agent Harness DNA analytics: tools, delegation, cache, retries, chronotype, prompts.

Pure Python stdlib module consuming normalized ``AdapterResult`` objects.
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from collections import Counter, defaultdict
from typing import Any, Sequence

from ai_wrapped.adapters.base import PROMPT_TOPIC_BUCKETS, extract_prompt_topics
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket

TOOL_FAMILIES: tuple[str, ...] = (
    "Read/Search",
    "Edit/Write",
    "Shell/Bash",
    "Subagent/Delegate",
    "Web/MCP",
    "Git/Test",
    "Other",
)

# Ordered matching rules (more specific families evaluated before generic read/write).
_WEB_MCP_TOKENS: tuple[str, ...] = (
    "mcp__",
    "mcp:",
    "mcp_",
    "web_search",
    "websearch",
    "search_web",
    "web_fetch",
    "webfetch",
    "fetch_url",
    "read_url",
    "open_url",
    "browser",
    "playwright",
    "firecrawl",
    "http_request",
    "navigate",
    "list_resources",
    "read_resource",
)

_SUBAGENT_TOKENS: tuple[str, ...] = (
    "subagent",
    "invoke_subagent",
    "delegate",
    "dispatch",
    "swarm",
    "spawn_agent",
    "spawn",
    "run_workflow",
    "post_message",
    "read_board",
    "orchestrate",
    "handoff",
    "agent_task",
)

_SUBAGENT_EXACT: frozenset[str] = frozenset(
    {"agent", "task", "subagent", "delegate", "worker", "swarm"}
)

_GIT_TEST_TOKENS: tuple[str, ...] = (
    "git_",
    "pytest",
    "run_test",
    "run_tests",
    "test_runner",
    "cargo_test",
    "jest",
    "vitest",
    "unittest",
    "lint",
    "typecheck",
    "git_diff",
    "git_status",
    "git_commit",
)

_SHELL_TOKENS: tuple[str, ...] = (
    "bash",
    "shell",
    "run_command",
    "exec_command",
    "execute_command",
    "command_status",
    "send_command_input",
    "terminal",
    "powershell",
    "computer",
)

_SHELL_EXACT: frozenset[str] = frozenset({"sh", "zsh", "exec", "cmd", "command", "run"})

_EDIT_WRITE_TOKENS: tuple[str, ...] = (
    "edit",
    "write",
    "patch",
    "replace",
    "str_replace",
    "apply_patch",
    "create_file",
    "update_file",
    "delete_file",
    "save_file",
    "insert_line",
    "notebook_edit",
    "multi_edit",
    "modify_file",
)

_READ_SEARCH_TOKENS: tuple[str, ...] = (
    "read",
    "view_file",
    "view_code",
    "grep",
    "glob",
    "find_by_name",
    "find_files",
    "list_dir",
    "file_search",
    "codebase_search",
    "search",
    "ripgrep",
    "inspect",
    "outline",
    "symbol",
    "cat_file",
)

_READ_SEARCH_EXACT: frozenset[str] = frozenset({"ls", "rg", "fd", "cat", "head", "tail", "find"})

_SENSITIVE_TOPIC_RE = re.compile(
    r"(?:@|/Users/|/home/|\\Users\\|\bsk-|\bghp_|\bxox[baprs]-|\bAKIA|eyJ)",
    re.IGNORECASE,
)


def classify_tool_family(tool_name: str) -> str:
    """Map any raw agent tool name to one of the 7 canonical tool families."""
    raw = (tool_name or "").strip()
    if not raw:
        return "Other"
    lower = raw.lower()
    norm = re.sub(r"[\s\-]+", "_", lower)

    if any(tok in norm for tok in _WEB_MCP_TOKENS) or lower.startswith(("mcp.", "http_", "fetch")):
        return "Web/MCP"

    if norm in _SUBAGENT_EXACT or any(tok in norm for tok in _SUBAGENT_TOKENS):
        return "Subagent/Delegate"

    if any(tok in norm for tok in _GIT_TEST_TOKENS) or norm in {"git", "test", "tests", "diff"}:
        return "Git/Test"

    if norm in _SHELL_EXACT or any(tok in norm for tok in _SHELL_TOKENS):
        return "Shell/Bash"

    if any(tok in norm for tok in _EDIT_WRITE_TOKENS):
        return "Edit/Write"

    if norm in _READ_SEARCH_EXACT or any(tok in norm for tok in _READ_SEARCH_TOKENS):
        return "Read/Search"

    return "Other"


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) on a pre-sorted sequence."""
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return float(sorted_vals[0])
    rank = (pct / 100.0) * (n - 1)
    lo = int(math.floor(rank))
    hi = min(n - 1, lo + 1)
    frac = rank - lo
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def _quarter_key(day: str) -> str:
    if not day or len(day) < 7:
        return ""
    try:
        dt = _dt.date.fromisoformat(day[:10])
        q = ((dt.month - 1) // 3) + 1
        return f"{dt.year}-Q{q}"
    except ValueError:
        return ""


def _hour_label(hour: int) -> str:
    return f"{hour % 24:02d}:00"


def _sanitize_topic_label(topic: str) -> str:
    cleaned = " ".join(str(topic or "").strip().split()).lower()
    if not cleaned:
        return ""
    if cleaned in PROMPT_TOPIC_BUCKETS:
        return cleaned
    if _SENSITIVE_TOPIC_RE.search(cleaned):
        return ""
    buckets = extract_prompt_topics(cleaned)
    return buckets[0] if buckets else "general"


def _session_duration_sec(session: SessionRecord) -> float:
    if session.duration_sec and session.duration_sec > 0:
        return float(session.duration_sec)
    if (
        session.started_at is not None
        and session.ended_at is not None
        and session.ended_at > session.started_at
    ):
        return float(session.ended_at - session.started_at)
    return 0.0


def _bucket_efficiency(bucket: TokenBucket) -> dict[str, Any]:
    total = bucket.total_tokens
    fresh = bucket.fresh_io_tokens
    cache_read_share = round(bucket.cache_read_tokens / total, 4) if total > 0 else 0.0
    cache_total_share = round(bucket.cache_share, 4) if total > 0 else 0.0
    fresh_io_share = round(fresh / total, 4) if total > 0 else 0.0
    if bucket.input_tokens > 0:
        out_in_ratio = round(bucket.output_tokens / bucket.input_tokens, 4)
    elif bucket.output_tokens > 0:
        out_in_ratio = round(float(bucket.output_tokens), 4)
    else:
        out_in_ratio = 0.0
    return {
        "total_tokens": total,
        "input_tokens": bucket.input_tokens,
        "output_tokens": bucket.output_tokens,
        "cache_read_tokens": bucket.cache_read_tokens,
        "cache_write_tokens": bucket.cache_write_tokens,
        "reasoning_tokens": bucket.reasoning_tokens,
        "fresh_io_tokens": fresh,
        "cache_read_share": cache_read_share,
        "cache_total_share": cache_total_share,
        "fresh_io_share": fresh_io_share,
        "output_to_input_ratio": out_in_ratio,
    }


def _classify_chronotype(hourly_dist: dict[int, int]) -> tuple[str, str, dict[str, float]]:
    total = sum(hourly_dist.values())
    blocks_raw = {
        "late_night": sum(hourly_dist.get(h, 0) for h in range(0, 5)),      # 00:00-04:59
        "early_morning": sum(hourly_dist.get(h, 0) for h in range(5, 9)),   # 05:00-08:59
        "morning": sum(hourly_dist.get(h, 0) for h in range(9, 12)),        # 09:00-11:59
        "afternoon": sum(hourly_dist.get(h, 0) for h in range(12, 17)),     # 12:00-16:59
        "evening": sum(hourly_dist.get(h, 0) for h in range(17, 21)),       # 17:00-20:59
        "night": sum(hourly_dist.get(h, 0) for h in range(21, 24)),         # 21:00-23:59
    }
    if total <= 0:
        zero_shares = {k: 0.0 for k in blocks_raw}
        return ("Unmeasured", "No hourly activity timestamps available.", zero_shares)

    shares = {k: round(v / total, 4) for k, v in blocks_raw.items()}
    peak_hour = max(range(24), key=lambda h: hourly_dist.get(h, 0))
    night_combined = shares["night"] + shares["late_night"]
    morning_combined = shares["early_morning"] + shares["morning"]
    daylight_combined = shares["morning"] + shares["afternoon"]

    if shares["late_night"] >= 0.22:
        return (
            "Midnight Sprinter",
            f"{round(shares['late_night'] * 100, 1)}% of activity lands between midnight and 05:00 (peak {_hour_label(peak_hour)}).",
            shares,
        )
    if night_combined >= 0.32 or peak_hour in (21, 22, 23, 0, 1, 2, 3):
        return (
            "Night Owl",
            f"{round(night_combined * 100, 1)}% of activity lands after 21:00 (peak {_hour_label(peak_hour)}).",
            shares,
        )
    if morning_combined >= 0.42 or peak_hour in (5, 6, 7, 8):
        return (
            "Early Bird",
            f"{round(morning_combined * 100, 1)}% of activity lands before noon (peak {_hour_label(peak_hour)}).",
            shares,
        )
    if shares["evening"] >= 0.34:
        return (
            "Evening Architect",
            f"{round(shares['evening'] * 100, 1)}% of activity concentrates in 17:00-21:00 (peak {_hour_label(peak_hour)}).",
            shares,
        )
    if daylight_combined >= 0.55:
        return (
            "Daylight Builder",
            f"{round(daylight_combined * 100, 1)}% of activity runs during 09:00-17:00 (peak {_hour_label(peak_hour)}).",
            shares,
        )
    return (
        "All-Hours Polymath",
        f"Activity spans morning through night with peak at {_hour_label(peak_hour)}.",
        shares,
    )


def compute_prompt_evolution(adapter_results: Sequence[AdapterResult]) -> dict[str, Any]:
    """Compute prompt length distribution, quarterly evolution, and non-PII topic buckets."""
    all_lengths: list[int] = []
    lengths_by_quarter: dict[str, list[int]] = defaultdict(list)
    topic_counts: Counter[str] = Counter()
    topics_by_quarter: dict[str, Counter[str]] = defaultdict(Counter)

    for res in adapter_results:
        for sess in res.sessions:
            q = _quarter_key(sess.day)
            for length in sess.prompt_lengths:
                try:
                    n = int(length)
                except (TypeError, ValueError):
                    continue
                if n <= 0:
                    continue
                all_lengths.append(n)
                if q:
                    lengths_by_quarter[q].append(n)

            for raw_topic in sess.prompt_topics:
                topic = _sanitize_topic_label(raw_topic)
                if not topic:
                    continue
                topic_counts[topic] += 1
                if q:
                    topics_by_quarter[q][topic] += 1

    prompt_count = len(all_lengths)
    sorted_lengths = sorted(all_lengths)
    short_cnt = sum(1 for n in all_lengths if n < 120)
    medium_cnt = sum(1 for n in all_lengths if 120 <= n <= 600)
    deep_cnt = sum(1 for n in all_lengths if n > 600)

    by_quarter: list[dict[str, Any]] = []
    for q in sorted(lengths_by_quarter.keys()):
        q_vals = sorted(lengths_by_quarter[q])
        q_cnt = len(q_vals)
        q_short = sum(1 for n in q_vals if n < 120)
        q_deep = sum(1 for n in q_vals if n > 600)
        by_quarter.append(
            {
                "quarter": q,
                "prompt_count": q_cnt,
                "median_length": round(_percentile(q_vals, 50), 1),
                "mean_length": round(sum(q_vals) / q_cnt, 1) if q_cnt else 0.0,
                "p90_length": round(_percentile(q_vals, 90), 1),
                "short_command_share": round(q_short / q_cnt, 4) if q_cnt else 0.0,
                "deep_spec_share": round(q_deep / q_cnt, 4) if q_cnt else 0.0,
            }
        )

    length_trend_pct: float | None = None
    if len(by_quarter) >= 2 and by_quarter[0]["median_length"] > 0:
        first_med = by_quarter[0]["median_length"]
        last_med = by_quarter[-1]["median_length"]
        length_trend_pct = round(((last_med - first_med) / first_med) * 100.0, 1)

    total_topics = sum(topic_counts.values())
    top_topics = [
        {
            "topic": topic,
            "count": cnt,
            "share": round(cnt / total_topics, 4) if total_topics > 0 else 0.0,
        }
        for topic, cnt in topic_counts.most_common(15)
    ]

    quarterly_topics: dict[str, list[dict[str, Any]]] = {}
    for q in sorted(topics_by_quarter.keys()):
        q_total = sum(topics_by_quarter[q].values())
        quarterly_topics[q] = [
            {
                "topic": topic,
                "count": cnt,
                "share": round(cnt / q_total, 4) if q_total > 0 else 0.0,
            }
            for topic, cnt in topics_by_quarter[q].most_common(5)
        ]

    return {
        "prompt_count": prompt_count,
        "median_length": round(_percentile(sorted_lengths, 50), 1) if prompt_count else 0.0,
        "mean_length": round(sum(sorted_lengths) / prompt_count, 1) if prompt_count else 0.0,
        "p90_length": round(_percentile(sorted_lengths, 90), 1) if prompt_count else 0.0,
        "max_length": max(sorted_lengths) if prompt_count else 0,
        "short_command_count": short_cnt,
        "medium_task_count": medium_cnt,
        "deep_spec_count": deep_cnt,
        "short_command_share": round(short_cnt / prompt_count, 4) if prompt_count else 0.0,
        "medium_task_share": round(medium_cnt / prompt_count, 4) if prompt_count else 0.0,
        "deep_spec_share": round(deep_cnt / prompt_count, 4) if prompt_count else 0.0,
        "by_quarter": by_quarter,
        "length_trend_pct": length_trend_pct,
        "top_topics": top_topics,
        "topics_by_quarter": quarterly_topics,
    }


def compute_harness_dna(adapter_results: Sequence[AdapterResult]) -> dict[str, Any]:
    """Compute comprehensive Agent Harness DNA from normalized AdapterResult list."""
    raw_tool_counts: Counter[str] = Counter()
    family_counts: Counter[str] = Counter()
    tools_by_agent: dict[str, dict[str, Any]] = {}

    total_sessions = 0
    subagent_sessions = 0
    parent_children: Counter[str] = Counter()

    overall_bucket = TokenBucket()
    agent_buckets: dict[str, tuple[str, TokenBucket]] = {}
    model_buckets: dict[str, TokenBucket] = defaultdict(TokenBucket)

    total_errors = 0
    sessions_with_errors = 0
    errors_by_agent: dict[str, dict[str, Any]] = {}

    hourly_tokens: dict[int, int] = {h: 0 for h in range(24)}
    hourly_sessions: dict[int, int] = {h: 0 for h in range(24)}

    durations: list[float] = []
    total_messages = 0
    session_tool_calls_sum = 0
    longest_session_meta: dict[str, Any] | None = None
    longest_duration = 0.0

    for res in adapter_results:
        # 1. Tool counts: prefer adapter-level rollup, fall back to session-level if absent.
        agent_tool_map: Counter[str] = Counter()
        if res.tool_counts:
            for t_name, cnt in res.tool_counts.items():
                if cnt and cnt > 0:
                    agent_tool_map[t_name] += int(cnt)
        else:
            for sess in res.sessions:
                for t_name, cnt in sess.tool_counts.items():
                    if cnt and cnt > 0:
                        agent_tool_map[t_name] += int(cnt)

        agent_fam: Counter[str] = Counter()
        for t_name, cnt in agent_tool_map.items():
            raw_tool_counts[t_name] += cnt
            fam = classify_tool_family(t_name)
            family_counts[fam] += cnt
            agent_fam[fam] += cnt

        agent_tool_total = sum(agent_tool_map.values())
        if agent_tool_total > 0:
            top_fam = agent_fam.most_common(1)[0][0]
            tools_by_agent[res.agent] = {
                "display_name": res.display_name,
                "total_calls": agent_tool_total,
                "top_family": top_fam,
                "families": {f: agent_fam.get(f, 0) for f in TOOL_FAMILIES if agent_fam.get(f, 0) > 0},
            }

        # 2. Tokens by agent and model
        a_bucket = TokenBucket()
        if res.daily_tokens:
            for b in res.daily_tokens.values():
                a_bucket.add(b)
        elif res.events:
            for ev in res.events:
                a_bucket.add_counts(
                    input_tokens=ev.input_tokens,
                    output_tokens=ev.output_tokens,
                    cache_read_tokens=ev.cache_read_tokens,
                    cache_write_tokens=ev.cache_write_tokens,
                    reasoning_tokens=ev.reasoning_tokens,
                )
        elif res.sessions:
            for sess in res.sessions:
                a_bucket.add(sess.tokens)

        overall_bucket.add(a_bucket)
        if a_bucket.total_tokens > 0 or res.detected:
            prev_disp, prev_b = agent_buckets.get(res.agent, (res.display_name, TokenBucket()))
            prev_b.add(a_bucket)
            agent_buckets[res.agent] = (prev_disp or res.display_name, prev_b)

        if res.models:
            for m_name, m_b in res.models.items():
                model_buckets[m_name].add(m_b)
        elif res.events:
            for ev in res.events:
                m_key = (ev.model or "unknown").strip() or "unknown"
                model_buckets[m_key].add_counts(
                    input_tokens=ev.input_tokens,
                    output_tokens=ev.output_tokens,
                    cache_read_tokens=ev.cache_read_tokens,
                    cache_write_tokens=ev.cache_write_tokens,
                    reasoning_tokens=ev.reasoning_tokens,
                )

        # 3. Hourly tokens
        if res.hourly_tokens:
            for h, tok in res.hourly_tokens.items():
                if 0 <= int(h) <= 23 and tok > 0:
                    hourly_tokens[int(h)] += int(tok)
        elif res.events:
            for ev in res.events:
                if ev.hour is not None and 0 <= ev.hour <= 23:
                    hourly_tokens[ev.hour] += ev.total_tokens

        # 4. Sessions: delegation, errors, duration, hourly sessions
        a_errors = 0
        a_sess_with_err = 0
        a_sessions = len(res.sessions)
        for sess in res.sessions:
            total_sessions += 1
            total_messages += max(0, int(sess.message_count or 0))
            session_tool_calls_sum += max(0, int(sess.tool_call_count or 0))

            if sess.parent_session_id:
                subagent_sessions += 1
                parent_children[f"{res.agent}:{sess.parent_session_id}"] += 1

            err_n = max(0, int(sess.error_count or 0))
            if err_n > 0:
                total_errors += err_n
                sessions_with_errors += 1
                a_errors += err_n
                a_sess_with_err += 1

            if sess.hour is not None and 0 <= sess.hour <= 23:
                hourly_sessions[sess.hour] += 1

            dur = _session_duration_sec(sess)
            if dur > 0:
                durations.append(dur)
                if dur > longest_duration:
                    longest_duration = dur
                    longest_session_meta = {
                        "agent": res.agent,
                        "display_name": res.display_name,
                        "day": sess.day,
                        "duration_sec": round(dur, 1),
                        "duration_min": round(dur / 60.0, 1),
                        "tokens": sess.tokens.total_tokens,
                        "tool_call_count": sess.tool_call_count,
                    }

        if a_errors == 0 and isinstance(res.extra_metrics.get("error_count"), int):
            extra_err = max(0, int(res.extra_metrics["error_count"]))
            if extra_err > 0:
                total_errors += extra_err
                a_errors = extra_err

        if a_sessions > 0 or a_errors > 0:
            errors_by_agent[res.agent] = {
                "display_name": res.display_name,
                "errors": a_errors,
                "sessions": a_sessions,
                "sessions_with_errors": a_sess_with_err,
                "errors_per_100_sessions": round(a_errors * 100.0 / max(1, a_sessions), 2)
                if a_sessions > 0
                else 0.0,
            }

    # Finalize tool-call DNA
    total_tool_calls = sum(raw_tool_counts.values())
    tool_families_list = [
        {
            "family": fam,
            "count": family_counts.get(fam, 0),
            "share": round(family_counts.get(fam, 0) / total_tool_calls, 4)
            if total_tool_calls > 0
            else 0.0,
        }
        for fam in TOOL_FAMILIES
    ]
    tool_families_list.sort(key=lambda x: (-x["count"], x["family"]))

    top_tools = [
        {
            "tool": tool,
            "family": classify_tool_family(tool),
            "count": cnt,
            "share": round(cnt / total_tool_calls, 4) if total_tool_calls > 0 else 0.0,
        }
        for tool, cnt in raw_tool_counts.most_common(15)
    ]

    # Finalize subagent delegation
    root_sessions = max(0, total_sessions - subagent_sessions)
    parents_with_subagents = len(parent_children)
    max_fan_out = max(parent_children.values()) if parent_children else 0
    avg_fan_out = (
        round(sum(parent_children.values()) / parents_with_subagents, 2)
        if parents_with_subagents > 0
        else 0.0
    )

    delegation = {
        "total_sessions": total_sessions,
        "root_sessions": root_sessions,
        "subagent_sessions": subagent_sessions,
        "subagent_ratio": round(subagent_sessions / total_sessions, 4) if total_sessions > 0 else 0.0,
        "parents_with_subagents": parents_with_subagents,
        "max_fan_out": max_fan_out,
        "avg_fan_out": avg_fan_out,
        "delegation_tool_calls": family_counts.get("Subagent/Delegate", 0),
    }

    # Finalize cache efficiency
    cache_by_agent = [
        {
            "agent": a_key,
            "display_name": disp,
            **_bucket_efficiency(bucket),
        }
        for a_key, (disp, bucket) in sorted(
            agent_buckets.items(), key=lambda kv: kv[1][1].total_tokens, reverse=True
        )
    ]
    cache_by_model = [
        {
            "model": m_name,
            **_bucket_efficiency(bucket),
        }
        for m_name, bucket in sorted(
            model_buckets.items(), key=lambda kv: kv[1].total_tokens, reverse=True
        )[:15]
    ]
    cache_efficiency = {
        "overall": _bucket_efficiency(overall_bucket),
        "by_agent": cache_by_agent,
        "by_model": cache_by_model,
    }

    # Finalize retry / error rate
    effective_tool_calls = total_tool_calls if total_tool_calls > 0 else session_tool_calls_sum
    retry_and_errors = {
        "total_errors": total_errors,
        "sessions_with_errors": sessions_with_errors,
        "error_session_share": round(sessions_with_errors / total_sessions, 4)
        if total_sessions > 0
        else 0.0,
        "errors_per_100_tool_calls": round(total_errors * 100.0 / effective_tool_calls, 2)
        if effective_tool_calls > 0
        else 0.0,
        "errors_per_100_sessions": round(total_errors * 100.0 / total_sessions, 2)
        if total_sessions > 0
        else 0.0,
        "by_agent": errors_by_agent,
    }

    # Finalize chronotype & session shape
    active_hourly = hourly_tokens if sum(hourly_tokens.values()) > 0 else hourly_sessions
    archetype, archetype_reason, time_blocks = _classify_chronotype(active_hourly)
    total_hourly = sum(active_hourly.values())
    peak_hour = max(range(24), key=lambda h: active_hourly.get(h, 0)) if total_hourly > 0 else 0
    quietest_hour = min(range(24), key=lambda h: active_hourly.get(h, 0)) if total_hourly > 0 else 0

    sorted_durations = sorted(durations)
    med_dur = _percentile(sorted_durations, 50)
    p90_dur = _percentile(sorted_durations, 90)
    max_dur = max(sorted_durations) if sorted_durations else 0.0

    chronotype = {
        "archetype": archetype,
        "archetype_reason": archetype_reason,
        "peak_hour": peak_hour,
        "peak_hour_label": _hour_label(peak_hour),
        "quietest_hour": quietest_hour,
        "quietest_hour_label": _hour_label(quietest_hour),
        "time_blocks": time_blocks,
        "hourly_distribution": [
            {
                "hour": h,
                "label": _hour_label(h),
                "tokens": hourly_tokens.get(h, 0),
                "sessions": hourly_sessions.get(h, 0),
                "share": round(active_hourly.get(h, 0) / total_hourly, 4) if total_hourly > 0 else 0.0,
            }
            for h in range(24)
        ],
    }

    session_shape = {
        "total_sessions": total_sessions,
        "measured_duration_sessions": len(sorted_durations),
        "median_duration_sec": round(med_dur, 1),
        "median_duration_min": round(med_dur / 60.0, 1),
        "p90_duration_sec": round(p90_dur, 1),
        "p90_duration_min": round(p90_dur / 60.0, 1),
        "max_duration_sec": round(max_dur, 1),
        "max_duration_min": round(max_dur / 60.0, 1),
        "longest_session": longest_session_meta,
        "avg_messages_per_session": round(total_messages / total_sessions, 1) if total_sessions > 0 else 0.0,
        "avg_tools_per_session": round(effective_tool_calls / total_sessions, 1) if total_sessions > 0 else 0.0,
    }

    prompt_evolution = compute_prompt_evolution(adapter_results)

    return {
        "total_tool_calls": effective_tool_calls,
        "tool_families": tool_families_list,
        "tool_family_counts": {fam: family_counts.get(fam, 0) for fam in TOOL_FAMILIES},
        "top_tools": top_tools,
        "tools_by_agent": tools_by_agent,
        "delegation": delegation,
        "cache_efficiency": cache_efficiency,
        "retry_and_errors": retry_and_errors,
        "chronotype": chronotype,
        "session_shape": session_shape,
        "prompt_evolution": prompt_evolution,
    }
