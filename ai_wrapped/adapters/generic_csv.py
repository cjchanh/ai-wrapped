"""Generic user-supplied CSV / JSONL / JSON adapter for any unsupported AI tool."""

from __future__ import annotations

import math
import csv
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


def _safe_int(value: Any) -> int:
    if value is None or value == "":
        return 0
    try:
        return max(0, int(round(float(str(value).strip().replace(",", "")))))
    except ValueError:
        return 0


def _safe_float(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        v = float(str(value).strip().lstrip("$").replace(",", ""))
        return v if math.isfinite(v) and v >= 0 else None
    except ValueError:
        return None


def _pick(row: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] not in (None, ""):
            return row[k]
    return None


def _normalize_row(raw: dict[str, Any]) -> dict[str, Any]:
    return {str(k).strip().lower(): v for k, v in raw.items() if k is not None}


class GenericAdapter(BaseAdapter):
    """Parses user-supplied CSV, JSONL, or JSON telemetry files via ``extra_paths``.

    Expected canonical schema (extra aliases also accepted):
    ``date,agent,model,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,cost_usd``
    """

    name = "generic"
    display_name = "Generic CSV / JSONL"
    category = "generic"
    stability = "supported"
    description = "Ingests user-supplied CSV or JSONL usage exports via extra_paths for any AI tool."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        # Only activates when the user explicitly supplies files/directories via extra_paths.
        return []

    def _discover_files(self, detected: list[Path]) -> list[Path]:
        files: list[Path] = []
        seen: set[str] = set()
        allowed_suffixes = (".csv", ".tsv", ".jsonl", ".ndjson", ".jsonl.zst", ".json")

        def _add(p: Path) -> None:
            if not p.is_file():
                return
            lname = p.name.lower()
            if not lname.endswith(allowed_suffixes):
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

    def _iter_records(self, path: Path, warnings: list[str]) -> list[dict[str, Any]]:
        lname = path.name.lower()
        if lname.endswith((".jsonl", ".ndjson", ".jsonl.zst")):
            return list(iter_jsonl(path, warnings=warnings))

        if lname.endswith((".csv", ".tsv")):
            delimiter = "\t" if lname.endswith(".tsv") else ","
            rows: list[dict[str, Any]] = []
            try:
                with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
                    reader = csv.DictReader(fh, delimiter=delimiter)
                    for r in reader:
                        if isinstance(r, dict):
                            rows.append(r)
            except (OSError, csv.Error) as exc:
                warnings.append(f"generic_csv_error:{path.name}:{exc.__class__.__name__}")
            return rows

        if lname.endswith(".json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError) as exc:
                warnings.append(f"generic_json_error:{path.name}:{exc.__class__.__name__}")
                return []
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict)]
            if isinstance(data, dict):
                for key in ("events", "records", "rows", "usage", "data"):
                    arr = data.get(key)
                    if isinstance(arr, list):
                        return [x for x in arr if isinstance(x, dict)]
                return [data]
        return []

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
        rows_parsed = 0
        rows_skipped = 0
        total_cost_usd = 0.0
        agent_tokens: Counter[str] = Counter()
        agent_costs: dict[str, float] = defaultdict(float)
        sessions_map: dict[str, SessionRecord] = {}

        for fpath in files:
            result.source_paths.append(str(fpath))
            for raw_row in self._iter_records(fpath, result.warnings):
                row = _normalize_row(raw_row)
                ts_raw = _pick(row, "date", "day", "timestamp", "time", "created_at", "ts")
                day, hour, epoch = parse_timestamp(ts_raw)
                if not day:
                    rows_skipped += 1
                    continue
                if date_filtered and not in_date_range(day, since, until):
                    continue

                # Optional explicit hour override
                hour_raw = _pick(row, "hour")
                if hour_raw is not None:
                    try:
                        h_int = int(hour_raw)
                        if 0 <= h_int <= 23:
                            hour = h_int
                    except (TypeError, ValueError):
                        pass

                row_agent = str(_pick(row, "agent", "tool", "source", "provider") or self.name).strip() or self.name
                model = str(_pick(row, "model", "model_id", "model_name") or "unknown").strip() or "unknown"
                workspace = safe_workspace_name(_pick(row, "workspace", "project", "repo", "cwd"))
                sid = str(_pick(row, "session_id", "session", "conversation_id") or f"{row_agent}:{day}").strip()

                inp = _safe_int(_pick(row, "input_tokens", "prompt_tokens", "input", "tokens_in"))
                out = _safe_int(_pick(row, "output_tokens", "completion_tokens", "output", "tokens_out"))
                cr = _safe_int(
                    _pick(row, "cache_read_tokens", "cache_read", "cached_tokens", "cache_reads", "cache_hit_tokens")
                )
                cw = _safe_int(
                    _pick(row, "cache_write_tokens", "cache_write", "cache_writes", "cache_creation_tokens")
                )
                reas = _safe_int(_pick(row, "reasoning_tokens", "thinking_tokens", "reasoning"))
                if inp == 0 and out == 0 and cr == 0 and cw == 0 and reas == 0:
                    tot = _safe_int(_pick(row, "total_tokens", "total"))
                    if tot > 0:
                        inp = tot

                cost = _safe_float(_pick(row, "cost_usd", "cost", "usd", "spend_usd"))
                if inp + out + cr + cw + reas == 0 and cost is None:
                    rows_skipped += 1
                    continue

                ev = TokenEvent(
                    agent=row_agent,
                    day=day,
                    hour=hour,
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
                rows_parsed += 1
                agent_tokens[row_agent] += ev.total_tokens
                if cost is not None:
                    total_cost_usd += cost
                    agent_costs[row_agent] += cost

                # Optional tool call tracking
                tool_raw = _pick(row, "tool_name", "tools")
                if isinstance(tool_raw, str) and tool_raw.strip():
                    for part in tool_raw.split(";"):
                        tname = part.strip()
                        if tname:
                            result.tool_counts[tname] = result.tool_counts.get(tname, 0) + 1

                srec = sessions_map.get(sid)
                if srec is None:
                    srec = SessionRecord(
                        agent=row_agent,
                        session_id=sid,
                        day=day,
                        hour=hour,
                        started_at=epoch,
                        ended_at=epoch,
                        model=model,
                        workspace=workspace,
                        message_count=1,
                        tokens=TokenBucket(inp, out, cr, cw, reas),
                    )
                    sessions_map[sid] = srec
                else:
                    srec.message_count += 1
                    srec.tokens.add_counts(inp, out, cr, cw, reas)
                    if epoch is not None:
                        if srec.started_at is None or epoch < srec.started_at:
                            srec.started_at = epoch
                        if srec.ended_at is None or epoch > srec.ended_at:
                            srec.ended_at = epoch
                        if srec.started_at is not None and srec.ended_at is not None:
                            srec.duration_sec = round(max(0.0, srec.ended_at - srec.started_at), 3)

        result.sessions = sorted(
            sessions_map.values(),
            key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id),
        )
        result.extra_metrics = {
            "total_cost_usd": round(total_cost_usd, 6),
            "rows_parsed": rows_parsed,
            "rows_skipped": rows_skipped,
            "agents": {
                ag: {
                    "tokens": tok,
                    "cost_usd": round(agent_costs.get(ag, 0.0), 6),
                }
                for ag, tok in agent_tokens.most_common()
            },
        }
        return result
