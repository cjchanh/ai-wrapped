"""Grok CLI local session update logs adapter (~/.grok/sessions/**/updates.jsonl)."""

from __future__ import annotations

import datetime as _dt
import json
import os
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    extract_prompt_topics,
    in_date_range,
    parse_timestamp,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_MAX_TOPICS_PER_SESSION = 20
_TICKS_PER_USD = 1e10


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


def _snippet(text: str, limit: int = 120) -> str:
    return " ".join(text.split())[:limit]


def _split_grok_usage(usage: dict[str, Any]) -> tuple[int, int, int, int, int, float] | None:
    """Return disjoint (fresh_in, vis_out, cache_read, cache_write, reasoning, cost_usd)."""
    raw_in = _to_int(
        usage.get("inputTokens") or usage.get("input_tokens") or usage.get("prompt_tokens")
    )
    raw_out = _to_int(
        usage.get("outputTokens") or usage.get("output_tokens") or usage.get("completion_tokens")
    )
    c_read = _to_int(usage.get("cachedReadTokens") or usage.get("cache_read_tokens") or usage.get("cached_tokens"))
    c_write = _to_int(usage.get("cacheCreationTokens") or usage.get("cache_creation_tokens"))
    reasoning = _to_int(usage.get("reasoningTokens") or usage.get("reasoning_tokens"))
    raw_total = _to_int(usage.get("totalTokens") or usage.get("total_tokens"))
    ticks = _to_int(usage.get("costUsdTicks"))
    cost_usd = ticks / _TICKS_PER_USD if ticks > 0 else 0.0
    if cost_usd == 0.0 and isinstance(usage.get("cost_usd"), (int, float)):
        cost_usd = max(0.0, float(usage["cost_usd"]))

    if raw_in == 0 and raw_out == 0 and c_read == 0 and c_write == 0 and reasoning == 0:
        return None

    # Grok CLI reports totalTokens == inputTokens + outputTokens, where
    # inputTokens includes cachedReadTokens and outputTokens includes reasoningTokens.
    in_includes_cache = raw_in >= c_read and (raw_total == 0 or (raw_in + raw_out) == raw_total)
    fresh_in = max(0, raw_in - c_read) if in_includes_cache else raw_in
    if in_includes_cache and c_write > 0 and fresh_in >= c_write:
        fresh_in = max(0, fresh_in - c_write)

    out_includes_reasoning = raw_out >= reasoning and (raw_total == 0 or (raw_in + raw_out) == raw_total)
    vis_out = max(0, raw_out - reasoning) if out_includes_reasoning else raw_out

    return (fresh_in, vis_out, c_read, c_write, reasoning, cost_usd)


