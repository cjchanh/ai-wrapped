"""Adapter for Goose CLI/Desktop session JSONL and SQLite logs."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    in_date_range,
    iter_jsonl,
    open_sqlite_ro,
    parse_timestamp,
    quote_sqlite_ident,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("testing", ("test", "pytest", "spec", "assert")),
    ("debugging", ("bug", "fix", "error", "traceback", "fail")),
    ("refactor", ("refactor", "clean", "simplify", "rename")),
    ("architecture", ("design", "architect", "schema", "api")),
    ("security", ("security", "auth", "secret", "privacy", "audit")),
    ("docs", ("readme", "docs", "document", "guide")),
)


def _extract_topics(text: str) -> list[str]:
    lowered = text.lower()
    return [topic for topic, words in _TOPIC_KEYWORDS if any(w in lowered for w in words)]


def _safe_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in con.execute(f"PRAGMA table_info({quote_sqlite_ident(table)})")}


def _extract_goose_content(
    content: Any,
    tools: Counter[str],
    prompt_lengths: list[int],
    prompt_topics: set[str],
    role: str,
    include_prompts: bool,
) -> int:
    """Inspect Goose message content blocks and return error count increment."""
    errors = 0
    if isinstance(content, str):
        if role == "user" and content.strip() and include_prompts:
            prompt_lengths.append(len(content))
            prompt_topics.update(_extract_topics(content))
        return 0

    if not isinstance(content, list):
        return 0

    user_parts: list[str] = []
    for blk in content:
        if not isinstance(blk, dict):
            continue
        btype = str(blk.get("type") or "")
        if btype == "text" and isinstance(blk.get("text"), str):
            if role == "user":
                user_parts.append(blk["text"])
        elif btype in ("toolRequest", "tool_use", "toolCall"):
            tname = ""
            tc = blk.get("toolCall")
            if isinstance(tc, dict):
                val = tc.get("value") if isinstance(tc.get("value"), dict) else tc
                if isinstance(val, dict) and val.get("name"):
                    tname = str(val["name"])
            elif blk.get("name"):
                tname = str(blk["name"])
            if tname:
                tools[tname] += 1
        elif btype in ("toolResponse", "tool_result"):
            tr = blk.get("toolResult")
            if isinstance(tr, dict) and (
                tr.get("status") == "error" or tr.get("isError") or tr.get("error")
            ):
                errors += 1
            elif blk.get("is_error") or blk.get("isError"):
                errors += 1

    if role == "user" and user_parts:
        joined = "\n".join(user_parts).strip()
        if joined and include_prompts:
            prompt_lengths.append(len(joined))
            prompt_topics.update(_extract_topics(joined))
    return errors


class GooseAdapter(BaseAdapter):
    """Parser for Goose local JSONL sessions and SQLite sessions.db."""

    name = "goose"
    display_name = "Goose"
    category = "cli"
    stability = "experimental"
    description = "Parses Goose sessions (*.jsonl and sessions.db) across macOS, Linux, and Windows."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".local" / "share" / "goose" / "sessions",
            base / ".local" / "share" / "goose" / "sessions.db",
            base / "Library" / "Application Support" / "Block" / "goose" / "data" / "sessions",
            base / "Library" / "Application Support" / "Block" / "goose" / "data" / "sessions.db",
            base / "Library" / "Application Support" / "goose" / "sessions",
            base / "Library" / "Application Support" / "goose" / "sessions.db",
            base / ".config" / "goose" / "sessions",
            base / "AppData" / "Roaming" / "Block" / "goose" / "data" / "sessions",
            base / "AppData" / "Roaming" / "Block" / "goose" / "data" / "sessions.db",
        ]

    def _discover_artifacts(self, detected: list[Path]) -> tuple[list[Path], list[Path]]:
        jsonl_files: list[Path] = []
        dbs: list[Path] = []
        seen: set[str] = set()

        def _add(target: list[Path], p: Path) -> None:
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key not in seen:
                seen.add(key)
                target.append(p)

        for p in detected:
            if p.is_file():
                lname = p.name.lower()
                if lname.endswith((".db", ".sqlite", ".sqlite3")):
                    _add(dbs, p)
                elif lname.endswith((".jsonl", ".jsonl.zst")):
                    _add(jsonl_files, p)
            elif p.is_dir():
                for pat in ("*.jsonl", "*.jsonl.zst"):
                    for jf in sorted(p.rglob(pat)):
                        if jf.is_file():
                            _add(jsonl_files, jf)
                for pat in ("*.db", "*.sqlite"):
                    for df in sorted(p.rglob(pat)):
                        if df.is_file():
                            _add(dbs, df)

        return jsonl_files, dbs

    def _parse_jsonl_session(
        self,
        path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
    ) -> SessionRecord | None:
        date_filtered = bool(since or until)
        sid = path.stem
        if sid.endswith(".jsonl"):
            sid = sid[:-6]
        workspace = ""
        model = "unknown"
        min_ts: float | None = None
        max_ts: float | None = None
        first_day = ""
        first_hour: int | None = None

        header_inp = 0
        header_out = 0
        header_total = 0
        per_msg_events = 0

        sess_bucket = TokenBucket()
        tools: Counter[str] = Counter()
        prompt_lengths: list[int] = []
        prompt_topics: set[str] = set()
        msg_count = 0
        err_count = 0
        any_event_in_range = False

        for idx, obj in enumerate(iter_jsonl(path, warnings=result.warnings)):
            # Line 0 in Goose JSONL is often session metadata header (no "role" key)
            if idx == 0 and "role" not in obj:
                if obj.get("id") or obj.get("session_id"):
                    sid = str(obj.get("id") or obj.get("session_id"))
                if obj.get("working_dir") or obj.get("cwd"):
                    workspace = safe_workspace_name(obj.get("working_dir") or obj.get("cwd"))
                if obj.get("model") or obj.get("model_name"):
                    model = str(obj.get("model") or obj.get("model_name"))
                for ts_key in ("created_at", "timestamp", "updated_at"):
                    d, h, ep = parse_timestamp(obj.get(ts_key))
                    if ep is not None:
                        if min_ts is None or ep < min_ts:
                            min_ts = ep
                            if d:
                                first_day = d
                                first_hour = h
                        if max_ts is None or ep > max_ts:
                            max_ts = ep
                header_inp = _safe_int(
                    obj.get("accumulated_input_tokens") or obj.get("input_tokens")
                )
                header_out = _safe_int(
                    obj.get("accumulated_output_tokens") or obj.get("output_tokens")
                )
                header_total = _safe_int(
                    obj.get("accumulated_total_tokens") or obj.get("total_tokens")
                )
                continue

            msg_count += 1
            role = str(obj.get("role") or "")
            d, h, ep = parse_timestamp(obj.get("created") or obj.get("timestamp"))
            if ep is not None:
                if min_ts is None or ep < min_ts:
                    min_ts = ep
                    if d:
                        first_day = d
                        first_hour = h
                if max_ts is None or ep > max_ts:
                    max_ts = ep

            if obj.get("model") and model == "unknown":
                model = str(obj["model"])

            err_count += _extract_goose_content(
                obj.get("content"), tools, prompt_lengths, prompt_topics, role, include_prompts
            )

            usage = obj.get("usage")
            if isinstance(usage, dict):
                inp = _safe_int(usage.get("input_tokens") or usage.get("prompt_tokens") or usage.get("input"))
                out = _safe_int(usage.get("output_tokens") or usage.get("completion_tokens") or usage.get("output"))
                cr = _safe_int(usage.get("cache_read_tokens") or usage.get("cacheRead"))
                cw = _safe_int(usage.get("cache_write_tokens") or usage.get("cacheWrite"))
                reas = _safe_int(usage.get("reasoning_tokens"))
                if inp + out + cr + cw + reas > 0:
                    per_msg_events += 1
                    ev_day = d or first_day
                    ev_hour = h if h is not None else first_hour
                    if not date_filtered or in_date_range(ev_day, since, until):
                        ev = TokenEvent(
                            agent=self.name,
                            day=ev_day,
                            hour=ev_hour,
                            model=str(obj.get("model") or model),
                            session_id=sid,
                            workspace=workspace,
                            input_tokens=inp,
                            output_tokens=out,
                            cache_read_tokens=cr,
                            cache_write_tokens=cw,
                            reasoning_tokens=reas,
                        )
                        accumulate_event(result, ev)
                        sess_bucket.add_counts(inp, out, cr, cw, reas)
                        any_event_in_range = True

        if not first_day:
            try:
                first_day, first_hour, mtime = parse_timestamp(path.stat().st_mtime)
                min_ts = min_ts or mtime
                max_ts = max_ts or mtime
            except OSError:
                pass

        # Use header accumulated totals ONLY when no per-message usage events were emitted
        if per_msg_events == 0 and (header_inp > 0 or header_out > 0 or header_total > 0):
            if not date_filtered or in_date_range(first_day, since, until):
                inp = header_inp
                out = header_out
                if inp == 0 and out == 0 and header_total > 0:
                    inp = header_total
                ev = TokenEvent(
                    agent=self.name,
                    day=first_day,
                    hour=first_hour,
                    model=model,
                    session_id=sid,
                    workspace=workspace,
                    input_tokens=inp,
                    output_tokens=out,
                )
                accumulate_event(result, ev)
                sess_bucket.add_counts(inp, out, 0, 0, 0)
                any_event_in_range = True

        if date_filtered and not any_event_in_range and not in_date_range(first_day, since, until):
            return None

        for tname, cnt in tools.items():
            result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt

        dur = (
            round(max(0.0, max_ts - min_ts), 3)
            if (min_ts is not None and max_ts is not None and max_ts >= min_ts)
            else 0.0
        )
        return SessionRecord(
            agent=self.name,
            session_id=sid,
            day=first_day,
            hour=first_hour,
            started_at=min_ts,
            ended_at=max_ts,
            duration_sec=dur,
            model=model,
            workspace=workspace,
            message_count=msg_count,
            tool_call_count=sum(tools.values()),
            tokens=sess_bucket,
            tool_counts=dict(tools),
            prompt_lengths=prompt_lengths,
            prompt_topics=sorted(prompt_topics) if include_prompts else [],
            error_count=err_count,
        )

    def _parse_sqlite_db(
        self,
        db_path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
        seen_sids: set[str],
    ) -> list[SessionRecord]:
        sessions: list[SessionRecord] = []
        date_filtered = bool(since or until)
        try:
            with open_sqlite_ro(db_path) as con:
                tables = {
                    str(r[0])
                    for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                if "sessions" not in tables:
                    return sessions
                scols = _table_columns(con, "sessions")
                if "id" not in scols:
                    return sessions

                wanted = [
                    "id",
                    "working_dir",
                    "created_at",
                    "updated_at",
                    "total_tokens",
                    "input_tokens",
                    "output_tokens",
                    "accumulated_total_tokens",
                    "accumulated_input_tokens",
                    "accumulated_output_tokens",
                    "model_config_json",
                    "model",
                ]
                sel = [c for c in wanted if c in scols]
                sess_map: dict[str, SessionRecord] = {}

                sel_sql = ", ".join(quote_sqlite_ident(c) for c in sel)
                for row in con.execute(f"SELECT {sel_sql} FROM sessions"):
                    rdict = {c: row[c] for c in sel}
                    sid = str(rdict["id"])
                    if sid in seen_sids:
                        continue
                    day, hour, start_ep = parse_timestamp(rdict.get("created_at"))
                    _, _, end_ep = parse_timestamp(rdict.get("updated_at"))
                    if date_filtered and not in_date_range(day, since, until):
                        continue

                    mdl = str(rdict.get("model") or "unknown")
                    if mdl == "unknown" and isinstance(rdict.get("model_config_json"), str):
                        try:
                            mc = json.loads(rdict["model_config_json"])
                            if isinstance(mc, dict) and (mc.get("model_name") or mc.get("model")):
                                mdl = str(mc.get("model_name") or mc.get("model"))
                        except json.JSONDecodeError:
                            pass

                    inp = _safe_int(rdict.get("accumulated_input_tokens") or rdict.get("input_tokens"))
                    out = _safe_int(rdict.get("accumulated_output_tokens") or rdict.get("output_tokens"))
                    tot = _safe_int(rdict.get("accumulated_total_tokens") or rdict.get("total_tokens"))
                    if inp == 0 and out == 0 and tot > 0:
                        inp = tot

                    ws = safe_workspace_name(rdict.get("working_dir"))
                    bucket = TokenBucket()
                    if inp + out > 0:
                        ev = TokenEvent(
                            agent=self.name,
                            day=day,
                            hour=hour,
                            model=mdl,
                            session_id=sid,
                            workspace=ws,
                            input_tokens=inp,
                            output_tokens=out,
                        )
                        accumulate_event(result, ev)
                        bucket.add_counts(inp, out, 0, 0, 0)

                    dur = (
                        round(max(0.0, end_ep - start_ep), 3)
                        if (start_ep is not None and end_ep is not None and end_ep >= start_ep)
                        else 0.0
                    )
                    rec = SessionRecord(
                        agent=self.name,
                        session_id=sid,
                        day=day,
                        hour=hour,
                        started_at=start_ep,
                        ended_at=end_ep,
                        duration_sec=dur,
                        model=mdl,
                        workspace=ws,
                        tokens=bucket,
                    )
                    sess_map[sid] = rec
                    seen_sids.add(sid)

                if "messages" in tables and sess_map:
                    mcols = _table_columns(con, "messages")
                    if "session_id" in mcols and "role" in mcols:
                        content_col = "content_json" if "content_json" in mcols else ("content" if "content" in mcols else None)
                        sel_m = ["session_id", "role"] + ([content_col] if content_col else [])
                        sel_m_sql = ", ".join(quote_sqlite_ident(c) for c in sel_m)
                        for row in con.execute(f"SELECT {sel_m_sql} FROM messages"):
                            sid = str(row["session_id"])
                            srec = sess_map.get(sid)
                            if srec is None:
                                continue
                            srec.message_count += 1
                            if content_col and row[content_col]:
                                raw = row[content_col]
                                parsed: Any = raw
                                if isinstance(raw, str) and raw.lstrip().startswith(("[", "{")):
                                    try:
                                        parsed = json.loads(raw)
                                    except json.JSONDecodeError:
                                        parsed = raw
                                tctr: Counter[str] = Counter()
                                topics: set[str] = set(srec.prompt_topics)
                                srec.error_count += _extract_goose_content(
                                    parsed,
                                    tctr,
                                    srec.prompt_lengths,
                                    topics,
                                    str(row["role"] or ""),
                                    include_prompts,
                                )
                                for tname, cnt in tctr.items():
                                    srec.tool_counts[tname] = srec.tool_counts.get(tname, 0) + cnt
                                    result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt
                                srec.tool_call_count = sum(srec.tool_counts.values())
                                if include_prompts:
                                    srec.prompt_topics = sorted(topics)

                sessions.extend(sess_map.values())
        except (sqlite3.Error, OSError) as exc:
            result.warnings.append(f"goose_db_error:{db_path.name}:{exc.__class__.__name__}")
        return sessions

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
        jsonl_files, dbs = self._discover_artifacts(detected)
        if not jsonl_files and not dbs:
            return result

        result.detected = True
        sessions: list[SessionRecord] = []
        seen_sids: set[str] = set()

        for jf in jsonl_files:
            result.source_paths.append(str(jf))
            srec = self._parse_jsonl_session(jf, result, since, until, include_prompts)
            if srec is not None:
                sessions.append(srec)
                seen_sids.add(srec.session_id)

        for db_path in dbs:
            result.source_paths.append(str(db_path))
            sessions.extend(
                self._parse_sqlite_db(db_path, result, since, until, include_prompts, seen_sids)
            )

        result.sessions = sorted(
            sessions, key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id)
        )
        result.extra_metrics = {
            "jsonl_files": len(jsonl_files),
            "sqlite_dbs": len(dbs),
        }
        return result
