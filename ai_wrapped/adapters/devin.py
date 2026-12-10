"""Devin CLI sessions.db, ATIF session logs, and ~/.devin adapter."""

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


def _day_to_sec_bounds(since: str | None, until: str | None) -> tuple[float | None, float | None]:
    since_sec: float | None = None
    until_sec: float | None = None
    if since:
        try:
            since_sec = _dt.datetime.strptime(since, "%Y-%m-%d").timestamp() - 86400.0
        except ValueError:
            pass
    if until:
        try:
            until_sec = _dt.datetime.strptime(until, "%Y-%m-%d").timestamp() + 2 * 86400.0
        except ValueError:
            pass
    return (since_sec, until_sec)


def _snippet(text: str, limit: int = 120) -> str:
    return " ".join(text.split())[:limit]


class DevinAdapter(BaseAdapter):
    name = "devin"
    display_name = "Devin CLI"
    category = "cli"
    stability = "supported"
    description = "Devin CLI sessions.db, ATIF session exports, and ~/.devin artifacts"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        return [
            base / ".local" / "share" / "devin" / "cli" / "sessions.db",
            base / ".local" / "share" / "devin",
            base / "AppData" / "Roaming" / "devin" / "cli" / "sessions.db",
            base / ".devin",
        ]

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
        devin_home_dirs: list[Path] = []
        atif_files: list[Path] = []
        seen_resolved: set[str] = set()

        for path in found:
            try:
                if path.is_file():
                    key = str(path.resolve())
                    if key in seen_resolved:
                        continue
                    seen_resolved.add(key)
                    if path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                        db_files.append(path)
                    elif path.name.endswith(".atif.json") or path.suffix.lower() == ".json":
                        atif_files.append(path)
                elif path.is_dir():
                    cand_db = path / "cli" / "sessions.db"
                    if cand_db.is_file():
                        key = str(cand_db.resolve())
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            db_files.append(cand_db)
                    if path.name == ".devin":
                        devin_home_dirs.append(path)
                    else:
                        # Extra directory: discover sessions.db or *.atif.json
                        for cand in sorted(path.glob("**/sessions.db")):
                            key = str(cand.resolve())
                            if key not in seen_resolved:
                                seen_resolved.add(key)
                                db_files.append(cand)
                        for cand in sorted(path.glob("**/*.atif.json")):
                            key = str(cand.resolve())
                            if key not in seen_resolved:
                                seen_resolved.add(key)
                                atif_files.append(cand)
            except OSError as exc:
                result.warnings.append(f"scan_error:{path.name}:{exc.__class__.__name__}")

        since_sec, until_sec = _day_to_sec_bounds(since, until)

        sessions_map: dict[str, SessionRecord] = {}
        session_model_tokens: dict[str, Counter[str]] = {}
        session_meta: dict[str, dict[str, Any]] = {}
        seen_request_ids: dict[str, tuple[int, int, int, int]] = {}
        duplicate_nodes = 0
        conflicting_rids = 0
        total_acu_cost = 0.0

        def _get_session(sid: str) -> SessionRecord:
            rec = sessions_map.get(sid)
            if rec is None:
                meta = session_meta.get(sid, {})
                rec = SessionRecord(
                    agent=self.name,
                    session_id=sid,
                    model=meta.get("model", "unknown"),
                    workspace=meta.get("workspace", ""),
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

        # 1. Primary source: Devin CLI sessions.db
        for db_path in db_files:
            try:
                with open_sqlite_ro(db_path) as con:
                    tables = {
                        r[0]
                        for r in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                    if "sessions" in tables:
                        cols = {r[1] for r in con.execute("PRAGMA table_info(sessions)").fetchall()}
                        sel = [quote_sqlite_ident("id")]
                        for c in ("working_directory", "model", "created_at", "last_activity_at", "metadata"):
                            qc = quote_sqlite_ident(c)
                            sel.append(qc if c in cols else f"NULL AS {qc}")
                        for row in con.execute(f"SELECT {', '.join(sel)} FROM sessions"):
                            sid = str(row["id"] or "")
                            if not sid or sid in session_meta:
                                continue
                            acu = 0.0
                            if row["metadata"]:
                                try:
                                    mobj = json.loads(str(row["metadata"]))
                                    if isinstance(mobj, dict):
                                        acu = _to_float(mobj.get("total_acu_cost"))
                                except json.JSONDecodeError:
                                    pass
                            session_meta[sid] = {
                                "workspace": safe_workspace_name(row["working_directory"]),
                                "model": str(row["model"] or "unknown").strip() or "unknown",
                                "created_at": row["created_at"],
                                "last_activity_at": row["last_activity_at"],
                                "acu_cost": acu,
                            }

                    if "prompt_history" in tables:
                        p_where: list[str] = ["is_shell = 0"]
                        p_params: list[Any] = []
                        if since_sec is not None:
                            p_where.append("timestamp >= ?")
                            p_params.append(since_sec)
                        if until_sec is not None:
                            p_where.append("timestamp <= ?")
                            p_params.append(until_sec)
                        try:
                            for row in con.execute(
                                "SELECT session_id, content, timestamp FROM prompt_history WHERE "
                                + " AND ".join(p_where),
                                p_params,
                            ):
                                day, hour, epoch = parse_timestamp(row["timestamp"])
                                if not in_date_range(day, since, until):
                                    continue
                                sid = str(row["session_id"] or "")
                                if not sid:
                                    continue
                                txt = str(row["content"] or "").strip()
                                if not txt:
                                    continue
                                rec = _get_session(sid)
                                _touch_ts(rec, day, hour, epoch)
                                rec.message_count += 1
                                if include_prompts:
                                    rec.prompt_lengths.append(len(txt))
                                    if len(rec.prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                        for topic in extract_prompt_topics(txt):
                                            if topic not in rec.prompt_topics and len(rec.prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                                rec.prompt_topics.append(topic)
                        except sqlite3.Error:
                            pass

                    if "message_nodes" in tables:
                        m_where = [
                            "chat_message LIKE '%metrics%'",
                            "chat_message LIKE '%input_tokens%'",
                        ]
                        m_params: list[Any] = []
                        if since_sec is not None:
                            m_where.append("created_at >= ?")
                            m_params.append(since_sec)
                        if until_sec is not None:
                            m_where.append("created_at <= ?")
                            m_params.append(until_sec)

                        # Use indexed sessions(last_activity_at) + message_nodes(session_id)
                        # to avoid full-table blob scans on windowed queries.
                        batches: list[list[str] | None] = [None]
                        if "sessions" in tables and (since_sec is not None or until_sec is not None):
                            s_clauses: list[str] = []
                            s_params: list[Any] = []
                            if since_sec is not None:
                                s_clauses.append("(last_activity_at IS NULL OR last_activity_at >= ?)")
                                s_params.append(since_sec)
                            if until_sec is not None:
                                s_clauses.append("(created_at IS NULL OR created_at <= ?)")
                                s_params.append(until_sec)
                            cand_sids = [
                                str(r[0])
                                for r in con.execute(
                                    "SELECT id FROM sessions WHERE " + " AND ".join(s_clauses),
                                    s_params,
                                ).fetchall()
                                if r[0]
                            ]
                            if not cand_sids:
                                batches = []
                            elif len(cand_sids) <= 1200:
                                batches = [
                                    cand_sids[i : i + 400] for i in range(0, len(cand_sids), 400)
                                ]

                        # Use SQLite C-side json_extract so multi-GB blobs never cross into Python.
                        for sid_batch in batches:
                            where_parts = list(m_where)
                            params = list(m_params)
                            if sid_batch is not None:
                                ph = ",".join("?" for _ in sid_batch)
                                where_parts.insert(0, f"session_id IN ({ph})")
                                params = list(sid_batch) + params
                            sql = (
                                "SELECT session_id, created_at,"
                                " json_extract(chat_message, '$.metadata') AS meta,"
                                " json_extract(chat_message, '$.tool_calls') AS tcalls"
                                " FROM message_nodes WHERE "
                                + " AND ".join(where_parts)
                            )
                            for row in con.execute(sql, params):
                                meta_raw = row["meta"]
                                if not meta_raw:
                                    continue
                                try:
                                    metadata = json.loads(meta_raw) if isinstance(meta_raw, str) else meta_raw
                                except json.JSONDecodeError:
                                    continue
                                if not isinstance(metadata, dict):
                                    continue
                                metrics = metadata.get("metrics")
                                if not isinstance(metrics, dict):
                                    continue

                                inp = _to_int(metrics.get("input_tokens"))
                                out_t = _to_int(metrics.get("output_tokens"))
                                c_read = _to_int(metrics.get("cache_read_tokens"))
                                c_write = _to_int(metrics.get("cache_creation_tokens"))
                                if inp == 0 and out_t == 0 and c_read == 0 and c_write == 0:
                                    continue

                                amounts = (inp, out_t, c_read, c_write)
                                rid = metadata.get("request_id")
                                if isinstance(rid, str) and rid:
                                    prior = seen_request_ids.get(rid)
                                    if prior is not None:
                                        if prior == amounts:
                                            duplicate_nodes += 1
                                            continue
                                        conflicting_rids += 1
                                    else:
                                        seen_request_ids[rid] = amounts

                                day, hour, epoch = parse_timestamp(
                                    metadata.get("started_generation_at") or row["created_at"]
                                )
                                if not in_date_range(day, since, until):
                                    continue

                                sid = str(row["session_id"] or "")
                                if not sid:
                                    continue
                                rec = _get_session(sid)
                                _touch_ts(rec, day, hour, epoch)
                                rec.message_count += 1

                                model = str(
                                    metadata.get("generation_model")
                                    or session_meta.get(sid, {}).get("model")
                                    or "unknown"
                                ).strip() or "unknown"

                                ev = TokenEvent(
                                    agent=self.name,
                                    day=day,
                                    hour=hour,
                                    model=model,
                                    session_id=sid,
                                    workspace=rec.workspace,
                                    input_tokens=inp,
                                    output_tokens=out_t,
                                    cache_read_tokens=c_read,
                                    cache_write_tokens=c_write,
                                )
                                accumulate_event(result, ev)
                                rec.tokens.add_counts(
                                    input_tokens=inp,
                                    output_tokens=out_t,
                                    cache_read_tokens=c_read,
                                    cache_write_tokens=c_write,
                                )
                                session_model_tokens[sid][model] += ev.total_tokens

                                # Tool calls embedded on the billed assistant node.
                                tcalls_raw = row["tcalls"]
                                if tcalls_raw:
                                    try:
                                        tcalls = json.loads(tcalls_raw) if isinstance(tcalls_raw, str) else tcalls_raw
                                    except json.JSONDecodeError:
                                        tcalls = None
                                    if isinstance(tcalls, list):
                                        for tc in tcalls:
                                            if not isinstance(tc, dict):
                                                continue
                                            fn = tc.get("function")
                                            fn_name = fn.get("name") if isinstance(fn, dict) else None
                                            tname = str(
                                                tc.get("name")
                                                or fn_name
                                                or "unknown"
                                            ).strip() or "unknown"
                                            rec.tool_counts[tname] = rec.tool_counts.get(tname, 0) + 1
                                            rec.tool_call_count += 1
                                            result.tool_counts[tname] = result.tool_counts.get(tname, 0) + 1

            except sqlite3.Error as exc:
                result.warnings.append(f"sqlite_error:{db_path.name}:{exc.__class__.__name__}")

        # 2. Secondary source: ATIF session exports (for sessions not already in sessions.db)
        atif_scanned = 0
        atif_added = 0
        for af in atif_files:
            try:
                st = af.stat()
            except OSError:
                continue
            if since_sec is not None and st.st_mtime < since_sec:
                continue
            atif_scanned += 1
            try:
                obj = json.loads(af.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(obj, dict):
                continue
            sid = str(obj.get("session_id") or af.parent.name).strip() or af.parent.name
            if sid in sessions_map:
                # Already accounted for with higher-fidelity per-turn data from sessions.db.
                continue

            steps = obj.get("steps") if isinstance(obj.get("steps"), list) else []
            first_day = ""
            first_hour: int | None = None
            first_epoch: float | None = None
            last_epoch: float | None = None
            tool_counts: Counter[str] = Counter()
            prompt_lengths: list[int] = []
            prompt_topics: list[str] = []

            for step in steps:
                if not isinstance(step, dict):
                    continue
                d, h, ep = parse_timestamp(step.get("timestamp"))
                if ep is not None:
                    if first_epoch is None or ep < first_epoch:
                        first_epoch = ep
                        first_day = d
                        first_hour = h
                    if last_epoch is None or ep > last_epoch:
                        last_epoch = ep
                if step.get("source") == "user" and isinstance(step.get("message"), str):
                    txt = step["message"].strip()
                    if txt and include_prompts:
                        prompt_lengths.append(len(txt))
                        if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                            for topic in extract_prompt_topics(txt):
                                if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                    prompt_topics.append(topic)
                tcalls = step.get("tool_calls")
                if isinstance(tcalls, list):
                    for tc in tcalls:
                        if isinstance(tc, dict):
                            tname = str(tc.get("function_name") or tc.get("name") or "unknown").strip() or "unknown"
                            tool_counts[tname] += 1

            if not first_day:
                first_day, first_hour, first_epoch = parse_timestamp(st.st_mtime)
            if not in_date_range(first_day, since, until):
                continue

            agent_info = obj.get("agent") if isinstance(obj.get("agent"), dict) else {}
            model = str(agent_info.get("model_name") or "devin").strip() or "devin"
            fm = obj.get("final_metrics") if isinstance(obj.get("final_metrics"), dict) else {}
            raw_in = _to_int(fm.get("total_prompt_tokens"))
            c_read = _to_int(fm.get("total_cached_tokens"))
            out_t = _to_int(fm.get("total_completion_tokens"))
            fresh_in = max(0, raw_in - c_read) if raw_in >= c_read else raw_in

            sess_bucket = TokenBucket()
            if fresh_in > 0 or out_t > 0 or c_read > 0:
                ev = TokenEvent(
                    agent=self.name,
                    day=first_day,
                    hour=first_hour,
                    model=model,
                    session_id=sid,
                    input_tokens=fresh_in,
                    output_tokens=out_t,
                    cache_read_tokens=c_read,
                )
                accumulate_event(result, ev)
                sess_bucket.add_counts(
                    input_tokens=fresh_in,
                    output_tokens=out_t,
                    cache_read_tokens=c_read,
                )

            for tname, tcnt in tool_counts.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + tcnt

            duration = (
                max(0.0, last_epoch - first_epoch)
                if first_epoch is not None and last_epoch is not None
                else 0.0
            )
            sessions_map[sid] = SessionRecord(
                agent=self.name,
                session_id=sid,
                day=first_day,
                hour=first_hour,
                started_at=first_epoch,
                ended_at=last_epoch or first_epoch,
                duration_sec=round(duration, 2),
                model=model,
                message_count=len(steps),
                tool_call_count=sum(tool_counts.values()),
                tokens=sess_bucket,
                tool_counts=dict(tool_counts),
                prompt_lengths=prompt_lengths,
                prompt_topics=prompt_topics,
            )
            atif_added += 1

        # Finalize sessions
        for sid, rec in sessions_map.items():
            meta = session_meta.get(sid)
            if meta:
                total_acu_cost += meta.get("acu_cost", 0.0)
            if rec.started_at is not None and rec.ended_at is not None:
                rec.duration_sec = round(max(0.0, rec.ended_at - rec.started_at), 2)
            mc = session_model_tokens.get(sid)
            if mc:
                rec.model = mc.most_common(1)[0][0]
            result.sessions.append(rec)

        plans_count = 0
        for ddir in devin_home_dirs:
            plans_dir = ddir / "plans"
            if plans_dir.is_dir():
                try:
                    plans_count += sum(1 for p in plans_dir.iterdir() if p.is_file())
                except OSError:
                    pass

        result.extra_metrics.update(
            {
                "duplicate_nodes_skipped": duplicate_nodes,
                "conflicting_request_ids": conflicting_rids,
                "atif_scanned": atif_scanned,
                "atif_added": atif_added,
                "total_acu_cost": round(total_acu_cost, 4),
                "plans_count": plans_count,
            }
        )
        return result
