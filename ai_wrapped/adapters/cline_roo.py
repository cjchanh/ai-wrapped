"""Adapters for Cline and Roo Code task logs (CLI + VS Code / Cursor globalStorage)."""

from __future__ import annotations

import math
import json
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    in_date_range,
    parse_timestamp,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("testing", ("test", "pytest", "jest", "vitest", "spec", "assert")),
    ("debugging", ("bug", "fix", "error", "crash", "traceback", "fail")),
    ("refactor", ("refactor", "clean", "simplify", "rename")),
    ("architecture", ("design", "architect", "schema", "api", "interface")),
    ("security", ("security", "auth", "secret", "privacy", "audit")),
    ("frontend", ("react", "css", "html", "component", "ui", "layout")),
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


def _read_json(path: Path, warnings: list[str]) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        warnings.append(f"json_error:{path.name}:{exc.__class__.__name__}")
        return None


def _extract_text_from_content(content: Any) -> str:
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


class _ClineFamilyAdapter(BaseAdapter):
    """Shared parser for Cline and Roo Code task directories."""

    category = "ide"
    stability = "experimental"
    extension_id: str = ""
    home_dotdir: str = ""

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        paths: list[Path] = []
        if self.home_dotdir:
            paths.append(base / self.home_dotdir / "tasks")
            paths.append(base / self.home_dotdir / "data" / "tasks")
        if self.extension_id:
            editors = ("Code", "Cursor", "Code - Insiders", "Windsurf", "VSCodium")
            for ed in editors:
                paths.append(
                    base / "Library" / "Application Support" / ed / "User" / "globalStorage" / self.extension_id / "tasks"
                )
                paths.append(
                    base / ".config" / ed / "User" / "globalStorage" / self.extension_id / "tasks"
                )
                paths.append(
                    base / "AppData" / "Roaming" / ed / "User" / "globalStorage" / self.extension_id / "tasks"
                )
        return paths

    def _discover_task_dirs(self, detected: list[Path]) -> list[Path]:
        task_dirs: list[Path] = []
        seen: set[str] = set()

        def _add_dir(d: Path) -> None:
            try:
                key = str(d.resolve())
            except OSError:
                key = str(d)
            if key not in seen:
                seen.add(key)
                task_dirs.append(d)

        for p in detected:
            if p.is_file():
                if p.name in ("ui_messages.json", "api_conversation_history.json", "task_metadata.json"):
                    _add_dir(p.parent)
            elif p.is_dir():
                if (p / "ui_messages.json").is_file() or (p / "api_conversation_history.json").is_file():
                    _add_dir(p)
                    continue
                # Check if p contains a nested tasks/ dir
                nested_tasks = p / "tasks"
                scan_root = nested_tasks if nested_tasks.is_dir() else p
                try:
                    for child in sorted(scan_root.iterdir()):
                        if child.is_dir() and (
                            (child / "ui_messages.json").is_file()
                            or (child / "api_conversation_history.json").is_file()
                        ):
                            _add_dir(child)
                except OSError:
                    continue
        return task_dirs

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
        task_dirs = self._discover_task_dirs(detected)
        if not task_dirs:
            return result

        result.detected = True
        date_filtered = bool(since or until)
        total_cost_usd = 0.0
        sessions: list[SessionRecord] = []

        for tdir in task_dirs:
            tid = tdir.name
            ui_path = tdir / "ui_messages.json"
            api_path = tdir / "api_conversation_history.json"
            meta_path = tdir / "task_metadata.json"

            if ui_path.is_file():
                result.source_paths.append(str(ui_path))
            if api_path.is_file():
                result.source_paths.append(str(api_path))

            # Optional metadata file (model_usage / workspace)
            default_model = "unknown"
            workspace = ""
            if meta_path.is_file():
                meta_obj = _read_json(meta_path, result.warnings)
                if isinstance(meta_obj, dict):
                    if meta_obj.get("workspace") or meta_obj.get("cwd"):
                        workspace = safe_workspace_name(meta_obj.get("workspace") or meta_obj.get("cwd"))
                    mu = meta_obj.get("model_usage")
                    if isinstance(mu, list):
                        for item in mu:
                            if isinstance(item, dict) and (item.get("model_id") or item.get("model")):
                                default_model = str(item.get("model_id") or item.get("model"))
                                break
                    elif meta_obj.get("model"):
                        default_model = str(meta_obj["model"])

            # Fallback timestamp from task directory name (Cline/Roo uses Unix ms epoch as task ID)
            fb_day, fb_hour, fb_epoch = parse_timestamp(tid)
            min_ts: float | None = fb_epoch
            max_ts: float | None = fb_epoch
            first_day = fb_day
            first_hour = fb_hour

            sess_bucket = TokenBucket()
            sess_model_tokens: Counter[str] = Counter()
            ui_tools: Counter[str] = Counter()
            api_tools: Counter[str] = Counter()
            prompt_lengths: list[int] = []
            prompt_topics: set[str] = set()
            msg_count = 0
            err_count = 0
            any_event_in_range = False
            saw_api_req_started_tokens = False

            # 1. Parse ui_messages.json
            ui_messages = _read_json(ui_path, result.warnings) if ui_path.is_file() else None
            if isinstance(ui_messages, list):
                deferred_finished: list[tuple[str, int | None, dict[str, Any]]] = []
                for idx, item in enumerate(ui_messages):
                    if not isinstance(item, dict):
                        continue
                    ts_val = item.get("ts") or item.get("timestamp")
                    day, hour, epoch = parse_timestamp(ts_val)
                    if epoch is not None:
                        if min_ts is None or epoch < min_ts:
                            min_ts = epoch
                            if day:
                                first_day = day
                                first_hour = hour
                        if max_ts is None or epoch > max_ts:
                            max_ts = epoch

                    say = str(item.get("say") or "")
                    ask = str(item.get("ask") or "")
                    raw_text = item.get("text")

                    if say in ("error", "diff_error") or ask == "api_req_failed":
                        err_count += 1

                    if say in ("text", "user_feedback") and isinstance(raw_text, str) and raw_text.strip():
                        if (idx == 0 or say == "user_feedback") and include_prompts:
                            prompt_lengths.append(len(raw_text))
                            prompt_topics.update(_extract_topics(raw_text))

                    if say == "tool" and isinstance(raw_text, str):
                        try:
                            tobj = json.loads(raw_text)
                            if isinstance(tobj, dict) and tobj.get("tool"):
                                ui_tools[str(tobj["tool"])] += 1
                        except json.JSONDecodeError:
                            pass
                    elif say == "command":
                        ui_tools["execute_command"] += 1

                    if say in ("api_req_started", "api_req_finished"):
                        payload: dict[str, Any] | None = None
                        if isinstance(raw_text, str) and raw_text.strip().startswith("{"):
                            try:
                                parsed = json.loads(raw_text)
                                if isinstance(parsed, dict):
                                    payload = parsed
                            except json.JSONDecodeError:
                                payload = None
                        elif isinstance(raw_text, dict):
                            payload = raw_text
                        elif any(k in item for k in ("tokensIn", "tokensOut", "cacheReads", "cacheWrites")):
                            payload = item

                        if payload is None:
                            continue

                        if payload.get("cancelReason") or payload.get("streamingFailedMessage"):
                            err_count += 1

                        if say == "api_req_finished":
                            deferred_finished.append((day or first_day, hour if hour is not None else first_hour, payload))
                            continue

                        ev_day = day or first_day
                        ev_hour = hour if hour is not None else first_hour
                        inp = _safe_int(payload.get("tokensIn") or payload.get("tokens_in") or payload.get("inputTokens"))
                        out = _safe_int(payload.get("tokensOut") or payload.get("tokens_out") or payload.get("outputTokens"))
                        cw = _safe_int(payload.get("cacheWrites") or payload.get("cache_writes") or payload.get("cacheWriteTokens"))
                        cr = _safe_int(payload.get("cacheReads") or payload.get("cache_reads") or payload.get("cacheReadTokens"))
                        reas = _safe_int(payload.get("reasoningTokens") or payload.get("reasoning_tokens"))
                        cost = _safe_float(payload.get("cost"))
                        mdl = str(
                            payload.get("model")
                            or payload.get("apiModelId")
                            or payload.get("modelId")
                            or default_model
                        ).strip() or "unknown"
                        if mdl != "unknown":
                            default_model = mdl

                        if inp + out + cr + cw + reas > 0 or cost > 0:
                            saw_api_req_started_tokens = True
                            if date_filtered and not in_date_range(ev_day, since, until):
                                continue
                            ev = TokenEvent(
                                agent=self.name,
                                day=ev_day,
                                hour=ev_hour,
                                model=mdl,
                                session_id=tid,
                                workspace=workspace,
                                input_tokens=inp,
                                output_tokens=out,
                                cache_read_tokens=cr,
                                cache_write_tokens=cw,
                                reasoning_tokens=reas,
                                cost_usd=cost if cost > 0 else None,
                            )
                            accumulate_event(result, ev)
                            sess_bucket.add_counts(inp, out, cr, cw, reas)
                            sess_model_tokens[mdl] += max(1, ev.total_tokens)
                            total_cost_usd += cost
                            any_event_in_range = True

                # Fallback to api_req_finished only if api_req_started carried no token counts
                if not saw_api_req_started_tokens:
                    for ev_day, ev_hour, payload in deferred_finished:
                        inp = _safe_int(payload.get("tokensIn") or payload.get("tokens_in"))
                        out = _safe_int(payload.get("tokensOut") or payload.get("tokens_out"))
                        cw = _safe_int(payload.get("cacheWrites") or payload.get("cache_writes"))
                        cr = _safe_int(payload.get("cacheReads") or payload.get("cache_reads"))
                        cost = _safe_float(payload.get("cost"))
                        if inp + out + cr + cw == 0 and cost <= 0:
                            continue
                        if date_filtered and not in_date_range(ev_day, since, until):
                            continue
                        mdl = str(payload.get("model") or default_model).strip() or "unknown"
                        ev = TokenEvent(
                            agent=self.name,
                            day=ev_day,
                            hour=ev_hour,
                            model=mdl,
                            session_id=tid,
                            workspace=workspace,
                            input_tokens=inp,
                            output_tokens=out,
                            cache_read_tokens=cr,
                            cache_write_tokens=cw,
                            cost_usd=cost if cost > 0 else None,
                        )
                        accumulate_event(result, ev)
                        sess_bucket.add_counts(inp, out, cr, cw, 0)
                        sess_model_tokens[mdl] += max(1, ev.total_tokens)
                        total_cost_usd += cost
                        any_event_in_range = True

            # 2. Parse api_conversation_history.json
            api_hist = _read_json(api_path, result.warnings) if api_path.is_file() else None
            if isinstance(api_hist, list):
                api_user_prompts: list[int] = []
                for msg in api_hist:
                    if not isinstance(msg, dict):
                        continue
                    msg_count += 1
                    role = str(msg.get("role") or "")
                    content = msg.get("content")
                    if role == "user":
                        txt = _extract_text_from_content(content)
                        if txt and include_prompts:
                            api_user_prompts.append(len(txt))
                            prompt_topics.update(_extract_topics(txt))
                    if isinstance(content, list):
                        for blk in content:
                            if not isinstance(blk, dict):
                                continue
                            btype = blk.get("type")
                            if btype in ("tool_use", "toolCall"):
                                tname = blk.get("name")
                                if tname:
                                    api_tools[str(tname)] += 1
                            elif btype == "tool_result" and blk.get("is_error"):
                                err_count += 1
                if not prompt_lengths and api_user_prompts:
                    prompt_lengths = api_user_prompts

            if date_filtered and not any_event_in_range and not in_date_range(first_day, since, until):
                continue

            tools = api_tools if api_tools else ui_tools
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
                else default_model
            )
            sessions.append(
                SessionRecord(
                    agent=self.name,
                    session_id=tid,
                    day=first_day,
                    hour=first_hour,
                    started_at=min_ts,
                    ended_at=max_ts,
                    duration_sec=duration,
                    model=primary_model,
                    workspace=workspace,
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
            "task_count": len(result.sessions),
        }
        return result


class ClineAdapter(_ClineFamilyAdapter):
    """Parser for Cline CLI and VS Code / Cursor extension task telemetry."""

    name = "cline"
    display_name = "Cline"
    stability = "experimental"
    extension_id = "saoudrizwan.claude-dev"
    home_dotdir = ".cline"
    description = "Parses Cline tasks (ui_messages.json and api_conversation_history.json) across CLI and IDE storage."


class RooCodeAdapter(_ClineFamilyAdapter):
    """Parser for Roo Code extension task telemetry."""

    name = "roo-code"
    display_name = "Roo Code"
    stability = "experimental"
    extension_id = "rooveterinaryinc.roo-cline"
    home_dotdir = ".roo"
    description = "Parses Roo Code tasks (ui_messages.json and api_conversation_history.json) across IDE storage."