class GrokAdapter(BaseAdapter):
    name = "grok"
    display_name = "Grok CLI"
    category = "cli"
    stability = "supported"
    description = "Grok CLI session update logs (~/.grok/sessions/**/updates.jsonl)"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        return [
            base / ".grok" / "sessions",
            base / ".grok",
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

        since_epoch = _date_to_epoch(since) if since else None
        update_files: list[Path] = []
        seen_paths: set[str] = set()
        seen_roots: set[str] = set()

        def _consider_file(cand: Path) -> None:
            key = str(cand)
            if key in seen_paths:
                return
            try:
                st = cand.stat()
            except OSError:
                return
            if since_epoch is not None and st.st_mtime < (since_epoch - 86400.0):
                return
            seen_paths.add(key)
            update_files.append(cand)

        for path in found:
            try:
                if path.is_file() and path.suffix.lower() == ".jsonl":
                    _consider_file(path)
                elif path.is_dir():
                    # Check top-level history JSONL files directly in ~/.grok (skip sandbox-events.jsonl).
                    if path.name == ".grok" or not (path / "sessions").is_dir():
                        try:
                            with os.scandir(path) as top_it:
                                for ent in top_it:
                                    if (
                                        ent.is_file(follow_symlinks=False)
                                        and ent.name.endswith(".jsonl")
                                        and ent.name != "sandbox-events.jsonl"
                                    ):
                                        _consider_file(Path(ent.path))
                        except OSError:
                            pass

                    target = path / "sessions" if (path / "sessions").is_dir() else path
                    rkey = str(target.resolve())
                    if rkey in seen_roots:
                        continue
                    seen_roots.add(rkey)
                    # Fast 2-level scandir: sessions/<encoded-ws>/<session-id>/updates.jsonl
                    # or depth-1 sessions/<session-id>/updates.jsonl
                    matched_any = False
                    with os.scandir(target) as lvl1:
                        for e1 in lvl1:
                            if not e1.is_dir(follow_symlinks=False):
                                continue
                            direct = Path(e1.path) / "updates.jsonl"
                            if direct.is_file():
                                matched_any = True
                                _consider_file(direct)
                                continue
                            try:
                                with os.scandir(e1.path) as lvl2:
                                    for e2 in lvl2:
                                        if not e2.is_dir(follow_symlinks=False):
                                            continue
                                        nested = Path(e2.path) / "updates.jsonl"
                                        if nested.is_file():
                                            matched_any = True
                                            _consider_file(nested)
                            except OSError:
                                continue
                    if not matched_any and extra_paths and path in [p.expanduser() for p in extra_paths]:
                        for cand in sorted(path.rglob("*.jsonl")):
                            _consider_file(cand)
            except OSError as exc:
                result.warnings.append(f"scan_error:{path.name}:{exc.__class__.__name__}")

        seen_sessions: set[str] = set()
        files_scanned = 0
        total_cost_usd = 0.0
        total_api_ms = 0
        total_model_calls = 0

        for uf in update_files:
            files_scanned += 1
            parsed = self._scan_updates(
                path=uf,
                since=since,
                until=until,
                include_prompts=include_prompts,
                warnings=result.warnings,
            )
            if parsed is None:
                continue

            sess: SessionRecord = parsed["session"]
            events: list[TokenEvent] = parsed["events"]
            if sess.session_id in seen_sessions:
                continue
            if not events and sess.message_count == 0 and sess.tool_call_count == 0:
                continue
            if not events and not in_date_range(sess.day, since, until):
                continue

            seen_sessions.add(sess.session_id)
            for ev in events:
                accumulate_event(result, ev)
            for tname, tcnt in sess.tool_counts.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + tcnt

            total_cost_usd += parsed["cost_usd"]
            total_api_ms += parsed["api_duration_ms"]
            total_model_calls += parsed["model_calls"]
            result.sessions.append(sess)

        result.extra_metrics.update(
            {
                "files_scanned": files_scanned,
                "total_cost_usd": round(total_cost_usd, 4),
                "total_api_duration_ms": total_api_ms,
                "total_model_calls": total_model_calls,
            }
        )
        return result

    def _scan_updates(
        self,
        path: Path,
        since: str | None,
        until: str | None,
        include_prompts: bool,
        warnings: list[str],
    ) -> dict[str, Any] | None:
        session_id = path.parent.name
        workspace = ""
        if len(path.parents) >= 2 and path.parents[1].name != "sessions":
            decoded_ws = urllib.parse.unquote(path.parents[1].name)
            if "/" in decoded_ws or "\\" in decoded_ws:
                workspace = safe_workspace_name(decoded_ws)
        first_epoch: float | None = None
        last_epoch: float | None = None
        first_day = ""
        first_hour: int | None = None

        events: list[TokenEvent] = []
        sess_bucket = TokenBucket()
        tool_counts: Counter[str] = Counter()
        seen_tool_ids: set[str] = set()
        model_tokens: Counter[str] = Counter()
        prompt_lengths: list[int] = []
        prompt_topics: list[str] = []
        current_prompt_parts: list[str] = []
        turn_count = 0
        error_count = 0
        session_cost = 0.0
        api_duration_ms = 0
        model_calls = 0

        def _flush_prompt() -> None:
            if not current_prompt_parts:
                return
            joined = "".join(current_prompt_parts).strip()
            current_prompt_parts.clear()
            if joined and include_prompts:
                prompt_lengths.append(len(joined))
                if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                    for topic in extract_prompt_topics(joined):
                        if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                            prompt_topics.append(topic)

        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    # Fast substring pre-filter before full JSON parsing.
                    if (
                        "turn_completed" not in line
                        and "tool_call" not in line
                        and "user_message_chunk" not in line
                        and '"usage"' not in line
                        and '"error"' not in line
                    ):
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue

                    params = obj.get("params")
                    if not isinstance(params, dict):
                        params = {}
                    sid_candidate = params.get("sessionId") or obj.get("session_id") or obj.get("sessionId")
                    if isinstance(sid_candidate, str) and sid_candidate:
                        session_id = sid_candidate

                    update = params.get("update")
                    if not isinstance(update, dict):
                        update = {}
                    su = str(update.get("sessionUpdate") or obj.get("type") or "")

                    day, hour, epoch = parse_timestamp(obj.get("timestamp") or obj.get("created_at"))
                    if not in_date_range(day, since, until):
                        continue

                    if epoch is not None:
                        if first_epoch is None or epoch < first_epoch:
                            first_epoch = epoch
                            first_day = day
                            first_hour = hour
                        if last_epoch is None or epoch > last_epoch:
                            last_epoch = epoch
                    elif not first_day:
                        first_day = day
                        first_hour = hour

                    if not workspace and isinstance(params.get("cwd"), str):
                        workspace = safe_workspace_name(params["cwd"])

                    if su == "user_message_chunk":
                        content = update.get("content")
                        if isinstance(content, dict):
                            txt = content.get("text")
                            if isinstance(txt, str):
                                current_prompt_parts.append(txt)
                        elif isinstance(content, str):
                            current_prompt_parts.append(content)
                        continue

                    if current_prompt_parts:
                        _flush_prompt()

                    if su == "tool_call":
                        tid = update.get("toolCallId")
                        if isinstance(tid, str) and tid:
                            if tid in seen_tool_ids:
                                continue
                            seen_tool_ids.add(tid)
                        raw_tname = update.get("name") or update.get("toolName") or update.get("title") or "unknown"
                        tname = str(raw_tname).strip().split()[0][:64] if str(raw_tname).strip() else "unknown"
                        if "/" in tname or "\\" in tname:
                            tname = "tool_call"
                        tool_counts[tname] += 1
                        continue

                    if su == "tool_call_update":
                        status = str(update.get("status") or "").lower()
                        if status in ("error", "failed") or update.get("error"):
                            error_count += 1
                        continue

                    if su == "turn_completed" or (not su and isinstance(obj.get("usage"), dict)):
                        turn_count += 1
                        stop_reason = str(update.get("stop_reason") or "").lower()
                        if stop_reason in ("error", "failed"):
                            error_count += 1

                        usage = update.get("usage") if isinstance(update.get("usage"), dict) else obj.get("usage")
                        if not isinstance(usage, dict):
                            continue
                        api_duration_ms += _to_int(usage.get("apiDurationMs"))
                        model_calls += _to_int(usage.get("modelCalls"))

                        model_usage = usage.get("modelUsage")
                        emitted_per_model = False
                        if isinstance(model_usage, dict) and model_usage:
                            for mname, mu in model_usage.items():
                                if not isinstance(mu, dict):
                                    continue
                                split = _split_grok_usage(mu)
                                if split is None:
                                    continue
                                fresh, vis_out, c_read, c_write, reasoning, cost = split
                                label = str(mname or "grok").strip() or "grok"
                                ev = TokenEvent(
                                    agent=self.name,
                                    day=day,
                                    hour=hour,
                                    model=label,
                                    session_id=session_id,
                                    workspace=workspace,
                                    input_tokens=fresh,
                                    output_tokens=vis_out,
                                    cache_read_tokens=c_read,
                                    cache_write_tokens=c_write,
                                    reasoning_tokens=reasoning,
                                    cost_usd=cost if cost > 0 else None,
                                )
                                events.append(ev)
                                sess_bucket.add_counts(
                                    input_tokens=fresh,
                                    output_tokens=vis_out,
                                    cache_read_tokens=c_read,
                                    cache_write_tokens=c_write,
                                    reasoning_tokens=reasoning,
                                )
                                model_tokens[label] += ev.total_tokens
                                session_cost += cost
                                emitted_per_model = True

                        if not emitted_per_model:
                            split = _split_grok_usage(usage)
                            if split is not None:
                                fresh, vis_out, c_read, c_write, reasoning, cost = split
                                label = str(update.get("model") or obj.get("model") or "grok").strip() or "grok"
                                ev = TokenEvent(
                                    agent=self.name,
                                    day=day,
                                    hour=hour,
                                    model=label,
                                    session_id=session_id,
                                    workspace=workspace,
                                    input_tokens=fresh,
                                    output_tokens=vis_out,
                                    cache_read_tokens=c_read,
                                    cache_write_tokens=c_write,
                                    reasoning_tokens=reasoning,
                                    cost_usd=cost if cost > 0 else None,
                                )
                                events.append(ev)
                                sess_bucket.add_counts(
                                    input_tokens=fresh,
                                    output_tokens=vis_out,
                                    cache_read_tokens=c_read,
                                    cache_write_tokens=c_write,
                                    reasoning_tokens=reasoning,
                                )
                                model_tokens[label] += ev.total_tokens
                                session_cost += cost
        except OSError as exc:
            warnings.append(f"unreadable:{path.name}:{exc.__class__.__name__}")
            return None

        _flush_prompt()
        if not events and turn_count == 0 and not tool_counts and not prompt_lengths:
            return None

        top_model = model_tokens.most_common(1)[0][0] if model_tokens else "grok"
        duration = (
            max(0.0, last_epoch - first_epoch)
            if first_epoch is not None and last_epoch is not None
            else 0.0
        )

        session = SessionRecord(
            agent=self.name,
            session_id=session_id,
            day=first_day,
            hour=first_hour,
            started_at=first_epoch,
            ended_at=last_epoch,
            duration_sec=round(duration, 2),
            model=top_model,
            workspace=workspace,
            message_count=turn_count + len(prompt_lengths),
            tool_call_count=sum(tool_counts.values()),
            tokens=sess_bucket,
            tool_counts=dict(tool_counts),
            prompt_lengths=prompt_lengths,
            prompt_topics=prompt_topics,
            error_count=error_count,
        )
        return {
            "session": session,
            "events": events,
            "cost_usd": session_cost,
            "api_duration_ms": api_duration_ms,
            "model_calls": model_calls,
        }
