"""Claude Code local transcript and stats-cache adapter."""

from __future__ import annotations

import datetime as _dt
import json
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

_MAX_FILE_BYTES = 250 * 1024 * 1024
_MAX_TOPICS_PER_SESSION = 20


def _to_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _date_to_epoch(day: str) -> float | None:
    try:
        dt = _dt.datetime.strptime(day, "%Y-%m-%d")
        return dt.timestamp()
    except ValueError:
        return None


def _span_days(days: list[str]) -> int:
    valid: list[_dt.date] = []
    for d in days:
        try:
            valid.append(_dt.date.fromisoformat(d))
        except ValueError:
            continue
    if not valid:
        return 0
    return max(1, (max(valid) - min(valid)).days + 1)


def _extract_usage(usage: dict[str, Any]) -> tuple[int, int, int, int, int] | None:
    """Return (fresh_input, visible_output, cache_read, cache_write, reasoning) or None."""
    iterations = usage.get("iterations")
    if isinstance(iterations, list) and iterations:
        fresh = 0
        raw_out = 0
        cache_read = 0
        cache_write = 0
        for item in iterations:
            if not isinstance(item, dict):
                continue
            fresh += _to_int(item.get("input_tokens"))
            raw_out += _to_int(item.get("output_tokens"))
            cache_read += _to_int(item.get("cache_read_input_tokens"))
            cache_write += _to_int(item.get("cache_creation_input_tokens"))
    else:
        fresh = _to_int(usage.get("input_tokens"))
        raw_out = _to_int(usage.get("output_tokens"))
        cache_read = _to_int(usage.get("cache_read_input_tokens"))
        cache_write = _to_int(usage.get("cache_creation_input_tokens"))

    details = usage.get("output_tokens_details")
    raw_thinking = 0
    if isinstance(details, dict):
        raw_thinking = _to_int(details.get("thinking_tokens") or details.get("reasoning_tokens"))

    if fresh == 0 and raw_out == 0 and cache_read == 0 and cache_write == 0 and raw_thinking == 0:
        return None

    # Anthropic output_tokens includes thinking_tokens; split cleanly without double counting.
    reasoning = min(raw_thinking, raw_out) if raw_out > 0 else raw_thinking
    visible_out = max(0, raw_out - reasoning)
    return (fresh, visible_out, cache_read, cache_write, reasoning)


def _extract_user_text(content: Any) -> tuple[str, int]:
    """Return (user_text, tool_error_count) for a Claude user message content payload."""
    if isinstance(content, str):
        return (content.strip(), 0)
    if not isinstance(content, list):
        return ("", 0)
    parts: list[str] = []
    errors = 0
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "tool_result":
            if block.get("is_error") is True:
                errors += 1
        elif btype == "text":
            txt = block.get("text")
            if isinstance(txt, str) and txt.strip():
                parts.append(txt.strip())
    return ("\n".join(parts), errors)


def _workspace_from_project_dir(project_dir_name: str) -> str:
    cleaned = project_dir_name.strip("-")
    if not cleaned:
        return ""
    parts = [p for p in cleaned.split("-") if p]
    return parts[-1] if parts else cleaned


def _snippet(text: str, limit: int = 120) -> str:
    collapsed = " ".join(text.split())
    return collapsed[:limit]


