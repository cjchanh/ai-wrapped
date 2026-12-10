"""Upstream export importer for ccusage, tokscale, and CodeBurn JSON artifacts."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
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


import math


_KNOWN_AGENT_SLUGS: dict[str, str] = {
    "claude": "claude",
    "claude-code": "claude",
    "claude_code": "claude",
    "codex": "codex",
    "codex-cli": "codex",
    "cursor": "cursor",
    "opencode": "opencode",
    "antigravity": "antigravity",
    "gemini": "gemini-cli",
    "gemini-cli": "gemini-cli",
    "devin": "devin",
    "grok": "grok",
    "muse": "muse",
    "hermes": "hermes",
    "pi": "pi",
    "cline": "cline",
    "roo": "roo-code",
    "roo-code": "roo-code",
    "continue": "continue",
    "aider": "aider",
    "goose": "goose",
    "zed": "zed",
    "windsurf": "windsurf",
    "copilot": "copilot",
    "kiro": "kiro",
    "crush": "crush",
    "factory": "factory",
    "droid": "factory",
    "amp": "amp",
}


def _safe_int(value: Any) -> int:
    if value is None or value == "" or isinstance(value, bool):
        return 0
    try:
        v = float(str(value).strip().replace(",", ""))
        if not math.isfinite(v):
            return 0
        return max(0, int(round(v)))
    except (TypeError, ValueError):
        return 0


def _safe_float(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        v = float(str(value).strip().lstrip("$").replace(",", ""))
        return v if math.isfinite(v) and v >= 0 else None
    except (TypeError, ValueError):
        return None


def _pick(obj: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in obj and obj[k] not in (None, ""):
            return obj[k]
    return None


def _extract_tokens_and_cost(
    obj: dict[str, Any],
) -> tuple[int, int, int, int, int, float | None]:
    """Extract strictly separate 5-bucket token counts plus optional cost."""
    nested: dict[str, Any] | None = None
    for nkey in ("tokens", "tokenBreakdown", "tokenCounts", "token_counts"):
        if isinstance(obj.get(nkey), dict):
            nested = obj[nkey]
            break
    src = nested if nested is not None else obj

    inp = _safe_int(
        _pick(src, "inputTokens", "input_tokens", "input", "promptTokens", "prompt_tokens")
    )
    out = _safe_int(
        _pick(src, "outputTokens", "output_tokens", "output", "completionTokens", "completion_tokens")
    )
    cr = _safe_int(
        _pick(
            src,
            "cacheReadTokens",
            "cache_read_tokens",
            "cacheRead",
            "cache_read",
            "cachedTokens",
            "cached_tokens",
            "cacheReadInputTokens",
        )
    )
    cw = _safe_int(
        _pick(
            src,
            "cacheCreationTokens",
            "cacheWriteTokens",
            "cache_creation_tokens",
            "cache_write_tokens",
            "cacheWrite",
            "cache_write",
            "cacheCreationInputTokens",
        )
    )
    reas = _safe_int(
        _pick(
            src,
            "reasoningTokens",
            "reasoning_tokens",
            "reasoning",
            "thinkingTokens",
            "thinking_tokens",
        )
    )

    if inp == 0 and out == 0 and cr == 0 and cw == 0 and reas == 0:
        # Check parent dict if nested tokens dict was partial/empty
        if nested is not None:
            inp = _safe_int(_pick(obj, "inputTokens", "input_tokens", "input"))
            out = _safe_int(_pick(obj, "outputTokens", "output_tokens", "output"))
            cr = _safe_int(_pick(obj, "cacheReadTokens", "cache_read_tokens", "cacheRead"))
            cw = _safe_int(
                _pick(
                    obj,
                    "cacheCreationTokens",
                    "cacheWriteTokens",
                    "cache_creation_tokens",
                    "cache_write_tokens",
                    "cacheWrite",
                )
            )
            reas = _safe_int(_pick(obj, "reasoningTokens", "reasoning_tokens", "reasoning"))

    if inp == 0 and out == 0 and cr == 0 and cw == 0 and reas == 0:
        tot = _safe_int(_pick(src, "totalTokens", "total_tokens") or _pick(obj, "totalTokens", "total_tokens"))
        if tot > 0:
            inp = tot

    cost_raw = _pick(obj, "totalCost", "costUSD", "cost_usd", "total_cost", "cost")
    if cost_raw is None and nested is not None:
        cost_raw = _pick(nested, "totalCost", "costUSD", "cost_usd", "cost")
    if cost_raw is None and isinstance(obj.get("totals"), dict):
        cost_raw = _pick(obj["totals"], "cost", "totalCost", "costUSD", "cost_usd")
    if isinstance(cost_raw, dict):
        cost = _safe_float(_pick(cost_raw, "total", "usd", "totalCost"))
    else:
        cost = _safe_float(cost_raw)

    return (inp, out, cr, cw, reas, cost)


def _detect_format(data: Any) -> str:
    """Classify an upstream JSON payload as ccusage, tokscale, codeburn, or generic-upstream."""
    if isinstance(data, dict):
        tool_hint = str(
            _pick(data, "schema", "tool", "generator", "source", "exporter", "format") or ""
        ).lower()
        meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
        meta_hint = str(_pick(meta, "schema", "tool", "generator", "source", "exporter") or "").lower()
        combined = f"{tool_hint} {meta_hint}"
        if "ccusage" in combined:
            return "ccusage"
        if "tokscale" in combined:
            return "tokscale"
        if "codeburn" in combined:
            return "codeburn"

        if "contributions" in data and isinstance(data["contributions"], list):
            return "tokscale"

        # Structural heuristics
        for key in ("daily", "sessions", "blocks", "monthly"):
            arr = data.get(key)
            if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                sample = arr[0]
                if any(
                    k in sample
                    for k in ("cacheCreationTokens", "modelsUsed", "modelBreakdowns", "totalCost", "tokenCounts")
                ):
                    return "ccusage"
                tok_dict = sample.get("tokens") if isinstance(sample.get("tokens"), dict) else {}
                if any(
                    k in sample or k in tok_dict
                    for k in ("cacheRead", "cacheWrite", "reasoning", "sources", "clients", "client", "tokenBreakdown")
                ):
                    return "tokscale"
                if any(k in sample for k in ("project", "tool", "tokens")):
                    return "codeburn"

        if "entries" in data and isinstance(data["entries"], list) and data["entries"]:
            sample = data["entries"][0]
            if isinstance(sample, dict):
                tok_dict = sample.get("tokens") if isinstance(sample.get("tokens"), dict) else {}
                if any(
                    k in sample or k in tok_dict
                    for k in ("client", "clients", "sources", "cacheRead", "cacheWrite", "reasoning", "tokenBreakdown")
                ):
                    return "tokscale"
                if "tokens" in sample and isinstance(sample["tokens"], dict):
                    return "codeburn"
                if any(k in sample for k in ("project", "tool")):
                    return "codeburn"
                return "tokscale"

        if "records" in data and isinstance(data["records"], list):
            return "codeburn"

        if "models" in data and isinstance(data["models"], (list, dict)):
            return "tokscale"

    elif isinstance(data, list) and data and isinstance(data[0], dict):
        sample = data[0]
        if any(k in sample for k in ("cacheCreationTokens", "modelsUsed", "modelBreakdowns")):
            return "ccusage"
        if "tokens" in sample and isinstance(sample["tokens"], dict):
            return "codeburn"
        if any(k in sample for k in ("cacheRead", "cacheWrite", "reasoning")):
            return "tokscale"
        if any(k in sample for k in ("project", "tool")):
            return "codeburn"

    return "upstream"


def _default_agent_for_format(fmt: str, root_meta: dict[str, Any]) -> str:
    meta = root_meta.get("metadata") if isinstance(root_meta.get("metadata"), dict) else {}
    agents = meta.get("agents")
    if isinstance(agents, list) and len(agents) == 1 and isinstance(agents[0], str) and agents[0].strip():
        return agents[0].strip().lower()
    for candidate in (
        root_meta.get("agent"),
        root_meta.get("source"),
        meta.get("agent"),
        meta.get("source"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            low = candidate.strip().lower()
            if low not in ("ccusage", "tokscale", "codeburn", "upstream", "json"):
                return low
    if fmt == "ccusage":
        return "claude"
    return "upstream"


def _extract_model_name(obj: dict[str, Any], fallback: str = "unknown") -> str:
    direct = _pick(obj, "modelName", "model", "modelId", "model_id", "model_name")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    models_used = obj.get("modelsUsed") or obj.get("models_used") or obj.get("models")
    if isinstance(models_used, list):
        for m in models_used:
            if isinstance(m, str) and m.strip():
                return m.strip()
            if isinstance(m, dict):
                nm = _pick(m, "modelName", "model", "name", "id")
                if isinstance(nm, str) and nm.strip():
                    return nm.strip()
    return fallback


class UpstreamImportAdapter(BaseAdapter):
    """Interoperable importer for ``ccusage``, ``tokscale``, and ``CodeBurn`` JSON exports.

    Pass one or more exported JSON/JSONL files (or directories) via ``extra_paths``
    (CLI: ``--import-upstream <path>``). Tagged ``source_type="upstream"`` so downstream
    aggregation keeps upstream exports clearly labeled and avoids double-counting
    against native local scans.
    """

    name = "upstream"
    display_name = "Upstream Import"
    category = "upstream"
    stability = "supported"
    description = "Imports JSON exports from ccusage, tokscale, and CodeBurn without double-counting."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        # Strictly opt-in via extra_paths / --import-upstream.
        return []

    def _discover_files(self, detected: list[Path]) -> list[Path]:
        files: list[Path] = []
        seen: set[str] = set()
        allowed = (".json", ".jsonl", ".ndjson", ".jsonl.zst")

        def _add(p: Path) -> None:
            if not p.is_file():
                return
            if not p.name.lower().endswith(allowed):
                return
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key not in seen:
                seen.add(key)
                files.append(p)

        for p in detected:
            if p.is_file():
                _add(p)
            elif p.is_dir():
                for item in sorted(p.rglob("*")):
                    if item.is_file():
                        _add(item)
        return files

    def _emit_record(
        self,
        *,
        result: AdapterResult,
        sessions_map: dict[str, SessionRecord],
        upstream_agents: dict[str, dict[str, Any]],
        agent: str,
        day: str,
        hour: int | None,
        epoch: float | None,
        model: str,
        session_id: str,
        workspace: str,
        inp: int,
        out: int,
        cr: int,
        cw: int,
        reas: int,
        cost: float | None,
        tools: Counter[str] | None,
        since: str | None,
        until: str | None,
    ) -> bool:
        date_filtered = bool(since or until)
        if date_filtered and not in_date_range(day, since, until):
            return False
        if inp + out + cr + cw + reas == 0 and cost is None:
            return False

        ev = TokenEvent(
            agent=agent,
            day=day,
            hour=hour,
            model=model or "unknown",
            session_id=session_id,
            workspace=workspace,
            input_tokens=inp,
            output_tokens=out,
            cache_read_tokens=cr,
            cache_write_tokens=cw,
            reasoning_tokens=reas,
            cost_usd=cost,
        )
        accumulate_event(result, ev)

        ag_entry = upstream_agents[agent]
        ag_entry["tokens"] += ev.total_tokens
        ag_entry["fresh_io_tokens"] += inp + out + reas
        ag_entry["events"] += 1
        if cost is not None:
            ag_entry["cost_usd"] += cost

        if tools:
            for tname, cnt in tools.items():
                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt

        sid = session_id or f"upstream:{agent}:{day or 'unknown'}"
        srec = sessions_map.get(sid)
        if srec is None:
            srec = SessionRecord(
                agent=agent,
                session_id=sid,
                day=day,
                hour=hour,
                started_at=epoch,
                ended_at=epoch,
                model=model or "unknown",
                workspace=workspace,
                message_count=1,
                tool_call_count=sum(tools.values()) if tools else 0,
                tokens=TokenBucket(inp, out, cr, cw, reas),
                tool_counts=dict(tools) if tools else {},
            )
            sessions_map[sid] = srec
        else:
            srec.message_count += 1
            srec.tokens.add_counts(inp, out, cr, cw, reas)
            if tools:
                for tname, cnt in tools.items():
                    srec.tool_counts[tname] = srec.tool_counts.get(tname, 0) + cnt
                srec.tool_call_count = sum(srec.tool_counts.values())
            if epoch is not None:
                if srec.started_at is None or epoch < srec.started_at:
                    srec.started_at = epoch
                if srec.ended_at is None or epoch > srec.ended_at:
                    srec.ended_at = epoch
                if srec.started_at is not None and srec.ended_at is not None:
                    srec.duration_sec = round(max(0.0, srec.ended_at - srec.started_at), 3)
        return True

    def _extract_tools(self, item: dict[str, Any]) -> Counter[str]:
        tools: Counter[str] = Counter()
        t_single = item.get("tool") or item.get("tool_name")
        if isinstance(t_single, str) and t_single.strip():
            # Avoid treating exporter names or AI agent slugs as tool calls
            low = t_single.strip().lower()
            if low not in ("ccusage", "tokscale", "codeburn") and low not in _KNOWN_AGENT_SLUGS:
                tools[t_single.strip()] += 1
        t_many = item.get("tools") or item.get("tool_counts")
        if isinstance(t_many, dict):
            for k, v in t_many.items():
                cnt = _safe_int(v)
                if k and cnt > 0:
                    tools[str(k)] += cnt
        elif isinstance(t_many, list):
            for elem in t_many:
                if isinstance(elem, str) and elem.strip():
                    tools[elem.strip()] += 1
                elif isinstance(elem, dict) and elem.get("name"):
                    tools[str(elem["name"])] += max(1, _safe_int(elem.get("count") or 1))
        return tools

    def _ingest_item(
        self,
        item: dict[str, Any],
        *,
        default_agent: str,
        fallback_day: str,
        result: AdapterResult,
        sessions_map: dict[str, SessionRecord],
        upstream_agents: dict[str, dict[str, Any]],
        since: str | None,
        until: str | None,
    ) -> int:
        if item.get("isGap") is True:
            return 0
        count = 0
        ts_raw = _pick(
            item,
            "date",
            "day",
            "timestamp",
            "lastActivity",
            "last_activity",
            "created_at",
            "createdAt",
            "startTime",
            "month",
        )
        day, hour, epoch = parse_timestamp(ts_raw)
        if not day and isinstance(ts_raw, str) and len(ts_raw) == 7 and ts_raw[4] == "-":
            # Monthly aggregate YYYY-MM -> anchor to first of month
            day = f"{ts_raw}-01"
        if not day:
            day = fallback_day

        raw_agent = _pick(item, "agent", "source", "client", "provider")
        if not raw_agent:
            tool_val = str(item.get("tool") or "").strip().lower()
            if tool_val in _KNOWN_AGENT_SLUGS:
                raw_agent = _KNOWN_AGENT_SLUGS[tool_val]
        item_agent = str(raw_agent or default_agent).strip().lower() or default_agent
        item_agent = _KNOWN_AGENT_SLUGS.get(item_agent, item_agent)
        if item_agent in ("ccusage", "tokscale", "codeburn"):
            item_agent = default_agent

        workspace = safe_workspace_name(
            _pick(item, "projectPath", "project_path", "project", "workspace", "repo", "cwd")
        )
        sid = str(_pick(item, "sessionId", "session_id", "session", "id") or "").strip()
        tools = self._extract_tools(item)

        # 1. Prefer ccusage `modelBreakdowns` when present (exact per-model split, zero double-count)
        breakdowns = item.get("modelBreakdowns") or item.get("model_breakdowns")
        if isinstance(breakdowns, list) and breakdowns:
            emitted_any = False
            for idx, bd in enumerate(breakdowns):
                if not isinstance(bd, dict):
                    continue
                inp, out, cr, cw, reas, cost = _extract_tokens_and_cost(bd)
                mdl = _extract_model_name(bd, _extract_model_name(item))
                bd_agent = str(_pick(bd, "agent", "source", "client") or item_agent).strip().lower() or item_agent
                if self._emit_record(
                    result=result,
                    sessions_map=sessions_map,
                    upstream_agents=upstream_agents,
                    agent=bd_agent,
                    day=day,
                    hour=hour,
                    epoch=epoch,
                    model=mdl,
                    session_id=sid,
                    workspace=workspace,
                    inp=inp,
                    out=out,
                    cr=cr,
                    cw=cw,
                    reas=reas,
                    cost=cost,
                    tools=tools if idx == 0 else None,
                    since=since,
                    until=until,
                ):
                    count += 1
                    emitted_any = True
            if emitted_any:
                return count

        # 2. Handle tokscale nested `sources` / `clients` / `models` sub-records inside a daily row
        for sub_key in ("sources", "clients", "breakdown"):
            sub = item.get(sub_key)
            if isinstance(sub, dict) and sub:
                emitted_any = False
                for sub_name, sub_val in sub.items():
                    if not isinstance(sub_val, dict):
                        continue
                    inp, out, cr, cw, reas, cost = _extract_tokens_and_cost(sub_val)
                    sub_agent = str(sub_name).strip().lower() if sub_key in ("sources", "clients") else item_agent
                    sub_mdl = _extract_model_name(sub_val, _extract_model_name(item))
                    if self._emit_record(
                        result=result,
                        sessions_map=sessions_map,
                        upstream_agents=upstream_agents,
                        agent=sub_agent,
                        day=day,
                        hour=hour,
                        epoch=epoch,
                        model=sub_mdl,
                        session_id=sid,
                        workspace=workspace,
                        inp=inp,
                        out=out,
                        cr=cr,
                        cw=cw,
                        reas=reas,
                        cost=cost,
                        tools=None,
                        since=since,
                        until=until,
                    ):
                        count += 1
                        emitted_any = True
                if emitted_any:
                    return count
            elif isinstance(sub, list) and sub and isinstance(sub[0], dict):
                emitted_any = False
                for sub_val in sub:
                    if not isinstance(sub_val, dict):
                        continue
                    inp, out, cr, cw, reas, cost = _extract_tokens_and_cost(sub_val)
                    sub_agent = str(_pick(sub_val, "source", "agent", "client") or item_agent).strip().lower() or item_agent
                    sub_mdl = _extract_model_name(sub_val, _extract_model_name(item))
                    if self._emit_record(
                        result=result,
                        sessions_map=sessions_map,
                        upstream_agents=upstream_agents,
                        agent=sub_agent,
                        day=day,
                        hour=hour,
                        epoch=epoch,
                        model=sub_mdl,
                        session_id=sid,
                        workspace=workspace,
                        inp=inp,
                        out=out,
                        cr=cr,
                        cw=cw,
                        reas=reas,
                        cost=cost,
                        tools=None,
                        since=since,
                        until=until,
                    ):
                        count += 1
                        emitted_any = True
                if emitted_any:
                    return count

        # 3. Direct item-level usage
        inp, out, cr, cw, reas, cost = _extract_tokens_and_cost(item)
        mdl = _extract_model_name(item)
        if self._emit_record(
            result=result,
            sessions_map=sessions_map,
            upstream_agents=upstream_agents,
            agent=item_agent,
            day=day,
            hour=hour,
            epoch=epoch,
            model=mdl,
            session_id=sid,
            workspace=workspace,
            inp=inp,
            out=out,
            cr=cr,
            cw=cw,
            reas=reas,
            cost=cost,
            tools=tools if tools else None,
            since=since,
            until=until,
        ):
            count += 1
        return count

    def _parse_file(
        self,
        path: Path,
        result: AdapterResult,
        sessions_map: dict[str, SessionRecord],
        upstream_agents: dict[str, dict[str, Any]],
        formats_seen: set[str],
        since: str | None,
        until: str | None,
    ) -> int:
        lname = path.name.lower()
        records_added = 0

        if lname.endswith((".jsonl", ".ndjson", ".jsonl.zst")):
            items = list(iter_jsonl(path, warnings=result.warnings))
            if not items:
                return 0
            fmt = _detect_format(items)
            formats_seen.add(fmt)
            default_agent = _default_agent_for_format(fmt, {})
            for item in items:
                records_added += self._ingest_item(
                    item,
                    default_agent=default_agent,
                    fallback_day="",
                    result=result,
                    sessions_map=sessions_map,
                    upstream_agents=upstream_agents,
                    since=since,
                    until=until,
                )
            return records_added

        try:
            data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            result.warnings.append(f"upstream_json_error:{path.name}:{exc.__class__.__name__}")
            return 0

        fmt = _detect_format(data)
        formats_seen.add(fmt)

        if isinstance(data, list):
            default_agent = _default_agent_for_format(fmt, {})
            for item in data:
                if isinstance(item, dict):
                    records_added += self._ingest_item(
                        item,
                        default_agent=default_agent,
                        fallback_day="",
                        result=result,
                        sessions_map=sessions_map,
                        upstream_agents=upstream_agents,
                        since=since,
                        until=until,
                    )
            return records_added

        if not isinstance(data, dict):
            return 0

        default_agent = _default_agent_for_format(fmt, data)
        meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
        fb_day, _, _ = parse_timestamp(
            _pick(data, "date", "generatedAt", "generated_at", "as_of")
            or _pick(meta, "date", "generatedAt", "generated_at", "endDate", "end_date")
        )

        # Pick ONE canonical granularity array per file to avoid double-counting summary sections.
        # For CodeBurn v3 exports, `records` may be capped to 30 days while `daily` holds the full window.
        key_order = (
            ("daily", "days", "entries", "records", "sessions", "blocks", "monthly", "contributions")
            if fmt == "codeburn"
            else ("entries", "contributions", "sessions", "daily", "days", "records", "blocks", "monthly")
        )
        chosen_items: list[dict[str, Any]] = []
        for list_key in key_order:
            arr = data.get(list_key)
            if isinstance(arr, list) and arr:
                chosen_items = [x for x in arr if isinstance(x, dict)]
                if chosen_items:
                    break

        if chosen_items:
            for item in chosen_items:
                records_added += self._ingest_item(
                    item,
                    default_agent=default_agent,
                    fallback_day=fb_day,
                    result=result,
                    sessions_map=sessions_map,
                    upstream_agents=upstream_agents,
                    since=since,
                    until=until,
                )
            return records_added

        # Fallback: tokscale `models` summary (list or dict keyed by model name)
        models_block = data.get("models") or data.get("byModel")
        if isinstance(models_block, list):
            for item in models_block:
                if isinstance(item, dict):
                    records_added += self._ingest_item(
                        item,
                        default_agent=default_agent,
                        fallback_day=fb_day,
                        result=result,
                        sessions_map=sessions_map,
                        upstream_agents=upstream_agents,
                        since=since,
                        until=until,
                    )
            return records_added
        if isinstance(models_block, dict):
            for mname, mval in models_block.items():
                if isinstance(mval, dict):
                    merged = {"model": mname, **mval}
                    records_added += self._ingest_item(
                        merged,
                        default_agent=default_agent,
                        fallback_day=fb_day,
                        result=result,
                        sessions_map=sessions_map,
                        upstream_agents=upstream_agents,
                        since=since,
                        until=until,
                    )
            return records_added

        # Single-object fallback
        records_added += self._ingest_item(
            data,
            default_agent=default_agent,
            fallback_day=fb_day,
            result=result,
            sessions_map=sessions_map,
            upstream_agents=upstream_agents,
            since=since,
            until=until,
        )
        return records_added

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
            source_type="upstream",
        )
        detected = self.detect(home=home, extra_paths=extra_paths)
        files = self._discover_files(detected)
        if not files:
            return result

        result.detected = True
        sessions_map: dict[str, SessionRecord] = {}
        upstream_agents: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"tokens": 0, "fresh_io_tokens": 0, "cost_usd": 0.0, "events": 0}
        )
        formats_seen: set[str] = set()
        records_parsed = 0

        for fpath in files:
            result.source_paths.append(str(fpath))
            records_parsed += self._parse_file(
                fpath,
                result=result,
                sessions_map=sessions_map,
                upstream_agents=upstream_agents,
                formats_seen=formats_seen,
                since=since,
                until=until,
            )

        result.sessions = sorted(
            sessions_map.values(),
            key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id),
        )
        total_cost = sum(info["cost_usd"] for info in upstream_agents.values())
        result.extra_metrics = {
            "formats_detected": sorted(formats_seen),
            "records_parsed": records_parsed,
            "total_cost_usd": round(total_cost, 6),
            "upstream_agents": {
                ag: {
                    "tokens": info["tokens"],
                    "fresh_io_tokens": info["fresh_io_tokens"],
                    "cost_usd": round(info["cost_usd"], 6),
                    "events": info["events"],
                }
                for ag, info in sorted(
                    upstream_agents.items(), key=lambda kv: kv[1]["tokens"], reverse=True
                )
            },
        }
        return result
