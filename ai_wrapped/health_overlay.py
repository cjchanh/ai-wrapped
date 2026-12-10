"""Optional Body-vs-Code health overlay plugin for ai-wrapped.

Pure Python stdlib module. Parses generic health CSV, JSON, or SQLite files
(auto-detecting columns dynamically via ``PRAGMA table_info`` using read-only
SQLite URIs, with zero hardcoded user paths) and correlates sleep bands,
workout days, and step counts against daily commits, code churn, and tokens.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

from ai_wrapped.adapters.base import in_date_range, open_sqlite_ro, parse_timestamp
from ai_wrapped.schema import HealthDayRecord, TokenBucket

_DATE_COL_CANDIDATES: tuple[str, ...] = (
    "day",
    "date",
    "calendar_date",
    "summary_date",
    "recorded_date",
    "metric_date",
    "local_date",
    "sleep_date",
    "workout_date",
    "start_day",
    "start_date",
)

_SLEEP_HOURS_COLS: tuple[str, ...] = (
    "sleep_hours",
    "sleep_hrs",
    "total_sleep_hours",
    "asleep_hours",
    "total_asleep_hours",
    "sleep_duration_hours",
)
_SLEEP_MIN_COLS: tuple[str, ...] = (
    "sleep_minutes",
    "sleep_min",
    "total_sleep_minutes",
    "asleep_minutes",
    "total_asleep_minutes",
    "asleep_min",
)
_SLEEP_SEC_COLS: tuple[str, ...] = (
    "sleep_seconds",
    "sleep_sec",
    "total_sleep_seconds",
    "asleep_seconds",
    "asleep_sec",
    "total_asleep_sec",
    "total_sleep_sec",
)
_STEPS_COLS: tuple[str, ...] = ("steps", "step_count", "total_steps", "daily_steps")
_RHR_COLS: tuple[str, ...] = (
    "resting_hr",
    "resting_heart_rate",
    "rhr",
    "resting_bpm",
    "resting_hr_bpm",
)
_WORKOUT_COUNT_COLS: tuple[str, ...] = ("workout_count", "workouts", "num_workouts")
_WORKOUT_MIN_COLS: tuple[str, ...] = (
    "workout_minutes",
    "workout_min",
    "exercise_minutes",
    "active_workout_minutes",
)
_WORKOUT_SEC_COLS: tuple[str, ...] = ("workout_seconds", "workout_sec")
_RECOVERY_COLS: tuple[str, ...] = (
    "recovery_band",
    "recovery",
    "readiness_band",
    "recovery_zone",
    "recovery_status",
)
_SOURCE_COLS: tuple[str, ...] = ("source", "provider", "data_source", "device_source")


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _to_int(val: Any) -> int | None:
    f = _to_float(val)
    return int(round(f)) if f is not None else None


def _normalize_day(raw: Any) -> str:
    if raw is None or raw == "" or isinstance(raw, bool):
        return ""
    day, _, _ = parse_timestamp(raw)
    return day


def _row_to_health_record(norm_row: dict[str, Any]) -> HealthDayRecord | None:
    raw_day = None
    for k in _DATE_COL_CANDIDATES:
        if norm_row.get(k) not in (None, ""):
            raw_day = norm_row[k]
            break
    day = _normalize_day(raw_day)
    if not day:
        return None

    sleep_h: float | None = None
    for k in _SLEEP_HOURS_COLS:
        if k in norm_row:
            sleep_h = _to_float(norm_row[k])
            if sleep_h is not None:
                break
    if sleep_h is None:
        for k in _SLEEP_MIN_COLS:
            if k in norm_row:
                mins = _to_float(norm_row[k])
                if mins is not None:
                    sleep_h = mins / 60.0
                    break
    if sleep_h is None:
        for k in _SLEEP_SEC_COLS:
            if k in norm_row:
                secs = _to_float(norm_row[k])
                if secs is not None:
                    sleep_h = secs / 3600.0
                    break
    if sleep_h is not None and (sleep_h <= 0 or sleep_h > 24):
        sleep_h = None

    steps: int | None = None
    for k in _STEPS_COLS:
        if k in norm_row:
            steps = _to_int(norm_row[k])
            if steps is not None and steps >= 0:
                break

    rhr: float | None = None
    for k in _RHR_COLS:
        if k in norm_row:
            rhr = _to_float(norm_row[k])
            if rhr is not None and 25 <= rhr <= 160:
                break
            rhr = None

    w_count = 0
    for k in _WORKOUT_COUNT_COLS:
        if k in norm_row:
            wc = _to_int(norm_row[k])
            if wc is not None and wc >= 0:
                w_count = wc
                break

    w_min = 0.0
    for k in _WORKOUT_MIN_COLS:
        if k in norm_row:
            wm = _to_float(norm_row[k])
            if wm is not None and wm >= 0:
                w_min = wm
                break
    if w_min == 0.0:
        for k in _WORKOUT_SEC_COLS:
            if k in norm_row:
                ws = _to_float(norm_row[k])
                if ws is not None and ws > 0:
                    w_min = ws / 60.0
                    break
    if w_min > 0 and w_count == 0:
        w_count = 1

    rec_band = ""
    for k in _RECOVERY_COLS:
        if norm_row.get(k) not in (None, ""):
            rec_band = str(norm_row[k]).strip()
            break

    return HealthDayRecord(
        day=day,
        sleep_hours=round(sleep_h, 2) if sleep_h is not None else None,
        steps=steps,
        resting_hr=round(rhr, 1) if rhr is not None else None,
        workout_count=w_count,
        workout_minutes=round(w_min, 1),
        recovery_band=rec_band,
    )


def load_health_csv(
    path: str | Path,
    since: str | None = None,
    until: str | None = None,
) -> list[HealthDayRecord]:
    """Parse a generic health CSV (``day,sleep_hours,steps,resting_hr,workout_minutes,recovery_band``)."""
    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"Health CSV file not found: {src}")

    by_day: dict[str, HealthDayRecord] = {}
    with src.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if not row:
                continue
            norm = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
            rec = _row_to_health_record(norm)
            if rec is None:
                continue
            if (since or until) and not in_date_range(rec.day, since, until):
                continue
            by_day[rec.day] = rec

    return [by_day[d] for d in sorted(by_day.keys())]


def load_health_json(
    path: str | Path,
    since: str | None = None,
    until: str | None = None,
) -> list[HealthDayRecord]:
    """Parse a generic health JSON file (list of day objects or dict with ``days``/``records``)."""
    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"Health JSON file not found: {src}")

    payload = json.loads(src.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        rows = [r for r in payload if isinstance(r, dict)]
    elif isinstance(payload, dict):
        rows = []
        for key in ("days", "records", "health", "items", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                rows = [r for r in val if isinstance(r, dict)]
                break
    else:
        rows = []

    by_day: dict[str, HealthDayRecord] = {}
    for row in rows:
        norm = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
        rec = _row_to_health_record(norm)
        if rec is None:
            continue
        if (since or until) and not in_date_range(rec.day, since, until):
            continue
        by_day[rec.day] = rec

    return [by_day[d] for d in sorted(by_day.keys())]


def _quote_ident(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _pick_col(cols_lower: dict[str, str], candidates: Sequence[str]) -> str | None:
    for cand in candidates:
        if cand in cols_lower:
            return cols_lower[cand]
    return None


def load_health_sqlite(
    path: str | Path,
    since: str | None = None,
    until: str | None = None,
) -> tuple[list[HealthDayRecord], dict[str, Any]]:
    """Dynamically inspect and read a generic SQLite health database (read-only).

    Uses ``PRAGMA table_info`` to detect daily summary or domain tables (sleep,
    steps, resting HR, workouts, recovery) without any hardcoded paths or vendor
    lock-in. Returns ``(records, source_meta)``.
    """
    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"Health SQLite database not found: {src}")

    by_day: dict[str, HealthDayRecord] = {}
    tables_used: list[str] = []
    source_bounds: dict[str, dict[str, Any]] = {}

    with open_sqlite_ro(src) as con:
        table_rows = con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        table_names = [str(r[0]) for r in table_rows]

        table_specs: list[dict[str, Any]] = []
        for tname in table_names:
            try:
                info_rows = con.execute(f"PRAGMA table_info({_quote_ident(tname)})").fetchall()
            except Exception:
                continue
            cols_lower = {str(r[1]).strip().lower(): str(r[1]) for r in info_rows}
            date_col = _pick_col(cols_lower, _DATE_COL_CANDIDATES)
            if not date_col:
                continue

            tlow = tname.lower()
            is_sleep_tbl = "sleep" in tlow
            is_workout_tbl = "workout" in tlow or "exercise" in tlow

            sleep_h_col = _pick_col(cols_lower, _SLEEP_HOURS_COLS)
            sleep_m_col = _pick_col(cols_lower, _SLEEP_MIN_COLS) or (
                _pick_col(cols_lower, ("duration_minutes", "duration_min")) if is_sleep_tbl else None
            )
            sleep_s_col = _pick_col(cols_lower, _SLEEP_SEC_COLS) or (
                _pick_col(cols_lower, ("duration_sec", "duration_seconds", "duration"))
                if is_sleep_tbl
                else None
            )
            steps_col = _pick_col(cols_lower, _STEPS_COLS)
            rhr_col = _pick_col(cols_lower, _RHR_COLS)
            w_cnt_col = _pick_col(cols_lower, _WORKOUT_COUNT_COLS)
            w_min_col = _pick_col(cols_lower, _WORKOUT_MIN_COLS) or (
                _pick_col(cols_lower, ("duration_minutes", "duration_min")) if is_workout_tbl else None
            )
            w_sec_col = _pick_col(cols_lower, _WORKOUT_SEC_COLS) or (
                _pick_col(cols_lower, ("duration_sec", "duration_seconds", "duration"))
                if is_workout_tbl
                else None
            )
            rec_col = _pick_col(cols_lower, _RECOVERY_COLS)
            src_col = _pick_col(cols_lower, _SOURCE_COLS)

            metric_count = sum(
                1
                for present in (
                    bool(sleep_h_col or sleep_m_col or sleep_s_col),
                    bool(steps_col),
                    bool(rhr_col),
                    bool(w_cnt_col or w_min_col or w_sec_col),
                    bool(rec_col),
                )
                if present
            )
            if metric_count == 0:
                continue

            priority_bonus = 0
            if any(tok in tlow for tok in ("daily", "merged", "summary", "health_day")):
                priority_bonus += 10
            table_specs.append(
                {
                    "name": tname,
                    "score": metric_count * 5 + priority_bonus,
                    "is_workout_tbl": is_workout_tbl and not w_cnt_col,
                    "date_col": date_col,
                    "sleep_h_col": sleep_h_col,
                    "sleep_m_col": sleep_m_col,
                    "sleep_s_col": sleep_s_col,
                    "steps_col": steps_col,
                    "rhr_col": rhr_col,
                    "w_cnt_col": w_cnt_col,
                    "w_min_col": w_min_col,
                    "w_sec_col": w_sec_col,
                    "rec_col": rec_col,
                    "src_col": src_col,
                }
            )

        table_specs.sort(key=lambda s: (-s["score"], s["name"]))

        for spec in table_specs:
            tname = spec["name"]
            selected_cols: list[str] = []
            for key in (
                "date_col",
                "sleep_h_col",
                "sleep_m_col",
                "sleep_s_col",
                "steps_col",
                "rhr_col",
                "w_cnt_col",
                "w_min_col",
                "w_sec_col",
                "rec_col",
                "src_col",
            ):
                col = spec[key]
                if col and col not in selected_cols:
                    selected_cols.append(col)

            sql = f"SELECT {', '.join(_quote_ident(c) for c in selected_cols)} FROM {_quote_ident(tname)}"
            try:
                cur = con.execute(sql)
            except Exception:
                continue

            # Event-level workout tables sum multiple workouts per day.
            workout_day_agg: dict[str, tuple[int, float]] = {}
            saw_rows = False

            for row in cur:
                saw_rows = True
                day = _normalize_day(row[spec["date_col"]])
                if not day:
                    continue
                if (since or until) and not in_date_range(day, since, until):
                    continue

                if spec["src_col"]:
                    sval = str(row[spec["src_col"]] or "").strip()
                    if sval:
                        sb = source_bounds.setdefault(
                            sval, {"min_day": day, "max_day": day, "rows": 0}
                        )
                        if day < sb["min_day"]:
                            sb["min_day"] = day
                        if day > sb["max_day"]:
                            sb["max_day"] = day
                        sb["rows"] += 1

                rec = by_day.setdefault(day, HealthDayRecord(day=day))

                if rec.sleep_hours is None:
                    sh: float | None = None
                    if spec["sleep_h_col"]:
                        sh = _to_float(row[spec["sleep_h_col"]])
                    elif spec["sleep_m_col"]:
                        sm = _to_float(row[spec["sleep_m_col"]])
                        sh = sm / 60.0 if sm is not None else None
                    elif spec["sleep_s_col"]:
                        ss = _to_float(row[spec["sleep_s_col"]])
                        sh = ss / 3600.0 if ss is not None else None
                    if sh is not None and 0 < sh <= 24:
                        rec.sleep_hours = round(sh, 2)

                if rec.steps is None and spec["steps_col"]:
                    st = _to_int(row[spec["steps_col"]])
                    if st is not None and st >= 0:
                        rec.steps = st

                if rec.resting_hr is None and spec["rhr_col"]:
                    rh = _to_float(row[spec["rhr_col"]])
                    if rh is not None and 25 <= rh <= 160:
                        rec.resting_hr = round(rh, 1)

                if spec["is_workout_tbl"]:
                    wm_val = 0.0
                    if spec["w_min_col"]:
                        wm = _to_float(row[spec["w_min_col"]])
                        wm_val = max(0.0, wm) if wm is not None else 0.0
                    elif spec["w_sec_col"]:
                        ws = _to_float(row[spec["w_sec_col"]])
                        wm_val = max(0.0, ws / 60.0) if ws is not None else 0.0
                    prev_c, prev_m = workout_day_agg.get(day, (0, 0.0))
                    workout_day_agg[day] = (prev_c + 1, prev_m + wm_val)
                else:
                    if rec.workout_count == 0 and spec["w_cnt_col"]:
                        wc = _to_int(row[spec["w_cnt_col"]])
                        if wc is not None and wc >= 0:
                            rec.workout_count = wc
                    if rec.workout_minutes == 0.0:
                        wm_val = 0.0
                        if spec["w_min_col"]:
                            wm = _to_float(row[spec["w_min_col"]])
                            wm_val = max(0.0, wm) if wm is not None else 0.0
                        elif spec["w_sec_col"]:
                            ws = _to_float(row[spec["w_sec_col"]])
                            wm_val = max(0.0, ws / 60.0) if ws is not None else 0.0
                        if wm_val > 0:
                            rec.workout_minutes = round(wm_val, 1)
                            if rec.workout_count == 0:
                                rec.workout_count = 1

                if not rec.recovery_band and spec["rec_col"]:
                    rb = str(row[spec["rec_col"]] or "").strip()
                    if rb:
                        rec.recovery_band = rb

            if saw_rows:
                tables_used.append(tname)

            for day, (wc, wm) in workout_day_agg.items():
                rec = by_day[day]
                if rec.workout_count == 0 and rec.workout_minutes == 0.0:
                    rec.workout_count = wc
                    rec.workout_minutes = round(wm, 1)

    records = [by_day[d] for d in sorted(by_day.keys())]
    meta: dict[str, Any] = {
        "format": "sqlite",
        "tables_used": tables_used,
        "sources": source_bounds,
        "multi_source_rhr_caveat": len(source_bounds) > 1,
    }
    return records, meta


def load_health_with_meta(
    path: str | Path,
    since: str | None = None,
    until: str | None = None,
) -> tuple[list[HealthDayRecord], dict[str, Any]]:
    """Auto-detect CSV, JSON, or SQLite health file and return ``(records, meta)``."""
    src = Path(path).expanduser()
    suffix = src.suffix.lower()
    if suffix in {".sqlite", ".sqlite3", ".db"}:
        return load_health_sqlite(src, since=since, until=until)
    if suffix == ".json":
        return load_health_json(src, since=since, until=until), {"format": "json"}
    return load_health_csv(src, since=since, until=until), {"format": "csv"}


def load_health_records(
    path: str | Path,
    since: str | None = None,
    until: str | None = None,
) -> list[HealthDayRecord]:
    """Auto-detect CSV, JSON, or SQLite health file and load normalized day records."""
    records, _ = load_health_with_meta(path, since=since, until=until)
    return records


def _pearson_r(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    if den_x == 0.0 or den_y == 0.0:
        return None
    return round(num / (den_x * den_y), 4)


def _extract_day_git(entry: dict[str, Any] | int | None) -> tuple[int, int, int]:
    if entry is None:
        return (0, 0, 0)
    if isinstance(entry, int):
        return (max(0, entry), 0, 0)
    return (
        max(0, int(entry.get("commits", 0) or 0)),
        max(0, int(entry.get("lines_added", 0) or 0)),
        max(0, int(entry.get("lines_deleted", 0) or 0)),
    )


def _extract_day_tokens(entry: TokenBucket | dict[str, Any] | int | None) -> int:
    if entry is None:
        return 0
    if isinstance(entry, TokenBucket):
        return entry.total_tokens
    if isinstance(entry, dict):
        if "total_tokens" in entry:
            return max(0, int(entry["total_tokens"] or 0))
        return max(0, int(entry.get("tokens", 0) or 0))
    return max(0, int(entry))


def _summarize_group(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "days": 0,
            "total_commits": 0,
            "avg_commits": 0.0,
            "total_tokens": 0,
            "avg_tokens": 0.0,
            "avg_lines_added": 0.0,
            "avg_churn_ratio": 0.0,
            "aggregate_churn_ratio": 0.0,
            "avg_sleep_hours": None,
            "avg_steps": None,
        }
    total_commits = sum(r["commits"] for r in rows)
    total_tokens = sum(r["tokens"] for r in rows)
    total_added = sum(r["lines_added"] for r in rows)
    total_deleted = sum(r["lines_deleted"] for r in rows)
    churn_vals = [r["churn_ratio"] for r in rows if r["lines_added"] > 0 or r["lines_deleted"] > 0]
    sleep_vals = [r["sleep_hours"] for r in rows if r["sleep_hours"] is not None]
    step_vals = [r["steps"] for r in rows if r["steps"] is not None]
    return {
        "days": n,
        "total_commits": total_commits,
        "avg_commits": round(total_commits / n, 2),
        "total_tokens": total_tokens,
        "avg_tokens": round(total_tokens / n, 1),
        "avg_lines_added": round(total_added / n, 1),
        "avg_churn_ratio": round(sum(churn_vals) / len(churn_vals), 4) if churn_vals else 0.0,
        "aggregate_churn_ratio": round(total_deleted / max(1, total_added), 4)
        if (total_added or total_deleted)
        else 0.0,
        "avg_sleep_hours": round(sum(sleep_vals) / len(sleep_vals), 2) if sleep_vals else None,
        "avg_steps": int(round(sum(step_vals) / len(step_vals))) if step_vals else None,
    }


def _sleep_band(hours: float) -> str:
    if hours < 6.0:
        return "<6h"
    if hours < 7.5:
        return "6-7.5h"
    return ">=7.5h"


def compute_health_overlay(
    health_records: Sequence[HealthDayRecord],
    daily_commits: dict[str, dict[str, Any] | int] | Sequence[dict[str, Any]] | None = None,
    daily_tokens: dict[str, TokenBucket | dict[str, Any] | int] | None = None,
    source_meta: dict[str, Any] | None = None,
    high_step_threshold: int = 8000,
) -> dict[str, Any]:
    """Correlate sleep bands, workout days, and step activity with coding output.

    ``daily_commits`` may be either a ``dict[day, git_day_dict | int]`` or a
    sequence of combined daily activity dicts (e.g. ``WrappedReport.daily``).
    """
    git_map: dict[str, dict[str, Any] | int] = {}
    tok_map: dict[str, TokenBucket | dict[str, Any] | int] = dict(daily_tokens or {})

    if isinstance(daily_commits, dict):
        git_map = daily_commits
    elif isinstance(daily_commits, (list, tuple)):
        for row in daily_commits:
            if not isinstance(row, dict):
                continue
            day_k = str(row.get("day") or row.get("date") or "").strip()
            if not day_k:
                continue
            git_map[day_k] = row
            if day_k not in tok_map:
                if "total_tokens" in row:
                    tok_map[day_k] = int(row.get("total_tokens", 0) or 0)
                elif "tokens" in row:
                    tok_map[day_k] = int(row.get("tokens", 0) or 0)

    joined: list[dict[str, Any]] = []
    for rec in health_records:
        commits, added, deleted = _extract_day_git(git_map.get(rec.day))
        tokens = _extract_day_tokens(tok_map.get(rec.day))
        churn = (deleted / max(1, added)) if (added or deleted) else 0.0
        is_workout = rec.workout_count > 0 or rec.workout_minutes > 0
        joined.append(
            {
                "day": rec.day,
                "sleep_hours": rec.sleep_hours,
                "steps": rec.steps,
                "resting_hr": rec.resting_hr,
                "workout_count": rec.workout_count,
                "workout_minutes": rec.workout_minutes,
                "is_workout": is_workout,
                "recovery_band": rec.recovery_band,
                "commits": commits,
                "lines_added": added,
                "lines_deleted": deleted,
                "churn_ratio": churn,
                "tokens": tokens,
            }
        )

    if not joined:
        return {
            "enabled": False,
            "days_with_health": 0,
            "overlap_days_with_ai": 0,
            "overlap_days_with_git": 0,
            "overview": {},
            "sleep_bands": [],
            "workout_vs_rest": {},
            "step_bands": {},
            "recovery_bands": [],
            "correlations": {},
            "insights": [],
            "source_meta": dict(source_meta or {}),
        }

    sleep_vals = [r["sleep_hours"] for r in joined if r["sleep_hours"] is not None]
    step_vals = [r["steps"] for r in joined if r["steps"] is not None]
    rhr_vals = [r["resting_hr"] for r in joined if r["resting_hr"] is not None]
    workout_rows = [r for r in joined if r["is_workout"]]
    rest_rows = [r for r in joined if not r["is_workout"]]

    # Sleep bands: <6h, 6-7.5h, >=7.5h
    sleep_groups: dict[str, list[dict[str, Any]]] = {"<6h": [], "6-7.5h": [], ">=7.5h": []}
    for r in joined:
        if r["sleep_hours"] is not None:
            sleep_groups[_sleep_band(r["sleep_hours"])].append(r)

    sleep_bands = [
        {"band": band, **_summarize_group(sleep_groups[band])}
        for band in ("<6h", "6-7.5h", ">=7.5h")
    ]

    # Workout days vs rest days
    w_stats = _summarize_group(workout_rows)
    r_stats = _summarize_group(rest_rows)
    commit_delta_pct = (
        round(((w_stats["avg_commits"] - r_stats["avg_commits"]) / r_stats["avg_commits"]) * 100.0, 1)
        if r_stats["avg_commits"] > 0 and w_stats["days"] > 0
        else None
    )
    token_delta_pct = (
        round(((w_stats["avg_tokens"] - r_stats["avg_tokens"]) / r_stats["avg_tokens"]) * 100.0, 1)
        if r_stats["avg_tokens"] > 0 and w_stats["days"] > 0
        else None
    )
    workout_vs_rest = {
        "workout_day": w_stats,
        "rest_day": r_stats,
        "commit_delta_pct": commit_delta_pct,
        "token_delta_pct": token_delta_pct,
    }

    # High-step days vs lower-step days
    step_rows = [r for r in joined if r["steps"] is not None]
    effective_step_threshold = int(high_step_threshold)
    high_step_rows = [r for r in step_rows if r["steps"] >= effective_step_threshold]
    low_step_rows = [r for r in step_rows if r["steps"] < effective_step_threshold]
    step_bands = {
        "threshold_steps": effective_step_threshold,
        "high_steps": _summarize_group(high_step_rows),
        "lower_steps": _summarize_group(low_step_rows),
    }

    # Recovery bands (if present)
    rec_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in joined:
        if r["recovery_band"]:
            rec_groups[r["recovery_band"]].append(r)
    recovery_bands = [
        {"band": band, **_summarize_group(rows)}
        for band, rows in sorted(rec_groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]

    # Pearson correlations
    sleep_rows = [r for r in joined if r["sleep_hours"] is not None]
    sleep_churn_rows = [r for r in sleep_rows if r["lines_added"] > 0 or r["lines_deleted"] > 0]
    correlations = {
        "sleep_vs_commits_r": _pearson_r(
            [r["sleep_hours"] for r in sleep_rows], [float(r["commits"]) for r in sleep_rows]
        ),
        "sleep_vs_tokens_r": _pearson_r(
            [r["sleep_hours"] for r in sleep_rows], [float(r["tokens"]) for r in sleep_rows]
        ),
        "sleep_vs_churn_r": _pearson_r(
            [r["sleep_hours"] for r in sleep_churn_rows],
            [float(r["churn_ratio"]) for r in sleep_churn_rows],
        ),
        "steps_vs_commits_r": _pearson_r(
            [float(r["steps"]) for r in step_rows], [float(r["commits"]) for r in step_rows]
        ),
        "steps_vs_tokens_r": _pearson_r(
            [float(r["steps"]) for r in step_rows], [float(r["tokens"]) for r in step_rows]
        ),
        "workout_minutes_vs_commits_r": _pearson_r(
            [float(r["workout_minutes"]) for r in joined], [float(r["commits"]) for r in joined]
        ),
        "workout_minutes_vs_tokens_r": _pearson_r(
            [float(r["workout_minutes"]) for r in joined], [float(r["tokens"]) for r in joined]
        ),
    }

    # Concise data-backed insights
    insights: list[str] = []
    short_sleep = sleep_bands[0]
    well_rested = sleep_bands[2]
    if short_sleep["days"] >= 2 and well_rested["days"] >= 2:
        insights.append(
            f"On >=7.5h sleep days ({well_rested['days']}d), avg output was {well_rested['avg_commits']} commits/day "
            f"(churn {well_rested['avg_churn_ratio']:.2f}) vs {short_sleep['avg_commits']} commits/day "
            f"(churn {short_sleep['avg_churn_ratio']:.2f}) on <6h sleep days ({short_sleep['days']}d)."
        )
    if w_stats["days"] >= 2 and r_stats["days"] >= 2:
        delta_txt = f" ({commit_delta_pct:+.1f}%)" if commit_delta_pct is not None else ""
        insights.append(
            f"Workout days ({w_stats['days']}d) averaged {w_stats['avg_commits']} commits/day{delta_txt} "
            f"vs {r_stats['avg_commits']} commits/day on rest days ({r_stats['days']}d)."
        )
    if high_step_rows and low_step_rows:
        hs = step_bands["high_steps"]
        ls = step_bands["lower_steps"]
        insights.append(
            f"High-step days (>={effective_step_threshold:,} steps, {hs['days']}d) averaged "
            f"{hs['avg_commits']} commits/day vs {ls['avg_commits']} on lower-step days ({ls['days']}d)."
        )

    overview = {
        "avg_sleep_hours": round(sum(sleep_vals) / len(sleep_vals), 2) if sleep_vals else None,
        "median_sleep_hours": round(statistics.median(sleep_vals), 2) if sleep_vals else None,
        "avg_steps": int(round(sum(step_vals) / len(step_vals))) if step_vals else None,
        "median_steps": int(round(statistics.median(step_vals))) if step_vals else None,
        "total_steps": int(sum(step_vals)) if step_vals else 0,
        "avg_resting_hr": round(sum(rhr_vals) / len(rhr_vals), 1) if rhr_vals else None,
        "workout_days": len(workout_rows),
        "rest_days": len(rest_rows),
        "total_workout_minutes": round(sum(r["workout_minutes"] for r in joined), 1),
    }

    return {
        "enabled": True,
        "days_with_health": len(joined),
        "overlap_days_with_ai": sum(1 for r in joined if r["tokens"] > 0),
        "overlap_days_with_git": sum(1 for r in joined if r["commits"] > 0),
        "overview": overview,
        "sleep_bands": sleep_bands,
        "workout_vs_rest": workout_vs_rest,
        "step_bands": step_bands,
        "recovery_bands": recovery_bands,
        "correlations": correlations,
        "insights": insights,
        "source_meta": dict(source_meta or {}),
    }
