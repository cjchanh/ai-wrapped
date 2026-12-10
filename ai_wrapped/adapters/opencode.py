"""OpenCode SQLite database adapter (supports legacy v1 and v2 tables)."""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    extract_prompt_topics,
    in_date_range,
    open_sqlite_ro,
    parse_timestamp,
    quote_sqlite_ident,
    safe_float,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_MAX_TOPICS_PER_SESSION = 20


def _to_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> float:
    out = safe_float(value, default=0.0)
    return out if out is not None else 0.0


def _day_to_ms_bounds(since: str | None, until: str | None) -> tuple[int | None, int | None]:
    since_ms: int | None = None
    until_ms: int | None = None
    if since:
        try:
            dt = _dt.datetime.strptime(since, "%Y-%m-%d")
            since_ms = int((dt.timestamp() - 86400.0) * 1000)
        except ValueError:
            pass
    if until:
        try:
            dt = _dt.datetime.strptime(until, "%Y-%m-%d")
            until_ms = int((dt.timestamp() + 2 * 86400.0) * 1000)
        except ValueError:
            pass
    return (since_ms, until_ms)


def _snippet(text: str, limit: int = 120) -> str:
    return " ".join(text.split())[:limit]


def _parse_model_fields(
    model_json: str | None,
    provider_id: str | None,
    model_id: str | None,
) -> tuple[str, str]:
    """Return (provider, full_model_label)."""
    prov = str(provider_id or "").strip()
    mid = str(model_id or "").strip()
    if model_json:
        try:
            mobj = json.loads(model_json)
            if isinstance(mobj, dict):
                prov = str(mobj.get("providerID") or prov).strip()
                mid = str(mobj.get("id") or mobj.get("modelID") or mid).strip()
            elif isinstance(mobj, str) and mobj.strip():
                mid = mobj.strip()
        except json.JSONDecodeError:
            pass
    if prov and mid:
        return (prov, f"{prov}/{mid}")
    if mid:
        return (prov or "unknown", mid)
    return (prov or "unknown", "unknown")


