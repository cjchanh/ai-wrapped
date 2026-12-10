"""Cursor local AI code tracking, chat stores, and CSV/JSON usage export adapter."""

from __future__ import annotations

import csv
import datetime as _dt
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    extract_prompt_topics,
    in_date_range,
    open_sqlite_ro,
    parse_timestamp,
    safe_float,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_MAX_TOPICS_PER_SESSION = 20
_POWERED_BY_RE = re.compile(r"powered by ([^\n]{2,64}?)(?:\.(?:\s|$)|$)", re.IGNORECASE)
_WORKSPACE_RE = re.compile(r"Workspace Path:\s*([^\n\r]+)")
def _strip_user_info_blocks(text: str) -> str:
    """Linear-time removal of <user_info>...</user_info> blocks (no ReDoS)."""
    if "<user_info>" not in text:
        return text
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        start = text.find("<user_info>", pos)
        if start == -1:
            out.append(text[pos:])
            break
        out.append(text[pos:start])
        end = text.find("</user_info>", start + 11)
        if end == -1:
            break
        pos = end + 12
    return "".join(out)
_CONFIG_JSON_NAMES = {
    "mcp.json",
    "hooks.json",
    "argv.json",
    "cli-config.json",
    "permissions.json",
    "statsig-cache.json",
    "ide_state.json",
    "agent-cli-state.json",
    "prompt_history.json",
}


def _to_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if not cleaned or cleaned in ("-", "N/A", "null", "None"):
            return 0
        try:
            return max(0, int(float(cleaned)))
        except ValueError:
            return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip().lstrip("$").replace(",", "").rstrip("%")
        if not cleaned or cleaned in ("-", "N/A", "null", "None"):
            return None
        return safe_float(cleaned)
    return safe_float(value)


def _date_to_epoch(day: str) -> float | None:
    try:
        return _dt.datetime.strptime(day, "%Y-%m-%d").timestamp()
    except ValueError:
        return None


def _snippet(text: str, limit: int = 120) -> str:
    return " ".join(text.split())[:limit]


