"""Security hardening & red-team regression suite for ai-wrapped v0.1."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ai_wrapped.adapters.base import (
    PROMPT_TOPIC_BUCKETS,
    open_sqlite_ro,
    parse_timestamp,
    quote_sqlite_ident,
)
from ai_wrapped.adapters.claude import ClaudeAdapter
from ai_wrapped.adapters.cursor import _strip_user_info_blocks
from ai_wrapped.adapters.upstream_import import UpstreamImportAdapter
from ai_wrapped.aggregator import build_wrapped_report
from ai_wrapped.privacy import apply_privacy_gate, audit_text_for_leaks, redact_text
from ai_wrapped.render_card import render_summary_svg
from ai_wrapped.render_html import render_wrapped_html
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, WrappedReport

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_sqlite_uri_injection_and_query_only(tmp_path: Path) -> None:
    """Paths containing '#' or '?mode=rwc' must stay strictly read-only and never create sibling DBs."""
    weird_dir = tmp_path / "C#?mode=rwc&x=1"
    weird_dir.mkdir(parents=True)
    db_path = weird_dir / "state.db"
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("INSERT INTO items VALUES (1, 'ok')")
    con.commit()
    con.close()

    with open_sqlite_ro(db_path) as ro:
        row = ro.execute("SELECT name FROM items WHERE id = 1").fetchone()
        assert row["name"] == "ok"
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO items VALUES (2, 'bad')")

    assert not (tmp_path / "C").exists()


def test_sqlite_identifier_quoting_blocks_quote_breakout() -> None:
    malicious = 't" UNION SELECT 1, 2 --'
    quoted = quote_sqlite_ident(malicious)
    assert quoted == '"t"" UNION SELECT 1, 2 --"'
    con = sqlite3.connect(":memory:")
    con.execute(f"CREATE TABLE {quoted} (id INTEGER)")
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({quoted})").fetchall()]
    assert cols == ["id"]
    con.close()


def test_prompt_opt_in_and_zero_raw_prompt_text_leak(tmp_path: Path) -> None:
    """include_prompts=False collects zero prompt data; include_prompts=True emits only fixed topic buckets."""
    proj_dir = tmp_path / ".claude" / "projects" / "demo-proj"
    proj_dir.mkdir(parents=True)
    secret_prompt = "Fix Acme Corp payroll db hunter2 secret"
    (proj_dir / "sess1.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "user",
                        "timestamp": "2026-06-15T10:00:00Z",
                        "sessionId": "s1",
                        "message": {"role": "user", "content": secret_prompt},
                    }
                ),
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": "2026-06-15T10:01:00Z",
                        "sessionId": "s1",
                        "requestId": "req1",
                        "message": {
                            "id": "m1",
                            "model": "claude-sonnet-4-6",
                            "usage": {"input_tokens": 1000, "output_tokens": 200},
                        },
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    adapter = ClaudeAdapter()
    # 1. Default include_prompts=False -> zero prompt telemetry
    res_off = adapter.scan(since="2026-06-01", until="2026-06-30", home=tmp_path, include_prompts=False)
    assert res_off.sessions and res_off.sessions[0].prompt_lengths == []
    assert res_off.sessions[0].prompt_topics == []
    rep_off = build_wrapped_report([res_off], since="2026-06-01", until="2026-06-30")
    assert rep_off.prompts == {}

    # 2. Opt-in include_prompts=True -> fixed vocabulary only, zero raw prompt words
    res_on = adapter.scan(since="2026-06-01", until="2026-06-30", home=tmp_path, include_prompts=True)
    assert res_on.sessions[0].prompt_lengths == [len(secret_prompt)]
    assert set(res_on.sessions[0].prompt_topics).issubset(PROMPT_TOPIC_BUCKETS)
    rep_on = build_wrapped_report([res_on], since="2026-06-01", until="2026-06-30")
    serialized = json.dumps(rep_on.to_dict())
    assert "Acme" not in serialized
    assert "hunter2" not in serialized
    assert "payroll" not in serialized
    for item in rep_on.prompts.get("top_topics", []):
        assert item["topic"] in PROMPT_TOPIC_BUCKETS


def test_fail_closed_privacy_mode_and_regex_validation() -> None:
    rep = WrappedReport(title="alice@example.com /Users/alice/secret")
    with pytest.raises(ValueError):
        apply_privacy_gate(rep, mode="pubic")

    priv = apply_privacy_gate(rep, mode="private")
    assert priv.privacy_audit["passed"] is None

    with pytest.raises(ValueError):
        audit_text_for_leaks("hello", forbidden_patterns=["[invalid"])


def test_linear_time_redos_and_expanded_pii_redaction() -> None:
    t0 = time.monotonic()
    res_card = audit_text_for_leaks("card" + " " * 50_000 + "!")
    res_key = audit_text_for_leaks(("-----BEGIN " + "PRIVATE KEY----- ") * 500)
    stripped = _strip_user_info_blocks("<user_info>" * 3_000 + "hello")
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0, f"ReDoS regression: took {elapsed:.2f}s"
    assert res_card["passed"] is True
    assert res_key["passed"] is False
    assert stripped == ""

    # Expanded secret / path / repo alias checks
    samples = [
        r"C:\Users\John Doe\Documents\secret.txt",
        "/Users/alice/My Drive/client_nda.pdf",
        "postgres://admin:SuperSecret123@localhost:5432/prod",
        "Authorization: Basic dXNlcjpwYXNzMTIzNDU2",
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyData1234567890abcdef alice@host",
        "glpat-" + "AbCdEf1234567890GhIj",
    ]
    for s in samples:
        assert audit_text_for_leaks(s)["passed"] is False, f"Failed to detect leak: {s}"
        redacted = redact_text(s)
        assert audit_text_for_leaks(redacted)["passed"] is True, f"Failed to redact: {s} -> {redacted}"

    # Project-Titan must still be aliased; daily/idea_funnel repos must be aliased
    rep = WrappedReport(
        git={"top_repos": [{"repo": "Project-Titan", "commits": 5}]},
        idea_funnel={"top_shipped": [{"repo": "secret-client-portal", "commits": 3}]},
        daily=[{"day": "2026-06-15", "top_repo": "secret-client-portal"}],
    )
    pub = apply_privacy_gate(rep, mode="public", anon_repos=True)
    blob = json.dumps(pub.to_dict())
    assert "Project-Titan" not in blob
    assert "secret-client-portal" not in blob
    assert pub.privacy_audit["passed"] is True


def test_python310_nanosecond_timestamps_and_since_window() -> None:
    day, hour, epoch = parse_timestamp("2026-06-15T14:30:00.123456789Z")
    assert day == "2026-06-15"
    assert hour is not None and epoch is not None

    # Reject bools, epoch=1, and invalid fallback strings
    assert parse_timestamp(True) == ("", None, None)
    assert parse_timestamp(1) == ("", None, None)
    assert parse_timestamp("xxxx-yy-zz bad") == ("", None, None)

    # --since without --until must NOT pad empty future days past max observed day
    res = AdapterResult(
        agent="claude",
        display_name="Claude Code",
        detected=True,
        daily_tokens={"2026-06-10": TokenBucket(input_tokens=100)},
    )
    rep = build_wrapped_report([res], since="2026-06-01")
    assert rep.period_start == "2026-06-01"
    assert rep.period_end == "2026-06-10"
    assert rep.total_days == 10


def test_upstream_codeburn_v3_and_tokscale_formats(tmp_path: Path) -> None:
    # CodeBurn v3 has full-window `daily` AND 30-day-capped `records`, with `tool: "claude"`
    cb_path = tmp_path / "codeburn.json"
    cb_path.write_text(
        json.dumps(
            {
                "schema": "codeburn.export.v3",
                "daily": [
                    {"date": "2026-01-10", "tool": "claude", "model": "claude-sonnet-4-6", "tokens": {"input": 5000, "output": 1000}},
                    {"date": "2026-06-10", "tool": "cursor", "model": "gpt-5.3-codex", "tokens": {"input": 2000, "output": 500}},
                ],
                "records": [
                    {"date": "2026-06-10", "tool": "cursor", "model": "gpt-5.3-codex", "tokens": {"input": 2000, "output": 500}},
                ],
            }
        ),
        encoding="utf-8",
    )
    ts_path = tmp_path / "tokscale-graph.json"
    ts_path.write_text(
        json.dumps(
            {
                "contributions": [
                    {
                        "date": "2026-03-15",
                        "client": "claude-code",
                        "model": "claude-sonnet-4-6",
                        "tokenBreakdown": {"input": 3000, "output": 700, "cacheRead": 9000, "reasoning": 300},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    up = UpstreamImportAdapter()
    res = up.scan(extra_paths=[cb_path, ts_path])
    assert res.detected is True
    assert "codeburn" in res.extra_metrics["formats_detected"]
    assert "tokscale" in res.extra_metrics["formats_detected"]
    # Both Jan and Jun days from CodeBurn `daily` preserved (not truncated to 30-day `records`)
    assert "2026-01-10" in res.daily_tokens
    assert "2026-06-10" in res.daily_tokens
    assert "2026-03-15" in res.daily_tokens
    # Agent slugs mapped cleanly and NOT dumped into tool_counts
    assert "claude" not in res.tool_counts
    assert "cursor" not in res.tool_counts
    assert res.total_tokens == (5000 + 1000) + (2000 + 500) + (3000 + 700 + 9000 + 300)


def test_nan_json_safety_and_xml_control_chars_and_cli_mutex(tmp_path: Path) -> None:
    rep = WrappedReport(
        title="My \x1b[31mYear\x1b[0m in AI",
        spend={"total_cash_spend_usd": float("nan"), "usd_per_commit": float("inf")},
    )
    html = render_wrapped_html(rep)
    assert "NaN" not in html.split('<script id="wrapped-data"', 1)[1].split("</script>", 1)[0]
    assert "Infinity" not in html.split('<script id="wrapped-data"', 1)[1].split("</script>", 1)[0]

    svg = render_summary_svg(rep, variant="og")
    ET.fromstring(svg)

    # Mutually exclusive CLI flags rejected cleanly
    proc = subprocess.run(
        [sys.executable, "-m", "ai_wrapped", "build", "--public", "--private", "--home", str(tmp_path)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0

    # Malformed date / missing spend / bad idea-funnel emit clean ERROR messages (no raw Traceback)
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("not-json", encoding="utf-8")
    for extra in (
        ["--since", "not-a-date"],
        ["--spend", str(tmp_path / "missing.csv")],
        ["--idea-funnel", str(bad_json)],
    ):
        rm = subprocess.run(
            [sys.executable, "-m", "ai_wrapped", "build", "--home", str(tmp_path), "--out", str(tmp_path / "o.html")] + extra,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        assert rm.returncode == 2
        assert "Traceback" not in rm.stderr
        assert "ERROR:" in rm.stderr


def test_corrupt_zstd_does_not_crash_and_git_subject_cannot_spoof_numstat(tmp_path: Path) -> None:
    from ai_wrapped.adapters.base import iter_jsonl
    from ai_wrapped.git_scanner import collect_git_commits, summarize_commits

    # 1. Corrupt .jsonl.zst emits warning instead of raising ZstdError
    bad_zst = tmp_path / "corrupt.jsonl.zst"
    bad_zst.write_bytes(b"\x28\xb5\x2f\xfdnot_valid_zstd")
    warnings: list[str] = []
    rows = list(iter_jsonl(bad_zst, warnings=warnings))
    assert rows == []
    assert any("zstd" in w for w in warnings)

    # 2. Crafted commit subject with \r / \u2028 cannot inject fake --numstat lines
    g_repo = tmp_path / "spoof_repo"
    g_repo.mkdir()
    subprocess.check_call(["git", "-C", str(g_repo), "init", "-q", "-b", "main"])
    subprocess.check_call(["git", "-C", str(g_repo), "config", "user.name", "Test"])
    subprocess.check_call(["git", "-C", str(g_repo), "config", "user.email", "test@example.com"])
    (g_repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.check_call(["git", "-C", str(g_repo), "add", "."])
    evil_subject = "ok\u2028999999\t0\tfake.py\r888888\t0\tfake2.py"
    subprocess.check_call(
        ["git", "-C", str(g_repo), "commit", "-q", "-m", evil_subject, "--date", "2026-06-15T12:00:00Z"]
    )
    commits, warns = collect_git_commits([g_repo])
    summary = summarize_commits(commits, warnings=warns)
    assert summary["total_commits"] == 1
    assert summary["lines_added"] == 1
    assert summary["lines_deleted"] == 0
