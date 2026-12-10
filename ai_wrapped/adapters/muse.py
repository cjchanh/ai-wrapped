"""Adapter for Muse Code local session index and JSONL telemetry."""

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
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("testing", ("test", "pytest", "unittest", "assert", "spec", "coverage")),
    ("debugging", ("bug", "fix", "error", "traceback", "crash", "broken", "fail")),
    ("refactor", ("refactor", "cleanup", "simplify", "rename", "extract")),
    ("architecture", ("design", "architect", "schema", "pipeline", "interface")),
    ("security", ("security", "auth", "secret", "privacy", "sanitize", "audit")),
    ("docs", ("readme", "docs", "document", "changelog", "guide")),
    ("frontend", ("html", "css", "svg", "chart", "ui", "layout", "render")),
    ("git", ("git", "commit", "branch", "merge", "diff", "rebase")),
)


def _extract_topics(text: str) -> list[str]:
    lowered = text.lower()
    found: list[str] = []
    for topic, words in _TOPIC_KEYWORDS:
        if any(w in lowered for w in words):
            found.append(topic)
    return found


def _safe_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _split_inclusive_usage(
    raw_input: int,
    raw_output: int,
    cache_read: int,
    cache_write: int,
    reasoning: int,
) -> tuple[int, int, int, int, int]:
    """Normalize inclusive OpenAI/Muse usage counters into disjoint TokenBucket fields.

    Muse logs ``input_tokens`` inclusive of ``cache_read_tokens`` (``cached_tokens``)
    and ``output_tokens`` inclusive of ``reasoning_tokens``. Subtract overlapping
    sub-buckets when the raw total is >= the sub-bucket so ``TokenBucket.total_tokens``
    matches true total tokens without double-counting.
    """
    inp = raw_input - cache_read if cache_read > 0 and raw_input >= cache_read else raw_input
    out = raw_output - reasoning if reasoning > 0 and raw_output >= reasoning else raw_output
    return (max(0, inp), max(0, out), max(0, cache_read), max(0, cache_write), max(0, reasoning))


def _infer_parent_from_path(path: Path) -> str | None:
    """Infer parent session ID from nested subagent/approval-review directory layout."""
    parent_name = path.parent.name
    grandparent_name = path.parent.parent.name if path.parent.parent != path.parent else ""
    if grandparent_name in ("subagent", "subagents", "children"):
        candidate = path.parent.parent.parent.name
        if candidate and candidate not in ("sessions", "muse"):
            return candidate
    if parent_name in ("approval-review", "subagent", "subagents", "children"):
        candidate = path.parent.parent.name
        if candidate and candidate not in ("sessions", "muse"):
            return candidate
    return None


def _is_synthetic_review_ts(ts_val: Any) -> bool:
    """Detect Muse approval-review synthetic monotonic placeholder timestamps."""
    if isinstance(ts_val, int):
        return 1780531500000000 <= ts_val < 1780531501000000
    return False


def _infer_day_from_path(path: Path) -> str:
    """Extract YYYY-MM-DD from sessions/YYYY/MM/DD/... directory structure if present."""
    parts = path.parts
    for i in range(len(parts) - 3):
        y, m, d = parts[i], parts[i + 1], parts[i + 2]
        if len(y) == 4 and len(m) == 2 and len(d) == 2 and y.isdigit() and m.isdigit() and d.isdigit():
            return f"{y}-{m}-{d}"
    return ""


