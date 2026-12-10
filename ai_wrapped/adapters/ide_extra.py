"""Ecosystem IDE and CLI agent adapters (Zed, Windsurf, Copilot, Kiro, Crush, Factory)."""

from __future__ import annotations

import json
import math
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
    ("testing", ("test", "pytest", "jest", "spec", "assert")),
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


def _safe_float(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        v = float(str(value).strip().lstrip("$").replace(",", ""))
        return v if math.isfinite(v) and v > 0 else None
    except ValueError:
        return None


def _extract_usage_dict(obj: dict[str, Any]) -> tuple[int, int, int, int, int, float | None]:
    """Extract normalized token counts and optional cost from a flexible usage dict."""
    u = (
        obj.get("usage")
        or obj.get("token_usage")
        or obj.get("tokenUsage")
        or obj.get("tokens")
        or obj
    )
    if not isinstance(u, dict):
        u = obj

    inp = _safe_int(
        u.get("input_tokens")
        or u.get("prompt_tokens")
        or u.get("promptTokens")
        or u.get("inputTokens")
        or u.get("tokensIn")
        or u.get("input")
    )
    out = _safe_int(
        u.get("output_tokens")
        or u.get("completion_tokens")
        or u.get("completionTokens")
        or u.get("outputTokens")
        or u.get("tokensOut")
        or u.get("output")
    )
    cr = _safe_int(
        u.get("cache_read_tokens")
        or u.get("cacheReadTokens")
        or u.get("cacheRead")
        or u.get("cache_read_input_tokens")
        or u.get("cached_tokens")
        or u.get("cacheReads")
    )
    cw = _safe_int(
        u.get("cache_write_tokens")
        or u.get("cacheWriteTokens")
        or u.get("cacheWrite")
        or u.get("cache_creation_input_tokens")
        or u.get("cacheWrites")
    )
    reas = _safe_int(
        u.get("reasoning_tokens")
        or u.get("reasoningTokens")
        or u.get("thinking_tokens")
        or u.get("thoughts")
    )
    if inp == 0 and out == 0 and cr == 0 and cw == 0 and reas == 0:
        tot = _safe_int(u.get("total_tokens") or u.get("totalTokens"))
        if tot > 0:
            inp = tot

    cost_raw = u.get("cost_usd") if u.get("cost_usd") is not None else u.get("cost")
    if cost_raw is None:
        cost_raw = obj.get("cost_usd") if obj.get("cost_usd") is not None else obj.get("cost")
    if isinstance(cost_raw, dict):
        cost = _safe_float(cost_raw.get("total") or cost_raw.get("usd"))
    else:
        cost = _safe_float(cost_raw)

    return (inp, out, cr, cw, reas, cost)


def _extract_model_name(obj: dict[str, Any], fallback: str = "unknown") -> str:
    for key in ("model", "model_id", "modelId", "model_name", "modelName", "selectedModel"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            nested = val.get("model") or val.get("id") or val.get("name")
            if isinstance(nested, str) and nested.strip():
                return nested.strip()
    return fallback


def _extract_tools_from_obj(obj: dict[str, Any], tools: Counter[str]) -> None:
    for key in ("tool_calls", "toolCalls", "tool_uses", "toolUses"):
        arr = obj.get(key)
        if not isinstance(arr, list):
            continue
        for tc in arr:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            if isinstance(fn, dict) and fn.get("name"):
                tools[str(fn["name"])] += 1
            elif tc.get("name"):
                tools[str(tc["name"])] += 1
            elif tc.get("tool"):
                tools[str(tc["tool"])] += 1
    content = obj.get("content") or obj.get("parts")
    if isinstance(content, list):
        for blk in content:
            if not isinstance(blk, dict):
                continue
            if blk.get("type") in ("tool_use", "toolCall", "tool_call", "functionCall"):
                tname = blk.get("name") or blk.get("tool")
                if tname:
                    tools[str(tname)] += 1


def _extract_text(content: Any) -> str:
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
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


class _DefensiveArtifactAdapter(BaseAdapter):
    """Reusable defensive parser for JSON, JSONL, and SQLite agent artifacts."""

    stability = "experimental"
    artifact_extensions: tuple[str, ...] = (".json", ".jsonl", ".jsonl.zst", ".db", ".sqlite", ".sqlite3")

    def _discover_artifacts(self, detected: list[Path]) -> tuple[list[Path], list[Path], list[Path]]:
        jsonl_files: list[Path] = []
        json_files: list[Path] = []
        sqlite_dbs: list[Path] = []
        seen: set[str] = set()

        def _classify(p: Path) -> None:
            if not p.is_file():
                return
            lname = p.name.lower()
            # Skip obvious non-session config / package / lock files
            if lname in ("settings.json", "config.json", "package.json", "tsconfig.json", "mcp.json"):
                return
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key in seen:
                return
            if lname.endswith((".jsonl", ".jsonl.zst")):
                seen.add(key)
                jsonl_files.append(p)
            elif lname.endswith((".db", ".sqlite", ".sqlite3")):
                seen.add(key)
                sqlite_dbs.append(p)
            elif lname.endswith((".json", ".chat")):
                seen.add(key)
                json_files.append(p)

        for p in detected:
            if p.is_file():
                _classify(p)
            elif p.is_dir():
                try:
                    for item in sorted(p.rglob("*")):
                        if item.is_file():
                            _classify(item)
                except OSError:
                    continue

        return jsonl_files, json_files, sqlite_dbs

    def _parse_jsonl_file(
        self,
        path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
    ) -> tuple[SessionRecord | None, float]:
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

        sess_bucket = TokenBucket()
        tools: Counter[str] = Counter()
        prompt_lengths: list[int] = []
        prompt_topics: set[str] = set()
        msg_count = 0
        err_count = 0
        total_cost = 0.0
        any_event_in_range = False
        saw_records = False

        for obj in iter_jsonl(path, warnings=result.warnings):
            saw_records = True
            if obj.get("session_id") or obj.get("sessionId"):
                sid = str(obj.get("session_id") or obj.get("sessionId"))
            if not workspace and (obj.get("cwd") or obj.get("workspace") or obj.get("working_dir")):
                workspace = safe_workspace_name(
                    obj.get("cwd") or obj.get("workspace") or obj.get("working_dir")
                )
            mdl = _extract_model_name(obj, model)
            if mdl != "unknown":
                model = mdl

            ts_raw = (
                obj.get("timestamp")
                or obj.get("created_at")
                or obj.get("createdAt")
                or obj.get("ts")
                or obj.get("time")
            )
            day, hour, epoch = parse_timestamp(ts_raw)
            if epoch is not None:
                if min_ts is None or epoch < min_ts:
                    min_ts = epoch
                    if day:
                        first_day = day
                        first_hour = hour
                if max_ts is None or epoch > max_ts:
                    max_ts = epoch

            role = str(obj.get("role") or (obj.get("message") or {}).get("role") if isinstance(obj.get("message"), dict) else obj.get("role") or "")
            if role:
                msg_count += 1
            if role == "user":
                txt = _extract_text(
                    obj.get("content")
                    or (obj.get("message", {}).get("content") if isinstance(obj.get("message"), dict) else None)
                    or obj.get("prompt")
                )
                if txt:
                    prompt_lengths.append(len(txt))
                    if include_prompts:
                        prompt_topics.update(_extract_topics(txt))

            _extract_tools_from_obj(obj, tools)
            if isinstance(obj.get("message"), dict):
                _extract_tools_from_obj(obj["message"], tools)
            if obj.get("error") or obj.get("is_error") or obj.get("isError"):
                err_count += 1

            inp, out, cr, cw, reas, cost = _extract_usage_dict(obj)
            if inp == 0 and out == 0 and cr == 0 and cw == 0 and reas == 0 and isinstance(obj.get("message"), dict):
                inp, out, cr, cw, reas, cost = _extract_usage_dict(obj["message"])

            if inp + out + cr + cw + reas > 0 or cost is not None:
                ev_day = day or first_day
                ev_hour = hour if hour is not None else first_hour
                if not date_filtered or in_date_range(ev_day, since, until):
                    ev = TokenEvent(
                        agent=self.name,
                        day=ev_day,
                        hour=ev_hour,
                        model=mdl,
                        session_id=sid,
                        workspace=workspace,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        cache_write_tokens=cw,
                        reasoning_tokens=reas,
                        cost_usd=cost,
                    )
                    accumulate_event(result, ev)
                    sess_bucket.add_counts(inp, out, cr, cw, reas)
                    if cost is not None:
                        total_cost += cost
                    any_event_in_range = True

        if not saw_records:
            return None, 0.0
        if not first_day:
            try:
                first_day, first_hour, mtime = parse_timestamp(path.stat().st_mtime)
                min_ts = min_ts or mtime
                max_ts = max_ts or mtime
            except OSError:
                pass
        if date_filtered and not any_event_in_range and not in_date_range(first_day, since, until):
            return None, 0.0

        for tname, cnt in tools.items():
            result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt
        dur = (
            round(max(0.0, max_ts - min_ts), 3)
            if (min_ts is not None and max_ts is not None and max_ts >= min_ts)
            else 0.0
        )
        return (
            SessionRecord(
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
            ),
            total_cost,
        )

    def _parse_json_file(
        self,
        path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
    ) -> tuple[SessionRecord | None, float]:
        date_filtered = bool(since or until)
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            result.warnings.append(f"{self.name}_json_error:{path.name}:{exc.__class__.__name__}")
            return None, 0.0

        if not isinstance(data, (dict, list)):
            return None, 0.0

        sid = path.stem
        workspace = ""
        model = "unknown"
        min_ts: float | None = None
        max_ts: float | None = None
        first_day = ""
        first_hour: int | None = None
        sess_bucket = TokenBucket()
        tools: Counter[str] = Counter()
        prompt_lengths: list[int] = []
        prompt_topics: set[str] = set()
        msg_count = 0
        err_count = 0
        total_cost = 0.0
        any_event_in_range = False

        items: list[dict[str, Any]] = []
        if isinstance(data, dict):
            if data.get("sessionId") or data.get("session_id") or data.get("id"):
                sid = str(data.get("sessionId") or data.get("session_id") or data.get("id"))
            if data.get("cwd") or data.get("workspace") or data.get("workingDirectory"):
                workspace = safe_workspace_name(
                    data.get("cwd") or data.get("workspace") or data.get("workingDirectory")
                )
            model = _extract_model_name(data, model)
            for ts_key in ("creationDate", "created_at", "createdAt", "timestamp", "updated_at", "updatedAt"):
                d, h, ep = parse_timestamp(data.get(ts_key))
                if ep is not None:
                    if min_ts is None or ep < min_ts:
                        min_ts = ep
                        if d:
                            first_day = d
                            first_hour = h
                    if max_ts is None or ep > max_ts:
                        max_ts = ep

            # Session-level usage (only if items don't carry per-turn usage)
            for list_key in ("requests", "messages", "turns", "events", "history", "chat"):
                arr = data.get(list_key)
                if isinstance(arr, list):
                    items = [x for x in arr if isinstance(x, dict)]
                    break
        elif isinstance(data, list):
            items = [x for x in data if isinstance(x, dict)]

        per_item_usage = 0
        for item in items:
            msg_count += 1
            d, h, ep = parse_timestamp(
                item.get("timestamp") or item.get("created_at") or item.get("ts")
            )
            if ep is not None:
                if min_ts is None or ep < min_ts:
                    min_ts = ep
                    if d:
                        first_day = d
                        first_hour = h
                if max_ts is None or ep > max_ts:
                    max_ts = ep

            imdl = _extract_model_name(item, model)
            if imdl != "unknown":
                model = imdl

            # Copilot Chat request shape (`message` + `response` + `result`)
            if isinstance(item.get("message"), dict) and "response" in item:
                ptxt = _extract_text(item["message"].get("text") or item["message"].get("parts"))
                if ptxt and include_prompts:
                    prompt_lengths.append(len(ptxt))
                    prompt_topics.update(_extract_topics(ptxt))
                res_obj = item.get("result")
                if isinstance(res_obj, dict):
                    if res_obj.get("errorDetails"):
                        err_count += 1
                    meta = res_obj.get("metadata") if isinstance(res_obj.get("metadata"), dict) else res_obj
                    inp, out, cr, cw, reas, cost = _extract_usage_dict(meta)
                    if inp + out + cr + cw + reas > 0 or cost is not None:
                        per_item_usage += 1
                        ev_day = d or first_day
                        ev_hour = h if h is not None else first_hour
                        if not date_filtered or in_date_range(ev_day, since, until):
                            ev = TokenEvent(
                                agent=self.name,
                                day=ev_day,
                                hour=ev_hour,
                                model=imdl,
                                session_id=sid,
                                workspace=workspace,
                                input_tokens=inp,
                                output_tokens=out,
                                cache_read_tokens=cr,
                                cache_write_tokens=cw,
                                reasoning_tokens=reas,
                                cost_usd=cost,
                            )
                            accumulate_event(result, ev)
                            sess_bucket.add_counts(inp, out, cr, cw, reas)
                            if cost is not None:
                                total_cost += cost
                            any_event_in_range = True
                if isinstance(item.get("response"), list):
                    for resp in item["response"]:
                        if isinstance(resp, dict):
                            if resp.get("kind") == "toolInvocationSerialized" and resp.get("toolId"):
                                tools[str(resp["toolId"])] += 1
                            _extract_tools_from_obj(resp, tools)
                continue

            role = str(item.get("role") or "")
            if role == "user":
                ptxt = _extract_text(item.get("content") or item.get("text") or item.get("prompt"))
                if ptxt and include_prompts:
                    prompt_lengths.append(len(ptxt))
                    prompt_topics.update(_extract_topics(ptxt))

            _extract_tools_from_obj(item, tools)
            if item.get("error") or item.get("is_error") or item.get("isError"):
                err_count += 1

            inp, out, cr, cw, reas, cost = _extract_usage_dict(item)
            if inp + out + cr + cw + reas > 0 or cost is not None:
                per_item_usage += 1
                ev_day = d or first_day
                ev_hour = h if h is not None else first_hour
                if not date_filtered or in_date_range(ev_day, since, until):
                    ev = TokenEvent(
                        agent=self.name,
                        day=ev_day,
                        hour=ev_hour,
                        model=imdl,
                        session_id=sid,
                        workspace=workspace,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        cache_write_tokens=cw,
                        reasoning_tokens=reas,
                        cost_usd=cost,
                    )
                    accumulate_event(result, ev)
                    sess_bucket.add_counts(inp, out, cr, cw, reas)
                    if cost is not None:
                        total_cost += cost
                    any_event_in_range = True

        if not first_day:
            try:
                first_day, first_hour, mtime = parse_timestamp(path.stat().st_mtime)
                min_ts = min_ts or mtime
                max_ts = max_ts or mtime
            except OSError:
                pass

        # Top-level usage fallback when items lacked per-item usage
        if per_item_usage == 0 and isinstance(data, dict):
            inp, out, cr, cw, reas, cost = _extract_usage_dict(data)
            if inp + out + cr + cw + reas > 0 or cost is not None:
                if not date_filtered or in_date_range(first_day, since, until):
                    ev = TokenEvent(
                        agent=self.name,
                        day=first_day,
                        hour=first_hour,
                        model=model,
                        session_id=sid,
                        workspace=workspace,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        cache_write_tokens=cw,
                        reasoning_tokens=reas,
                        cost_usd=cost,
                    )
                    accumulate_event(result, ev)
                    sess_bucket.add_counts(inp, out, cr, cw, reas)
                    if cost is not None:
                        total_cost += cost
                    any_event_in_range = True

        # Ignore unrelated JSON files that had no messages, no tokens, and no tools
        if msg_count == 0 and sess_bucket.total_tokens == 0 and not tools:
            return None, 0.0
        if date_filtered and not any_event_in_range and not in_date_range(first_day, since, until):
            return None, 0.0

        for tname, cnt in tools.items():
            result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt
        dur = (
            round(max(0.0, max_ts - min_ts), 3)
            if (min_ts is not None and max_ts is not None and max_ts >= min_ts)
            else 0.0
        )
        return (
            SessionRecord(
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
            ),
            total_cost,
        )

    def _parse_sqlite_file(
        self,
        db_path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
    ) -> tuple[list[SessionRecord], float]:
        sessions: list[SessionRecord] = []
        total_cost = 0.0
        date_filtered = bool(since or until)
        try:
            with open_sqlite_ro(db_path) as con:
                tables = {
                    str(r[0])
                    for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                for tbl in ("sessions", "threads", "conversations"):
                    if tbl not in tables:
                        continue
                    q_tbl = quote_sqlite_ident(tbl)
                    cols = {str(r[1]) for r in con.execute(f"PRAGMA table_info({q_tbl})")}
                    id_col = "id" if "id" in cols else ("session_id" if "session_id" in cols else None)
                    if not id_col:
                        continue
                    sel_candidates = [
                        id_col,
                        "parent_session_id",
                        "model",
                        "model_id",
                        "workspace",
                        "cwd",
                        "working_dir",
                        "created_at",
                        "updated_at",
                        "timestamp",
                        "message_count",
                        "prompt_tokens",
                        "completion_tokens",
                        "input_tokens",
                        "output_tokens",
                        "cache_read_tokens",
                        "cache_write_tokens",
                        "reasoning_tokens",
                        "total_tokens",
                        "cost",
                        "cost_usd",
                        "data",
                    ]
                    sel = [c for c in sel_candidates if c in cols]
                    # Preserve unique column list
                    sel = list(dict.fromkeys(sel))
                    for row in con.execute(f"SELECT {', '.join(sel)} FROM {q_tbl}"):
                        rdict = {c: row[c] for c in sel}
                        sid = str(rdict[id_col])
                        day, hour, start_ep = parse_timestamp(
                            rdict.get("created_at") or rdict.get("timestamp") or rdict.get("updated_at")
                        )
                        _, _, end_ep = parse_timestamp(rdict.get("updated_at"))
                        if date_filtered and not in_date_range(day, since, until):
                            continue

                        # Parse embedded JSON `data` column if present (e.g. Zed threads.db)
                        embedded: dict[str, Any] = {}
                        raw_data = rdict.get("data")
                        if isinstance(raw_data, (str, bytes)):
                            try:
                                text_data = (
                                    raw_data.decode("utf-8", errors="ignore")
                                    if isinstance(raw_data, bytes)
                                    else raw_data
                                )
                                if text_data.lstrip().startswith("{"):
                                    parsed = json.loads(text_data)
                                    if isinstance(parsed, dict):
                                        embedded = parsed
                            except json.JSONDecodeError:
                                pass

                        merged = {**embedded, **{k: v for k, v in rdict.items() if v is not None}}
                        mdl = _extract_model_name(merged, "unknown")
                        ws = safe_workspace_name(
                            merged.get("workspace") or merged.get("cwd") or merged.get("working_dir")
                        )
                        inp, out, cr, cw, reas, cost = _extract_usage_dict(merged)
                        bucket = TokenBucket()
                        if inp + out + cr + cw + reas > 0 or cost is not None:
                            ev = TokenEvent(
                                agent=self.name,
                                day=day,
                                hour=hour,
                                model=mdl,
                                session_id=sid,
                                workspace=ws,
                                input_tokens=inp,
                                output_tokens=out,
                                cache_read_tokens=cr,
                                cache_write_tokens=cw,
                                reasoning_tokens=reas,
                                cost_usd=cost,
                            )
                            accumulate_event(result, ev)
                            bucket.add_counts(inp, out, cr, cw, reas)
                            if cost is not None:
                                total_cost += cost

                        tools: Counter[str] = Counter()
                        prompt_lengths: list[int] = []
                        prompt_topics: set[str] = set()
                        msg_cnt = _safe_int(merged.get("message_count"))
                        if isinstance(embedded.get("messages"), list):
                            msg_cnt = max(msg_cnt, len(embedded["messages"]))
                            for m in embedded["messages"]:
                                if not isinstance(m, dict):
                                    continue
                                _extract_tools_from_obj(m, tools)
                                if str(m.get("role") or "") == "user":
                                    ptxt = _extract_text(m.get("content") or m.get("text"))
                                    if ptxt:
                                        prompt_lengths.append(len(ptxt))
                                        if include_prompts:
                                            prompt_topics.update(_extract_topics(ptxt))

                        for tname, cnt in tools.items():
                            result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt
                        dur = (
                            round(max(0.0, end_ep - start_ep), 3)
                            if (start_ep is not None and end_ep is not None and end_ep >= start_ep)
                            else 0.0
                        )
                        parent_sid = merged.get("parent_session_id")
                        sessions.append(
                            SessionRecord(
                                agent=self.name,
                                session_id=sid,
                                day=day,
                                hour=hour,
                                started_at=start_ep,
                                ended_at=end_ep,
                                duration_sec=dur,
                                model=mdl,
                                workspace=ws,
                                parent_session_id=str(parent_sid) if parent_sid else None,
                                message_count=msg_cnt,
                                tool_call_count=sum(tools.values()),
                                tokens=bucket,
                                tool_counts=dict(tools),
                                prompt_lengths=prompt_lengths,
                                prompt_topics=sorted(prompt_topics) if include_prompts else [],
                            )
                        )
                    break  # Avoid double-reading if multiple alias tables exist
        except (sqlite3.Error, OSError) as exc:
            result.warnings.append(f"{self.name}_db_error:{db_path.name}:{exc.__class__.__name__}")
        return sessions, total_cost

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
        jsonl_files, json_files, sqlite_dbs = self._discover_artifacts(detected)
        if not jsonl_files and not json_files and not sqlite_dbs:
            return result

        sessions: list[SessionRecord] = []
        total_cost = 0.0
        matched_sources: list[str] = []

        for jf in jsonl_files:
            srec, cost = self._parse_jsonl_file(jf, result, since, until, include_prompts)
            if srec is not None:
                matched_sources.append(str(jf))
                sessions.append(srec)
                total_cost += cost

        for jfile in json_files:
            srec, cost = self._parse_json_file(jfile, result, since, until, include_prompts)
            if srec is not None:
                matched_sources.append(str(jfile))
                sessions.append(srec)
                total_cost += cost

        for db_path in sqlite_dbs:
            db_sessions, cost = self._parse_sqlite_file(
                db_path, result, since, until, include_prompts
            )
            if db_sessions:
                matched_sources.append(str(db_path))
                sessions.extend(db_sessions)
                total_cost += cost

        if not matched_sources and not result.events and not sessions:
            return result

        result.detected = True
        result.source_paths = matched_sources
        result.sessions = sorted(
            sessions, key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id)
        )
        result.extra_metrics = {
            "total_cost_usd": round(total_cost, 6),
        }
        return result


class ZedAdapter(_DefensiveArtifactAdapter):
    """Parser for Zed AI threads.db and conversations JSON artifacts."""

    name = "zed"
    display_name = "Zed AI"
    category = "ide"
    stability = "experimental"
    description = "Parses Zed AI threads.db and conversations across macOS, Linux, and Windows."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / "Library" / "Application Support" / "Zed" / "threads" / "threads.db",
            base / "Library" / "Application Support" / "Zed" / "conversations",
            base / ".local" / "share" / "zed" / "threads" / "threads.db",
            base / ".local" / "share" / "zed" / "conversations",
            base / ".config" / "zed" / "conversations",
            base / "AppData" / "Local" / "Zed" / "threads" / "threads.db",
            base / "AppData" / "Local" / "Zed" / "conversations",
        ]


class WindsurfAdapter(_DefensiveArtifactAdapter):
    """Parser for Windsurf Cascade sessions and local telemetry."""

    name = "windsurf"
    display_name = "Windsurf"
    category = "ide"
    stability = "experimental"
    description = "Parses Windsurf Cascade session and usage artifacts across macOS, Linux, and Windows."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".codeium" / "windsurf" / "cascade",
            base / "Library" / "Application Support" / "Windsurf" / "User" / "globalStorage" / "codeium.windsurf",
            base / ".config" / "Windsurf" / "User" / "globalStorage" / "codeium.windsurf",
            base / "AppData" / "Roaming" / "Windsurf" / "User" / "globalStorage" / "codeium.windsurf",
        ]


