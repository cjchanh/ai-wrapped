"""Codex CLI session rollout adapter (.jsonl and .jsonl.zst)."""

from __future__ import annotations

import datetime as _dt
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    extract_prompt_topics,
    in_date_range,
    iter_jsonl,
    parse_timestamp,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_MAX_TOPICS_PER_SESSION = 20
_ROLLOUT_DATE_RE = re.compile(r"^rollout-(\d{4}-\d{2}-\d{2})T")
_INJECTED_PREFIXES = (
    "# AGENTS.md",
    "<INSTRUCTIONS>",
    "<environment_context>",
    "<permissions ",
    "<collaboration_mode>",
    "<skills_instructions>",
)


_NOISY_REASONING_MARKERS = ('"type":"reasoning"', '"type": "reasoning"')
_KEEP_LINE_MARKERS = ('"token_count"', '"session_meta"', '"turn_context"', '"user_message"')


def _iter_codex_objects(path: Path, warnings: list[str]):
    """Fast-path JSONL reader that skips giant encrypted reasoning blobs before json.loads."""
    if path.suffix.lower() == ".zst":
        yield from iter_jsonl(path, warnings=warnings)
        return
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                if any(m in line for m in _NOISY_REASONING_MARKERS) and not any(
                    k in line for k in _KEEP_LINE_MARKERS
                ):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError as exc:
        warnings.append(f"read_error:{path.name}:{exc.__class__.__name__}")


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


def _extract_user_message_text(payload: dict[str, Any]) -> str:
    """Extract genuine user prompt text from a Codex response_item or user_message payload."""
    ptype = payload.get("type")
    if ptype == "user_message":
        msg = payload.get("message") or payload.get("text") or ""
        return msg.strip() if isinstance(msg, str) else ""

    if ptype == "message" and payload.get("role") == "user":
        content = payload.get("content")
        parts: list[str] = []
        if isinstance(content, str):
            parts.append(content.strip())
        elif isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") in ("input_text", "text"):
                    txt = item.get("text")
                    if isinstance(txt, str) and txt.strip():
                        parts.append(txt.strip())
        joined = "\n".join(p for p in parts if p)
        if not joined:
            return ""
        # Skip boilerplate system/context injection messages.
        if joined.startswith(_INJECTED_PREFIXES):
            return ""
        return joined

    return ""


