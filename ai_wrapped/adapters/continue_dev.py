"""Adapter for Continue (~/.continue/sessions and ~/.continue/dev_data)."""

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
    ("testing", ("test", "pytest", "jest", "spec", "assert")),
    ("debugging", ("bug", "fix", "error", "traceback", "fail")),
    ("refactor", ("refactor", "clean", "simplify", "rename")),
    ("architecture", ("design", "architect", "schema", "api")),
    ("security", ("security", "auth", "token", "secret", "privacy")),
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


def _strip_file_uri(raw: Any) -> str:
    if not raw:
        return ""
    s = str(raw).strip()
    if s.startswith("file://"):
        s = s[7:]
    return safe_workspace_name(s)


def _extract_message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, dict) and isinstance(blk.get("text"), str):
                parts.append(blk["text"])
            elif isinstance(blk, str):
                parts.append(blk)
        return "\n".join(parts)
    return ""


class ContinueAdapter(BaseAdapter):
    """Parser for Continue IDE extension sessions and dev_data telemetry."""

    name = "continue"
    display_name = "Continue"
    category = "ide"
    stability = "supported"
    description = "Parses Continue sessions/*.json and dev_data (tokensGenerated.jsonl, toolUsage.jsonl, devdata.sqlite)."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".continue" / "sessions",
            base / ".continue" / "dev_data",
        ]

    def _discover_artifacts(
        self,
        detected: list[Path],
    ) -> tuple[list[Path], list[Path], list[Path], list[Path], list[Path]]:
        session_jsons: list[Path] = []
        session_indexes: list[Path] = []
        token_jsonls: list[Path] = []
        tool_jsonls: list[Path] = []
        sqlite_dbs: list[Path] = []

        seen: set[str] = set()

        def _add(target: list[Path], p: Path) -> None:
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key not in seen:
                seen.add(key)
                target.append(p)

        def _scan_dir(root: Path) -> None:
            for item in sorted(root.rglob("*")):
                if not item.is_file():
                    continue
                lname = item.name.lower()
                if lname == "sessions.json":
                    _add(session_indexes, item)
                elif lname.endswith(".json") and (
                    item.parent.name == "sessions" or root.name == "sessions"
                ):
                    _add(session_jsons, item)
                elif lname == "tokensgenerated.jsonl":
                    _add(token_jsonls, item)
                elif lname == "toolusage.jsonl":
                    _add(tool_jsonls, item)
                elif lname == "devdata.sqlite" or lname.endswith(".sqlite"):
                    _add(sqlite_dbs, item)

        for p in detected:
            if p.is_file():
                lname = p.name.lower()
                if lname == "sessions.json":
                    _add(session_indexes, p)
                elif lname.endswith(".json"):
                    _add(session_jsons, p)
                elif lname == "tokensgenerated.jsonl":
                    _add(token_jsonls, p)
                elif lname == "toolusage.jsonl":
                    _add(tool_jsonls, p)
                elif lname.endswith((".sqlite", ".db")):
                    _add(sqlite_dbs, p)
            elif p.is_dir():
                _scan_dir(p)

        return session_indexes, session_jsons, token_jsonls, tool_jsonls, sqlite_dbs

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
        session_indexes, session_jsons, token_jsonls, tool_jsonls, sqlite_dbs = (
            self._discover_artifacts(detected)
        )
        if not any((session_indexes, session_jsons, token_jsonls, tool_jsonls, sqlite_dbs)):
            return result

        result.detected = True
        date_filtered = bool(since or until)
        providers: Counter[str] = Counter()

        # 1. Load sessions.json index metadata (dateCreated, workspaceDirectory)
        index_meta: dict[str, dict[str, Any]] = {}
        for idx_path in session_indexes:
            result.source_paths.append(str(idx_path))
            try:
                data = json.loads(idx_path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError) as exc:
                result.warnings.append(f"continue_index_error:{idx_path.name}:{exc.__class__.__name__}")
                continue
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("sessionId"):
                        index_meta[str(item["sessionId"])] = item

        # 2. Parse dev_data tokensGenerated.jsonl (preferred over devdata.sqlite to prevent double-counting)
        jsonl_token_events = 0
        for tf in token_jsonls:
            result.source_paths.append(str(tf))
            for obj in iter_jsonl(tf, warnings=result.warnings):
                day, hour, _ = parse_timestamp(obj.get("timestamp"))
                if date_filtered and not in_date_range(day, since, until):
                    continue
                inp = _safe_int(obj.get("promptTokens") or obj.get("input_tokens"))
                out = _safe_int(obj.get("generatedTokens") or obj.get("output_tokens"))
                cr = _safe_int(obj.get("cacheReadTokens") or obj.get("cache_read_tokens"))
                cw = _safe_int(obj.get("cacheWriteTokens") or obj.get("cache_write_tokens"))
                if inp + out + cr + cw == 0:
                    continue
                mdl = str(obj.get("model") or "unknown").strip() or "unknown"
                prov = str(obj.get("provider") or "").strip()
                ev = TokenEvent(
                    agent=self.name,
                    day=day,
                    hour=hour,
                    model=mdl,
                    session_id=str(obj.get("sessionId") or ""),
                    input_tokens=inp,
                    output_tokens=out,
                    cache_read_tokens=cr,
                    cache_write_tokens=cw,
                )
                accumulate_event(result, ev)
                jsonl_token_events += 1
                if prov:
                    providers[prov] += ev.total_tokens

        # 3. Fallback to devdata.sqlite ONLY when no tokensGenerated.jsonl events were present
        sqlite_token_events = 0
        if jsonl_token_events == 0:
            for db_path in sqlite_dbs:
                result.source_paths.append(str(db_path))
                try:
                    with open_sqlite_ro(db_path) as con:
                        tables = {
                            str(r[0])
                            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                        }
                        if "tokens_generated" not in tables:
                            continue
                        cols = {
                            str(r[1]) for r in con.execute("PRAGMA table_info(tokens_generated)")
                        }
                        wanted = [
                            "model",
                            "provider",
                            "tokens_generated",
                            "tokens_prompt",
                            "timestamp",
                        ]
                        sel = [c for c in wanted if c in cols]
                        if not sel:
                            continue
                        for row in con.execute(
                            "SELECT " + ", ".join(sel) + " FROM tokens_generated"
                        ):
                            rdict = {c: row[c] for c in sel}
                            day, hour, _ = parse_timestamp(rdict.get("timestamp"))
                            if date_filtered and not in_date_range(day, since, until):
                                continue
                            inp = _safe_int(rdict.get("tokens_prompt"))
                            out = _safe_int(rdict.get("tokens_generated"))
                            if inp + out == 0:
                                continue
                            mdl = str(rdict.get("model") or "unknown").strip() or "unknown"
                            prov = str(rdict.get("provider") or "").strip()
                            ev = TokenEvent(
                                agent=self.name,
                                day=day,
                                hour=hour,
                                model=mdl,
                                input_tokens=inp,
                                output_tokens=out,
                            )
                            accumulate_event(result, ev)
                            sqlite_token_events += 1
                            if prov:
                                providers[prov] += ev.total_tokens
                except (sqlite3.Error, OSError) as exc:
                    result.warnings.append(f"continue_db_error:{db_path.name}:{exc.__class__.__name__}")

        # 4. Parse dev_data toolUsage.jsonl (track seen toolCallIds to dedupe against sessions/*.json)
        seen_tool_call_ids: set[str] = set()
        for tuf in tool_jsonls:
            result.source_paths.append(str(tuf))
            for obj in iter_jsonl(tuf, warnings=result.warnings):
                day, _, _ = parse_timestamp(obj.get("timestamp"))
                if date_filtered and day and not in_date_range(day, since, until):
                    continue
                fn = obj.get("functionName") or obj.get("toolName") or obj.get("name")
                tcid = obj.get("toolCallId")
                if tcid:
                    seen_tool_call_ids.add(str(tcid))
                if fn:
                    tname = str(fn)
                    result.tool_counts[tname] = result.tool_counts.get(tname, 0) + 1

        # 5. Parse sessions/<uuid>.json files
        sessions: list[SessionRecord] = []
        seen_sids: set[str] = set()
        for sj in session_jsons:
            result.source_paths.append(str(sj))
            try:
                data = json.loads(sj.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError) as exc:
                result.warnings.append(f"continue_session_error:{sj.name}:{exc.__class__.__name__}")
                continue
            if not isinstance(data, dict):
                continue

            sid = str(data.get("sessionId") or sj.stem)
            seen_sids.add(sid)
            imeta = index_meta.get(sid) or {}
            ts_raw = data.get("dateCreated") or imeta.get("dateCreated")
            day, hour, started_at = parse_timestamp(ts_raw)
            if not day:
                try:
                    day, hour, started_at = parse_timestamp(sj.stat().st_mtime)
                except OSError:
                    pass
            if date_filtered and not in_date_range(day, since, until):
                continue

            workspace = _strip_file_uri(
                data.get("workspaceDirectory") or imeta.get("workspaceDirectory")
            )
            history = data.get("history")
            msg_count = 0
            err_count = 0
            sess_tools: Counter[str] = Counter()
            prompt_lengths: list[int] = []
            prompt_topics: set[str] = set()
            sess_model = "unknown"

            if isinstance(history, list):
                for item in history:
                    if not isinstance(item, dict):
                        continue
                    msg = item.get("message")
                    if isinstance(msg, dict):
                        msg_count += 1
                        role = str(msg.get("role") or "")
                        if role == "user":
                            txt = _extract_message_text(msg.get("content"))
                            if txt and include_prompts:
                                prompt_lengths.append(len(txt))
                                prompt_topics.update(_extract_topics(txt))
                        for tc in msg.get("toolCalls") or []:
                            if not isinstance(tc, dict):
                                continue
                            tcid = str(tc.get("id") or "")
                            fn = tc.get("function")
                            tname = (
                                str(fn["name"])
                                if isinstance(fn, dict) and fn.get("name")
                                else str(tc.get("name") or "")
                            )
                            if tname:
                                sess_tools[tname] += 1
                                if not tcid or tcid not in seen_tool_call_ids:
                                    result.tool_counts[tname] = result.tool_counts.get(tname, 0) + 1
                                    if tcid:
                                        seen_tool_call_ids.add(tcid)

                    for tcs in item.get("toolCallStates") or []:
                        if isinstance(tcs, dict):
                            st = str(tcs.get("status") or "").lower()
                            if st in ("errored", "error", "failed", "canceled", "cancelled"):
                                err_count += 1

                    for plog in item.get("promptLogs") or []:
                        if isinstance(plog, dict):
                            mtitle = plog.get("modelTitle") or plog.get("model")
                            if mtitle and sess_model == "unknown":
                                sess_model = str(mtitle)

            sessions.append(
                SessionRecord(
                    agent=self.name,
                    session_id=sid,
                    day=day,
                    hour=hour,
                    started_at=started_at,
                    model=sess_model,
                    workspace=workspace,
                    message_count=msg_count,
                    tool_call_count=sum(sess_tools.values()),
                    tool_counts=dict(sess_tools),
                    prompt_lengths=prompt_lengths,
                    prompt_topics=sorted(prompt_topics) if include_prompts else [],
                    error_count=err_count,
                )
            )

        # Include index-only sessions if their JSON file is absent
        for sid, imeta in index_meta.items():
            if sid in seen_sids:
                continue
            day, hour, started_at = parse_timestamp(imeta.get("dateCreated"))
            if date_filtered and not in_date_range(day, since, until):
                continue
            sessions.append(
                SessionRecord(
                    agent=self.name,
                    session_id=sid,
                    day=day,
                    hour=hour,
                    started_at=started_at,
                    workspace=_strip_file_uri(imeta.get("workspaceDirectory")),
                )
            )

        result.sessions = sorted(
            sessions, key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id)
        )
        result.extra_metrics = {
            "token_events_from_jsonl": jsonl_token_events,
            "token_events_from_sqlite": sqlite_token_events,
            "providers": dict(providers.most_common()),
        }
        return result
