"""Adapter for Pi Agent JSONL session logs."""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    in_date_range,
    iter_jsonl,
    parse_timestamp,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("testing", ("test", "pytest", "verify", "assert", "spec")),
    ("debugging", ("bug", "fix", "error", "traceback", "fail")),
    ("refactor", ("refactor", "clean", "simplify", "rename")),
    ("architecture", ("design", "architect", "schema", "pipeline")),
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


def _safe_float(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        v = float(value)
        return v if math.isfinite(v) and v > 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "text" and isinstance(blk.get("text"), str):
                parts.append(blk["text"])
            elif isinstance(blk, str):
                parts.append(blk)
        return "\n".join(parts)
    return ""


class PiAgentAdapter(BaseAdapter):
    """Parser for Pi Agent ``~/.pi/agent/sessions/**/*.jsonl`` files."""

    name = "pi"
    display_name = "Pi Agent"
    category = "cli"
    stability = "supported"
    description = "Parses Pi Agent JSONL session transcripts, token usage, costs, models, and tool calls."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".pi" / "agent" / "sessions",
            base / ".pi" / "sessions",
            base / ".local" / "share" / "pi" / "sessions",
            base / "AppData" / "Local" / "pi" / "sessions",
        ]

    def _discover_files(self, detected: list[Path]) -> list[Path]:
        files: list[Path] = []
        seen: set[str] = set()
        for p in detected:
            cands: list[Path] = []
            if p.is_file() and p.name.endswith((".jsonl", ".jsonl.zst")):
                cands.append(p)
            elif p.is_dir():
                cands.extend(sorted(p.rglob("*.jsonl")))
                cands.extend(sorted(p.rglob("*.jsonl.zst")))
            for c in cands:
                if not c.is_file():
                    continue
                try:
                    key = str(c.resolve())
                except OSError:
                    key = str(c)
                if key not in seen:
                    seen.add(key)
                    files.append(c)
        return files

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
        files = self._discover_files(detected)
        if not files:
            return result

        result.detected = True
        date_filtered = bool(since or until)
        total_cost_usd = 0.0
        providers: Counter[str] = Counter()
        thinking_levels: Counter[str] = Counter()
        sessions: list[SessionRecord] = []

        for jf in files:
            result.source_paths.append(str(jf))
            sid = jf.stem
            if sid.endswith(".jsonl"):
                sid = sid[:-6]
            workspace = ""
            parent_sid: str | None = None
            current_model = "unknown"
            current_provider = ""

            min_ts: float | None = None
            max_ts: float | None = None
            first_day = ""
            first_hour: int | None = None

            sess_bucket = TokenBucket()
            sess_model_tokens: Counter[str] = Counter()
            asst_tools: Counter[str] = Counter()
            result_tools: Counter[str] = Counter()
            prompt_lengths: list[int] = []
            prompt_topics: set[str] = set()
            msg_count = 0
            err_count = 0
            any_event_in_range = False

            for obj in iter_jsonl(jf, warnings=result.warnings):
                etype = obj.get("type")
                day, hour, epoch = parse_timestamp(obj.get("timestamp"))
                if epoch is not None:
                    if min_ts is None or epoch < min_ts:
                        min_ts = epoch
                        if day:
                            first_day = day
                            first_hour = hour
                    if max_ts is None or epoch > max_ts:
                        max_ts = epoch

                if etype == "session":
                    if obj.get("id"):
                        sid = str(obj["id"])
                    if obj.get("cwd"):
                        workspace = safe_workspace_name(obj["cwd"])
                    if obj.get("parentSession"):
                        parent_sid = str(obj["parentSession"])

                elif etype == "model_change":
                    mdl = obj.get("modelId") or obj.get("model")
                    if mdl:
                        current_model = str(mdl)
                    if obj.get("provider"):
                        current_provider = str(obj["provider"])

                elif etype == "thinking_level_change":
                    lvl = obj.get("thinkingLevel")
                    if lvl:
                        thinking_levels[str(lvl)] += 1

                elif etype == "message":
                    msg = obj.get("message")
                    if not isinstance(msg, dict):
                        continue
                    msg_count += 1
                    role = str(msg.get("role") or "")
                    m_day, m_hour, m_epoch = parse_timestamp(msg.get("timestamp"))
                    ev_day = day or m_day or first_day
                    ev_hour = hour if hour is not None else (m_hour if m_hour is not None else first_hour)
                    if m_epoch is not None:
                        if min_ts is None or m_epoch < min_ts:
                            min_ts = m_epoch
                            if m_day and not first_day:
                                first_day = m_day
                                first_hour = m_hour
                        if max_ts is None or m_epoch > max_ts:
                            max_ts = m_epoch

                    if role == "user":
                        txt = _extract_content_text(msg.get("content"))
                        if txt and include_prompts:
                            prompt_lengths.append(len(txt))
                            prompt_topics.update(_extract_topics(txt))

                    elif role == "toolResult":
                        tname = msg.get("toolName") or msg.get("name")
                        if tname:
                            result_tools[str(tname)] += 1
                        if msg.get("isError"):
                            err_count += 1

                    elif role == "assistant":
                        mdl = str(msg.get("model") or msg.get("responseModel") or current_model or "unknown").strip() or "unknown"
                        prov = str(msg.get("provider") or current_provider or "").strip()
                        if mdl != "unknown":
                            current_model = mdl
                        if prov:
                            current_provider = prov

                        stop_reason = str(msg.get("stopReason") or "").lower()
                        if stop_reason in ("error", "aborted") or msg.get("errorMessage"):
                            err_count += 1

                        content = msg.get("content")
                        if isinstance(content, list):
                            for blk in content:
                                if not isinstance(blk, dict):
                                    continue
                                btype = blk.get("type")
                                if btype in ("toolCall", "tool_use", "functionCall"):
                                    tname = blk.get("name")
                                    if tname:
                                        asst_tools[str(tname)] += 1

                        usage = msg.get("usage")
                        if isinstance(usage, dict):
                            if date_filtered and not in_date_range(ev_day, since, until):
                                continue
                            inp = _safe_int(usage.get("input") or usage.get("input_tokens"))
                            out = _safe_int(usage.get("output") or usage.get("output_tokens"))
                            cr = _safe_int(usage.get("cacheRead") or usage.get("cache_read_tokens"))
                            cw = _safe_int(usage.get("cacheWrite") or usage.get("cache_write_tokens"))
                            reas = _safe_int(
                                usage.get("reasoning")
                                or usage.get("reasoningTokens")
                                or usage.get("reasoning_tokens")
                            )
                            total_reported = _safe_int(
                                usage.get("totalTokens") or usage.get("total_tokens")
                            )
                            # Pi reports totalTokens == input + output + cacheRead + cacheWrite
                            # (output already includes reasoning); avoid double-counting reasoning.
                            if (
                                reas > 0
                                and out >= reas
                                and total_reported > 0
                                and (inp + out + cr + cw) == total_reported
                            ):
                                out = out - reas
                            cost_raw = usage.get("cost")
                            ev_cost: float | None = None
                            if isinstance(cost_raw, dict):
                                cval = _safe_float(cost_raw.get("total"))
                                if cval > 0:
                                    ev_cost = cval
                            elif cost_raw is not None:
                                cval = _safe_float(cost_raw)
                                if cval > 0:
                                    ev_cost = cval

                            if inp + out + cr + cw + reas > 0 or ev_cost is not None:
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
                                    cost_usd=ev_cost,
                                )
                                accumulate_event(result, ev)
                                sess_bucket.add_counts(inp, out, cr, cw, reas)
                                sess_model_tokens[mdl] += max(1, ev.total_tokens)
                                if ev_cost is not None:
                                    total_cost_usd += ev_cost
                                if prov:
                                    providers[prov] += ev.total_tokens
                                any_event_in_range = True

            if date_filtered and not any_event_in_range and not in_date_range(first_day, since, until):
                continue

            tools = asst_tools if asst_tools else result_tools
            for tname, cnt in tools.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt

            duration = (
                round(max(0.0, max_ts - min_ts), 3)
                if (min_ts is not None and max_ts is not None and max_ts >= min_ts)
                else 0.0
            )
            primary_model = (
                sess_model_tokens.most_common(1)[0][0]
                if sess_model_tokens
                else current_model
            )
            sessions.append(
                SessionRecord(
                    agent=self.name,
                    session_id=sid,
                    day=first_day,
                    hour=first_hour,
                    started_at=min_ts,
                    ended_at=max_ts,
                    duration_sec=duration,
                    model=primary_model,
                    workspace=workspace,
                    parent_session_id=parent_sid,
                    message_count=msg_count,
                    tool_call_count=sum(tools.values()),
                    tokens=sess_bucket,
                    tool_counts=dict(tools),
                    prompt_lengths=prompt_lengths,
                    prompt_topics=sorted(prompt_topics) if include_prompts else [],
                    error_count=err_count,
                )
            )

        result.sessions = sorted(
            sessions, key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id)
        )
        result.extra_metrics = {
            "total_cost_usd": round(total_cost_usd, 6),
            "providers": dict(providers.most_common()),
            "thinking_levels": dict(thinking_levels),
        }
        return result
