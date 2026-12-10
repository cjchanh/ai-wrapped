"""Google Gemini CLI local session JSON adapter."""

from __future__ import annotations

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

_MAX_TOPICS_PER_SESSION = 20


def _to_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _snippet(text: str, limit: int = 120) -> str:
    return " ".join(text.split())[:limit]


def _extract_content_text(content: Any) -> str:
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
    if isinstance(content, dict):
        txt = content.get("text") or content.get("content")
        return txt.strip() if isinstance(txt, str) else ""
    return ""


def _split_gemini_tokens(tokens: dict[str, Any]) -> tuple[int, int, int, int, int] | None:
    """Normalize Gemini CLI tokens dict into disjoint (fresh_in, output, cache_read, cache_write, reasoning)."""
    raw_in = _to_int(tokens.get("input") or tokens.get("inputTokens") or tokens.get("prompt"))
    raw_out = _to_int(tokens.get("output") or tokens.get("outputTokens") or tokens.get("candidates"))
    cached = _to_int(tokens.get("cached") or tokens.get("cachedTokens") or tokens.get("cacheRead"))
    cache_write = _to_int(tokens.get("cacheWrite") or tokens.get("cacheCreation"))
    thoughts = _to_int(tokens.get("thoughts") or tokens.get("thoughtTokens") or tokens.get("reasoning"))
    tool_tok = _to_int(tokens.get("tool") or tokens.get("toolTokens"))
    raw_total = _to_int(tokens.get("total") or tokens.get("totalTokens"))

    if raw_in == 0 and raw_out == 0 and cached == 0 and cache_write == 0 and thoughts == 0 and tool_tok == 0:
        return None

    # Gemini API promptTokenCount (input) normally includes cachedContentTokenCount (cached).
    if cached > 0 and raw_in >= cached:
        sum_if_included = raw_in + raw_out + thoughts + tool_tok + cache_write
        sum_if_disjoint = raw_in + cached + raw_out + thoughts + tool_tok + cache_write
        if raw_total == 0 or abs(sum_if_included - raw_total) <= abs(sum_if_disjoint - raw_total):
            fresh_in = max(0, raw_in - cached)
        else:
            fresh_in = raw_in
    else:
        fresh_in = raw_in

    return (fresh_in, raw_out + tool_tok, cached, cache_write, thoughts)


