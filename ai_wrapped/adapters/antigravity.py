"""Antigravity IDE / CLI local transcripts and conversation summary DB adapter."""

from __future__ import annotations

import datetime as _dt
import json
import re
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
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_MAX_FILE_BYTES = 250 * 1024 * 1024
_MAX_TOPICS_PER_SESSION = 20
_MODEL_CHANGE_MARKER = "changed setting `Model Selection` from "
_MODEL_SLUG_RE = re.compile(r"[^a-z0-9._-]+")


def _to_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _date_to_epoch(day: str) -> float | None:
    try:
        return _dt.datetime.strptime(day, "%Y-%m-%d").timestamp()
    except ValueError:
        return None


def _slug_model(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip()
    if not text or text.lower() == "none":
        return None
    slug = _MODEL_SLUG_RE.sub("-", text.lower()).strip("-")
    return slug or None


def _extract_model_selection(content: str) -> str | None:
    if _MODEL_CHANGE_MARKER not in content or " to " not in content:
        return None
    after_from = content.split(_MODEL_CHANGE_MARKER, 1)[1]
    if " to " not in after_from:
        return None
    after_to = after_from.split(" to ", 1)[1]
    first_line = after_to.splitlines()[0]
    candidate = re.split(r"\.(?:\s|$)", first_line, maxsplit=1)[0].strip("` \t\r\n")
    return _slug_model(candidate)


def _provider_bucket(model_name: str) -> str:
    low = model_name.lower()
    if low.startswith(("claude-", "gpt-oss", "anthropic")):
        return "claude"
    if low.startswith(("gemini-", "google")):
        return "gemini"
    return "other"


def _snippet(text: str, limit: int = 120) -> str:
    return " ".join(text.split())[:limit]


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                txt = item.get("text") or item.get("content")
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt.strip())
        return "\n".join(parts)
    return ""


