"""Unit tests for canonical schema and base adapter utilities."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    in_date_range,
    iter_jsonl,
    open_sqlite_ro,
    parse_timestamp,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, TokenBucket, TokenEvent, WrappedReport
from conftest import make_sqlite, write_jsonl, write_jsonl_zst


class _DummyAdapter(BaseAdapter):
    name = "dummy"
    display_name = "Dummy"

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [base / ".dummy" / "logs"]

    def scan(
        self,
        since: str | None = None,
        until: str | None = None,
        home: Path | None = None,
        extra_paths: list[Path] | None = None,
        include_prompts: bool = False,
    ) -> AdapterResult:
        found = self.detect(home=home, extra_paths=extra_paths)
        return AdapterResult(
            agent=self.name,
            display_name=self.display_name,
            detected=bool(found),
            source_paths=[str(p) for p in found],
        )


def test_token_bucket_math_and_clamping() -> None:
    b = TokenBucket()
    b.add_counts(
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=800,
        cache_write_tokens=50,
        reasoning_tokens=20,
    )
    assert b.total_tokens == 1020
    assert b.fresh_io_tokens == 170
    assert pytest.approx(b.cache_share, rel=1e-4) == 850 / 1020

    # Negative inputs clamp to 0
    b.add_counts(input_tokens=-500, output_tokens=-10)
    assert b.total_tokens == 1020

    d = b.to_dict()
    assert d["total_tokens"] == 1020
    assert d["fresh_io_tokens"] == 170
    assert d["cache_share"] == round(850 / 1020, 4)


def test_adapter_result_summarize_and_wrapped_report_to_dict() -> None:
    res = AdapterResult(agent="demo", display_name="Demo", detected=True)
    ev1 = TokenEvent(
        agent="demo",
        day="2026-05-01",
        hour=9,
        model="model-a",
        input_tokens=1000,
        output_tokens=500,
        cache_read_tokens=2000,
    )
    ev2 = TokenEvent(
        agent="demo",
        day="2026-05-03",
        hour=21,
        model="model-b",
        input_tokens=400,
        output_tokens=100,
    )
    accumulate_event(res, ev1)
    accumulate_event(res, ev2)
    res.tool_counts["Read"] = 5

    summary = res.summarize()
    assert summary["agent"] == "demo"
    assert summary["event_count"] == 2
    assert summary["active_days"] == 2
    assert summary["first_day"] == "2026-05-01"
    assert summary["last_day"] == "2026-05-03"
    assert summary["tokens"]["total_tokens"] == 4000
    assert summary["top_models"][0]["model"] == "model-a"
    assert res.hourly_tokens[9] == 3500
    assert res.hourly_tokens[21] == 500

    report = WrappedReport(title="Synthetic Wrapped", privacy_mode="public")
    as_d = report.to_dict()
    assert as_d["schema_version"] == "ai-wrapped/1.0"
    assert as_d["title"] == "Synthetic Wrapped"
    assert as_d["privacy_mode"] == "public"


def test_parse_timestamp_variants() -> None:
    # ISO-8601 UTC
    day, hour, epoch = parse_timestamp("2026-06-15T12:30:00Z")
    assert len(day) == 10 and day.startswith("2026-06-1")
    assert hour is not None and 0 <= hour <= 23
    assert epoch is not None and epoch > 1_700_000_000

    # Date only
    day, hour, epoch = parse_timestamp("2026-06-15")
    assert day == "2026-06-15"
    assert hour is None
    assert epoch is not None

    # Unix s, ms, us, ns
    sec = 1781526600
    d_s, h_s, e_s = parse_timestamp(sec)
    d_ms, h_ms, e_ms = parse_timestamp(sec * 1_000)
    d_us, h_us, e_us = parse_timestamp(sec * 1_000_000)
    d_ns, h_ns, e_ns = parse_timestamp(sec * 1_000_000_000)
    assert d_s == d_ms == d_us == d_ns
    assert h_s == h_ms == h_us == h_ns
    assert pytest.approx(e_s, abs=1.0) == e_ms == e_us == e_ns

    # Numeric string & invalid values
    d_str, _, _ = parse_timestamp(str(sec))
    assert d_str == d_s
    assert parse_timestamp(None) == ("", None, None)
    assert parse_timestamp("") == ("", None, None)
    assert parse_timestamp(0) == ("", None, None)
    assert parse_timestamp("not-a-date") == ("", None, None)


def test_in_date_range() -> None:
    assert in_date_range("2026-06-15", "2026-06-01", "2026-06-30") is True
    assert in_date_range("2026-05-31", "2026-06-01", "2026-06-30") is False
    assert in_date_range("2026-07-01", "2026-06-01", "2026-06-30") is False
    assert in_date_range("", "2026-06-01", "2026-06-30") is False


def test_iter_jsonl_plain_malformed_and_zst(tmp_path: Path) -> None:
    plain = write_jsonl(
        tmp_path / "sample.jsonl",
        [{"id": 1, "ok": True}, {"id": 2, "ok": False}],
        raw_lines=["{corrupt json", "[1, 2, 3]", "   "],
    )
    objs = list(iter_jsonl(plain))
    assert objs == [{"id": 1, "ok": True}, {"id": 2, "ok": False}]

    zst_path = write_jsonl_zst(
        tmp_path / "compressed.jsonl.zst",
        [{"seq": 1, "kind": "zstd"}, {"seq": 2, "kind": "zstd"}],
    )
    warnings: list[str] = []
    zst_objs = list(iter_jsonl(zst_path, warnings=warnings))
    assert zst_objs == [{"seq": 1, "kind": "zstd"}, {"seq": 2, "kind": "zstd"}]
    assert warnings == []


def test_open_sqlite_ro_enforces_read_only(tmp_path: Path) -> None:
    db = make_sqlite(
        tmp_path / "ro.db",
        ["CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)"],
        [("INSERT INTO items VALUES (?, ?)", (1, "alpha"))],
    )
    with open_sqlite_ro(db) as con:
        row = con.execute("SELECT val FROM items WHERE id = 1").fetchone()
        assert row["val"] == "alpha"
        with pytest.raises(sqlite3.OperationalError):
            con.execute("INSERT INTO items VALUES (2, 'beta')")


def test_safe_workspace_name_and_base_adapter_detect(fake_home: Path, tmp_path: Path) -> None:
    assert safe_workspace_name("/workspace/demo-repo/") == "demo-repo"
    assert safe_workspace_name("") == ""
    assert safe_workspace_name(None) == ""

    adapter = _DummyAdapter()
    assert adapter.detect(home=fake_home) == []

    log_dir = fake_home / ".dummy" / "logs"
    log_dir.mkdir(parents=True)
    extra = tmp_path / "extra.log"
    extra.write_text("ok", encoding="utf-8")

    found = adapter.detect(home=fake_home, extra_paths=[extra, log_dir])
    assert len(found) == 2