def _norm_key(k: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", k.strip().lower()).strip("_")


def _extract_blob_text(content: Any) -> tuple[str, list[str]]:
    """Return (plain_text, tool_names) from a Cursor store.db JSON message content."""
    if isinstance(content, str):
        return (content, [])
    if not isinstance(content, list):
        return ("", [])
    parts: list[str] = []
    tools: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            itype = str(item.get("type") or "").lower()
            if itype in ("tool-call", "tool_use", "tool_call"):
                tname = str(item.get("toolName") or item.get("name") or "unknown").strip() or "unknown"
                tools.append(tname)
            elif itype in ("text", "reasoning"):
                txt = item.get("text")
                if isinstance(txt, str) and txt:
                    parts.append(txt)
    return ("\n".join(parts), tools)


class CursorAdapter(BaseAdapter):
    name = "cursor"
    display_name = "Cursor"
    category = "ide"
    stability = "supported"
    description = "Cursor local AI code tracking DB, chat stores, and CSV/JSON usage exports"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = (home or Path.home()).expanduser()
        cursor_dir = base / ".cursor"
        candidates: list[Path] = [
            cursor_dir / "ai-tracking" / "ai-code-tracking.db",
            cursor_dir / "chats",
        ]
        try:
            if cursor_dir.is_dir():
                for csv_file in sorted(cursor_dir.glob("*.csv")):
                    candidates.append(csv_file)
        except OSError:
            pass
        return candidates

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

        tracking_dbs: list[Path] = []
        chat_dirs: list[Path] = []
        store_dbs: list[Path] = []
        csv_files: list[Path] = []
        json_files: list[Path] = []

        for path in found:
            try:
                if path.is_file():
                    low = path.name.lower()
                    if low == "store.db":
                        store_dbs.append(path)
                    elif path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                        tracking_dbs.append(path)
                    elif path.suffix.lower() == ".csv":
                        csv_files.append(path)
                    elif path.suffix.lower() == ".json" and low not in _CONFIG_JSON_NAMES:
                        json_files.append(path)
                elif path.is_dir():
                    if path.name == "chats" or (path / "store.db").exists():
                        chat_dirs.append(path)
                    else:
                        # Extra dir: scan for tracking DBs, chat stores, and CSV/JSON exports.
                        for cand in sorted(path.glob("*.csv")):
                            csv_files.append(cand)
                        for cand in sorted(path.glob("*.json")):
                            if cand.name.lower() not in _CONFIG_JSON_NAMES:
                                json_files.append(cand)
                        if (path / "ai-tracking" / "ai-code-tracking.db").is_file():
                            tracking_dbs.append(path / "ai-tracking" / "ai-code-tracking.db")
                        if (path / "chats").is_dir():
                            chat_dirs.append(path / "chats")
            except OSError as exc:
                result.warnings.append(f"scan_error:{path.name}:{exc.__class__.__name__}")

        # 1. Exact CSV / JSON usage exports first so we know if real billing tokens exist.
        export_events = 0
        export_cost_usd = 0.0
        for cf in csv_files:
            ev_n, cost_v = self._scan_usage_csv(cf, result, since=since, until=until)
            export_events += ev_n
            export_cost_usd += cost_v
        for jf in json_files:
            ev_n, cost_v = self._scan_usage_json(jf, result, since=since, until=until)
            export_events += ev_n
            export_cost_usd += cost_v

        has_usage_export = export_events > 0

        # 2. Local AI code tracking SQLite database (scored_commits AI vs human stats).
        tracking_stats: dict[str, Any] = {}
        for tdb in tracking_dbs:
            stats = self._scan_tracking_db(tdb, since=since, until=until, warnings=result.warnings)
            if stats:
                tracking_stats = stats

        # 3. Local chat stores (~/.cursor/chats/*/*/store.db).
        all_stores: list[Path] = list(store_dbs)
        for cdir in chat_dirs:
            try:
                if (cdir / "store.db").is_file():
                    all_stores.append(cdir / "store.db")
                else:
                    all_stores.extend(sorted(cdir.glob("*/*/store.db")))
            except OSError:
                continue

        chat_stats = self._scan_chat_stores(
            store_paths=all_stores,
            result=result,
            since=since,
            until=until,
            include_prompts=include_prompts,
            emit_estimated_tokens=(not has_usage_export),
        )

        result.extra_metrics.update(
            {
                "has_usage_export": has_usage_export,
                "export_events": export_events,
                "export_cost_usd": round(export_cost_usd, 4),
                "tokens_estimated": (not has_usage_export and chat_stats["estimated_events"] > 0),
                "chat_stores_found": chat_stats["stores_found"],
                "chat_sessions_parsed": chat_stats["sessions_parsed"],
            }
        )
        if tracking_stats:
            result.extra_metrics["ai_code_tracking"] = tracking_stats

        return result

    def _scan_usage_csv(
        self,
        path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
    ) -> tuple[int, float]:
        added = 0
        total_cost = 0.0
        try:
            with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
                reader = csv.DictReader(fh)
                if not reader.fieldnames:
                    return (0, 0.0)
                for idx, raw_row in enumerate(reader):
                    row = {_norm_key(k): v for k, v in raw_row.items() if k is not None}
                    day, hour, _ = parse_timestamp(
                        row.get("date")
                        or row.get("timestamp")
                        or row.get("created_at")
                        or row.get("created")
                        or row.get("event_date")
                        or row.get("request_date")
                        or row.get("time")
                    )
                    if not in_date_range(day, since, until):
                        continue

                    model = str(row.get("model") or row.get("model_name") or "cursor").strip() or "cursor"
                    in_with_cw = _to_int(row.get("input_w_cache_write") or row.get("input_with_cache_write"))
                    in_no_cw = _to_int(
                        row.get("input_w_o_cache_write")
                        or row.get("input_without_cache_write")
                        or row.get("input_tokens")
                        or row.get("input")
                    )
                    c_write = _to_int(row.get("cache_write") or row.get("cache_write_tokens") or row.get("cache_creation"))
                    c_read = _to_int(
                        row.get("cache_read")
                        or row.get("cache_read_tokens")
                        or row.get("cache_read_input_tokens")
                        or row.get("cached_tokens")
                    )
                    out_t = _to_int(row.get("output_tokens") or row.get("output"))
                    reasoning = _to_int(row.get("reasoning_tokens") or row.get("thinking_tokens"))
                    total_col = _to_int(row.get("total_tokens") or row.get("total"))

                    # Cursor's official CSV export uses disjoint "Input (w/ Cache Write)" (cache
                    # write tokens) and "Input (w/o Cache Write)" (fresh input tokens). Only
                    # subtract in_no_cw when total_col explicitly proves in_with_cw is cumulative.
                    if c_write == 0 and in_with_cw > 0:
                        cumulative_sum = in_with_cw + c_read + out_t + reasoning
                        disjoint_sum = in_with_cw + in_no_cw + c_read + out_t + reasoning
                        if (
                            total_col > 0
                            and in_no_cw > 0
                            and in_with_cw >= in_no_cw
                            and abs(cumulative_sum - total_col) < abs(disjoint_sum - total_col)
                        ):
                            c_write = in_with_cw - in_no_cw
                        else:
                            c_write = in_with_cw
                    fresh_in = in_no_cw

                    if fresh_in == 0 and out_t == 0 and c_read == 0 and c_write == 0 and reasoning == 0:
                        if total_col > 0:
                            fresh_in = total_col
                        else:
                            continue

                    cost = _to_float(
                        row.get("cost")
                        or row.get("cost_usd")
                        or row.get("cost_in_usd")
                        or row.get("total_cost")
                    )
                    if cost is not None:
                        total_cost += cost

                    ev = TokenEvent(
                        agent=self.name,
                        day=day,
                        hour=hour,
                        model=model,
                        session_id=f"cursor-csv:{path.stem}:{day}:{idx}",
                        input_tokens=fresh_in,
                        output_tokens=out_t,
                        cache_read_tokens=c_read,
                        cache_write_tokens=c_write,
                        reasoning_tokens=reasoning,
                        cost_usd=cost,
                    )
                    accumulate_event(result, ev)
                    added += 1
        except (OSError, csv.Error) as exc:
            result.warnings.append(f"csv_error:{path.name}:{exc.__class__.__name__}")
        return (added, total_cost)

    def _scan_usage_json(
        self,
        path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
    ) -> tuple[int, float]:
        added = 0
        total_cost = 0.0
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            result.warnings.append(f"json_error:{path.name}:{exc.__class__.__name__}")
            return (0, 0.0)

        rows: list[Any] = []
        if isinstance(raw, list):
            rows = raw
        elif isinstance(raw, dict):
            for key in ("usageEvents", "events", "data", "items", "records"):
                val = raw.get(key)
                if isinstance(val, list):
                    rows = val
                    break

        for idx, item in enumerate(rows):
            if not isinstance(item, dict):
                continue
            day, hour, _ = parse_timestamp(
                item.get("timestamp") or item.get("date") or item.get("createdAt") or item.get("created_at")
            )
            if not in_date_range(day, since, until):
                continue
            tok = item.get("tokenUsage") if isinstance(item.get("tokenUsage"), dict) else item
            fresh_in = _to_int(tok.get("inputTokens") or tok.get("input_tokens") or tok.get("input"))
            out_t = _to_int(tok.get("outputTokens") or tok.get("output_tokens") or tok.get("output"))
            c_read = _to_int(tok.get("cacheReadTokens") or tok.get("cache_read_tokens") or tok.get("cacheRead"))
            c_write = _to_int(tok.get("cacheWriteTokens") or tok.get("cache_write_tokens") or tok.get("cacheWrite"))
            reasoning = _to_int(tok.get("reasoningTokens") or tok.get("reasoning_tokens"))
            if fresh_in == 0 and out_t == 0 and c_read == 0 and c_write == 0 and reasoning == 0:
                continue

            model = str(item.get("model") or item.get("modelName") or "cursor").strip() or "cursor"
            cost = _to_float(item.get("cost") or item.get("costUsd") or item.get("cost_usd"))
            if cost is None and item.get("costCents") is not None:
                c = _to_float(item.get("costCents"))
                if c is not None:
                    cost = c / 100.0
            if cost is not None:
                total_cost += cost

            ev = TokenEvent(
                agent=self.name,
                day=day,
                hour=hour,
                model=model,
                session_id=str(item.get("sessionId") or item.get("conversationId") or f"cursor-json:{path.stem}:{idx}"),
                input_tokens=fresh_in,
                output_tokens=out_t,
                cache_read_tokens=c_read,
                cache_write_tokens=c_write,
                reasoning_tokens=reasoning,
                cost_usd=cost,
            )
            accumulate_event(result, ev)
            added += 1
        return (added, total_cost)

    def _scan_tracking_db(
        self,
        db_path: Path,
        since: str | None,
        until: str | None,
        warnings: list[str],
    ) -> dict[str, Any]:
        stats: dict[str, Any] = {}
        try:
            with open_sqlite_ro(db_path) as con:
                tables = {
                    r[0]
                    for r in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "scored_commits" in tables:
                    commits = 0
                    lines_added = 0
                    lines_deleted = 0
                    tab_added = 0
                    tab_deleted = 0
                    composer_added = 0
                    composer_deleted = 0
                    human_added = 0
                    human_deleted = 0
                    blank_added = 0
                    v2_pcts: list[float] = []
                    branches: set[str] = set()
                    commit_days: set[str] = set()

                    for row in con.execute("SELECT * FROM scored_commits"):
                        rkeys = set(row.keys())
                        commit_date = row["commitDate"] if "commitDate" in rkeys else None
                        scored_at = row["scoredAt"] if "scoredAt" in rkeys else None
                        day, _, _ = parse_timestamp(commit_date)
                        if not day and commit_date:
                            try:
                                dt = _dt.datetime.strptime(
                                    str(commit_date).strip(),
                                    "%a %b %d %H:%M:%S %Y %z",
                                ).astimezone()
                                day = dt.strftime("%Y-%m-%d")
                            except ValueError:
                                day = ""
                        if not day:
                            day, _, _ = parse_timestamp(scored_at)
                        if (since or until) and not in_date_range(day, since, until):
                            continue
                        commits += 1
                        if day:
                            commit_days.add(day)
                        bname = row["branchName"] if "branchName" in rkeys else None
                        if bname:
                            branches.add(str(bname))
                        lines_added += _to_int(row["linesAdded"] if "linesAdded" in rkeys else 0)
                        lines_deleted += _to_int(row["linesDeleted"] if "linesDeleted" in rkeys else 0)
                        tab_added += _to_int(row["tabLinesAdded"] if "tabLinesAdded" in rkeys else 0)
                        tab_deleted += _to_int(row["tabLinesDeleted"] if "tabLinesDeleted" in rkeys else 0)
                        composer_added += _to_int(row["composerLinesAdded"] if "composerLinesAdded" in rkeys else 0)
                        composer_deleted += _to_int(row["composerLinesDeleted"] if "composerLinesDeleted" in rkeys else 0)
                        human_added += _to_int(row["humanLinesAdded"] if "humanLinesAdded" in rkeys else 0)
                        human_deleted += _to_int(row["humanLinesDeleted"] if "humanLinesDeleted" in rkeys else 0)
                        blank_added += _to_int(row["blankLinesAdded"] if "blankLinesAdded" in rkeys else 0)
                        v2_raw = row["v2AiPercentage"] if "v2AiPercentage" in rkeys else None
                        v1_raw = row["v1AiPercentage"] if "v1AiPercentage" in rkeys else None
                        pct = _to_float(v2_raw if v2_raw is not None else v1_raw)
                        if pct is not None:
                            v2_pcts.append(pct)

                    ai_added = tab_added + composer_added
                    non_blank_denom = ai_added + human_added
                    ai_share = round(100.0 * ai_added / non_blank_denom, 2) if non_blank_denom > 0 else 0.0
                    stats = {
                        "scored_commits": commits,
                        "active_commit_days": len(commit_days),
                        "branches": len(branches),
                        "lines_added": lines_added,
                        "lines_deleted": lines_deleted,
                        "tab_lines_added": tab_added,
                        "tab_lines_deleted": tab_deleted,
                        "composer_lines_added": composer_added,
                        "composer_lines_deleted": composer_deleted,
                        "ai_lines_added": ai_added,
                        "human_lines_added": human_added,
                        "human_lines_deleted": human_deleted,
                        "blank_lines_added": blank_added,
                        "ai_line_share_pct": ai_share,
                        "mean_commit_ai_pct": round(sum(v2_pcts) / len(v2_pcts), 2) if v2_pcts else None,
                    }

                if "ai_code_hashes" in tables:
                    cnt = con.execute("SELECT COUNT(*) FROM ai_code_hashes").fetchone()[0]
                    stats["ai_code_hashes"] = int(cnt or 0)
        except sqlite3.Error as exc:
            warnings.append(f"sqlite_error:{db_path.name}:{exc.__class__.__name__}")
        return stats

    def _scan_chat_stores(
        self,
        store_paths: list[Path],
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
        emit_estimated_tokens: bool,
    ) -> dict[str, int]:
        since_epoch = _date_to_epoch(since) if since else None
        seen_ids: set[str] = set()
        stores_found = len(store_paths)
        sessions_parsed = 0
        estimated_events = 0

        for st_path in store_paths:
            try:
                st = st_path.stat()
            except OSError:
                continue
            if since_epoch is not None and st.st_mtime < (since_epoch - 86400.0):
                continue

            try:
                with open_sqlite_ro(st_path) as con:
                    meta_row = con.execute("SELECT value FROM meta WHERE key = '0'").fetchone()
                    meta: dict[str, Any] = {}
                    if meta_row and meta_row[0]:
                        raw_meta = str(meta_row[0])
                        try:
                            meta = json.loads(bytes.fromhex(raw_meta).decode("utf-8", errors="replace"))
                        except (ValueError, json.JSONDecodeError):
                            try:
                                meta = json.loads(raw_meta)
                            except json.JSONDecodeError:
                                meta = {}

                    sid = str(meta.get("agentId") or st_path.parent.name).strip() or st_path.parent.name
                    if sid in seen_ids:
                        continue

                    day, hour, created_epoch = parse_timestamp(meta.get("createdAt") or st.st_mtime)
                    if not in_date_range(day, since, until):
                        continue

                    seen_ids.add(sid)
                    sessions_parsed += 1
                    model = str(meta.get("lastUsedModel") or meta.get("model") or "cursor").strip() or "cursor"
                    workspace = ""
                    tool_counts: Counter[str] = Counter()
                    prompt_lengths: list[int] = []
                    prompt_topics: list[str] = []
                    msg_count = 0
                    in_chars = 0
                    out_chars = 0

                    # Filter JSON blobs in SQLite C-side so binary protobuf rows are skipped fast.
                    blob_rows = con.execute(
                        "SELECT data FROM blobs WHERE substr(data, 1, 1) = X'7B' OR substr(data, 1, 1) = '{'"
                    )
                    for (bdata,) in blob_rows:
                        try:
                            raw_txt = bdata.decode("utf-8", errors="replace") if isinstance(bdata, (bytes, bytearray)) else str(bdata)
                            obj = json.loads(raw_txt)
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            continue
                        if not isinstance(obj, dict):
                            continue
                        role = str(obj.get("role") or "").lower()
                        text, tools = _extract_blob_text(obj.get("content"))

                        if role == "system":
                            if model == "cursor" and text:
                                m = _POWERED_BY_RE.search(text)
                                if m:
                                    model = m.group(1).strip()
                            in_chars += len(text)
                        elif role == "user":
                            msg_count += 1
                            if not workspace and text:
                                wm = _WORKSPACE_RE.search(text)
                                if wm:
                                    workspace = safe_workspace_name(wm.group(1).strip())
                            cleaned = _strip_user_info_blocks(text).strip()
                            if cleaned and include_prompts:
                                prompt_lengths.append(len(cleaned))
                                if len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                    for topic in extract_prompt_topics(cleaned):
                                        if topic not in prompt_topics and len(prompt_topics) < _MAX_TOPICS_PER_SESSION:
                                            prompt_topics.append(topic)
                            in_chars += len(text)
                        elif role == "assistant":
                            msg_count += 1
                            for tname in tools:
                                tool_counts[tname] += 1
                                result.tool_counts[tname] = result.tool_counts.get(tname, 0) + 1
                            out_chars += len(text) + len(tools) * 40
                        elif role == "tool":
                            in_chars += len(text)

                    est_in = in_chars // 4
                    est_out = out_chars // 4
                    sess_bucket = TokenBucket()
                    if emit_estimated_tokens and (est_in > 0 or est_out > 0):
                        ev = TokenEvent(
                            agent=self.name,
                            day=day,
                            hour=hour,
                            model=model,
                            session_id=sid,
                            workspace=workspace,
                            input_tokens=est_in,
                            output_tokens=est_out,
                        )
                        accumulate_event(result, ev)
                        sess_bucket.add_counts(input_tokens=est_in, output_tokens=est_out)
                        estimated_events += 1

                    end_epoch = max(created_epoch, st.st_mtime) if created_epoch is not None else st.st_mtime
                    duration = max(0.0, end_epoch - created_epoch) if created_epoch is not None else 0.0
                    # Cap absurd mtime drift (e.g., copied files) cleanly.
                    if duration > 7 * 86400:
                        duration = 0.0

                    result.sessions.append(
                        SessionRecord(
                            agent=self.name,
                            session_id=sid,
                            day=day,
                            hour=hour,
                            started_at=created_epoch,
                            ended_at=end_epoch if duration > 0 else created_epoch,
                            duration_sec=round(duration, 2),
                            model=model,
                            workspace=workspace,
                            message_count=msg_count,
                            tool_call_count=sum(tool_counts.values()),
                            tokens=sess_bucket,
                            tool_counts=dict(tool_counts),
                            prompt_lengths=prompt_lengths,
                            prompt_topics=prompt_topics,
                        )
                    )
            except sqlite3.Error as exc:
                result.warnings.append(f"chat_db_error:{st_path.parent.name}:{exc.__class__.__name__}")
                continue

        return {
            "stores_found": stores_found,
            "sessions_parsed": sessions_parsed,
            "estimated_events": estimated_events,
        }