def _extract_intent_text(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    for block in payload.get("refill_blocks") or []:
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(block["text"])
    if parts:
        return "\n".join(parts)
    for msg in payload.get("model_messages") or []:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
    return "\n".join(parts)


class MuseAdapter(BaseAdapter):
    """Parser for Muse Code ``session-index.db`` and ``sessions/**/*.jsonl`` logs."""

    name = "muse"
    display_name = "Muse Code"
    category = "cli"
    stability = "supported"
    description = "Parses Muse Code session-index.db, session/subagent JSONL logs, TUI history, and local tracing."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        roots = [
            base / ".local" / "share" / "muse",
            base / "Library" / "Application Support" / "muse",
            base / "AppData" / "Local" / "muse",
        ]
        paths: list[Path] = []
        for root in roots:
            paths.extend(
                [
                    root / "session-index.db",
                    root / "sessions",
                    root / "tui-history.jsonl",
                    root / "local-tracing",
                ]
            )
        return paths

    def _discover_artifacts(
        self,
        detected_paths: list[Path],
    ) -> tuple[list[Path], list[Path], list[Path], list[Path]]:
        dbs: list[Path] = []
        jsonl_files: list[Path] = []
        tui_files: list[Path] = []
        tracing_files: list[Path] = []

        seen_dbs: set[str] = set()
        seen_jsonl: set[str] = set()
        seen_tui: set[str] = set()
        seen_trace: set[str] = set()

        def _add_unique(target: list[Path], seen: set[str], p: Path) -> None:
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key not in seen:
                seen.add(key)
                target.append(p)

        def _scan_sessions_dir(sdir: Path) -> None:
            for pattern in ("*.jsonl", "*.jsonl.zst"):
                for jf in sorted(sdir.rglob(pattern)):
                    if jf.is_file():
                        _add_unique(jsonl_files, seen_jsonl, jf)

        for p in detected_paths:
            if p.is_file():
                lname = p.name.lower()
                if lname.endswith((".db", ".sqlite", ".sqlite3")):
                    _add_unique(dbs, seen_dbs, p)
                elif lname == "tui-history.jsonl":
                    _add_unique(tui_files, seen_tui, p)
                elif lname.endswith((".jsonl", ".jsonl.zst")):
                    _add_unique(jsonl_files, seen_jsonl, p)
                elif lname.endswith(".log"):
                    _add_unique(tracing_files, seen_trace, p)
            elif p.is_dir():
                lname = p.name.lower()
                if lname == "sessions":
                    _scan_sessions_dir(p)
                elif lname == "local-tracing":
                    for tf in sorted(p.rglob("*")):
                        if tf.is_file():
                            _add_unique(tracing_files, seen_trace, tf)
                else:
                    # Treat as a muse root directory or arbitrary session directory
                    cand_db = p / "session-index.db"
                    if cand_db.is_file():
                        _add_unique(dbs, seen_dbs, cand_db)
                    cand_sessions = p / "sessions"
                    if cand_sessions.is_dir():
                        _scan_sessions_dir(cand_sessions)
                    cand_tui = p / "tui-history.jsonl"
                    if cand_tui.is_file():
                        _add_unique(tui_files, seen_tui, cand_tui)
                    cand_trace = p / "local-tracing"
                    if cand_trace.is_dir():
                        for tf in sorted(cand_trace.rglob("*")):
                            if tf.is_file():
                                _add_unique(tracing_files, seen_trace, tf)
                    # Also pick up any direct jsonl files if p is a session folder itself
                    if not cand_sessions.is_dir():
                        for pattern in ("*.jsonl", "*.jsonl.zst"):
                            for jf in sorted(p.rglob(pattern)):
                                if jf.is_file() and jf.name.lower() != "tui-history.jsonl":
                                    _add_unique(jsonl_files, seen_jsonl, jf)

        return dbs, jsonl_files, tui_files, tracing_files

    def _read_session_index(
        self,
        db_path: Path,
        warnings: list[str],
    ) -> dict[str, dict[str, Any]]:
        meta: dict[str, dict[str, Any]] = {}
        try:
            with open_sqlite_ro(db_path) as con:
                tables = {
                    r[0]
                    for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                if "sessions" not in tables:
                    return meta
                cols = {r[1] for r in con.execute("PRAGMA table_info(sessions)")}
                if "session_id" not in cols:
                    return meta

                wanted = [
                    "session_id",
                    "session_log_path",
                    "workspace_root",
                    "workspace_key",
                    "provider_id",
                    "model_id",
                    "created_at_us",
                    "updated_at_us",
                    "prompt_count",
                    "status",
                    "msp_created_at_us",
                    "msp_updated_at_us",
                    "msp_last_activity_at_us",
                    "msp_turn_count",
                    "msp_fork_source_session_id",
                    "msp_provider_id",
                    "msp_model_id",
                    "msp_kind",
                    "msp_parent_session_id",
                    "msp_spawned_by_parent_session_id",
                ]
                selected = [c for c in wanted if c in cols]
                sql = "SELECT " + ", ".join(selected) + " FROM sessions"
                for row in con.execute(sql):
                    rec = {c: row[c] for c in selected}
                    sid = str(rec.get("session_id") or "").strip()
                    if sid:
                        meta[sid] = rec
        except (sqlite3.Error, OSError) as exc:
            warnings.append(f"muse_db_error:{db_path.name}:{exc.__class__.__name__}")
        return meta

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
        if not detected:
            return result

        dbs, jsonl_files, tui_files, tracing_files = self._discover_artifacts(detected)
        if not dbs and not jsonl_files and not tui_files:
            return result

        result.detected = True
        for p in dbs:
            result.source_paths.append(str(p))
        for p in jsonl_files:
            result.source_paths.append(str(p))
        for p in tui_files:
            result.source_paths.append(str(p))

        # 1. Read session-index.db metadata
        db_sessions: dict[str, dict[str, Any]] = {}
        for db_path in dbs:
            db_sessions.update(self._read_session_index(db_path, result.warnings))

        # Track cross-session parent links learned from subagent.control.* events
        bound_parents: dict[str, str] = {}
        forked_sessions = 0
        for sid, srow in db_sessions.items():
            fork_src = srow.get("msp_fork_source_session_id")
            if fork_src:
                forked_sessions += 1
                bound_parents.setdefault(sid, str(fork_src))
            parent_ref = srow.get("msp_parent_session_id") or srow.get("msp_spawned_by_parent_session_id")
            if parent_ref:
                bound_parents[sid] = str(parent_ref)

        # Aggregate telemetry across JSONL session/subagent/review files
        sessions_map: dict[str, SessionRecord] = {}
        seen_usage_ids: set[str] = set()
        raw_input_total = 0
        raw_output_total = 0
        main_model_calls = 0
        internal_attribution_calls = 0
        compaction_tokens = 0
        reminder_tokens = 0
        total_turns = 0
        providers: Counter[str] = Counter()

        date_filtered = bool(since or until)

        for jf in jsonl_files:
            fallback_sid = jf.parent.name if jf.name.startswith("session.") else jf.stem
            if fallback_sid.endswith(".jsonl"):
                fallback_sid = fallback_sid[:-6]
            inferred_parent = _infer_parent_from_path(jf)
            is_approval_review = jf.parent.name == "approval-review"
            path_day = _infer_day_from_path(jf)
            parent_db_meta = db_sessions.get(inferred_parent or "") or {}

            file_sid = fallback_sid
            file_workspace = ""
            file_model = ""
            file_provider = ""
            run_models: dict[str, str] = {}
            min_ts: float | None = None
            max_ts: float | None = None
            first_day = ""
            first_hour: int | None = None

            file_turns = 0
            file_messages = 0
            file_errors = 0
            file_tools_committed: Counter[str] = Counter()
            file_tools_effects: Counter[str] = Counter()
            file_prompt_lengths: list[int] = []
            file_prompt_topics: set[str] = set()

            mc_events: list[dict[str, Any]] = []
            gua_events: list[dict[str, Any]] = []

            # Precompute real fallback timestamp for approval-review files whose recorded_at is a synthetic counter
            review_fb_day, review_fb_hour, review_fb_epoch = ("", None, None)
            if is_approval_review:
                try:
                    review_fb_day, review_fb_hour, review_fb_epoch = parse_timestamp(jf.stat().st_mtime)
                except OSError:
                    pass
                if not review_fb_day:
                    review_fb_day, review_fb_hour, review_fb_epoch = parse_timestamp(
                        parent_db_meta.get("msp_created_at_us") or parent_db_meta.get("created_at_us")
                    )
                if not review_fb_day and path_day:
                    review_fb_day = path_day

            for obj in iter_jsonl(jf, warnings=result.warnings):
                stream = obj.get("stream")
                if isinstance(stream, dict):
                    if stream.get("id"):
                        file_sid = str(stream["id"])
                    if stream.get("kind") == "approval.review.runtime":
                        is_approval_review = True
                elif obj.get("session_id") and file_sid == fallback_sid:
                    file_sid = str(obj["session_id"])

                ts_val = obj.get("recorded_at") or obj.get("timestamp")
                if is_approval_review and _is_synthetic_review_ts(ts_val):
                    day, hour, epoch = review_fb_day, review_fb_hour, review_fb_epoch
                else:
                    day, hour, epoch = parse_timestamp(ts_val)
                if epoch is not None:
                    if min_ts is None or epoch < min_ts:
                        min_ts = epoch
                        if day:
                            first_day = day
                            first_hour = hour
                    if max_ts is None or epoch > max_ts:
                        max_ts = epoch

                pt = obj.get("payload_type")
                pl = obj.get("payload")

                # Handle Muse durable event envelope
                if isinstance(pl, dict):
                    if pt == "runtime.session.metadata":
                        rec = pl.get("record")
                        if isinstance(rec, dict):
                            if rec.get("workspace_root") and not file_workspace:
                                file_workspace = safe_workspace_name(rec["workspace_root"])
                            if rec.get("provider_id") and not file_provider:
                                file_provider = str(rec["provider_id"])

                    elif pt in ("run.model.configured", "runtime.model_reconfigure.completed"):
                        rec = pl.get("record") if isinstance(pl.get("record"), dict) else pl
                        mdl = rec.get("model_id") or rec.get("model")
                        if mdl:
                            file_model = str(mdl)
                            rs = rec.get("run_stream")
                            if isinstance(rs, dict) and rs.get("id"):
                                run_models[str(rs["id"])] = file_model
                        if rec.get("provider_id"):
                            file_provider = str(rec["provider_id"])

                    elif pt == "runtime.user_intent.accepted":
                        file_messages += 1
                        txt = _extract_intent_text(pl)
                        if txt and include_prompts:
                            file_prompt_lengths.append(len(txt))
                            file_prompt_topics.update(_extract_topics(txt))

                    elif pt == "subagent.control.child_session_bound":
                        rec = pl.get("record")
                        if isinstance(rec, dict):
                            csid = rec.get("child_session_id")
                            if csid:
                                bound_parents[str(csid)] = file_sid

                    elif pt == "subagent.control.spawn_accepted":
                        rec = pl.get("record")
                        if isinstance(rec, dict):
                            psid = rec.get("parent_session_id") or file_sid
                            sub_id = rec.get("subagent_id")
                            if sub_id and psid:
                                bound_parents.setdefault(str(sub_id), str(psid))

                    elif pt == "tool_batch.effect.started":
                        rec = pl.get("record")
                        if isinstance(rec, dict) and rec.get("tool_name"):
                            file_tools_effects[str(rec["tool_name"])] += 1

                    elif pt == "tool_batch.effect.terminal":
                        rec = pl.get("record")
                        if isinstance(rec, dict):
                            outcome = rec.get("outcome")
                            if isinstance(outcome, dict) and outcome.get("kind") in ("failed", "error", "timed_out"):
                                file_errors += 1

                    elif pt == "runtime.session" and pl.get("kind") == "run":
                        ev = pl.get("event")
                        run_id = str(pl.get("run_id") or "")
                        if isinstance(ev, dict):
                            ek = ev.get("kind")
                            if ek == "started":
                                file_turns += 1
                            elif ek == "assistant_message_committed":
                                file_messages += 1
                            elif ek == "assistant_tool_calls_committed":
                                for tc in ev.get("tool_calls") or []:
                                    if isinstance(tc, dict) and tc.get("name"):
                                        file_tools_committed[str(tc["name"])] += 1
                            elif ek == "model_failure_terminal_intent":
                                file_errors += 1
                            elif ek == "terminal":
                                if ev.get("terminal") in ("failed", "error", "aborted"):
                                    file_errors += 1
                            elif ek == "model_completed":
                                usage = ev.get("usage")
                                if isinstance(usage, dict):
                                    mdl = str(ev.get("model") or run_models.get(run_id) or file_model or "")
                                    if mdl:
                                        file_model = mdl
                                    mc_events.append(
                                        {
                                            "run_id": run_id,
                                            "day": day,
                                            "hour": hour,
                                            "model": mdl,
                                            "usage": usage,
                                        }
                                    )
                            elif ek == "goal_usage_attribution":
                                rec = ev.get("record")
                                if isinstance(rec, dict):
                                    q = rec.get("quantity")
                                    if isinstance(q, dict) and q.get("unit") == "tokens" and q.get("reported", True):
                                        gua_events.append(
                                            {
                                                "run_id": run_id,
                                                "day": day,
                                                "hour": hour,
                                                "usage_id": str(rec.get("usage_id") or ""),
                                                "family": str(rec.get("usage_family") or "provider"),
                                                "requester": str((rec.get("owner") or {}).get("requester_kind") or ""),
                                                "quantity": q,
                                            }
                                        )

                    elif pt == "runtime.session" and pl.get("kind") == "task":
                        ev = pl.get("event")
                        if isinstance(ev, dict) and ev.get("kind") in ("failed", "timed_out"):
                            file_errors += 1

                    elif pt == "turn.usage" and isinstance(pl.get("usage"), dict):
                        mdl = str(pl.get("model_id") or pl.get("model") or file_model or "")
                        if mdl:
                            file_model = mdl
                        mc_events.append(
                            {
                                "run_id": str(pl.get("run_id") or ""),
                                "day": day,
                                "hour": hour,
                                "model": mdl,
                                "usage": pl["usage"],
                            }
                        )

                    elif pt == "tool.call" and pl.get("tool_name"):
                        file_tools_committed[str(pl["tool_name"])] += 1

                # Fallback for simplified synthetic Muse JSONL shapes (e.g. top-level type="model_completed")
                elif obj.get("type") == "model_completed" and isinstance(obj.get("usage"), dict):
                    mdl = str(obj.get("model") or obj.get("model_id") or file_model or "")
                    if mdl:
                        file_model = mdl
                    mc_events.append(
                        {
                            "run_id": str(obj.get("run_id") or ""),
                            "day": day,
                            "hour": hour,
                            "model": mdl,
                            "usage": obj["usage"],
                        }
                    )

            # Enrich from session-index.db metadata (or parent metadata for approval-review / subagents)
            db_meta = db_sessions.get(file_sid) or {}
            if not file_model:
                file_model = str(
                    db_meta.get("msp_model_id")
                    or db_meta.get("model_id")
                    or parent_db_meta.get("msp_model_id")
                    or parent_db_meta.get("model_id")
                    or "unknown"
                ) or "unknown"
            if not file_workspace:
                file_workspace = safe_workspace_name(
                    db_meta.get("workspace_root")
                    or db_meta.get("workspace_key")
                    or parent_db_meta.get("workspace_root")
                    or parent_db_meta.get("workspace_key")
                )
            if not file_provider:
                file_provider = str(
                    db_meta.get("msp_provider_id")
                    or db_meta.get("provider_id")
                    or parent_db_meta.get("msp_provider_id")
                    or parent_db_meta.get("provider_id")
                    or ""
                )
            if file_provider:
                providers[file_provider] += 1

            if min_ts is None:
                d_day, d_hr, d_ep = parse_timestamp(
                    db_meta.get("msp_created_at_us") or db_meta.get("created_at_us")
                )
                if d_ep is not None:
                    min_ts = d_ep
                    first_day = d_day
                    first_hour = d_hr
            if max_ts is None:
                _, _, end_ep = parse_timestamp(
                    db_meta.get("msp_last_activity_at_us")
                    or db_meta.get("msp_updated_at_us")
                    or db_meta.get("updated_at_us")
                )
                if end_ep is not None:
                    max_ts = end_ep

            # Pair model_completed against goal_usage_attribution to avoid any double-count
            mc_keys: Counter[tuple[str, int, int]] = Counter()
            sess_bucket = TokenBucket()
            sess_event_in_range = False
            sess_model_counts: Counter[str] = Counter()

            for mc in mc_events:
                u = mc["usage"]
                raw_inp = _safe_int(u.get("input_tokens"))
                raw_out = _safe_int(u.get("output_tokens"))
                cr = max(_safe_int(u.get("cache_read_tokens")), _safe_int(u.get("cached_tokens")))
                cw = _safe_int(u.get("cache_write_tokens"))
                reas = _safe_int(u.get("reasoning_tokens"))
                mc_keys[(mc["run_id"], raw_inp, raw_out)] += 1

                ev_day = mc["day"] or first_day
                ev_hour = mc["hour"] if mc["hour"] is not None else first_hour
                if date_filtered and not in_date_range(ev_day, since, until):
                    continue
                if raw_inp == 0 and raw_out == 0 and cr == 0 and cw == 0 and reas == 0:
                    continue

                inp, out, cr_n, cw_n, reas_n = _split_inclusive_usage(raw_inp, raw_out, cr, cw, reas)
                mdl = mc["model"] or file_model or "unknown"
                ev = TokenEvent(
                    agent=self.name,
                    day=ev_day,
                    hour=ev_hour,
                    model=mdl,
                    session_id=file_sid,
                    workspace=file_workspace,
                    input_tokens=inp,
                    output_tokens=out,
                    cache_read_tokens=cr_n,
                    cache_write_tokens=cw_n,
                    reasoning_tokens=reas_n,
                )
                accumulate_event(result, ev)
                sess_bucket.add_counts(inp, out, cr_n, cw_n, reas_n)
                sess_model_counts[mdl] += ev.total_tokens
                raw_input_total += raw_inp
                raw_output_total += raw_out
                main_model_calls += 1
                sess_event_in_range = True

            # Capture unrecorded internal Muse calls (e.g. compaction & memory reminder calls)
            for ga in gua_events:
                uid = ga["usage_id"]
                if uid and uid in seen_usage_ids:
                    continue
                q = ga["quantity"]
                raw_inp = _safe_int(q.get("input_tokens"))
                raw_out = _safe_int(q.get("output_tokens"))
                cr = max(_safe_int(q.get("cache_read_tokens")), _safe_int(q.get("cached_tokens")))
                cw = _safe_int(q.get("cache_write_tokens"))
                reas = _safe_int(q.get("reasoning_tokens"))
                if raw_inp == 0 and raw_out == 0 and cr == 0 and cw == 0 and reas == 0:
                    continue
                key = (ga["run_id"], raw_inp, raw_out)
                if mc_keys[key] > 0:
                    mc_keys[key] -= 1
                    if uid:
                        seen_usage_ids.add(uid)
                    continue
                if uid:
                    seen_usage_ids.add(uid)

                ev_day = ga["day"] or first_day
                ev_hour = ga["hour"] if ga["hour"] is not None else first_hour
                if date_filtered and not in_date_range(ev_day, since, until):
                    continue

                inp, out, cr_n, cw_n, reas_n = _split_inclusive_usage(raw_inp, raw_out, cr, cw, reas)
                mdl = file_model or f"muse:{ga['family']}"
                ev = TokenEvent(
                    agent=self.name,
                    day=ev_day,
                    hour=ev_hour,
                    model=mdl,
                    session_id=file_sid,
                    workspace=file_workspace,
                    input_tokens=inp,
                    output_tokens=out,
                    cache_read_tokens=cr_n,
                    cache_write_tokens=cw_n,
                    reasoning_tokens=reas_n,
                )
                accumulate_event(result, ev)
                sess_bucket.add_counts(inp, out, cr_n, cw_n, reas_n)
                sess_model_counts[mdl] += ev.total_tokens
                raw_input_total += raw_inp
                raw_output_total += raw_out
                internal_attribution_calls += 1
                if ga["family"] == "compaction":
                    compaction_tokens += ev.total_tokens
                elif ga["requester"] == "reminder" or ga["family"] == "reminder":
                    reminder_tokens += ev.total_tokens
                sess_event_in_range = True

            # Skip session if date-filtered out and no events landed in range
            if date_filtered and not sess_event_in_range and not in_date_range(first_day, since, until):
                continue

            tools = file_tools_committed if file_tools_committed else file_tools_effects
            for tname, cnt in tools.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt

            primary_model = (
                sess_model_counts.most_common(1)[0][0]
                if sess_model_counts
                else (file_model or "unknown")
            )
            parent_sid = bound_parents.get(file_sid) or inferred_parent
            if parent_sid == file_sid:
                parent_sid = None

            duration = 0.0
            if min_ts is not None and max_ts is not None and max_ts >= min_ts:
                duration = round(max_ts - min_ts, 3)

            db_turns = _safe_int(db_meta.get("msp_turn_count") or db_meta.get("prompt_count"))
            effective_turns = file_turns or db_turns
            total_turns += effective_turns

            existing = sessions_map.get(file_sid)
            if existing is None:
                sessions_map[file_sid] = SessionRecord(
                    agent=self.name,
                    session_id=file_sid,
                    day=first_day,
                    hour=first_hour,
                    started_at=min_ts,
                    ended_at=max_ts,
                    duration_sec=duration,
                    model=primary_model,
                    workspace=file_workspace,
                    parent_session_id=parent_sid,
                    message_count=file_messages or _safe_int(db_meta.get("prompt_count")),
                    tool_call_count=sum(tools.values()),
                    tokens=sess_bucket,
                    tool_counts=dict(tools),
                    prompt_lengths=file_prompt_lengths,
                    prompt_topics=sorted(file_prompt_topics) if include_prompts else [],
                    error_count=file_errors,
                )
            else:
                existing.tokens.add(sess_bucket)
                existing.message_count += file_messages
                existing.tool_call_count += sum(tools.values())
                existing.error_count += file_errors
                existing.prompt_lengths.extend(file_prompt_lengths)
                for tname, cnt in tools.items():
                    existing.tool_counts[tname] = existing.tool_counts.get(tname, 0) + cnt
                if min_ts is not None and (existing.started_at is None or min_ts < existing.started_at):
                    existing.started_at = min_ts
                    if first_day:
                        existing.day = first_day
                        existing.hour = first_hour
                if max_ts is not None and (existing.ended_at is None or max_ts > existing.ended_at):
                    existing.ended_at = max_ts
                if existing.started_at is not None and existing.ended_at is not None:
                    existing.duration_sec = round(max(0.0, existing.ended_at - existing.started_at), 3)
                if not existing.parent_session_id and parent_sid:
                    existing.parent_session_id = parent_sid

        # 2. Include index-only DB sessions that had no JSONL file on disk
        for sid, srow in db_sessions.items():
            if sid in sessions_map:
                continue
            s_day, s_hr, s_start = parse_timestamp(
                srow.get("msp_created_at_us") or srow.get("created_at_us")
            )
            _, _, s_end = parse_timestamp(
                srow.get("msp_last_activity_at_us")
                or srow.get("msp_updated_at_us")
                or srow.get("updated_at_us")
            )
            if date_filtered and not in_date_range(s_day, since, until):
                continue
            duration = round(max(0.0, s_end - s_start), 3) if (s_start and s_end) else 0.0
            mdl = str(srow.get("msp_model_id") or srow.get("model_id") or "unknown") or "unknown"
            parent_sid = (
                bound_parents.get(sid)
                or (str(srow["msp_parent_session_id"]) if srow.get("msp_parent_session_id") else None)
                or (str(srow["msp_fork_source_session_id"]) if srow.get("msp_fork_source_session_id") else None)
            )
            turns = _safe_int(srow.get("msp_turn_count") or srow.get("prompt_count"))
            total_turns += turns
            sessions_map[sid] = SessionRecord(
                agent=self.name,
                session_id=sid,
                day=s_day,
                hour=s_hr,
                started_at=s_start,
                ended_at=s_end,
                duration_sec=duration,
                model=mdl,
                workspace=safe_workspace_name(srow.get("workspace_root") or srow.get("workspace_key")),
                parent_session_id=parent_sid,
                message_count=_safe_int(srow.get("prompt_count")),
            )

        # Backfill late-discovered parent links
        for sid, srec in sessions_map.items():
            if not srec.parent_session_id and sid in bound_parents and bound_parents[sid] != sid:
                srec.parent_session_id = bound_parents[sid]

        # 3. Count TUI history entries (metadata count only, never storing raw text)
        tui_entries = 0
        for tf in tui_files:
            try:
                with tf.open("r", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if line.strip():
                            tui_entries += 1
            except OSError:
                continue

        result.sessions = sorted(
            sessions_map.values(),
            key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id),
        )
        subagent_count = sum(1 for s in result.sessions if s.parent_session_id)
        root_count = len(result.sessions) - subagent_count

        result.extra_metrics = {
            "indexed_sessions": len(db_sessions),
            "root_sessions": root_count,
            "subagent_sessions": subagent_count,
            "forked_sessions": forked_sessions,
            "total_turns": total_turns,
            "main_model_calls": main_model_calls,
            "internal_attribution_calls": internal_attribution_calls,
            "compaction_tokens": compaction_tokens,
            "reminder_tokens": reminder_tokens,
            "raw_inclusive_input_tokens": raw_input_total,
            "raw_inclusive_output_tokens": raw_output_total,
            "providers": dict(providers),
            "tui_history_entries": tui_entries,
            "local_tracing_files": len(tracing_files),
        }
        return result
