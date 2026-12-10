"""v0.1 re-center verification suite:
- UpstreamImportAdapter (ccusage, tokscale, codeburn)
- Honest adapter stability labeling & Claude 30-day retention warning
- Privacy ON by default (public + anon_repos=True)
- Source coverage windows, labeled anchors separation, Fresh vs Gross separation
- Demo hygiene (zero health/prompts/spend line items/list-price hype)
- Fresh-clone offline 1-command `python3 -m ai_wrapped demo`
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ai_wrapped.adapters import load_adapters
from ai_wrapped.schema import AdapterResult, WrappedReport
from conftest import write_jsonl


REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_SUPPORTED = {
    "claude",
    "codex",
    "antigravity",
    "opencode",
    "cursor",
    "devin",
    "grok",
    "muse",
    "hermes",
    "pi",
    "continue",
    "aider",
    "upstream",
    "generic",
}

EXPECTED_EXPERIMENTAL = {
    "gemini-cli",
    "cline",
    "roo-code",
    "goose",
    "zed",
    "windsurf",
    "copilot",
    "kiro",
    "crush",
    "factory",
}


def _run_pkg_cli(*args: str, cwd: Path = REPO_ROOT, env_home: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(cwd)
    if env_home is not None:
        env["HOME"] = str(env_home)
    return subprocess.run(
        [sys.executable, "-m", "ai_wrapped", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )


def test_adapter_stability_labels_and_propagation(fake_home: Path) -> None:
    adapters = load_adapters()
    by_name = {a.name: a for a in adapters}

    assert EXPECTED_SUPPORTED.issubset(by_name.keys()), f"Missing supported adapters: {EXPECTED_SUPPORTED - set(by_name)}"
    assert EXPECTED_EXPERIMENTAL.issubset(by_name.keys()), f"Missing experimental adapters: {EXPECTED_EXPERIMENTAL - set(by_name)}"

    for name in sorted(EXPECTED_SUPPORTED):
        inst = by_name[name]
        assert inst.stability == "supported", f"Adapter {name!r} should have stability='supported', got {inst.stability!r}"
        res = inst.scan(home=fake_home)
        assert res.stability == "supported", f"AdapterResult for {name!r} did not propagate stability='supported'"
        assert res.summarize()["stability"] == "supported"

    for name in sorted(EXPECTED_EXPERIMENTAL):
        inst = by_name[name]
        assert inst.stability == "experimental", f"Adapter {name!r} should have stability='experimental', got {inst.stability!r}"
        res = inst.scan(home=fake_home)
        assert res.stability == "experimental", f"AdapterResult for {name!r} did not propagate stability='experimental'"
        assert res.summarize()["stability"] == "experimental"


def test_claude_30_day_retention_warning(fake_home: Path) -> None:
    claude = load_adapters(only=["claude"])[0]
    proj_dir = fake_home / ".claude" / "projects" / "-Users-alice-demo"

    # Short span (10 days <= 35 days, no stats-cache.json) MUST trigger retention warning
    write_jsonl(
        proj_dir / "short-1.jsonl",
        [
            {
                "type": "assistant",
                "uuid": "a1",
                "sessionId": "s1",
                "requestId": "r1",
                "timestamp": "2026-06-05T12:00:00Z",
                "message": {
                    "id": "m1",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "content": [],
                    "usage": {"input_tokens": 500, "output_tokens": 200},
                },
            },
            {
                "type": "assistant",
                "uuid": "a2",
                "sessionId": "s1",
                "requestId": "r2",
                "timestamp": "2026-06-15T12:00:00Z",
                "message": {
                    "id": "m2",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "content": [],
                    "usage": {"input_tokens": 500, "output_tokens": 200},
                },
            },
        ],
    )
    res_short = claude.scan(since="2026-01-01", until="2026-12-31", home=fake_home)
    assert res_short.detected is True
    joined_warn = " ".join(res_short.warnings).lower()
    assert "30 days" in joined_warn or "anchor" in joined_warn or "ccusage" in joined_warn, (
        f"Expected Claude 30-day retention warning for <=35d span, got warnings={res_short.warnings}"
    )

    # Longer span (> 35 days) should NOT trigger the short-span retention warning
    write_jsonl(
        proj_dir / "older-1.jsonl",
        [
            {
                "type": "assistant",
                "uuid": "a0",
                "sessionId": "s0",
                "requestId": "r0",
                "timestamp": "2026-03-01T12:00:00Z",
                "message": {
                    "id": "m0",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "content": [],
                    "usage": {"input_tokens": 500, "output_tokens": 200},
                },
            }
        ],
    )
    res_long = claude.scan(since="2026-01-01", until="2026-12-31", home=fake_home)
    assert not any("30 days" in w.lower() for w in res_long.warnings)


def test_upstream_import_adapter_ccusage_tokscale_codeburn(fake_home: Path, tmp_path: Path) -> None:
    adapters = load_adapters(only=["upstream"])
    assert len(adapters) == 1, "UpstreamImportAdapter failed to load"
    upstream = adapters[0]
    assert upstream.stability == "supported"
    assert upstream.category == "upstream"

    # Empty home cleanly undetected
    empty_res = upstream.scan(home=fake_home)
    assert empty_res.detected is False
    assert empty_res.total_tokens == 0

    # 1. ccusage daily --json fixture
    ccusage_daily = tmp_path / "ccusage-daily.json"
    ccusage_daily.write_text(
        json.dumps(
            {
                "daily": [
                    {
                        "date": "2026-06-10",
                        "inputTokens": 4000,
                        "outputTokens": 1000,
                        "cacheCreationTokens": 500,
                        "cacheReadTokens": 12000,
                        "totalTokens": 17500,
                        "totalCost": 0.14,
                        "modelsUsed": ["claude-sonnet-4-5"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    # 2. ccusage session --json fixture
    ccusage_session = tmp_path / "ccusage-session.json"
    ccusage_session.write_text(
        json.dumps(
            {
                "sessions": [
                    {
                        "sessionId": "cc-s1",
                        "lastActivity": "2026-06-11",
                        "inputTokens": 2000,
                        "outputTokens": 500,
                        "cacheCreationTokens": 300,
                        "cacheReadTokens": 5000,
                        "totalCost": 0.06,
                        "modelsUsed": ["claude-opus-4-1"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    # 3. tokscale JSON export fixture
    tokscale_json = tmp_path / "tokscale-export.json"
    tokscale_json.write_text(
        json.dumps(
            {
                "tool": "tokscale",
                "entries": [
                    {
                        "date": "2026-06-12",
                        "agent": "codex",
                        "model": "gpt-5-codex",
                        "input": 3000,
                        "output": 1200,
                        "cacheRead": 8000,
                        "cacheWrite": 0,
                        "reasoning": 400,
                        "cost": 0.09,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # 4. codeburn export --format json fixture
    codeburn_json = tmp_path / "codeburn-export.json"
    codeburn_json.write_text(
        json.dumps(
            {
                "source": "codeburn",
                "records": [
                    {
                        "date": "2026-06-13",
                        "source": "cursor",
                        "model": "claude-sonnet-4-5",
                        "project": "demo-app",
                        "input_tokens": 1500,
                        "output_tokens": 600,
                        "cache_read_tokens": 4000,
                        "cache_write_tokens": 200,
                        "cost": 0.05,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    res = upstream.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=[ccusage_daily, ccusage_session, tokscale_json, codeburn_json],
    )
    assert res.detected is True
    assert res.source_type == "upstream"
    assert res.stability == "supported"
    # 17500 + 7800 + 12600 + 6300 = 44200
    assert res.total_tokens == 44_200
    assert res.models["gpt-5-codex"].reasoning_tokens == 400
    assert "claude-sonnet-4-5" in res.models
    assert "claude-opus-4-1" in res.models


def test_privacy_on_by_default_source_windows_anchors_and_fresh_gross(
    sample_adapter_results: list[AdapterResult],
) -> None:
    from ai_wrapped import aggregator

    # Schema default must be public
    assert WrappedReport().privacy_mode == "public"

    git_summary = {
        "total_commits": 12,
        "total_repos": 2,
        "lines_added": 2000,
        "lines_deleted": 400,
        "top_repos": [
            {"repo": "secret-vault-repo", "commits": 9},
            {"repo": "internal-kernel-ops", "commits": 3},
        ],
    }
    spend_summary = {
        "actual_cash_usd": 450.0,
        "list_price_usd": 12_345.67,
        "leverage_multiplier": 27.4,
        "by_vendor": [{"vendor": "ExampleCloudAI", "amount_usd": 450.0, "count": 2}],
        "transactions": [{"date": "2026-06-10", "vendor": "Anthropic", "amount_usd": 200.0, "note": "Visa ending in 4242"}],
    }
    anchors = [
        {
            "agent": "claude",
            "label": "Claude /stats UI",
            "total_tokens": 50_000_000_000,
            "as_of": "2026-06-30",
        }
    ]

    # Call build_wrapped_report WITHOUT specifying privacy_mode or anon_repos
    report = aggregator.build_wrapped_report(
        sample_adapter_results,
        git_summary=git_summary,
        spend_summary=spend_summary,
        anchors=anchors,
        since="2026-06-01",
        until="2026-06-30",
    )

    # 1. Privacy ON by default + repos anonymized + by_vendor stripped
    assert report.privacy_mode == "public"
    serialized = json.dumps(report.to_dict())
    assert "secret-vault-repo" not in serialized
    assert "internal-kernel-ops" not in serialized
    assert "4242" not in serialized
    assert "ExampleCloudAI" not in serialized
    assert "transactions" not in report.spend
    assert "by_vendor" not in report.spend

    # 2. List-price hype hidden from public headline and spend
    headline_str = json.dumps(report.headline)
    assert "12345" not in headline_str
    assert "12,345" not in headline_str
    assert "list_price_usd" not in report.headline
    assert "list_price_usd" not in report.spend
    assert "leverage_multiplier" not in report.spend

    # 3. Opt-in health / idea_funnel remain empty when omitted
    assert not report.health_overlay
    assert not report.idea_funnel

    # 4. Source coverage windows populated for detected sources
    assert len(report.source_windows) >= 2
    for sw in report.source_windows:
        for req_key in ("agent", "display_name", "stability", "source_type", "first_day", "last_day", "span_days", "active_days"):
            assert req_key in sw, f"Missing {req_key!r} in source_window: {sw}"

    # 5. Anchors kept cleanly separate from local daily/gross totals (never silently mixed)
    assert len(report.anchors) == 1
    assert report.anchors[0]["label"] == "Claude /stats UI"
    # Local tokens from sample_adapter_results = 100k + 50k + 71k = 221_000 (NOT 692B!)
    assert report.tokens["total_tokens"] == 221_000

    # 6. Fresh vs Gross AND all 5 buckets kept strictly separate
    for bucket_key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens"):
        assert bucket_key in report.tokens
    assert report.tokens["fresh_io_tokens"] == (
        report.tokens["input_tokens"]
        + report.tokens["output_tokens"]
        + report.tokens["reasoning_tokens"]
    )
    assert report.tokens.get("gross_tokens", report.tokens["total_tokens"]) == 221_000
    assert report.headline.get("fresh_io_tokens") == report.tokens["fresh_io_tokens"]
    assert report.headline.get("gross_tokens", report.headline.get("total_tokens")) == 221_000

    # 7. Privacy leak auditor catches custom extra_forbidden terms
    from ai_wrapped.privacy import audit_text_for_leaks

    custom_audit = audit_text_for_leaks(
        "This draft references confidential-codename and embargoed roadmap notes.",
        extra_forbidden=["confidential-codename", "embargoed"],
    )
    assert custom_audit["passed"] is False
    assert custom_audit["finding_count"] >= 2


def test_upstream_and_local_dedupe_in_aggregator(fake_home: Path, tmp_path: Path) -> None:
    """When native local adapter and UpstreamImportAdapter cover the same (agent, day),
    aggregator must NOT double-count that day's tokens."""
    from ai_wrapped import aggregator
    from ai_wrapped.schema import TokenBucket, TokenEvent

    local_claude = AdapterResult(
        agent="claude",
        display_name="Claude Code",
        category="cli",
        stability="supported",
        source_type="local",
        detected=True,
        events=[
            TokenEvent(
                agent="claude",
                day="2026-06-15",
                hour=14,
                model="claude-sonnet-4-5",
                input_tokens=4000,
                output_tokens=1000,
                cache_read_tokens=10000,
            )
        ],
        daily_tokens={"2026-06-15": TokenBucket(4000, 1000, 10000, 0, 0)},
        models={"claude-sonnet-4-5": TokenBucket(4000, 1000, 10000, 0, 0)},
    )

    upstream = load_adapters(only=["upstream"])[0]
    cc_json = tmp_path / "cc-overlap.json"
    cc_json.write_text(
        json.dumps(
            {
                "daily": [
                    {
                        # Overlapping day with local_claude -> must NOT be double-counted!
                        "date": "2026-06-15",
                        "inputTokens": 4000,
                        "outputTokens": 1000,
                        "cacheCreationTokens": 0,
                        "cacheReadTokens": 10000,
                        "totalTokens": 15000,
                        "modelsUsed": ["claude-sonnet-4-5"],
                    },
                    {
                        # Historical day missing locally -> SHOULD be included!
                        "date": "2026-05-01",
                        "inputTokens": 2000,
                        "outputTokens": 500,
                        "cacheCreationTokens": 0,
                        "cacheReadTokens": 5000,
                        "totalTokens": 7500,
                        "modelsUsed": ["claude-sonnet-4-5"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    up_res = upstream.scan(since="2026-01-01", until="2026-12-31", home=fake_home, extra_paths=[cc_json])
    assert up_res.detected is True and up_res.total_tokens == 22_500

    report = aggregator.build_wrapped_report(
        [local_claude, up_res],
        since="2026-05-01",
        until="2026-06-30",
    )
    # 15_000 (June 15 local, NOT 30_000!) + 7_500 (May 1 upstream historical) = 22_500
    assert report.tokens["total_tokens"] == 22_500


def test_cli_privacy_default_stability_and_upstream_anchor_flags(fake_home: Path, tmp_path: Path) -> None:
    # 1. `adapters` prints STABILITY column with supported & experimental
    r_ad = _run_pkg_cli("adapters", env_home=fake_home)
    assert r_ad.returncode == 0, r_ad.stderr
    assert "stability" in r_ad.stdout.lower()
    assert "supported" in r_ad.stdout.lower()
    assert "experimental" in r_ad.stdout.lower()

    # 2. `build` defaults to public mode WITHOUT passing --public, supports --import-upstream and --anchor
    cc_json = tmp_path / "cc.json"
    cc_json.write_text(
        json.dumps(
            {
                "daily": [
                    {
                        "date": "2026-06-15",
                        "inputTokens": 2000,
                        "outputTokens": 800,
                        "cacheCreationTokens": 200,
                        "cacheReadTokens": 7000,
                        "totalTokens": 10000,
                        "totalCost": 0.05,
                        "modelsUsed": ["claude-sonnet-4-5"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    out_html = tmp_path / "default_pub.html"
    out_json = tmp_path / "default_pub.json"
    r_pub = _run_pkg_cli(
        "build",
        "--since",
        "2026-06-01",
        "--until",
        "2026-06-30",
        "--import-upstream",
        str(cc_json),
        "--anchor",
        "claude=500000000:Claude /stats UI",
        "--out",
        str(out_html),
        "--json-out",
        str(out_json),
        env_home=fake_home,
    )
    assert r_pub.returncode == 0, r_pub.stderr
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["privacy_mode"] == "public"
    assert data["tokens"]["total_tokens"] == 10_000
    assert len(data.get("anchors") or []) == 1
    assert data["anchors"][0]["total_tokens"] == 500_000_000

    # 3. `--private --show-repos` opts out to private mode
    out_priv_json = tmp_path / "priv.json"
    r_priv = _run_pkg_cli(
        "build",
        "--since",
        "2026-06-01",
        "--until",
        "2026-06-30",
        "--private",
        "--show-repos",
        "--out",
        str(tmp_path / "priv.html"),
        "--json-out",
        str(out_priv_json),
        env_home=fake_home,
    )
    assert r_priv.returncode == 0, r_priv.stderr
    priv_data = json.loads(out_priv_json.read_text(encoding="utf-8"))
    assert priv_data["privacy_mode"] == "private"


def test_demo_html_and_svg_strict_hygiene() -> None:
    from ai_wrapped.privacy import audit_text_for_leaks

    sample_html = REPO_ROOT / "examples" / "sample_wrapped.html"
    sample_svg = REPO_ROOT / "examples" / "sample_card.svg"
    assert sample_html.exists(), "examples/sample_wrapped.html missing"
    assert sample_svg.exists(), "examples/sample_card.svg missing"

    html_text = sample_html.read_text(encoding="utf-8")
    svg_text = sample_svg.read_text(encoding="utf-8")

    # 1. Privacy audit passes cleanly
    assert audit_text_for_leaks(html_text)["passed"] is True
    assert audit_text_for_leaks(svg_text)["passed"] is True

    # 2. Zero list-price hype keys in embedded JSON and SVG
    m = re.search(r'<script[^>]*id=["\']wrapped-data["\'][^>]*>(.*?)</script>', html_text, re.DOTALL)
    if not m:
        m = re.search(r"const\s+RAW\s*=\s*(\{.*?\});\s*\n", html_text, re.DOTALL)
    assert m is not None, "Could not locate embedded report JSON in sample_wrapped.html"
    payload = json.loads(m.group(1).replace(r"\u003c", "<"))
    for banned_key in ("list_price_usd", "estimated_list_price_usd", "leverage_multiplier", "by_vendor", "transactions"):
        assert banned_key not in (payload.get("headline") or {})
        assert banned_key not in (payload.get("spend") or {})
    assert "list-price" not in svg_text.lower()
    assert "leverage" not in svg_text.lower()

    assert payload.get("privacy_mode") == "public"
    assert not payload.get("health_overlay"), "Synthetic demo MUST contain ZERO health_overlay data"
    prompts = payload.get("prompts") or {}
    for bad_pkey in ("raw_prompts", "raw_samples", "prompt_samples", "prompt_texts", "sample_prompts", "user_prompts"):
        assert not prompts.get(bad_pkey), f"Demo leaked prompt field: {bad_pkey}"
    spend = payload.get("spend") or {}
    for bad_skey in ("transactions", "records", "line_items", "rows"):
        assert not spend.get(bad_skey), f"Demo leaked spend line items: {bad_skey}"
    # Verify valid SVG XML
    assert ET.fromstring(svg_text).tag.endswith("svg")


def test_fresh_clone_offline_one_command_demo(tmp_path: Path) -> None:
    """Copy repo cleanly into an isolated temp dir with isolated HOME and run
    `python3 -m ai_wrapped demo --out ... --card ...` with zero external deps."""
    clone_dir = tmp_path / "fresh-clone"
    shutil.copytree(
        REPO_ROOT / "ai_wrapped",
        clone_dir / "ai_wrapped",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copyfile(REPO_ROOT / "pyproject.toml", clone_dir / "pyproject.toml")

    iso_home = tmp_path / "empty-home"
    iso_home.mkdir()
    out_html = tmp_path / "fresh_demo.html"
    out_svg = tmp_path / "fresh_card.svg"

    proc = _run_pkg_cli(
        "demo",
        "--out",
        str(out_html),
        "--card",
        str(out_svg),
        cwd=clone_dir,
        env_home=iso_home,
    )
    assert proc.returncode == 0, f"Fresh-clone demo failed: {proc.stdout}\n{proc.stderr}"
    assert out_html.exists() and out_html.stat().st_size > 2000
    assert out_svg.exists() and ET.fromstring(out_svg.read_text(encoding="utf-8")).tag.endswith("svg")

    audit_proc = _run_pkg_cli(
        "audit-privacy",
        str(out_html),
        str(out_svg),
        cwd=clone_dir,
        env_home=iso_home,
    )
    assert audit_proc.returncode == 0, f"Fresh-clone demo failed audit-privacy: {audit_proc.stdout}\n{audit_proc.stderr}"