class CopilotAdapter(_DefensiveArtifactAdapter):
    """Parser for GitHub Copilot Chat (VS Code) and Copilot CLI session logs."""

    name = "copilot"
    display_name = "GitHub Copilot"
    category = "ide"
    stability = "experimental"
    description = "Parses GitHub Copilot Chat and Copilot CLI session artifacts across macOS, Linux, and Windows."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".copilot" / "session-state",
            base / ".copilot" / "sessions",
            base / "Library" / "Application Support" / "Code" / "User" / "globalStorage" / "github.copilot-chat",
            base / ".config" / "Code" / "User" / "globalStorage" / "github.copilot-chat",
            base / "AppData" / "Roaming" / "Code" / "User" / "globalStorage" / "github.copilot-chat",
        ]


class KiroAdapter(_DefensiveArtifactAdapter):
    """Parser for Kiro IDE agent chat and session artifacts."""

    name = "kiro"
    display_name = "Kiro"
    category = "ide"
    stability = "experimental"
    description = "Parses Kiro IDE session and chat artifacts across macOS, Linux, and Windows."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".kiro" / "sessions",
            base / ".kiro" / "chats",
            base / "Library" / "Application Support" / "Kiro" / "User" / "globalStorage" / "kiro.kiroagent",
            base / ".config" / "Kiro" / "User" / "globalStorage" / "kiro.kiroagent",
            base / "AppData" / "Roaming" / "Kiro" / "User" / "globalStorage" / "kiro.kiroagent",
        ]


class CrushAdapter(_DefensiveArtifactAdapter):
    """Parser for Crush CLI SQLite (crush.db) and session artifacts."""

    name = "crush"
    display_name = "Crush"
    category = "cli"
    stability = "experimental"
    description = "Parses Crush CLI crush.db and session logs across macOS, Linux, and Windows."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".local" / "share" / "crush" / "crush.db",
            base / ".local" / "share" / "crush" / "sessions",
            base / ".crush" / "crush.db",
            base / "Library" / "Application Support" / "crush" / "crush.db",
            base / "AppData" / "Local" / "crush" / "crush.db",
        ]


class FactoryAdapter(_DefensiveArtifactAdapter):
    """Parser for Factory Droid CLI session logs."""

    name = "factory"
    display_name = "Factory Droid"
    category = "cli"
    stability = "experimental"
    description = "Parses Factory Droid session JSONL and JSON logs across macOS, Linux, and Windows."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".factory" / "sessions",
            base / ".local" / "share" / "factory" / "sessions",
            base / "Library" / "Application Support" / "Factory" / "sessions",
            base / "AppData" / "Local" / "Factory" / "sessions",
        ]
