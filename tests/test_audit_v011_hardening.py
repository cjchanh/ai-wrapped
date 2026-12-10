"""v0.1.1 audit-hardening regression tests.

Covers:
1. Upstream deduplication rollup preservation (`deduplicate_upstream_results`)
   when an adapter supplies BOTH summary rollups (`daily_tokens`, `hourly_tokens`,
   `models`) AND partial `events`.
2. `TokenBucket.add()` negative count clamping to 0.
3. `privacy.py` webhook URL & labeled secret redaction (Slack, Discord, Zapier,
   Teams, `aws_secret_access_key`) with zero false positives on 40-char git SHAs.
4. `SECURITY.md` presence and documentation of the MCP trust boundary & `--allow-root`.
"""

from __future__ import annotations

from pathlib import Path

from ai_wrapped.aggregator import deduplicate_upstream_results
from ai_wrapped.privacy import audit_text_for_leaks, redact_text
from ai_wrapped.schema import AdapterResult, TokenBucket, TokenEvent

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_deduplicate_upstream_preserves_non_event_hourly_and_model_rollups() -> None:
    """Mixed adapter with BOTH summary rollups and partial events must not drop
    non-event hourly or model rollups during deduplicate_upstream_results."""
    local_claude = AdapterResult(
        agent="claude",
        display_name="Claude Code",
        category="cli",
        source_type="local",
        detected=True,
        daily_tokens={
            "2026-06-10": TokenBucket(input_tokens=1000, output_tokens=500),
        },
        hourly_tokens={10: 1500},
        models={"claude-sonnet-4-5": TokenBucket(input_tokens=1000, output_tokens=500)},
    )

    # Upstream/mixed result has:
    # - Day 2026-06-11 backed by a TokenEvent (hour=14, model=model-event, 3000 tokens)
    # - Day 2026-06-12 summary-only (NO event for 2026-06-12; hour=9 -> 5000 tokens, model=model-summary -> 5000 tokens)
    mixed_upstream = AdapterResult(
        agent="upstream",
        display_name="Upstream Import",
        category="upstream",
        source_type="upstream",
        detected=True,
        events=[
            TokenEvent(
                agent="codex",
                day="2026-06-11",
                hour=14,
                model="model-event",
                input_tokens=2000,
                output_tokens=1000,
            ),
        ],
        daily_tokens={
            "2026-06-11": TokenBucket(input_tokens=2000, output_tokens=1000),
            "2026-06-12": TokenBucket(input_tokens=4000, output_tokens=1000),
        },
        hourly_tokens={
            9: 5000,
            14: 3000,
        },
        models={
            "model-event": TokenBucket(input_tokens=2000, output_tokens=1000),
            "model-summary": TokenBucket(input_tokens=4000, output_tokens=1000),
        },
    )

    deduped = deduplicate_upstream_results(
        [local_claude, mixed_upstream],
        since="2026-06-01",
        until="2026-06-30",
    )
    up_res = next(r for r in deduped if r.source_type == "upstream")

    # Both days remain (no overlap with local claude on 2026-06-10)
    assert "2026-06-11" in up_res.daily_tokens
    assert "2026-06-12" in up_res.daily_tokens
    # Non-event hourly rollup (hour 9) AND event hourly rollup (hour 14) must both be preserved
    assert up_res.hourly_tokens.get(9, 0) == 5000
    assert up_res.hourly_tokens.get(14, 0) == 3000
    # Non-event model rollup (model-summary) AND event model rollup (model-event) must both be preserved
    assert "model-event" in up_res.models
    assert up_res.models["model-event"].total_tokens == 3000
    assert "model-summary" in up_res.models
    assert up_res.models["model-summary"].total_tokens == 5000


def test_token_bucket_add_clamps_negative_counts_to_zero() -> None:
    """TokenBucket.add() must clamp negative fields on `other` to 0."""
    base = TokenBucket(
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=200,
        cache_write_tokens=40,
        reasoning_tokens=10,
    )
    negative_other = TokenBucket(
        input_tokens=-500,
        output_tokens=-25,
        cache_read_tokens=-1000,
        cache_write_tokens=-40,
        reasoning_tokens=-9,
    )
    base.add(negative_other)
    assert base.input_tokens == 100
    assert base.output_tokens == 50
    assert base.cache_read_tokens == 200
    assert base.cache_write_tokens == 40
    assert base.reasoning_tokens == 10
    assert base.total_tokens == 400


def test_privacy_redacts_webhooks_and_labeled_secrets_without_git_sha_false_positives() -> None:
    """privacy.py catches Slack/Discord/Zapier/Teams webhooks and labeled secrets,
    while allowing 40-char git commit SHAs cleanly."""
    # Construct synthetic test payloads via concatenation so no literal secret prefixes appear in source.
    slack_hook = "https://hooks." + "slack.com/services/" + "T000SYNTH01/" + "B000SYNTH02/" + "AbCdEfGhIjKlMnOpQrStUvWx"
    discord_hook = "https://dis" + "cord.com/api/webhooks/" + "123456789012345678/" + "AbCdEfGhIjKlMnOpQrStUvWx123456"
    zapier_hook = "https://hooks." + "zapier.com/hooks/catch/" + "1234567/" + "abc123def456/"
    teams_hook = "https://contoso." + "webhook.office.com/webhookb2/" + "11111111-2222-3333-4444-555555555555@66666666/IncomingWebhook/abcdef1234567890"
    aws_secret_line = "aws_secret_" + "access_key = " + "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"

    for label, sample in (
        ("slack", slack_hook),
        ("discord", discord_hook),
        ("zapier", zapier_hook),
        ("teams", teams_hook),
    ):
        audit = audit_text_for_leaks(f"notify via {sample}")
        assert audit["passed"] is False, f"{label} webhook was not flagged by audit_text_for_leaks"
        assert any(f["rule"] == "webhook_url" for f in audit["findings"]), f"{label} missing webhook_url rule"
        redacted = redact_text(f"notify via {sample}")
        assert "[REDACTED_WEBHOOK]" in redacted
        assert sample not in redacted

    aws_audit = audit_text_for_leaks(aws_secret_line)
    assert aws_audit["passed"] is False
    assert any(f["rule"] == "labeled_secret" for f in aws_audit["findings"])
    aws_redacted = redact_text(aws_secret_line)
    assert "[REDACTED_SECRET]" in aws_redacted
    assert "EXAMPLEKEY" not in aws_redacted

    # 40-char git commit SHAs must NOT trigger false positives!
    clean_git_text = (
        "commit 4b825dc642cb6eb9a060e54bf8d69288fbee4904\n"
        "parent 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b\n"
        "tree 0123456789abcdef0123456789abcdef01234567\n"
    )
    sha_audit = audit_text_for_leaks(clean_git_text)
    assert sha_audit["passed"] is True, f"Git commit SHAs triggered false positive: {sha_audit}"
    assert redact_text(clean_git_text) == clean_git_text


def test_security_md_documents_mcp_trust_boundary_and_allow_root() -> None:
    """SECURITY.md must exist at repo root and document the MCP trust boundary and --allow-root."""
    sec_path = REPO_ROOT / "SECURITY.md"
    assert sec_path.is_file(), "SECURITY.md is missing from repository root"
    content = sec_path.read_text(encoding="utf-8")
    low = content.lower()
    assert "mcp" in low
    assert "trust boundary" in low or "root confinement" in low
    assert "--allow-root" in content
    assert "AI_WRAPPED_MCP_ROOTS" in content
