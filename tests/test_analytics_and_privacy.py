"""Tests for analytics engines (git, harness DNA, spend, health, aggregator)
and adversarial --public privacy leak detection & scrubbing."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ai_wrapped.schema import AdapterResult, WrappedReport
from conftest import make_sqlite


def _run_git(cwd: Path, *args: str, env_extra: dict[str, str] | None = None) -> None:
    import os

    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "Alice Tester")
    env.setdefault("GIT_AUTHOR_EMAIL", "alice" + "@" + "example.org")
    env.setdefault("GIT_COMMITTER_NAME", "Alice Tester")
    env.setdefault("GIT_COMMITTER_EMAIL", "alice" + "@" + "example.org")
    if env_extra:
        env.update(env_extra)
    subprocess.run(["git", *args], cwd=str(cwd), env=env, check=True, capture_output=True)


def test_git_scanner_numstat_languages_and_streak(tmp_path: Path) -> None:
    from ai_wrapped import git_scanner

    root = tmp_path / "repos"
    repo = root / "demo-service"
    repo.mkdir(parents=True)
    _run_git(repo, "init")

    # Commit 1: Python source + README
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo Service\n\nDocs line.\n", encoding="utf-8")
    _run_git(repo, "add", ".")
    _run_git(
        repo,
        "commit",
        "-m",
        "feat: initial python service",
        env_extra={
            "GIT_AUTHOR_DATE": "2026-06-10T10:00:00+0000",
            "GIT_COMMITTER_DATE": "2026-06-10T10:00:00+0000",
        },
    )

    # Commit 2: unit test + modification (churn!)
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_app.py").write_text(
        "from app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n\ndef sub(a: int, b: int) -> int:\n    return a - b\n",
        encoding="utf-8",
    )
    (repo / "config.json").write_text('{"env": "dev"}\n', encoding="utf-8")
    _run_git(repo, "add", ".")
    _run_git(
        repo,
        "commit",
        "-m",
        "test: add unit tests and sub helper",
        env_extra={
            "GIT_AUTHOR_DATE": "2026-06-11T11:30:00+0000",
            "GIT_COMMITTER_DATE": "2026-06-11T11:30:00+0000",
        },
    )

    repos = git_scanner.discover_git_repos([root], max_depth=3)
    assert any(r.name == "demo-service" for r in repos)

    # Call the module's scan entrypoint (supports scan_git_repos or scan_repos)
    scan_fn = getattr(git_scanner, "scan_git_repos", None) or getattr(git_scanner, "scan_repos")
    summary = scan_fn([root], since="2026-06-01", until="2026-06-30")
    assert isinstance(summary, dict)
    assert summary.get("total_commits") == 2
    assert summary.get("active_commit_days", summary.get("active_days")) == 2
    assert summary.get("longest_commit_streak", summary.get("longest_streak", 0)) >= 2
    assert summary.get("lines_added", summary.get("total_lines_added", 0)) > 0
    assert summary.get("lines_deleted", summary.get("total_lines_deleted", 0)) >= 1
    assert summary.get("churn_ratio", 0.0) > 0.0

    langs = summary.get("languages") or summary.get("top_languages") or {}
    if isinstance(langs, list):
        lang_names = {str(x.get("language") or x.get("name") or "").lower() for x in langs}
    else:
        lang_names = {str(k).lower() for k in langs.keys()}
    assert "python" in lang_names


def test_harness_dna_tools_subagents_retries_and_prompts(
    sample_adapter_results: list[AdapterResult],
) -> None:
    from ai_wrapped import harness_dna

    fn = (
        getattr(harness_dna, "compute_harness_dna", None)
        or getattr(harness_dna, "analyze_harness_dna")
    )
    dna = fn(sample_adapter_results)
    assert isinstance(dna, dict)

    # Tool-call grouping should be populated
    raw_json = json.dumps(dna)
    assert "Read" in raw_json or "read" in raw_json.lower()
    assert "Edit" in raw_json or "edit" in raw_json.lower()

    # Subagent metrics: 1 of 3 sessions has parent_session_id ("cl-sub-1" -> "cl-root-1")
    sub = dna.get("subagents") or dna.get("delegation") or dna
    sub_text = json.dumps(sub)
    assert "1" in sub_text

    # Retries / errors: total 3 errors across 45 tool calls / 3 sessions
    assert any(
        k in dna
        for k in ("retries", "error_rate", "errors", "cache_efficiency", "chronotype")
    )


def test_spend_and_category_allocation(
    tmp_path: Path, sample_adapter_results: list[AdapterResult]
) -> None:
    from ai_wrapped import spend_categories
    from ai_wrapped.schema import CommitRecord

    spend_csv = tmp_path / "spend.csv"
    spend_csv.write_text(
        "date,vendor,amount_usd,category,note\n"
        "2026-05-15,Anthropic,200.00,ai,Pro plan\n"
        "2026-06-15,OpenAI,100.00,ai,API usage\n"
        "2026-06-20,CloudHost,50.00,infra,VPS\n",
        encoding="utf-8",
    )

    load_fn = (
        getattr(spend_categories, "load_spend_records", None)
        or getattr(spend_categories, "load_spend")
    )
    records = load_fn(spend_csv)
    assert len(records) == 3

    summarize_fn = (
        getattr(spend_categories, "summarize_spend", None)
        or getattr(spend_categories, "compute_spend_summary")
    )
    spend_summary = summarize_fn(records, sample_adapter_results, total_commits=20)
    assert isinstance(spend_summary, dict)
    summary_text = json.dumps(spend_summary)
    assert "300" in summary_text or "350" in summary_text

    commits = [
        CommitRecord(repo="ml-engine", sha="a1", day="2026-05-10", hour=14, subject="feat: train model", lines_added=200),
        CommitRecord(repo="web-app", sha="b1", day="2026-06-10", hour=15, subject="feat: build ui", lines_added=300),
        CommitRecord(repo="web-app", sha="b2", day="2026-06-12", hour=16, subject="feat: polish ui", lines_added=250),
    ]
    daily_tokens = {"2026-05-10": 50_000, "2026-06-10": 100_000, "2026-06-12": 71_000}
    cats = spend_categories.classify_work(commits, daily_tokens, records)
    assert isinstance(cats, dict)
    assert cats


def test_health_overlay_csv_and_sqlite(tmp_path: Path) -> None:
    from ai_wrapped import health_overlay

    # 1. Generic CSV
    csv_path = tmp_path / "health.csv"
    csv_path.write_text(
        "day,sleep_hours,steps,resting_hr,workout_minutes,recovery_band\n"
        "2026-06-10,5.4,4500,62,0,low\n"
        "2026-06-11,6.8,8200,58,45,moderate\n"
        "2026-06-12,8.1,11500,54,60,high\n",
        encoding="utf-8",
    )
    daily_activity = [
        {"day": "2026-06-10", "commits": 2, "total_tokens": 100_000, "lines_added": 100, "lines_deleted": 60},
        {"day": "2026-06-11", "commits": 5, "total_tokens": 50_000, "lines_added": 250, "lines_deleted": 40},
        {"day": "2026-06-12", "commits": 8, "total_tokens": 71_000, "lines_added": 400, "lines_deleted": 30},
    ]

    load_fn = (
        getattr(health_overlay, "load_health_records", None)
        or getattr(health_overlay, "load_health")
    )
    records = load_fn(csv_path)
    assert len(records) == 3

    corr_fn = (
        getattr(health_overlay, "correlate_health", None)
        or getattr(health_overlay, "compute_health_overlay")
        or getattr(health_overlay, "build_health_overlay")
    )
    overlay = corr_fn(records, daily_activity)
    assert isinstance(overlay, dict)
    assert overlay

    # 2. Dynamic SQLite schema
    db_path = make_sqlite(
        tmp_path / "health.sqlite",
        [
            """CREATE TABLE daily_health (
                day TEXT PRIMARY KEY,
                sleep_hours REAL,
                steps INTEGER,
                resting_hr REAL,
                workout_minutes REAL
            )"""
        ],
        [
            ("INSERT INTO daily_health VALUES (?, ?, ?, ?, ?)", ("2026-06-10", 5.5, 5000, 61.0, 0.0)),
            ("INSERT INTO daily_health VALUES (?, ?, ?, ?, ?)", ("2026-06-12", 8.0, 10500, 55.0, 50.0)),
        ],
    )
    db_records = load_fn(db_path)
    assert len(db_records) == 2


def test_adversarial_public_privacy_gate_and_leak_audit(
    sample_adapter_results: list[AdapterResult],
) -> None:
    """Inject synthetic emails, home paths, API keys, JWTs, phone numbers,
    card suffixes, raw prompt text, and private repo names.
    Assert audit_text_for_leaks detects 100% of them and apply_privacy_gate
    eliminates 100% of them in public mode with anon_repos=True."""
    from ai_wrapped import aggregator, privacy

    # Construct synthetic secret strings dynamically so static repo scanners
    # do not flag literal fake credentials in tests.
    fake_email = "alice.builder" + "@" + "acme-private.io"
    fake_mac_path = "/Users/" + "alice" + "/Work/secret-falcon-core"
    fake_linux_path = "/home/" + "bob" + "/code/internal-billing-engine"
    fake_win_path = "C:\\Users\\" + "carol" + "\\dev\\secret-falcon-core"
    fake_openai = "sk" + "-proj-" + "AbCdEf0123456789AbCdEf0123456789"
    fake_ghp = "ghp" + "_" + "1234567890abcdef1234567890abcdef1234"
    fake_jwt = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkFsaWNlIn0."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"
    fake_slack = "xoxb" + "-1234567890-123456789012-AbCdEfGhIjKlMnOpQrStUvWx"
    fake_anthropic = "sk" + "-ant-" + "api03-FakeAnthropicKey0123456789"
    fake_gh_pat = "github_" + "pat_" + "11ABCDEFG0123456789_0123456789abcdef"
    fake_phone = "555" + "-867-" + "5309"
    fake_card = "Visa ending in " + "4242"
    fake_ssh = "/.ssh/" + "id_ed25519"
    fake_pem = (
        "-----BEGIN " + "PRIVATE KEY-----\n"
        "MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgw\n"
        "-----END " + "PRIVATE KEY-----"
    )
    private_repos = ["secret-falcon-core", "internal-billing-engine"]

    # 1. Every single adversarial payload MUST be caught by audit_text_for_leaks
    for label, payload in [
        ("email", f"Contact {fake_email} for details"),
        ("mac_home", f"Repo lives at {fake_mac_path}/src"),
        ("linux_home", f"Mirror at {fake_linux_path}"),
        ("win_home", f"Windows path {fake_win_path}"),
        ("openai_key", f"OPENAI_API_KEY={fake_openai}"),
        ("anthropic_key", f"ANTHROPIC_API_KEY={fake_anthropic}"),
        ("github_pat", f"token={fake_ghp}"),
        ("github_fine_pat", f"token={fake_gh_pat}"),
        ("jwt", f"Authorization: Bearer {fake_jwt}"),
        ("aws_key", f"AWS={fake_aws}"),
        ("slack_token", f"SLACK={fake_slack}"),
        ("phone", f"Call {fake_phone} today"),
        ("card_suffix", f"Billed to {fake_card}"),
        ("ssh_key_path", f"Key at {fake_ssh}"),
        ("pem_block", fake_pem),
    ]:
        audit = privacy.audit_text_for_leaks(payload)
        assert audit["passed"] is False, f"audit_text_for_leaks MISSED leak class: {label}"
        assert len(audit["findings"]) >= 1

    # Extra forbidden terms (e.g. private repo names) must also be caught
    repo_audit = privacy.audit_text_for_leaks(
        f"Top repo was {private_repos[0]}", extra_forbidden=private_repos
    )
    assert repo_audit["passed"] is False

    # 2. Build a WrappedReport stuffed with adversarial secrets & private repo names
    git_summary: dict[str, Any] = {
        "total_commits": 42,
        "total_repos": 2,
        "top_repos": [
            {"repo": private_repos[0], "commits": 30, "path": fake_mac_path},
            {"repo": private_repos[1], "commits": 12, "path": fake_linux_path},
        ],
        "repo_lifecycle": [
            {"repo": private_repos[0], "commits": 30, "lifespan_days": 120, "status": "sustained"},
            {"repo": private_repos[1], "commits": 12, "lifespan_days": 14, "status": "burst"},
        ],
    }
    report = aggregator.build_wrapped_report(
        sample_adapter_results,
        git_summary=git_summary,
        since="2026-06-01",
        until="2026-06-30",
        privacy_mode="private",
        anon_repos=False,
        title=f"Year in AI for {fake_email}",
    )
    report.subtitle = f"Built from {fake_mac_path} and {fake_linux_path} key={fake_openai}"
    report.highlights.append(
        {
            "title": "Secret Highlight",
            "detail": (
                f"Tokens {fake_ghp} {fake_gh_pat} {fake_anthropic} {fake_jwt} "
                f"{fake_aws} {fake_slack} {fake_phone} {fake_card} {fake_ssh} "
                f"in {private_repos[0]} ({fake_win_path}) {fake_pem}"
            ),
        }
    )
    report.prompts["raw_samples"] = [f"Secret prompt containing {fake_email} and {fake_openai}"]

    # 3. Apply public privacy gate with repo anonymization
    gated = privacy.apply_privacy_gate(report, mode="public", anon_repos=True)
    assert isinstance(gated, WrappedReport)
    assert gated.privacy_mode == "public"

    serialized = json.dumps(gated.to_dict())
    for forbidden in [
        fake_email,
        fake_mac_path,
        fake_linux_path,
        fake_win_path,
        fake_openai,
        fake_anthropic,
        fake_ghp,
        fake_gh_pat,
        fake_jwt,
        fake_aws,
        fake_slack,
        fake_phone,
        fake_card,
        fake_ssh,
        "MIIEvgIBADAN",
        *private_repos,
    ]:
        assert forbidden not in serialized, f"Public privacy gate LEAKED: {forbidden}"

    final_audit = privacy.audit_text_for_leaks(serialized, extra_forbidden=private_repos)
    assert final_audit["passed"] is True, f"Public output failed leak audit: {final_audit}"
    assert final_audit["findings"] == []

    # Fail-closed helper must pass on clean output and raise on leaky text
    privacy.assert_public_safe(serialized, extra_forbidden=private_repos)
    with pytest.raises(Exception):
        privacy.assert_public_safe(f"leaked {fake_openai}")