class GeminiCLIAdapter(BaseAdapter):
    name = "gemini-cli"
    display_name = "Gemini CLI"
    category = "cli"
    stability = "experimental"
    description = "Google Gemini CLI local session JSON files (~/.gemini/tmp/**/chats/session-*.json)"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        return [base / ".gemini" / "tmp"]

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

        session_files: list[Path] = []
        seen_resolved: set[str] = set()
        for path in found:
            try:
                if path.is_file() and path.suffix.lower() == ".json":
                    key = str(path.resolve())
                    if key not in seen_resolved:
                        seen_resolved.add(key)
                        session_files.append(path)
                elif path.is_dir():
                    matched = False
                    for cand in sorted(path.rglob("chats/session-*.json")):
                        matched = True
                        try:
                            key = str(cand.resolve())
                        except OSError:
                            continue
                        if key not in seen_resolved:
                            seen_resolved.add(key)
                            session_files.append(cand)
                    if not matched:
                        for cand in sorted(path.glob("session-*.json")):
                            try:
                                key = str(cand.resolve())
                            except OSError:
                                continue
                            if key not in seen_resolved:
                                seen_resolved.add(key)
                                session_files.append(cand)
            except OSError as exc:
                result.warnings.append(f"scan_error:{path.name}:{exc.__class__.__name__}")

        seen_session_ids: set[str] = set()
        files_scanned = 0

        for sf in session_files:
            files_scanned += 1
            try:
                raw = json.loads(sf.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError) as exc:
                result.warnings.append(f"unreadable:{sf.name}:{exc.__class__.__name__}")
                continue
            if not isinstance(raw, dict):
                continue

            sid = str(raw.get("sessionId") or raw.get("id") or sf.stem).strip() or sf.stem
            if sid in seen_session_ids:
                continue

            workspace = safe_workspace_name(
                raw.get("cwd") or raw.get("projectName") or raw.get("workspace")
            )
            if not workspace and len(sf.parents) >= 2 and sf.parent.name == "chats":
                workspace = sf.parents[1].name

            sess_start_day, sess_start_hour, sess_start_epoch = parse_timestamp(
                raw.get("startTime") or raw.get("createdAt")
            )
            _, _, sess_end_epoch = parse_timestamp(raw.get("lastUpdated") or raw.get("updatedAt"))
            if not sess_start_day:
                try:
                    sess_start_day, sess_start_hour, sess_start_epoch = parse_timestamp(sf.stat().st_mtime)
                except OSError:
                    pass

            default_model = str(raw.get("model") or "gemini").strip() or "gemini"
            messages = raw.get("messages")
            if not isinstance(messages, list):
                messages = []

            first_epoch: float | None = None
            last_epoch: float | None = None
            first_day = ""
            first_hour: int | None = None

            events: list[TokenEvent] = []
            sess_bucket = TokenBucket()
            tool_counts: Counter[str] = Counter()
            model_tokens: Counter[str] = Counter()
            prompt_lengths: list[int] = []
            prompt_topics: list[str] = []
            msg_count = 0
            error_count = 0

            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                mtype = str(msg.get("type") or msg.get("role") or "").lower()
                day, hour, epoch = parse_timestamp(msg.get("timestamp") or msg.get("createdAt"))
                if not day:
                    day = sess_start_day
                    hour = sess_start_hour
                    epoch = sess_start_epoch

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

                if mtype == "error":
                    error_count += 1
                    continue

                if mtype == "user":
                    text = _extract_content_text(msg.get("content"))
                    if text:
                        msg_count += 1
                        if include_prompts:
                            prompt_lengths.append(len(text))
                            if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                for topic in extract_prompt_topics(text):
                                    if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                        prompt_topics.append(topic)
                    continue

                if mtype in ("gemini", "assistant", "model"):
                    msg_count += 1

                # Tool calls
                tcalls = msg.get("toolCalls") or msg.get("tool_calls")
                if isinstance(tcalls, list):
                    for tc in tcalls:
                        if not isinstance(tc, dict):
                            continue
                        tname = str(tc.get("name") or tc.get("tool") or "unknown").strip() or "unknown"
                        tool_counts[tname] += 1
                        status = str(tc.get("status") or "").lower()
                        if status in ("error", "failed", "cancelled") or tc.get("error"):
                            error_count += 1

                tokens_obj = msg.get("tokens")
                if isinstance(tokens_obj, dict):
                    split = _split_gemini_tokens(tokens_obj)
                    if split is not None:
                        fresh, out_t, c_read, c_write, reasoning = split
                        model = str(msg.get("model") or default_model).strip() or default_model
                        ev = TokenEvent(
                            agent=self.name,
                            day=day,
                            hour=hour,
                            model=model,
                            session_id=sid,
                            workspace=workspace,
                            input_tokens=fresh,
                            output_tokens=out_t,
                            cache_read_tokens=c_read,
                            cache_write_tokens=c_write,
                            reasoning_tokens=reasoning,
                        )
                        events.append(ev)
                        sess_bucket.add_counts(
                            input_tokens=fresh,
                            output_tokens=out_t,
                            cache_read_tokens=c_read,
                            cache_write_tokens=c_write,
                            reasoning_tokens=reasoning,
                        )
                        model_tokens[model] += ev.total_tokens

            if not events and msg_count == 0 and not tool_counts:
                continue

            seen_session_ids.add(sid)
            for ev in events:
                accumulate_event(result, ev)
            for tname, tcnt in tool_counts.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + tcnt

            if first_epoch is None:
                first_epoch = sess_start_epoch
            if last_epoch is None:
                last_epoch = sess_end_epoch or first_epoch
            duration = (
                max(0.0, last_epoch - first_epoch)
                if first_epoch is not None and last_epoch is not None
                else 0.0
            )
            top_model = model_tokens.most_common(1)[0][0] if model_tokens else default_model

            result.sessions.append(
                SessionRecord(
                    agent=self.name,
                    session_id=sid,
                    day=first_day or sess_start_day,
                    hour=first_hour if first_hour is not None else sess_start_hour,
                    started_at=first_epoch,
                    ended_at=last_epoch,
                    duration_sec=round(duration, 2),
                    model=top_model,
                    workspace=workspace,
                    message_count=msg_count,
                    tool_call_count=sum(tool_counts.values()),
                    tokens=sess_bucket,
                    tool_counts=dict(tool_counts),
                    prompt_lengths=prompt_lengths,
                    prompt_topics=prompt_topics,
                    error_count=error_count,
                )
            )

        result.extra_metrics["session_files_scanned"] = files_scanned
        return result