class OpenCodeAdapter(BaseAdapter):
    name = "opencode"
    display_name = "OpenCode"
    category = "cli"
    stability = "supported"
    description = "OpenCode local SQLite database (v1 and v2 session/message/part schemas)"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        return [base / ".local" / "share" / "opencode" / "opencode.db"]

    def scan(
        self,
        since: str | None = None,
        until: str | None = None,
        home: Path | None = None,
        extra_paths: list[Path] | None = None,
        include_prompts: bool = False,
    ) -> AdapterResult:
        found = self.detect(home=home, extra_paths=extra_paths)
        result = AdapterResult(
            agent=self.name,
            display_name=self.display_name,
            category=self.category,
            stability=self.stability,
            source_type="local",
            detected=bool(found),
            source_paths=[str(p) for p in found],
        )
        if not found:
            return result

        db_files: list[Path] = []
        seen_resolved: set[str] = set()
        for p in found:
            try:
                if p.is_file():
                    key = str(p.resolve())
                    if key not in seen_resolved:
                        seen_resolved.add(key)
                        db_files.append(p)
                elif p.is_dir():
                    for cand in sorted(p.glob("*.db")):
                        key = str(cand.resolve())
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            db_files.append(cand)
            except OSError:
                continue

        since_ms, until_ms = _day_to_ms_bounds(since, until)
        seen_msg_ids: set[str] = set()
        seen_tool_keys: set[str] = set()
        cost_by_provider: dict[str, float] = {}
        events_by_provider: Counter[str] = Counter()
        total_cost_usd = 0.0
        subagent_sessions = 0

        sessions_map: dict[str, SessionRecord] = {}
        session_model_tokens: dict[str, Counter[str]] = {}
        session_meta: dict[str, dict[str, Any]] = {}

        def _get_session(sid: str) -> SessionRecord:
            rec = sessions_map.get(sid)
            if rec is None:
                meta = session_meta.get(sid, {})
                rec = SessionRecord(
                    agent=self.name,
                    session_id=sid,
                    workspace=meta.get("workspace", ""),
                    parent_session_id=meta.get("parent_id"),
                )
                sessions_map[sid] = rec
                session_model_tokens[sid] = Counter()
            return rec

        def _touch_ts(rec: SessionRecord, day: str, hour: int | None, epoch: float | None) -> None:
            if epoch is not None:
                if rec.started_at is None or epoch < rec.started_at:
                    rec.started_at = epoch
                    rec.day = day
                    rec.hour = hour
                if rec.ended_at is None or epoch > rec.ended_at:
                    rec.ended_at = epoch
            elif not rec.day and day:
                rec.day = day
                rec.hour = hour

        for db_path in db_files:
            try:
                with open_sqlite_ro(db_path) as con:
                    tables = {
                        r[0]
                        for r in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }

                    # 1. Load session metadata from session_v2 then legacy session.
                    for tbl in ("session_v2", "session"):
                        if tbl not in tables:
                            continue
                        q_tbl = quote_sqlite_ident(tbl)
                        cols = {
                            r[1] for r in con.execute(f"PRAGMA table_info({q_tbl})").fetchall()
                        }
                        sel_cols = ["id"]
                        for c in ("parent_id", "directory", "title", "time_created", "time_updated"):
                            sel_cols.append(c if c in cols else f"NULL AS {c}")
                        try:
                            for row in con.execute(f"SELECT {', '.join(sel_cols)} FROM {q_tbl}"):
                                sid = str(row["id"] or "")
                                if not sid or sid in session_meta:
                                    continue
                                session_meta[sid] = {
                                    "parent_id": str(row["parent_id"]) if row["parent_id"] else None,
                                    "workspace": safe_workspace_name(row["directory"]),
                                    "title": str(row["title"] or ""),
                                    "time_created": row["time_created"],
                                    "time_updated": row["time_updated"],
                                }
                        except sqlite3.Error as exc:
                            result.warnings.append(f"table_error:{tbl}:{exc.__class__.__name__}")

                    # 2. Load messages: session_message (v2) wins over legacy message by id.
                    msg_queries: list[tuple[str, str, list[Any]]] = []
                    time_clauses: list[str] = []
                    time_params: list[Any] = []
                    if since_ms is not None:
                        since_sec = since_ms // 1000
                        time_clauses.append(
                            "(typeof(time_created) != 'integer' OR time_created >= ? OR (time_created < 100000000000 AND time_created >= ?))"
                        )
                        time_params.extend([since_ms, since_sec])
                    if until_ms is not None:
                        until_sec = until_ms // 1000
                        time_clauses.append(
                            "(typeof(time_created) != 'integer' OR time_created <= ? OR (time_created < 100000000000 AND time_created <= ?))"
                        )
                        time_params.extend([until_ms, until_sec])
                    where_time = (" AND " + " AND ".join(time_clauses)) if time_clauses else ""

                    if "session_message" in tables:
                        msg_queries.append(
                            (
                                "session_message",
                                (
                                    "SELECT id, session_id, type AS msg_type, time_created,"
                                    " json_extract(data, '$.tokens') AS tokens_json,"
                                    " json_extract(data, '$.cost') AS cost_val,"
                                    " json_extract(data, '$.model') AS model_json,"
                                    " json_extract(data, '$.providerID') AS provider_id,"
                                    " json_extract(data, '$.modelID') AS model_id,"
                                    " json_extract(data, '$.path.cwd') AS cwd_val,"
                                    " json_extract(data, '$.text') AS user_text,"
                                    " json_extract(data, '$.error') AS err_val"
                                    " FROM session_message"
                                    " WHERE type IN ('user', 'assistant')"
                                    + where_time
                                ),
                                list(time_params),
                            )
                        )
                    if "message" in tables:
                        msg_queries.append(
                            (
                                "message",
                                (
                                    "SELECT id, session_id,"
                                    " json_extract(data, '$.role') AS msg_type,"
                                    " time_created,"
                                    " json_extract(data, '$.tokens') AS tokens_json,"
                                    " json_extract(data, '$.cost') AS cost_val,"
                                    " json_extract(data, '$.model') AS model_json,"
                                    " json_extract(data, '$.providerID') AS provider_id,"
                                    " json_extract(data, '$.modelID') AS model_id,"
                                    " json_extract(data, '$.path.cwd') AS cwd_val,"
                                    " json_extract(data, '$.text') AS user_text,"
                                    " json_extract(data, '$.error') AS err_val"
                                    " FROM message"
                                    " WHERE 1=1"
                                    + where_time
                                ),
                                list(time_params),
                            )
                        )

                    for tbl_name, sql, params in msg_queries:
                        try:
                            cursor = con.execute(sql, params)
                        except sqlite3.Error as exc:
                            result.warnings.append(f"query_error:{tbl_name}:{exc.__class__.__name__}")
                            continue
                        for row in cursor:
                            mid = str(row["id"] or "")
                            if mid:
                                if mid in seen_msg_ids:
                                    continue
                                seen_msg_ids.add(mid)

                            day, hour, epoch = parse_timestamp(row["time_created"])
                            if not in_date_range(day, since, until):
                                continue

                            sid = str(row["session_id"] or "")
                            if not sid:
                                continue
                            rec = _get_session(sid)
                            _touch_ts(rec, day, hour, epoch)
                            if not rec.workspace and row["cwd_val"]:
                                rec.workspace = safe_workspace_name(str(row["cwd_val"]))

                            mtype = str(row["msg_type"] or "").lower()
                            if mtype == "user":
                                rec.message_count += 1
                                utxt = row["user_text"]
                                if isinstance(utxt, str) and utxt.strip():
                                    stripped = utxt.strip()
                                    if include_prompts:
                                        rec.prompt_lengths.append(len(stripped))
                                        if len(rec.prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                            for topic in extract_prompt_topics(stripped):
                                                if topic not in rec.prompt_topics and len(rec.prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                                    rec.prompt_topics.append(topic)
                                continue

                            if mtype != "assistant":
                                continue

                            rec.message_count += 1
                            if row["err_val"]:
                                rec.error_count += 1

                            tok_raw = row["tokens_json"]
                            if not tok_raw:
                                continue
                            try:
                                tok = json.loads(tok_raw) if isinstance(tok_raw, str) else tok_raw
                            except json.JSONDecodeError:
                                continue
                            if not isinstance(tok, dict):
                                continue

                            cache = tok.get("cache")
                            if not isinstance(cache, dict):
                                cache = {}
                            fresh = _to_int(tok.get("input"))
                            out_t = _to_int(tok.get("output"))
                            reasoning = _to_int(tok.get("reasoning"))
                            c_read = _to_int(cache.get("read"))
                            c_write = _to_int(cache.get("write"))

                            if fresh == 0 and out_t == 0 and reasoning == 0 and c_read == 0 and c_write == 0:
                                continue

                            provider, model_label = _parse_model_fields(
                                row["model_json"], row["provider_id"], row["model_id"]
                            )
                            cost_val = _to_float(row["cost_val"])
                            total_cost_usd += cost_val
                            cost_by_provider[provider] = cost_by_provider.get(provider, 0.0) + cost_val
                            events_by_provider[provider] += 1

                            ev = TokenEvent(
                                agent=self.name,
                                day=day,
                                hour=hour,
                                model=model_label,
                                session_id=sid,
                                workspace=rec.workspace,
                                input_tokens=fresh,
                                output_tokens=out_t,
                                cache_read_tokens=c_read,
                                cache_write_tokens=c_write,
                                reasoning_tokens=reasoning,
                                cost_usd=cost_val if cost_val > 0 else None,
                            )
                            accumulate_event(result, ev)
                            rec.tokens.add_counts(
                                input_tokens=fresh,
                                output_tokens=out_t,
                                cache_read_tokens=c_read,
                                cache_write_tokens=c_write,
                                reasoning_tokens=reasoning,
                            )
                            session_model_tokens[sid][model_label] += ev.total_tokens

                    # 3. Extract tool calls from session_part (v2) then legacy part.
                    if "session_part" in tables:
                        sql_sp = (
                            "SELECT session_id, message_id, ordinal, call_id, time_created,"
                            " json_extract(data, '$.name') AS tname,"
                            " json_extract(data, '$.tool') AS ttool,"
                            " json_extract(data, '$.state.status') AS tstatus"
                            " FROM session_part WHERE type = 'tool'"
                            + where_time
                        )
                        try:
                            for row in con.execute(sql_sp, list(time_params)):
                                day, hour, epoch = parse_timestamp(row["time_created"])
                                if not in_date_range(day, since, until):
                                    continue
                                sid = str(row["session_id"] or "")
                                if not sid:
                                    continue
                                tkey = str(row["call_id"] or f"{sid}:{row['message_id']}:{row['ordinal']}")
                                if tkey in seen_tool_keys:
                                    continue
                                seen_tool_keys.add(tkey)
                                tname = str(row["tname"] or row["ttool"] or "unknown").strip() or "unknown"
                                rec = _get_session(sid)
                                _touch_ts(rec, day, hour, epoch)
                                rec.tool_counts[tname] = rec.tool_counts.get(tname, 0) + 1
                                rec.tool_call_count += 1
                                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + 1
                                if str(row["tstatus"] or "").lower() == "error":
                                    rec.error_count += 1
                        except sqlite3.Error as exc:
                            result.warnings.append(f"part_error:session_part:{exc.__class__.__name__}")

                    if "part" in tables:
                        sql_p = (
                            "SELECT id, session_id, message_id, time_created,"
                            " json_extract(data, '$.type') AS ptype,"
                            " json_extract(data, '$.callID') AS call_id,"
                            " json_extract(data, '$.tool') AS ttool,"
                            " json_extract(data, '$.name') AS tname,"
                            " json_extract(data, '$.state.status') AS tstatus"
                            " FROM part WHERE data LIKE '%\"tool\"%'"
                            + where_time
                        )
                        try:
                            for row in con.execute(sql_p, list(time_params)):
                                if row["ptype"] != "tool":
                                    continue
                                day, hour, epoch = parse_timestamp(row["time_created"])
                                if not in_date_range(day, since, until):
                                    continue
                                sid = str(row["session_id"] or "")
                                if not sid:
                                    continue
                                tkey = str(row["call_id"] or row["id"])
                                if tkey in seen_tool_keys:
                                    continue
                                seen_tool_keys.add(tkey)
                                tname = str(row["ttool"] or row["tname"] or "unknown").strip() or "unknown"
                                rec = _get_session(sid)
                                _touch_ts(rec, day, hour, epoch)
                                rec.tool_counts[tname] = rec.tool_counts.get(tname, 0) + 1
                                rec.tool_call_count += 1
                                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + 1
                                if str(row["tstatus"] or "").lower() == "error":
                                    rec.error_count += 1
                        except sqlite3.Error as exc:
                            result.warnings.append(f"part_error:part:{exc.__class__.__name__}")

            except sqlite3.Error as exc:
                result.warnings.append(f"sqlite_error:{db_path.name}:{exc.__class__.__name__}")

        for sid, rec in sessions_map.items():
            if rec.started_at is not None and rec.ended_at is not None:
                rec.duration_sec = round(max(0.0, rec.ended_at - rec.started_at), 2)
            mc = session_model_tokens.get(sid)
            if mc:
                rec.model = mc.most_common(1)[0][0]
            if rec.parent_session_id:
                subagent_sessions += 1
            result.sessions.append(rec)

        result.extra_metrics.update(
            {
                "total_cost_usd": round(total_cost_usd, 4),
                "cost_by_provider": {
                    p: round(v, 4)
                    for p, v in sorted(cost_by_provider.items(), key=lambda kv: (-kv[1], kv[0]))
                },
                "events_by_provider": dict(
                    sorted(events_by_provider.items(), key=lambda kv: (-kv[1], kv[0]))
                ),
                "subagent_sessions": subagent_sessions,
            }
        )
        return result
