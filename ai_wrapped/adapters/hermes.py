"""Adapter for Hermes Agent SQLite state database."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    in_date_range,
    open_sqlite_ro,
    parse_timestamp,
    quote_sqlite_ident,
    safe_float,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("testing", ("test", "pytest", "verify", "assert", "spec")),
    ("debugging", ("bug", "fix", "error", "traceback", "fail")),
    ("refactor", ("refactor", "clean", "simplify", "rename")),
    ("architecture", ("design", "architect", "schema", "pipeline", "delegate")),
    ("security", ("security", "auth", "secret", "privacy", "audit")),
    ("docs", ("readme", "docs", "document", "summary", "report")),
    ("ops", ("cron", "daemon", "deploy", "monitor", "status", "queue")),
)


def _extract_topics(text: str) -> list[str]:
    lowered = text.lower()
    return [topic for topic, words in _TOPIC_KEYWORDS if any(w in lowered for w in words)]


def _safe_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _safe_float(value: Any) -> float:
    v = safe_float(value, default=0.0)
    return v if v is not None and v > 0 else 0.0


def _table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in con.execute(f"PRAGMA table_info({quote_sqlite_ident(table)})")}


def _parse_tool_calls_json(raw: Any) -> list[str]:
    if not raw or not isinstance(raw, str):
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    names: list[str] = []
    if isinstance(parsed, list):
        for item in parsed:
            if not isinstance(item, dict):
                continue
            fn = item.get("function")
            if isinstance(fn, dict) and fn.get("name"):
                names.append(str(fn["name"]))
            elif item.get("name"):
                names.append(str(item["name"]))
    return names


class HermesAdapter(BaseAdapter):
    """Parser for Hermes Agent ``~/.hermes/state.db`` (read-only)."""

    name = "hermes"
    display_name = "Hermes Agent"
    category = "orchestrator"
    stability = "supported"
    description = "Parses Hermes Agent state.db tables (sessions, session_model_usage, messages) with zero double-counting."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".hermes" / "state.db",
            base / ".local" / "share" / "hermes" / "state.db",
            base / "Library" / "Application Support" / "hermes" / "state.db",
            base / "AppData" / "Local" / "hermes" / "state.db",
        ]

    def _discover_dbs(self, detected: list[Path]) -> list[Path]:
        dbs: list[Path] = []
        seen: set[str] = set()
        for p in detected:
            cands: list[Path] = []
            if p.is_file():
                cands.append(p)
            elif p.is_dir():
                if (p / "state.db").is_file():
                    cands.append(p / "state.db")
                else:
                    cands.extend(sorted(p.glob("*.db")))
                    cands.extend(sorted(p.glob("*.sqlite")))
            for c in cands:
                try:
                    key = str(c.resolve())
                except OSError:
                    key = str(c)
                if key not in seen:
                    seen.add(key)
                    dbs.append(c)
        return dbs

    def scan(
        self,
        since: str | None = None,
        until: str | None = None,
        home: Path | None = None,
        extra_paths: list[Path] | None = None,
        include_prompts: bool = False,
    ) -> AdapterResult:
        result = AdapterResult(
            agent=self.name,
            display_name=self.display_name,
            category=self.category,
            stability=self.stability,
            source_type="local",
        )
        detected = self.detect(home=home, extra_paths=extra_paths)
        dbs = self._discover_dbs(detected)
        if not dbs:
            return result

        result.detected = True
        date_filtered = bool(since or until)

        sessions_out: dict[str, SessionRecord] = {}
        billing_providers: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"tokens": 0, "api_calls": 0, "estimated_cost_usd": 0.0, "actual_cost_usd": 0.0}
        )
        total_est_cost = 0.0
        total_act_cost = 0.0
        total_api_calls = 0
        sources_breakdown: Counter[str] = Counter()
        smu_sessions_count = 0
        fallback_sessions_count = 0

        for db_path in dbs:
            result.source_paths.append(str(db_path))
            try:
                with open_sqlite_ro(db_path) as con:
                    tables = {
                        str(r[0])
                        for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                    }
                    if "sessions" not in tables and "session_model_usage" not in tables:
                        continue

                    # 1. Read sessions table
                    sess_rows: dict[str, dict[str, Any]] = {}
                    if "sessions" in tables:
                        scols = _table_columns(con, "sessions")
                        wanted_s = [
                            "id",
                            "source",
                            "model",
                            "parent_session_id",
                            "started_at",
                            "ended_at",
                            "end_reason",
                            "last_activity_at",
                            "message_count",
                            "tool_call_count",
                            "input_tokens",
                            "output_tokens",
                            "cache_read_tokens",
                            "cache_write_tokens",
                            "reasoning_tokens",
                            "billing_provider",
                            "estimated_cost_usd",
                            "actual_cost_usd",
                            "api_call_count",
                            "cwd",
                            "git_repo_root",
                        ]
                        sel_s = [c for c in wanted_s if c in scols]
                        if "id" in sel_s:
                            for row in con.execute("SELECT " + ", ".join(sel_s) + " FROM sessions"):
                                rdict = {c: row[c] for c in sel_s}
                                sid = str(rdict["id"])
                                sess_rows[sid] = rdict

                    # 2. Read session_model_usage table (preferred source of truth for token/model attribution)
                    smu_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
                    if "session_model_usage" in tables:
                        ucols = _table_columns(con, "session_model_usage")
                        wanted_u = [
                            "session_id",
                            "model",
                            "billing_provider",
                            "api_call_count",
                            "input_tokens",
                            "output_tokens",
                            "cache_read_tokens",
                            "cache_write_tokens",
                            "reasoning_tokens",
                            "estimated_cost_usd",
                            "actual_cost_usd",
                            "first_seen",
                            "last_seen",
                        ]
                        sel_u = [c for c in wanted_u if c in ucols]
                        if "session_id" in sel_u:
                            for row in con.execute(
                                "SELECT " + ", ".join(sel_u) + " FROM session_model_usage"
                            ):
                                rdict = {c: row[c] for c in sel_u}
                                smu_by_session[str(rdict["session_id"])].append(rdict)

                    # 3. Process tokens: prefer session_model_usage when present, fall back to sessions
                    all_sids = list(sess_rows.keys())
                    for sid in smu_by_session:
                        if sid not in sess_rows:
                            all_sids.append(sid)

                    included_sids: set[str] = set()
                    session_buckets: dict[str, TokenBucket] = defaultdict(TokenBucket)
                    session_top_model: dict[str, Counter[str]] = defaultdict(Counter)
                    session_last_seen: dict[str, float] = {}

                    for sid in all_sids:
                        srow = sess_rows.get(sid) or {}
                        s_day, s_hour, s_start = parse_timestamp(srow.get("started_at"))
                        _, _, s_end = parse_timestamp(
                            srow.get("ended_at") or srow.get("last_activity_at")
                        )
                        workspace = safe_workspace_name(srow.get("git_repo_root") or srow.get("cwd"))
                        usage_rows = smu_by_session.get(sid) or []
                        any_event_in_range = False

                        if usage_rows:
                            smu_sessions_count += 1
                            for urow in usage_rows:
                                inp = _safe_int(urow.get("input_tokens"))
                                out = _safe_int(urow.get("output_tokens"))
                                cr = _safe_int(urow.get("cache_read_tokens"))
                                cw = _safe_int(urow.get("cache_write_tokens"))
                                reas = _safe_int(urow.get("reasoning_tokens"))
                                est_c = _safe_float(urow.get("estimated_cost_usd"))
                                act_c = _safe_float(urow.get("actual_cost_usd"))
                                api_calls = _safe_int(urow.get("api_call_count"))

                                u_day, u_hour, u_first = parse_timestamp(
                                    urow.get("first_seen") or urow.get("last_seen") or srow.get("started_at")
                                )
                                _, _, u_last = parse_timestamp(urow.get("last_seen"))
                                if u_last is not None:
                                    prev = session_last_seen.get(sid, 0.0)
                                    if u_last > prev:
                                        session_last_seen[sid] = u_last
                                if not u_day:
                                    u_day, u_hour = s_day, s_hour

                                if date_filtered and not in_date_range(u_day, since, until):
                                    continue

                                mdl = str(urow.get("model") or srow.get("model") or "unknown").strip() or "unknown"
                                bp = str(urow.get("billing_provider") or srow.get("billing_provider") or "unknown").strip() or "unknown"
                                eff_cost = act_c if act_c > 0 else (est_c if est_c > 0 else None)

                                ev = TokenEvent(
                                    agent=self.name,
                                    day=u_day,
                                    hour=u_hour,
                                    model=mdl,
                                    session_id=sid,
                                    workspace=workspace,
                                    input_tokens=inp,
                                    output_tokens=out,
                                    cache_read_tokens=cr,
                                    cache_write_tokens=cw,
                                    reasoning_tokens=reas,
                                    cost_usd=eff_cost,
                                )
                                if ev.total_tokens > 0 or eff_cost is not None:
                                    accumulate_event(result, ev)
                                    session_buckets[sid].add_counts(inp, out, cr, cw, reas)
                                    session_top_model[sid][mdl] += max(1, ev.total_tokens)
                                    any_event_in_range = True

                                total_est_cost += est_c
                                total_act_cost += act_c
                                total_api_calls += api_calls
                                bp_entry = billing_providers[bp]
                                bp_entry["tokens"] += ev.total_tokens
                                bp_entry["api_calls"] += api_calls
                                bp_entry["estimated_cost_usd"] += est_c
                                bp_entry["actual_cost_usd"] += act_c
                        else:
                            # Fallback to sessions table ONLY when session has no session_model_usage rows
                            inp = _safe_int(srow.get("input_tokens"))
                            out = _safe_int(srow.get("output_tokens"))
                            cr = _safe_int(srow.get("cache_read_tokens"))
                            cw = _safe_int(srow.get("cache_write_tokens"))
                            reas = _safe_int(srow.get("reasoning_tokens"))
                            est_c = _safe_float(srow.get("estimated_cost_usd"))
                            act_c = _safe_float(srow.get("actual_cost_usd"))
                            api_calls = _safe_int(srow.get("api_call_count"))

                            if not date_filtered or in_date_range(s_day, since, until):
                                if inp + out + cr + cw + reas > 0 or est_c > 0 or act_c > 0:
                                    fallback_sessions_count += 1
                                    mdl = str(srow.get("model") or "unknown").strip() or "unknown"
                                    bp = str(srow.get("billing_provider") or "unknown").strip() or "unknown"
                                    eff_cost = act_c if act_c > 0 else (est_c if est_c > 0 else None)
                                    ev = TokenEvent(
                                        agent=self.name,
                                        day=s_day,
                                        hour=s_hour,
                                        model=mdl,
                                        session_id=sid,
                                        workspace=workspace,
                                        input_tokens=inp,
                                        output_tokens=out,
                                        cache_read_tokens=cr,
                                        cache_write_tokens=cw,
                                        reasoning_tokens=reas,
                                        cost_usd=eff_cost,
                                    )
                                    accumulate_event(result, ev)
                                    session_buckets[sid].add_counts(inp, out, cr, cw, reas)
                                    session_top_model[sid][mdl] += max(1, ev.total_tokens)
                                    any_event_in_range = True
                                    total_est_cost += est_c
                                    total_act_cost += act_c
                                    total_api_calls += api_calls
                                    bp_entry = billing_providers[bp]
                                    bp_entry["tokens"] += ev.total_tokens
                                    bp_entry["api_calls"] += api_calls
                                    bp_entry["estimated_cost_usd"] += est_c
                                    bp_entry["actual_cost_usd"] += act_c

                        if date_filtered and not any_event_in_range and not in_date_range(s_day, since, until):
                            continue

                        included_sids.add(sid)
                        src = str(srow.get("source") or "unknown")
                        sources_breakdown[src] += 1

                        eff_end = s_end or session_last_seen.get(sid)
                        duration = (
                            round(max(0.0, eff_end - s_start), 3)
                            if (s_start is not None and eff_end is not None and eff_end >= s_start)
                            else 0.0
                        )
                        primary_model = (
                            session_top_model[sid].most_common(1)[0][0]
                            if session_top_model[sid]
                            else (str(srow.get("model") or "unknown").strip() or "unknown")
                        )
                        parent_sid = srow.get("parent_session_id")
                        err_cnt = 1 if str(srow.get("end_reason") or "").lower() in ("error", "failed", "crash") else 0

                        sessions_out[sid] = SessionRecord(
                            agent=self.name,
                            session_id=sid,
                            day=s_day,
                            hour=s_hour,
                            started_at=s_start,
                            ended_at=eff_end,
                            duration_sec=duration,
                            model=primary_model,
                            workspace=workspace,
                            parent_session_id=str(parent_sid) if parent_sid else None,
                            message_count=_safe_int(srow.get("message_count")),
                            tool_call_count=_safe_int(srow.get("tool_call_count")),
                            tokens=session_buckets[sid],
                            error_count=err_cnt,
                        )

                    # 4. Read messages table for exact tool counts, prompt lengths, durations, and errors
                    if "messages" in tables and included_sids:
                        mcols = _table_columns(con, "messages")
                        if "session_id" in mcols and "role" in mcols:
                            has_tool_name = "tool_name" in mcols
                            has_tool_calls = "tool_calls" in mcols
                            has_content = "content" in mcols
                            has_ts = "timestamp" in mcols
                            has_finish = "finish_reason" in mcols

                            select_parts = ["session_id", "role"]
                            select_parts.append("tool_name" if has_tool_name else "NULL AS tool_name")
                            select_parts.append("tool_calls" if has_tool_calls else "NULL AS tool_calls")
                            select_parts.append("finish_reason" if has_finish else "NULL AS finish_reason")
                            select_parts.append("timestamp" if has_ts else "NULL AS timestamp")
                            if has_content:
                                select_parts.append("length(content) AS content_len")
                                if include_prompts:
                                    select_parts.append(
                                        "CASE WHEN role='user' THEN substr(content, 1, 1000) ELSE NULL END AS user_snippet"
                                    )
                                else:
                                    select_parts.append("NULL AS user_snippet")
                            else:
                                select_parts.append("0 AS content_len")
                                select_parts.append("NULL AS user_snippet")

                            tool_role_counts: dict[str, Counter[str]] = defaultdict(Counter)
                            asst_tc_counts: dict[str, Counter[str]] = defaultdict(Counter)
                            msg_counts: Counter[str] = Counter()
                            msg_max_ts: dict[str, float] = {}
                            msg_min_ts: dict[str, float] = {}
                            topics_by_sid: dict[str, set[str]] = defaultdict(set)

                            sql_m = "SELECT " + ", ".join(select_parts) + " FROM messages"
                            for row in con.execute(sql_m):
                                sid = str(row["session_id"])
                                if sid not in included_sids:
                                    continue
                                srec = sessions_out[sid]
                                role = str(row["role"] or "")
                                msg_counts[sid] += 1

                                if has_ts and row["timestamp"] is not None:
                                    _, _, ep = parse_timestamp(row["timestamp"])
                                    if ep is not None:
                                        if sid not in msg_min_ts or ep < msg_min_ts[sid]:
                                            msg_min_ts[sid] = ep
                                        if sid not in msg_max_ts or ep > msg_max_ts[sid]:
                                            msg_max_ts[sid] = ep

                                if role == "tool" and row["tool_name"]:
                                    tool_role_counts[sid][str(row["tool_name"])] += 1
                                elif role == "assistant" and row["tool_calls"]:
                                    for tname in _parse_tool_calls_json(row["tool_calls"]):
                                        asst_tc_counts[sid][tname] += 1
                                elif role == "user":
                                    if include_prompts:
                                        clen = _safe_int(row["content_len"])
                                        if clen > 0:
                                            srec.prompt_lengths.append(clen)
                                        if row["user_snippet"]:
                                            topics_by_sid[sid].update(_extract_topics(str(row["user_snippet"])))

                                fr = str(row["finish_reason"] or "").lower()
                                if fr in ("error", "failed", "aborted", "content_filter"):
                                    srec.error_count += 1

                            for sid in included_sids:
                                srec = sessions_out[sid]
                                if srec.message_count == 0 and msg_counts[sid] > 0:
                                    srec.message_count = msg_counts[sid]
                                # Prefer role='tool' tool_name; fall back to assistant tool_calls to avoid double-count
                                tcounts = tool_role_counts.get(sid) or asst_tc_counts.get(sid)
                                if tcounts:
                                    srec.tool_counts = dict(tcounts)
                                    srec.tool_call_count = max(srec.tool_call_count, sum(tcounts.values()))
                                    for tname, cnt in tcounts.items():
                                        result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt
                                if include_prompts and topics_by_sid.get(sid):
                                    srec.prompt_topics = sorted(topics_by_sid[sid])
                                if srec.duration_sec <= 0.0:
                                    lo = srec.started_at if srec.started_at is not None else msg_min_ts.get(sid)
                                    hi = srec.ended_at if srec.ended_at is not None else msg_max_ts.get(sid)
                                    if lo is not None and hi is not None and hi >= lo:
                                        srec.started_at = lo
                                        srec.ended_at = hi
                                        srec.duration_sec = round(hi - lo, 3)
            except (sqlite3.Error, OSError) as exc:
                result.warnings.append(f"hermes_db_error:{db_path.name}:{exc.__class__.__name__}")

        result.sessions = sorted(
            sessions_out.values(),
            key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id),
        )
        subagent_sessions = sum(1 for s in result.sessions if s.parent_session_id)

        # Round cost floats cleanly in provider summary
        providers_clean = {
            bp: {
                "tokens": info["tokens"],
                "api_calls": info["api_calls"],
                "estimated_cost_usd": round(info["estimated_cost_usd"], 6),
                "actual_cost_usd": round(info["actual_cost_usd"], 6),
            }
            for bp, info in sorted(
                billing_providers.items(), key=lambda kv: kv[1]["tokens"], reverse=True
            )
        }

        result.extra_metrics = {
            "estimated_cost_usd": round(total_est_cost, 6),
            "actual_cost_usd": round(total_act_cost, 6),
            "api_call_count": total_api_calls,
            "subagent_sessions": subagent_sessions,
            "billing_providers": providers_clean,
            "session_sources": dict(sources_breakdown),
            "sessions_from_model_usage": smu_sessions_count,
            "sessions_from_fallback": fallback_sessions_count,
        }
        return result
