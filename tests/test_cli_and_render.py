"""End-to-end tests for CLI commands, HTML deck renderer, and SVG social cards."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ai_wrapped.schema import AdapterResult, WrappedReport


REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*args: str, env_home: Path | None = None) -> subprocess.CompletedProcess[str]:
    import os

    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    if env_home is not None:
        env["HOME"] = str(env_home)
    return subprocess.run(
        [sys.executable, "-m", "ai_wrapped.cli", *args],
        cwd=str(REPO_ROOT),
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )


def _sample_report(include_optional: bool = True) -> WrappedReport:
    report = WrappedReport(
        generated_at="2026-06-30T12:00:00Z",
        period_start="2025-07-01",
        period_end="2026-06-30",
        total_days=365,
        privacy_mode="public",
        title='Year in "AI" & Code <2026>',
        subtitle="Synthetic multi-agent test deck",
        headline={
            "total_tokens": 125_000_000,
            "fresh_io_tokens": 25_000_000,
            "output_tokens": 8_500_000,
            "cache_share_pct": 80.0,
            "total_commits": 420,
            "total_repos": 12,
            "active_days": 210,
            "longest_streak": 28,
            "agents_detected": 4,
            "total_sessions": 310,
            "archetype": "NIGHT-OWL ARCHITECT",
        },
        tokens={
            "input_tokens": 15_000_000,
            "output_tokens": 8_500_000,
            "cache_read_tokens": 90_000_000,
            "cache_write_tokens": 10_000_000,
            "reasoning_tokens": 1_500_000,
            "total_tokens": 125_000_000,
            "fresh_io_tokens": 25_000_000,
            "cache_share": 0.80,
        },
        agents=[
            {"agent": "claude", "display_name": "Claude Code", "detected": True, "session_count": 150, "tokens": {"total_tokens": 70_000_000}},
            {"agent": "codex", "display_name": "Codex CLI", "detected": True, "session_count": 90, "tokens": {"total_tokens": 40_000_000}},
            {"agent": "opencode", "display_name": "OpenCode", "detected": True, "session_count": 40, "tokens": {"total_tokens": 10_000_000}},
            {"agent": "hermes", "display_name": "Hermes", "detected": True, "session_count": 30, "tokens": {"total_tokens": 5_000_000}},
        ],
        models=[
            {"model": "claude-sonnet-4-5", "total_tokens": 60_000_000, "output_tokens": 4_000_000},
            {"model": "gpt-5-codex", "total_tokens": 40_000_000, "output_tokens": 3_000_000},
            {"model": "claude-opus-4-1", "total_tokens": 25_000_000, "output_tokens": 1_500_000},
        ],
        daily=[
            {"day": "2026-06-10", "total_tokens": 2_000_000, "commits": 5, "active": True},
            {"day": "2026-06-11", "total_tokens": 3_500_000, "commits": 7, "active": True},
        ],
        weekly=[
            {"week": "2026-W23", "total_tokens": 15_000_000, "commits": 22, "spend_usd": 45.0},
            {"week": "2026-W24", "total_tokens": 22_000_000, "commits": 31, "spend_usd": 52.0},
        ],
        hourly_clock=[{"hour": h, "tokens": (h + 1) * 100_000} for h in range(24)],
        git={
            "total_commits": 420,
            "total_repos": 12,
            "lines_added": 45_000,
            "lines_deleted": 18_000,
            "churn_ratio": 0.40,
            "top_repos": [{"repo": "Project-01", "commits": 140}, {"repo": "Project-02", "commits": 95}],
            "languages": [{"language": "Python", "lines": 32_000}, {"language": "TypeScript", "lines": 13_000}],
        },
        harness_dna={
            "tool_families": {"Read/Search": 420, "Edit/Write": 310, "Shell/Bash": 180, "Subagent/Delegate": 45},
            "subagents": {"subagent_sessions": 45, "root_sessions": 265, "subagent_ratio": 0.145},
            "chronotype": {"peak_hour": 22, "archetype": "NIGHT-OWL ARCHITECT"},
        },
        spend={
            "actual_cash_usd": 600.0,
            "list_price_usd": 4_800.0,
            "leverage_multiplier": 8.0,
            "usd_per_commit": 1.43,
        },
        categories={
            "totals": [{"category": "AI/ML Infra", "share": 0.55}, {"category": "Applications", "share": 0.45}],
        },
        prompts={"median_length": 210, "topics": [{"topic": "testing", "count": 40}]},
        highlights=[{"title": "Peak Week", "detail": "22M tokens and 31 commits in W24"}],
    )
    if include_optional:
        report.idea_funnel = {"ideas": 24, "active": 12, "shipped": 8, "conversion_pct": 33.3}
        report.health_overlay = {
            "days_matched": 180,
            "sleep_bands": [
                {"band": "<6h", "days": 20, "avg_commits": 1.8},
                {"band": "6-7.5h", "days": 110, "avg_commits": 2.9},
                {"band": ">=7.5h", "days": 50, "avg_commits": 3.4},
            ],
        }
    return report


def test_render_summary_svg_og_and_story_xml_valid() -> None:
    from ai_wrapped.render_card import render_summary_svg

    report = _sample_report()

    og_svg = render_summary_svg(report, variant="og")
    root_og = ET.fromstring(og_svg)
    assert root_og.tag.endswith("svg")
    assert root_og.attrib["width"] == "1200"
    assert root_og.attrib["height"] == "630"
    assert "125.0M" in og_svg or "125M" in og_svg

    story_svg = render_summary_svg(report, variant="story")
    root_story = ET.fromstring(story_svg)
    assert root_story.tag.endswith("svg")
    assert root_story.attrib["width"] == "1080"
    assert root_story.attrib["height"] == "1350"

    with pytest.raises(ValueError):
        render_summary_svg(report, variant="invalid-size")


def test_render_wrapped_html_offline_and_script_escape_safety() -> None:
    from ai_wrapped.render_html import render_wrapped_html

    report = _sample_report(include_optional=True)
    # Inject hostile </script> XSS payload into report text fields
    xss_payload = '</script><script>window.__xss=1</script><img src=x onerror=alert(1)>'
    report.title = f"Hostile {xss_payload}"
    report.highlights.append({"title": "XSS", "detail": xss_payload})

    html = render_wrapped_html(report)
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert "</html>" in html.lower()

    # Zero external CDN script/stylesheet links
    assert not re.search(r'<script[^>]+src=["\']https?://', html, re.IGNORECASE)
    assert not re.search(r'<link[^>]+href=["\']https?://', html, re.IGNORECASE)

    # Embedded JSON must NEVER contain unescaped </script> breakout
    assert "</script><script>window.__xss=1" not in html
    assert r"\u003c/script>" in html or "&lt;/script&gt;" in html or r"<\/script>" in html

    # Optional slides absent should still render cleanly without crashing
    minimal_html = render_wrapped_html(_sample_report(include_optional=False))
    assert "</html>" in minimal_html.lower()


def test_cli_adapters_scan_build_demo_and_audit_privacy(fake_home: Path, tmp_path: Path) -> None:
    # 1. `ai-wrapped adapters` lists all 24 registered adapters
    r_adapters = _run_cli("adapters", env_home=fake_home)
    assert r_adapters.returncode == 0, r_adapters.stderr
    for name in ("claude", "codex", "opencode", "muse", "hermes", "pi", "generic"):
        assert name in r_adapters.stdout.lower()

    # 2. `ai-wrapped scan` on isolated empty home exits 0 and emits valid JSON
    r_scan = _run_cli("scan", env_home=fake_home)
    assert r_scan.returncode == 0, r_scan.stderr
    scan_data = json.loads(r_scan.stdout)
    assert isinstance(scan_data, (dict, list))

    # 3. `ai-wrapped demo` generates scrubbed demo deck + SVG card
    demo_html = tmp_path / "demo.html"
    demo_card = tmp_path / "demo.svg"
    r_demo = _run_cli("demo", "--out", str(demo_html), "--card", str(demo_card), env_home=fake_home)
    assert r_demo.returncode == 0, r_demo.stderr
    assert demo_html.exists() and demo_html.stat().st_size > 2000
    assert demo_card.exists() and ET.fromstring(demo_card.read_text(encoding="utf-8")).tag.endswith("svg")

    # 4. `ai-wrapped audit-privacy` exits 0 on clean demo HTML and 1 on leaky file
    r_clean = _run_cli("audit-privacy", str(demo_html), env_home=fake_home)
    assert r_clean.returncode == 0, f"Demo HTML failed audit-privacy: {r_clean.stdout} {r_clean.stderr}"

    leaky_file = tmp_path / "leaky.txt"
    leaky_file.write_text(
        "Leaked " + "alice" + "@acme.org and " + "sk" + "-proj-" + "0123456789abcdef0123456789abcdef\n",
        encoding="utf-8",
    )
    r_leaky = _run_cli("audit-privacy", str(leaky_file), env_home=fake_home)
    assert r_leaky.returncode == 1

    # 5. `ai-wrapped build --public --anon-repos` on synthetic generic CSV
    gen_csv = tmp_path / "usage.csv"
    gen_csv.write_text(
        "date,agent,model,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,cost_usd\n"
        "2026-06-15,generic,demo-model,5000,1500,8000,500,0.04\n",
        encoding="utf-8",
    )
    out_html = tmp_path / "built.html"
    out_json = tmp_path / "built.json"
    out_svg = tmp_path / "built.svg"
    r_build = _run_cli(
        "build",
        "--since",
        "2026-06-01",
        "--until",
        "2026-06-30",
        "--public",
        "--anon-repos",
        "--out",
        str(out_html),
        "--json-out",
        str(out_json),
        "--card",
        str(out_svg),
        env_home=fake_home,
    )
    assert r_build.returncode == 0, r_build.stderr
    assert out_html.exists()
    assert out_json.exists()
    assert out_svg.exists()
    built_report = json.loads(out_json.read_text(encoding="utf-8"))
    assert built_report.get("privacy_mode") == "public"
    assert _run_cli("audit-privacy", str(out_html), env_home=fake_home).returncode == 0