class ClaudeAdapter(BaseAdapter):
    name = "claude"
    display_name = "Claude Code"
    category = "cli"
    stability = "supported"
    description = "Claude Code JSONL session transcripts and stats-cache.json"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        return [
            base / ".claude" / "projects",
            base / ".claude" / "stats-cache.json",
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
        jsonl_files: list[tuple[Path, Path]] = []
        stats_cache_paths: list[Path] = []
        seen_resolved: set[str] = set()

        for path in found:
            try:
                if path.is_file():
                    if path.suffix.lower() == ".jsonl":
                        key = str(path.resolve())
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            jsonl_files.append((path, path.parent))
                    elif path.name == "stats-cache.json" or path.suffix.lower() == ".json":
                        stats_cache_paths.append(path)
                elif path.is_dir():
                    for candidate in sorted(path.rglob("*.jsonl")):
                        try:
                            key = str(candidate.resolve())
                        except OSError:
                            continue
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            jsonl_files.append((candidate, path))
                    sc = path / "stats-cache.json"
                    if sc.is_file():
                        stats_cache_paths.append(sc)
            except OSError as exc:
                result.warnings.append(f"scan_error:{path.name}:{exc.__class__.__name__}")

        seen_rel_keys: set[str] = set()
        session_costs: dict[str, tuple[float, str]] = {}
        files_scanned = 0
        files_skipped_size = 0
        subagent_sessions = 0
        deduped_chunks = 0

        for path, root in jsonl_files:
            try:
                rel_key = str(path.relative_to(root))
            except ValueError:
                rel_key = str(path)
            if rel_key in seen_rel_keys:
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_size > _MAX_FILE_BYTES:
                files_skipped_size += 1
                result.warnings.append(f"size_cap:{path.name}")
                continue
            if since_epoch is not None and st.st_mtime < (since_epoch - 86400.0):
                continue

            seen_rel_keys.add(rel_key)
            files_scanned += 1
            parsed = self._scan_transcript(
                path=path,
                root=root,
                since=since,
                until=until,
                include_prompts=include_prompts,
                warnings=result.warnings,
            )
            if parsed is None:
                continue

            deduped_chunks += parsed["deduped_chunks"]
            sess: SessionRecord = parsed["session"]
            events: list[TokenEvent] = parsed["events"]

            cost_total = parsed["cost_total"]
            cost_day = parsed["cost_day"]
            raw_sid = parsed["raw_session_id"]
            if cost_total and cost_day and in_date_range(cost_day, since, until):
                prior = session_costs.get(raw_sid)
                if prior is None or cost_total > prior[0]:
                    session_costs[raw_sid] = (cost_total, cost_day)

            if not events and sess.message_count == 0 and sess.tool_call_count == 0:
                continue
            if not sess.day or not in_date_range(sess.day, since, until):
                if not events:
                    continue

            for ev in events:
                accumulate_event(result, ev)

            for tname, tcnt in sess.tool_counts.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + tcnt

            if sess.parent_session_id:
                subagent_sessions += 1
            result.sessions.append(sess)

        stats_meta = self._read_stats_cache(
            stats_cache_paths=stats_cache_paths,
            result=result,
            since=since,
            until=until,
            allow_fallback=(len(result.events) == 0),
        )

        local_days = sorted(
            {d for d in result.daily_tokens.keys() if d}
            | {s.day for s in result.sessions if s.day}
        )
        local_span_days = _span_days(local_days)
        stats_cache_span_days = int(stats_meta.get("span_days", 0)) if stats_meta else 0
        if local_days and local_span_days <= 35 and stats_cache_span_days <= 35:
            result.warnings.append(
                "Claude Code deletes local transcripts older than 30 days by default — pass --anchor or a ccusage export for full-year totals."
            )

        reported_cost_usd = round(sum(amount for amount, _ in session_costs.values()), 6)
        result.extra_metrics.update(
            {
                "files_scanned": files_scanned,
                "files_skipped_size": files_skipped_size,
                "subagent_sessions": subagent_sessions,
                "streaming_chunks_deduped": deduped_chunks,
                "reported_cost_usd": reported_cost_usd,
                "local_span_days": local_span_days,
            }
        )
        if stats_meta:
            result.extra_metrics["stats_cache"] = stats_meta

        return result

    def _scan_transcript(
        self,
        path: Path,
        root: Path,
        since: str | None,
        until: str | None,
        include_prompts: bool,
        warnings: list[str],
    ) -> dict[str, Any] | None:
        is_subagent = "subagents" in path.parts or path.stem.startswith("agent-")
        raw_session_id: str | None = None
        workspace = ""
        first_epoch: float | None = None
        last_epoch: float | None = None
        first_day = ""
        first_hour: int | None = None
        cost_total = 0.0
        cost_day = ""

        # Dedupe streaming chunks by (message.id, requestId) so usage is never multi-counted.
        msg_usage: dict[tuple[str, str], dict[str, Any]] = {}
        msg_order: list[tuple[str, str]] = []
        seen_tool_ids: set[str] = set()
        tool_counts: Counter[str] = Counter()
        model_tokens: Counter[str] = Counter()
        prompt_lengths: list[int] = []
        prompt_topics: list[str] = []
        user_messages = 0
        error_count = 0
        deduped_chunks = 0
        anon_idx = 0

        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if (
                        '"assistant"' not in line
                        and '"user"' not in line
                        and '"cost-state"' not in line
                    ):
                        continue
                    if (
                        '"type":"progress"' in line
                        or '"type": "progress"' in line
                        or '"type":"file-history-snapshot"' in line
                        or '"type": "file-history-snapshot"' in line
                    ):
                        continue
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue

                    if raw_session_id is None:
                        sid = obj.get("sessionId") or obj.get("session_id")
                        if isinstance(sid, str) and sid:
                            raw_session_id = sid
                    if obj.get("isSidechain") is True:
                        is_subagent = True
                    if not workspace:
                        cwd = obj.get("cwd")
                        if isinstance(cwd, str) and cwd:
                            workspace = safe_workspace_name(cwd)

                    rec_type = obj.get("type")
                    if rec_type == "cost-state":
                        cval = _to_float(obj.get("totalCostUSD"))
                        if cval is not None and cval > cost_total:
                            cost_total = cval
                        cday, _, _ = parse_timestamp(obj.get("startTime") or obj.get("timestamp"))
                        if cday:
                            cost_day = cday
                        continue

                    day, hour, epoch = parse_timestamp(obj.get("timestamp"))
                    if epoch is not None and in_date_range(day, since, until):
                        if first_epoch is None or epoch < first_epoch:
                            first_epoch = epoch
                            first_day = day
                            first_hour = hour
                        if last_epoch is None or epoch > last_epoch:
                            last_epoch = epoch

                    if rec_type == "user":
                        if day and not in_date_range(day, since, until):
                            continue
                        msg = obj.get("message")
                        content = msg.get("content") if isinstance(msg, dict) else obj.get("content")
                        text, terr = _extract_user_text(content)
                        error_count += terr
                        if text:
                            user_messages += 1
                            if include_prompts:
                                prompt_lengths.append(len(text))
                                if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                    for topic in extract_prompt_topics(text):
                                        if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                            prompt_topics.append(topic)
                        continue

                    if rec_type != "assistant":
                        continue

                    if obj.get("isApiErrorMessage") is True:
                        if not day or in_date_range(day, since, until):
                            error_count += 1

                    msg = obj.get("message")
                    if not isinstance(msg, dict):
                        continue

                    # Collect tool_use blocks across streaming chunks, deduped by tool block id.
                    if not day or in_date_range(day, since, until):
                        content = msg.get("content")
                        if isinstance(content, list):
                            for block in content:
                                if not isinstance(block, dict):
                                    continue
                                if block.get("type") == "tool_use":
                                    tid = block.get("id")
                                    if isinstance(tid, str) and tid:
                                        if tid in seen_tool_ids:
                                            continue
                                        seen_tool_ids.add(tid)
                                    tname = str(block.get("name") or "unknown").strip() or "unknown"
                                    tool_counts[tname] += 1

                    usage = msg.get("usage")
                    if not isinstance(usage, dict):
                        continue
                    extracted = _extract_usage(usage)
                    if extracted is None:
                        continue

                    msg_id = msg.get("id")
                    req_id = obj.get("requestId")
                    if isinstance(msg_id, str) and msg_id:
                        key = (msg_id, str(req_id or ""))
                    elif isinstance(req_id, str) and req_id:
                        key = ("", req_id)
                    else:
                        anon_idx += 1
                        key = ("__anon__", str(anon_idx))

                    model = str(msg.get("model") or obj.get("requestedModel") or "unknown").strip() or "unknown"
                    entry = msg_usage.get(key)
                    if entry is None:
                        msg_order.append(key)
                        msg_usage[key] = {
                            "day": day,
                            "hour": hour,
                            "epoch": epoch,
                            "model": model,
                            "counts": extracted,
                            "stop_reason": msg.get("stop_reason"),
                        }
                    else:
                        deduped_chunks += 1
                        prev = entry["counts"]
                        # Take component-wise max so final chunk's full output_tokens wins.
                        merged = (
                            max(prev[0], extracted[0]),
                            max(prev[1], extracted[1]),
                            max(prev[2], extracted[2]),
                            max(prev[3], extracted[3]),
                            max(prev[4], extracted[4]),
                        )
                        entry["counts"] = merged
                        if model != "unknown" and entry["model"] == "unknown":
                            entry["model"] = model
                        if not entry["day"] and day:
                            entry["day"] = day
                            entry["hour"] = hour
                        if epoch is not None:
                            entry["epoch"] = epoch
                        if msg.get("stop_reason") is not None:
                            entry["stop_reason"] = msg.get("stop_reason")
        except OSError as exc:
            warnings.append(f"unreadable:{path.name}:{exc.__class__.__name__}")
            return None

        if not raw_session_id:
            if is_subagent and len(path.parents) >= 2 and path.parent.name == "subagents":
                raw_session_id = path.parents[1].name
            else:
                raw_session_id = path.stem

        if not workspace:
            try:
                rel_parts = path.relative_to(root).parts
                if len(rel_parts) >= 2:
                    workspace = _workspace_from_project_dir(rel_parts[0])
            except ValueError:
                pass

        parent_sid: str | None = None
        session_id = raw_session_id
        if is_subagent:
            parent_sid = raw_session_id
            if path.stem != raw_session_id:
                session_id = f"{raw_session_id}:{path.stem}"

        events: list[TokenEvent] = []
        sess_bucket = TokenBucket()
        asst_in_range = 0

        for key in msg_order:
            item = msg_usage[key]
            day = item["day"] or first_day
            hour = item["hour"] if item["hour"] is not None else first_hour
            if not day:
                try:
                    day, hour, _ = parse_timestamp(path.stat().st_mtime)
                except OSError:
                    day = ""
            if not in_date_range(day, since, until):
                continue
            fresh, vis_out, c_read, c_write, reasoning = item["counts"]
            model = item["model"]
            ev = TokenEvent(
                agent=self.name,
                day=day,
                hour=hour,
                model=model,
                session_id=session_id,
                workspace=workspace,
                input_tokens=fresh,
                output_tokens=vis_out,
                cache_read_tokens=c_read,
                cache_write_tokens=c_write,
                reasoning_tokens=reasoning,
            )
            events.append(ev)
            sess_bucket.add_counts(
                input_tokens=fresh,
                output_tokens=vis_out,
                cache_read_tokens=c_read,
                cache_write_tokens=c_write,
                reasoning_tokens=reasoning,
            )
            model_tokens[model] += ev.total_tokens
            asst_in_range += 1
            if not first_day:
                first_day = day
                first_hour = hour

        top_model = model_tokens.most_common(1)[0][0] if model_tokens else "unknown"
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
            parent_session_id=parent_sid,
            message_count=user_messages + asst_in_range,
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
            "raw_session_id": raw_session_id,
            "cost_total": cost_total,
            "cost_day": cost_day or first_day,
            "deduped_chunks": deduped_chunks,
        }

    def _read_stats_cache(
        self,
        stats_cache_paths: list[Path],
        result: AdapterResult,
        since: str | None,
        until: str | None,
        allow_fallback: bool,
    ) -> dict[str, Any]:
        for sc_path in stats_cache_paths:
            try:
                raw = json.loads(sc_path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError) as exc:
                result.warnings.append(f"stats_cache_error:{sc_path.name}:{exc.__class__.__name__}")
                continue
            if not isinstance(raw, dict):
                continue

            meta: dict[str, Any] = {
                "last_computed_date": raw.get("lastComputedDate"),
                "first_session_date": raw.get("firstSessionDate"),
                "total_sessions": _to_int(raw.get("totalSessions")),
                "total_messages": _to_int(raw.get("totalMessages")),
                "used_as_fallback": False,
            }
            longest = raw.get("longestSession")
            if isinstance(longest, dict):
                meta["longest_session_duration_ms"] = _to_int(longest.get("duration"))
                meta["longest_session_messages"] = _to_int(longest.get("messageCount"))

            sc_dates: list[str] = []
            for raw_ts in (raw.get("firstSessionDate"), raw.get("lastComputedDate")):
                d_str, _, _ = parse_timestamp(raw_ts)
                if d_str:
                    sc_dates.append(d_str)

            daily_activity = raw.get("dailyActivity")
            if isinstance(daily_activity, list):
                for d in daily_activity:
                    if isinstance(d, dict) and d.get("date"):
                        sc_dates.append(str(d["date"])[:10])
                in_range_days = [
                    d
                    for d in daily_activity
                    if isinstance(d, dict) and in_date_range(str(d.get("date") or ""), since, until)
                ]
                meta["daily_activity_days"] = len(in_range_days)
                meta["daily_activity_sessions"] = sum(_to_int(d.get("sessionCount")) for d in in_range_days)
                meta["daily_activity_tool_calls"] = sum(_to_int(d.get("toolCallCount")) for d in in_range_days)

            daily_models_raw = raw.get("dailyModelTokens")
            if isinstance(daily_models_raw, list):
                for row in daily_models_raw:
                    if isinstance(row, dict) and row.get("date"):
                        sc_dates.append(str(row["date"])[:10])
            meta["span_days"] = _span_days(sc_dates)

            if allow_fallback:
                added = 0
                daily_models = raw.get("dailyModelTokens")
                if isinstance(daily_models, list):
                    for row in daily_models:
                        if not isinstance(row, dict):
                            continue
                        day = str(row.get("date") or "")
                        if not in_date_range(day, since, until):
                            continue
                        tbm = row.get("tokensByModel")
                        if not isinstance(tbm, dict):
                            continue
                        for model, tok in tbm.items():
                            count = _to_int(tok)
                            if count <= 0:
                                continue
                            ev = TokenEvent(
                                agent=self.name,
                                day=day,
                                hour=None,
                                model=str(model or "unknown"),
                                session_id=f"stats-cache:{day}",
                                input_tokens=count,
                            )
                            accumulate_event(result, ev)
                            added += 1

                # Secondary fallback to aggregate modelUsage if dailyModelTokens was empty
                if added == 0 and isinstance(raw.get("modelUsage"), dict):
                    fallback_day = str(raw.get("lastComputedDate") or "")
                    if in_date_range(fallback_day, since, until):
                        for model, mu in raw["modelUsage"].items():
                            if not isinstance(mu, dict):
                                continue
                            ev = TokenEvent(
                                agent=self.name,
                                day=fallback_day,
                                hour=None,
                                model=str(model or "unknown"),
                                session_id="stats-cache:summary",
                                input_tokens=_to_int(mu.get("inputTokens")),
                                output_tokens=_to_int(mu.get("outputTokens")),
                                cache_read_tokens=_to_int(mu.get("cacheReadInputTokens")),
                                cache_write_tokens=_to_int(mu.get("cacheCreationInputTokens")),
                                cost_usd=_to_float(mu.get("costUSD")),
                            )
                            if ev.total_tokens > 0:
                                accumulate_event(result, ev)
                                added += 1

                if added > 0:
                    meta["used_as_fallback"] = True
                    result.warnings.append("used_stats_cache_fallback")

            return meta
        return {}