def _usage_tuple(d: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
    return (
        _to_int(d.get("input_tokens")),
        _to_int(d.get("cached_input_tokens")),
        _to_int(d.get("cache_write_input_tokens")),
        _to_int(d.get("output_tokens")),
        _to_int(d.get("reasoning_output_tokens")),
        _to_int(d.get("total_tokens")),
    )


def _split_codex_delta(
    delta: tuple[int, int, int, int, int, int],
    includes_reasoning: bool,
) -> tuple[int, int, int, int, int]:
    """Return disjoint (fresh_input, visible_output, cache_read, cache_write, reasoning)."""
    raw_in, cache_read, cache_write, raw_out, reasoning, _raw_total = delta
    fresh_in = max(0, raw_in - cache_read) if raw_in >= cache_read else raw_in
    if includes_reasoning and raw_out >= reasoning:
        visible_out = max(0, raw_out - reasoning)
    else:
        visible_out = raw_out
    return (fresh_in, visible_out, cache_read, cache_write, reasoning)


class CodexAdapter(BaseAdapter):
    name = "codex"
    display_name = "Codex CLI"
    category = "cli"
    stability = "supported"
    description = "Codex CLI session rollouts (.jsonl and .jsonl.zst)"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        return [
            base / ".codex" / "sessions",
            base / ".codex" / "archived_sessions",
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
        until_cutoff_day: str | None = None
        if until:
            try:
                until_cutoff_day = (
                    _dt.datetime.strptime(until, "%Y-%m-%d") + _dt.timedelta(days=1)
                ).strftime("%Y-%m-%d")
            except ValueError:
                until_cutoff_day = None
        rollout_files: list[tuple[Path, bool]] = []
        seen_resolved: set[str] = set()

        for path in found:
            is_archived = "archived_sessions" in path.parts
            try:
                if path.is_file():
                    if path.name.endswith((".jsonl", ".jsonl.zst")):
                        key = str(path.resolve())
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            rollout_files.append((path, is_archived))
                elif path.is_dir():
                    patterns = ("**/rollout-*.jsonl", "**/rollout-*.jsonl.zst")
                    matched = False
                    for pat in patterns:
                        for candidate in sorted(path.glob(pat)):
                            matched = True
                            try:
                                key = str(candidate.resolve())
                            except OSError:
                                continue
                            if key not in seen_resolved:
                                seen_resolved.add(key)
                                rollout_files.append((candidate, is_archived))
                    # Fallback for custom extra directories with arbitrary *.jsonl[.zst] names
                    if not matched and extra_paths and path in [p.expanduser() for p in extra_paths]:
                        for pat in ("**/*.jsonl", "**/*.jsonl.zst"):
                            for candidate in sorted(path.glob(pat)):
                                try:
                                    key = str(candidate.resolve())
                                except OSError:
                                    continue
                                if key not in seen_resolved:
                                    seen_resolved.add(key)
                                    rollout_files.append((candidate, is_archived))
            except OSError as exc:
                result.warnings.append(f"scan_error:{path.name}:{exc.__class__.__name__}")

        seen_session_ids: set[str] = set()
        zst_count = 0
        jsonl_count = 0
        archived_count = 0
        subagent_sessions = 0

        for path, is_archived in rollout_files:
            if until_cutoff_day is not None:
                m_date = _ROLLOUT_DATE_RE.match(path.name)
                if m_date and m_date.group(1) > until_cutoff_day:
                    continue
            try:
                st = path.stat()
            except OSError:
                continue
            if since_epoch is not None and st.st_mtime < (since_epoch - 86400.0):
                continue

            if path.suffix.lower() == ".zst":
                zst_count += 1
            else:
                jsonl_count += 1
            if is_archived:
                archived_count += 1

            parsed = self._scan_rollout(
                path=path,
                since=since,
                until=until,
                include_prompts=include_prompts,
                warnings=result.warnings,
            )
            if parsed is None:
                continue

            sess: SessionRecord = parsed["session"]
            events: list[TokenEvent] = parsed["events"]
            if sess.session_id in seen_session_ids:
                continue
            seen_session_ids.add(sess.session_id)

            if not events and sess.message_count == 0 and sess.tool_call_count == 0:
                continue
            if not events and not in_date_range(sess.day, since, until):
                continue

            for ev in events:
                accumulate_event(result, ev)
            for tname, tcnt in sess.tool_counts.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + tcnt
            if sess.parent_session_id:
                subagent_sessions += 1
            result.sessions.append(sess)

        result.extra_metrics.update(
            {
                "jsonl_files": jsonl_count,
                "zst_files": zst_count,
                "archived_files": archived_count,
                "subagent_sessions": subagent_sessions,
            }
        )
        return result

    def _scan_rollout(
        self,
        path: Path,
        since: str | None,
        until: str | None,
        include_prompts: bool,
        warnings: list[str],
    ) -> dict[str, Any] | None:
        session_id = ""
        parent_session_id: str | None = None
        workspace = ""
        current_model = "unknown"
        first_epoch: float | None = None
        last_epoch: float | None = None
        first_day = ""
        first_hour: int | None = None
        fallback_day = ""
        fallback_hour: int | None = None

        prev_total: tuple[int, int, int, int, int, int] | None = None
        events: list[TokenEvent] = []
        sess_bucket = TokenBucket()
        tool_counts: Counter[str] = Counter()
        model_tokens: Counter[str] = Counter()
        prompt_lengths: list[int] = []
        prompt_topics: list[str] = []
        seen_user_texts: set[tuple[str, str]] = set()
        message_count = 0
        error_count = 0
        saw_any = False

        for obj in _iter_codex_objects(path, warnings=warnings):
            saw_any = True
            ev_type = obj.get("type")
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                payload = {}

            day, hour, epoch = parse_timestamp(obj.get("timestamp") or payload.get("timestamp"))
            if day and not fallback_day:
                fallback_day = day
                fallback_hour = hour
            if epoch is not None and in_date_range(day, since, until):
                if first_epoch is None or epoch < first_epoch:
                    first_epoch = epoch
                    first_day = day
                    first_hour = hour
                if last_epoch is None or epoch > last_epoch:
                    last_epoch = epoch

            if ev_type == "session_meta":
                sid = payload.get("session_id") or payload.get("id")
                if isinstance(sid, str) and sid:
                    session_id = sid
                if not workspace and isinstance(payload.get("cwd"), str):
                    workspace = safe_workspace_name(payload["cwd"])
                mdl = payload.get("model")
                if isinstance(mdl, str) and mdl.strip():
                    current_model = mdl.strip()
                psid = payload.get("parent_session_id") or payload.get("forked_from_id")
                if isinstance(psid, str) and psid:
                    parent_session_id = psid
                continue

            if ev_type == "turn_context":
                mdl = payload.get("model")
                if isinstance(mdl, str) and mdl.strip():
                    current_model = mdl.strip()
                if not workspace and isinstance(payload.get("cwd"), str):
                    workspace = safe_workspace_name(payload["cwd"])
                continue

            ptype = payload.get("type")

            if ev_type == "response_item":
                if ptype in ("function_call", "custom_tool_call", "local_shell_call", "web_search_call"):
                    if not day or in_date_range(day, since, until):
                        tname = str(payload.get("name") or ptype or "unknown").strip() or "unknown"
                        tool_counts[tname] += 1
                    continue
                if ptype == "message":
                    role = payload.get("role")
                    if role == "user":
                        if not day or in_date_range(day, since, until):
                            text = _extract_user_message_text(payload)
                            if text:
                                turn_key = (day, text[:200])
                                if turn_key not in seen_user_texts:
                                    seen_user_texts.add(turn_key)
                                    message_count += 1
                                    if include_prompts:
                                        prompt_lengths.append(len(text))
                                        if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                            for topic in extract_prompt_topics(text):
                                                if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                                    prompt_topics.append(topic)
                    elif role == "assistant":
                        if not day or in_date_range(day, since, until):
                            message_count += 1
                    continue
                if ptype in ("function_call_output", "custom_tool_call_output"):
                    out_str = payload.get("output")
                    if isinstance(out_str, str) and '"exit_code":' in out_str and '"exit_code":0' not in out_str and '"exit_code": 0' not in out_str:
                        if not day or in_date_range(day, since, until):
                            error_count += 1
                    continue

            if ev_type == "event_msg":
                if ptype == "user_message":
                    if not day or in_date_range(day, since, until):
                        text = _extract_user_message_text(payload)
                        if text:
                            turn_key = (day, text[:200])
                            if turn_key not in seen_user_texts:
                                seen_user_texts.add(turn_key)
                                message_count += 1
                                if include_prompts:
                                    prompt_lengths.append(len(text))
                                    if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                        for topic in extract_prompt_topics(text):
                                            if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                                prompt_topics.append(topic)
                    continue

                if ptype == "error":
                    if not day or in_date_range(day, since, until):
                        error_count += 1
                    continue

                if ptype == "token_count":
                    info = payload.get("info")
                    if not isinstance(info, dict):
                        continue
                    tot_dict = info.get("total_token_usage")
                    last_dict = info.get("last_token_usage")

                    delta_tuple: tuple[int, int, int, int, int, int] | None = None
                    if isinstance(tot_dict, dict):
                        cur_tot = _usage_tuple(tot_dict)
                        if prev_total is not None:
                            if cur_tot == prev_total:
                                # Duplicate snapshot; do not double count.
                                continue
                            if all(cur_tot[i] >= prev_total[i] for i in range(5)):
                                delta_tuple = tuple(cur_tot[i] - prev_total[i] for i in range(6))  # type: ignore[assignment]
                            elif isinstance(last_dict, dict):
                                delta_tuple = _usage_tuple(last_dict)
                            else:
                                delta_tuple = cur_tot
                        else:
                            delta_tuple = _usage_tuple(last_dict) if isinstance(last_dict, dict) else cur_tot
                        prev_total = cur_tot
                    elif isinstance(last_dict, dict):
                        delta_tuple = _usage_tuple(last_dict)

                    if delta_tuple is None or sum(delta_tuple[:5]) <= 0:
                        continue

                    includes_reasoning = bool(info.get("last_usage_includes_reasoning", True))
                    fresh, vis_out, c_read, c_write, reasoning = _split_codex_delta(
                        delta_tuple,
                        includes_reasoning=includes_reasoning,
                    )
                    ev_day = day or fallback_day
                    ev_hour = hour if hour is not None else fallback_hour
                    if not in_date_range(ev_day, since, until):
                        continue

                    ev = TokenEvent(
                        agent=self.name,
                        day=ev_day,
                        hour=ev_hour,
                        model=current_model,
                        session_id=session_id or path.name.removesuffix(".zst").removesuffix(".jsonl"),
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
                    model_tokens[current_model] += ev.total_tokens
                    if not first_day:
                        first_day = ev_day
                        first_hour = ev_hour

        if not saw_any:
            return None

        if not session_id:
            session_id = path.name.removesuffix(".zst").removesuffix(".jsonl")
            for ev in events:
                ev.session_id = session_id

        top_model = model_tokens.most_common(1)[0][0] if model_tokens else current_model
        duration = (
            max(0.0, last_epoch - first_epoch)
            if first_epoch is not None and last_epoch is not None
            else 0.0
        )

        session = SessionRecord(
            agent=self.name,
            session_id=session_id,
            day=first_day or fallback_day,
            hour=first_hour if first_hour is not None else fallback_hour,
            started_at=first_epoch,
            ended_at=last_epoch,
            duration_sec=round(duration, 2),
            model=top_model,
            workspace=workspace,
            parent_session_id=parent_session_id,
            message_count=message_count + len(events),
            tool_call_count=sum(tool_counts.values()),
            tokens=sess_bucket,
            tool_counts=dict(tool_counts),
            prompt_lengths=prompt_lengths,
            prompt_topics=prompt_topics,
            error_count=error_count,
        )
        return {"session": session, "events": events}