class AntigravityAdapter(BaseAdapter):
    name = "antigravity"
    display_name = "Antigravity"
    category = "ide"
    stability = "supported"
    description = "Antigravity IDE & CLI brain transcripts and conversation summary database"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        gemini_dir = base / ".gemini"
        candidates: list[Path] = [
            gemini_dir / "antigravity" / "brain",
            gemini_dir / "antigravity" / "conversation_summaries.db",
            gemini_dir / "antigravity-cli" / "brain",
            gemini_dir / "antigravity-cli" / "conversation_summaries.db",
        ]
        # Discover any additional antigravity*/brain and summary DB variants cleanly.
        try:
            if gemini_dir.is_dir():
                for child in sorted(gemini_dir.glob("antigravity*")):
                    if child.is_dir():
                        brain = child / "brain"
                        if brain.is_dir() and brain not in candidates:
                            candidates.append(brain)
                        summary_db = child / "conversation_summaries.db"
                        if summary_db.is_file() and summary_db not in candidates:
                            candidates.append(summary_db)
        except OSError:
            pass
        return candidates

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

        since_epoch = _date_to_epoch(since) if since else None
        transcripts: list[Path] = []
        db_paths: list[Path] = []
        brain_roots: list[Path] = []
        seen_resolved: set[str] = set()

        for path in found:
            try:
                if path.is_file():
                    if path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                        db_paths.append(path)
                    elif path.suffix.lower() == ".jsonl":
                        key = str(path.resolve())
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            transcripts.append(path)
                elif path.is_dir():
                    brain_roots.append(path)
                    for tx in sorted(path.glob("*/.system_generated/logs/transcript.jsonl")):
                        try:
                            key = str(tx.resolve())
                        except OSError:
                            continue
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            transcripts.append(tx)
            except OSError as exc:
                result.warnings.append(f"scan_error:{path.name}:{exc.__class__.__name__}")

        seen_sessions: set[str] = set()
        provider_turns: Counter[str] = Counter()
        files_scanned = 0
        files_skipped_size = 0

        for tx in transcripts:
            try:
                st = tx.stat()
            except OSError:
                continue
            if st.st_size > _MAX_FILE_BYTES:
                files_skipped_size += 1
                result.warnings.append(f"size_cap:{tx.name}")
                continue
            if since_epoch is not None and st.st_mtime < (since_epoch - 86400.0):
                continue

            conv_id = tx.parents[2].name if len(tx.parents) >= 3 else tx.stem
            if conv_id in seen_sessions:
                continue

            files_scanned += 1
            parsed = self._scan_transcript(
                path=tx,
                conv_id=conv_id,
                since=since,
                until=until,
                include_prompts=include_prompts,
                warnings=result.warnings,
            )
            if parsed is None:
                continue

            sess: SessionRecord = parsed["session"]
            events: list[TokenEvent] = parsed["events"]
            if not events and sess.message_count == 0 and sess.tool_call_count == 0:
                continue
            if not events and not in_date_range(sess.day, since, until):
                continue

            seen_sessions.add(conv_id)
            for ev in events:
                accumulate_event(result, ev)
                provider_turns[_provider_bucket(ev.model)] += 1
            for tname, tcnt in sess.tool_counts.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + tcnt
            result.sessions.append(sess)

        summary_db_rows = 0
        for dbp in db_paths:
            summary_db_rows += self._scan_summary_db(
                db_path=dbp,
                seen_sessions=seen_sessions,
                result=result,
                since=since,
                until=until,
                include_prompts=include_prompts,
            )

        result.extra_metrics.update(
            {
                "brain_roots": len(brain_roots),
                "transcripts_scanned": files_scanned,
                "transcripts_skipped_size": files_skipped_size,
                "summary_db_rows": summary_db_rows,
                "provider_turns": dict(provider_turns),
            }
        )
        return result

    def _scan_transcript(
        self,
        path: Path,
        conv_id: str,
        since: str | None,
        until: str | None,
        include_prompts: bool,
        warnings: list[str],
    ) -> dict[str, Any] | None:
        current_model = "unknown"
        first_epoch: float | None = None
        last_epoch: float | None = None
        first_day = ""
        first_hour: int | None = None
        workspace = ""

        events: list[TokenEvent] = []
        sess_bucket = TokenBucket()
        tool_counts: Counter[str] = Counter()
        model_tokens: Counter[str] = Counter()
        prompt_lengths: list[int] = []
        prompt_topics: list[str] = []
        user_messages = 0
        error_count = 0

        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue

                    rec_type = obj.get("type")
                    day, hour, epoch = parse_timestamp(obj.get("created_at") or obj.get("timestamp"))

                    # Track model switches even before the date window so in-window turns get the right model.
                    if rec_type in ("USER_INPUT", "SYSTEM_MESSAGE", "GENERIC"):
                        raw_content = obj.get("content")
                        if isinstance(raw_content, str) and _MODEL_CHANGE_MARKER in raw_content:
                            switched = _extract_model_selection(raw_content)
                            if switched:
                                current_model = switched

                    if obj.get("model"):
                        mdl_val = str(obj["model"]).strip()
                        if mdl_val:
                            current_model = mdl_val

                    if not workspace and isinstance(obj.get("workspace"), str):
                        workspace = safe_workspace_name(obj["workspace"])

                    if epoch is not None and in_date_range(day, since, until):
                        if first_epoch is None or epoch < first_epoch:
                            first_epoch = epoch
                            first_day = day
                            first_hour = hour
                        if last_epoch is None or epoch > last_epoch:
                            last_epoch = epoch

                    if obj.get("status") == "ERROR" or rec_type == "ERROR":
                        if not day or in_date_range(day, since, until):
                            error_count += 1

                    if rec_type == "USER_INPUT":
                        if day and not in_date_range(day, since, until):
                            continue
                        text = _extract_text(obj.get("content"))
                        if text:
                            user_messages += 1
                            if include_prompts:
                                prompt_lengths.append(len(text))
                                if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                    for topic in extract_prompt_topics(text):
                                        if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                            prompt_topics.append(topic)
                        continue

                    if rec_type != "PLANNER_RESPONSE":
                        continue

                    if not day or not in_date_range(day, since, until):
                        continue

                    # Count tool calls emitted by the planner response.
                    tcalls = obj.get("tool_calls")
                    if isinstance(tcalls, list):
                        for tc in tcalls:
                            if isinstance(tc, dict):
                                tname = str(tc.get("name") or tc.get("tool") or "unknown").strip() or "unknown"
                                tool_counts[tname] += 1

                    inp = _to_int(obj.get("input_tokens"))
                    out = _to_int(obj.get("output_tokens"))
                    c_read = _to_int(obj.get("cache_read_tokens"))
                    c_write = _to_int(obj.get("cache_write_tokens"))
                    reasoning = _to_int(obj.get("reasoning_tokens") or obj.get("thinking_tokens"))

                    if inp == 0 and out == 0 and c_read == 0 and c_write == 0 and reasoning == 0:
                        continue

                    model = str(obj.get("model") or current_model or "unknown").strip() or "unknown"
                    ev = TokenEvent(
                        agent=self.name,
                        day=day,
                        hour=hour,
                        model=model,
                        session_id=conv_id,
                        workspace=workspace,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=c_read,
                        cache_write_tokens=c_write,
                        reasoning_tokens=reasoning,
                    )
                    events.append(ev)
                    sess_bucket.add_counts(
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=c_read,
                        cache_write_tokens=c_write,
                        reasoning_tokens=reasoning,
                    )
                    model_tokens[model] += ev.total_tokens
                    if not first_day:
                        first_day = day
                        first_hour = hour
        except OSError as exc:
            warnings.append(f"unreadable:{path.name}:{exc.__class__.__name__}")
            return None

        top_model = model_tokens.most_common(1)[0][0] if model_tokens else current_model
        duration = (
            max(0.0, last_epoch - first_epoch)
            if first_epoch is not None and last_epoch is not None
            else 0.0
        )

        session = SessionRecord(
            agent=self.name,
            session_id=conv_id,
            day=first_day,
            hour=first_hour,
            started_at=first_epoch,
            ended_at=last_epoch,
            duration_sec=round(duration, 2),
            model=top_model,
            workspace=workspace,
            message_count=user_messages + len(events),
            tool_call_count=sum(tool_counts.values()),
            tokens=sess_bucket,
            tool_counts=dict(tool_counts),
            prompt_lengths=prompt_lengths,
            prompt_topics=prompt_topics,
            error_count=error_count,
        )
        return {"session": session, "events": events}

    def _scan_summary_db(
        self,
        db_path: Path,
        seen_sessions: set[str],
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
    ) -> int:
        try:
            if db_path.stat().st_size == 0:
                return 0
        except OSError:
            return 0

        rows_found = 0
        try:
            with open_sqlite_ro(db_path) as con:
                tables = [
                    r[0]
                    for r in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                ]
                for tbl in tables:
                    if tbl.startswith("sqlite_"):
                        continue
                    q_tbl = quote_sqlite_ident(tbl)
                    cols = [
                        r[1]
                        for r in con.execute(f"PRAGMA table_info({q_tbl})").fetchall()
                    ]
                    col_set = {c.lower(): c for c in cols}
                    id_col = (
                        col_set.get("conversation_id")
                        or col_set.get("conversationid")
                        or col_set.get("session_id")
                        or col_set.get("id")
                    )
                    ts_col = (
                        col_set.get("updated_at")
                        or col_set.get("updatedat")
                        or col_set.get("created_at")
                        or col_set.get("createdat")
                        or col_set.get("timestamp")
                    )
                    if not id_col or not ts_col:
                        continue
                    for row in con.execute(f"SELECT * FROM {q_tbl}"):
                        rows_found += 1
                        sid = str(row[id_col] or "").strip()
                        if not sid or sid in seen_sessions:
                            continue
                        day, hour, epoch = parse_timestamp(row[ts_col])
                        if not in_date_range(day, since, until):
                            continue

                        model = "unknown"
                        for mk in ("model", "model_name", "modelid"):
                            if mk in col_set and row[col_set[mk]]:
                                model = str(row[col_set[mk]]).strip()
                                break
                        workspace = ""
                        for wk in ("workspace", "directory", "cwd"):
                            if wk in col_set and row[col_set[wk]]:
                                workspace = safe_workspace_name(str(row[col_set[wk]]))
                                break

                        inp = _to_int(row[col_set["input_tokens"]]) if "input_tokens" in col_set else 0
                        out = _to_int(row[col_set["output_tokens"]]) if "output_tokens" in col_set else 0
                        c_read = _to_int(row[col_set["cache_read_tokens"]]) if "cache_read_tokens" in col_set else 0
                        bucket = TokenBucket(input_tokens=inp, output_tokens=out, cache_read_tokens=c_read)

                        if bucket.total_tokens > 0:
                            accumulate_event(
                                result,
                                TokenEvent(
                                    agent=self.name,
                                    day=day,
                                    hour=hour,
                                    model=model,
                                    session_id=sid,
                                    workspace=workspace,
                                    input_tokens=inp,
                                    output_tokens=out,
                                    cache_read_tokens=c_read,
                                ),
                            )

                        topics: list[str] = []
                        if include_prompts:
                            for tk in ("title", "summary", "tldr"):
                                if tk in col_set and row[col_set[tk]]:
                                    for topic in extract_prompt_topics(str(row[col_set[tk]])):
                                        if topic not in topics:
                                            topics.append(topic)
                                    break

                        seen_sessions.add(sid)
                        result.sessions.append(
                            SessionRecord(
                                agent=self.name,
                                session_id=sid,
                                day=day,
                                hour=hour,
                                started_at=epoch,
                                ended_at=epoch,
                                model=model,
                                workspace=workspace,
                                tokens=bucket,
                                prompt_topics=topics,
                            )
                        )
        except sqlite3.Error as exc:
            result.warnings.append(f"sqlite_error:{db_path.name}:{exc.__class__.__name__}")
        return rows_found
