"""Privacy redaction gate and fail-closed leak auditor for ai-wrapped.

Pure Python stdlib module. Strips emails, home directory paths, API keys/tokens,
JWTs, Bearer credentials, phone numbers, payment card suffixes, raw prompt text,
and optionally aliases repository names deterministically before public export.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Sequence

from ai_wrapped.schema import WrappedReport


class PrivacyLeakError(ValueError):
    """Raised by ``assert_public_safe`` when sensitive strings remain in output."""


# Field names stripped entirely in public mode (may contain raw prompt text,
# spend line items, list-price hype, local filesystem paths, card memos, or emails).
PUBLIC_DROP_KEYS: frozenset[str] = frozenset(
    {
        "raw_prompts",
        "raw_samples",
        "prompt_samples",
        "prompt_snippets",
        "prompt_texts",
        "prompts_raw",
        "sample_prompts",
        "user_prompts",
        "messages",
        "transcript",
        "transcripts",
        "source_paths",
        "workspace_path",
        "repo_path",
        "file_path",
        "author_email",
        "email",
        "note",
        "notes",
        # Raw spend line-item rows & per-vendor breakdown (keep aggregate totals only in public mode)
        "transactions",
        "line_items",
        "spend_records",
        "spend_lines",
        "daily_spend",
        "by_vendor",
        # Local device / commit metadata that may carry personal identifiers
        "source_meta",
        "commits",
        "subject",
        # Per-adapter billing/cost estimates (keep separate from opt-in cash ledger in public mode)
        "reported_cost_usd",
        "total_cost_usd",
        "actual_cost_usd",
        "estimated_cost_usd",
        "export_cost_usd",
        "cost_by_provider",
        "billing_providers",
        # Retail list-price hype fields (hidden in public mode; footnote-only in private mode)
        "estimated_list_price_usd",
        "list_price_usd",
        "list_price_equivalent_usd",
        "estimated_list_usd",
        "list_usd",
        "list_price_by_model",
        "list_usd_per_billion_tokens",
        "leverage_multiplier",
        "total_leverage_multiplier",
    }
)

# Compiled linear-time leak/redaction patterns.
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"(?:(?:(?!-----BEGIN)[\s\S]){0,16384}?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----)?"
)
_SSH_PUBKEY_RE = re.compile(
    r"\b(?:ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-nistp(?:256|384|521))\s+[A-Za-z0-9+/]{24,}={0,3}(?:\s+\S+)?"
)
_URL_CRED_RE = re.compile(
    r"\b[a-z][a-z0-9+.-]{1,15}://[^\s/@\"'<>:]{1,64}:[^\s/@\"'<>]{1,128}@[^\s\"'<>]+"
)
_WEBHOOK_URL_RE = re.compile(
    r"(?:"
    r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]{12,}"
    r"|https://(?:discord|discordapp)\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]{16,}"
    r"|https://hooks\.zapier\.com/hooks/catch/[A-Za-z0-9/_-]{8,}"
    r"|https://[A-Za-z0-9.-]{1,253}\.webhook\.office\.com/webhookb2/[A-Za-z0-9@/_-]{16,}"
    r")",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_HOME_PATH_RE = re.compile(
    r"(?:/Users/[A-Za-z0-9._-]+(?:/[^\n\"'`,;)}\]<>]*)?"
    r"|/home/[A-Za-z0-9._-]+(?:/[^\n\"'`,;)}\]<>]*)?"
    r"|/root(?:/[^\s\"'`,;)}\]<>]+)"
    r"|~/[^\s\"'`,;)}\]<>]+"
    r"|[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)[A-Za-z0-9._ -]{1,64}(?:(?:\\{1,2}|/)[^\n\"'`,;)}\]<>]*)?)"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")
_BEARER_RE = re.compile(r"\b(?:Bearer|Basic)[ \t]+[A-Za-z0-9._~+/=-]{10,}\b", re.IGNORECASE)
_SECRET_PREFIX_RE = re.compile(
    r"(?:"
    r"\bsk-(?:proj|ant|live|test|svcacct)-[A-Za-z0-9_-]{8,}\b"
    r"|\bsk-[A-Za-z0-9_-]{16,}\b"
    r"|\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{12,}\b"
    r"|\bwhsec_[A-Za-z0-9]{12,}\b"
    r"|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{12,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{12,}\b"
    r"|\bglpat-[A-Za-z0-9_-]{12,}\b"
    r"|\b(?:npm|pypi|hf)_[A-Za-z0-9_-]{12,}\b"
    r"|\b(?:xai|gsk)_[A-Za-z0-9_-]{12,}\b"
    r"|\bxox[baprs]-[A-Za-z0-9-]{8,}\b"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bAIza[0-9A-Za-z_-]{20,}\b"
    r")"
)
_LABELED_SECRET_RE = re.compile(
    r"\b(?:aws_secret_access_key|secret_access_key|client_secret|api_secret|private_token)"
    r"[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+=_-]{24,}[\"']?",
    re.IGNORECASE,
)
_PRIVATE_PATH_RE = re.compile(
    r"(?:/\.ssh(?:/[^\s\"'`,;)}\]<>]*)?"
    r"|/\.aws(?:/[^\s\"'`,;)}\]<>]*)?"
    r"|/\.gnupg(?:/[^\s\"'`,;)}\]<>]*)?"
    r"|/Keychains?/[^\s\"'`,;)}\]<>]*"
    r"|\bid_(?:rsa|ed25519|ecdsa)\b)"
)
_PHONE_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s(\[\"'`:,;]))"
    r"(?:\+?1[-.\s])?"
    r"(?:\(\d{3}\)[-.\s]?|\d{3}[-.\s])"
    r"\d{3}[-.\s]\d{4}"
    r"(?=$|[\s)\],;.\"'<>])"
)
_CARD_SUFFIX_RE = re.compile(
    r"(?:"
    r"\b(?:card|visa|mastercard|amex|discover|ending[ \t]+in|acct|account)"
    r"(?:[ \t]{1,4}(?:ending[ \t]{1,4}in[ \t]{1,4})?|[ \t]{0,4}(?:#|x{1,8}|\*{1,8})[ \t]{0,4})\d{4}\b"
    r"|(?:\*{4}|x{4})[- \t]?\d{4}\b"
    r"|\b(?:\d{4}[- \t]){3}\d{4}\b"
    r")",
    re.IGNORECASE,
)

# Ordered list of (rule_name, compiled_regex, redaction_token)
_REDACTION_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("private_key", _PRIVATE_KEY_RE, "[REDACTED_KEY]"),
    ("ssh_public_key", _SSH_PUBKEY_RE, "[REDACTED_SSH_KEY]"),
    ("url_credential", _URL_CRED_RE, "[REDACTED_URL_CRED]"),
    ("webhook_url", _WEBHOOK_URL_RE, "[REDACTED_WEBHOOK]"),
    ("jwt", _JWT_RE, "[REDACTED_JWT]"),
    ("bearer_token", _BEARER_RE, "[REDACTED_AUTH]"),
    ("api_key_or_token", _SECRET_PREFIX_RE, "[REDACTED_SECRET]"),
    ("labeled_secret", _LABELED_SECRET_RE, "[REDACTED_SECRET]"),
    ("email", _EMAIL_RE, "[REDACTED_EMAIL]"),
    ("home_path", _HOME_PATH_RE, "[REDACTED_PATH]"),
    ("private_path", _PRIVATE_PATH_RE, "[REDACTED_PRIVATE_PATH]"),
    ("card_suffix", _CARD_SUFFIX_RE, "[REDACTED_CARD]"),
    ("phone_number", _PHONE_RE, "[REDACTED_PHONE]"),
)

_ALIASED_REPO_RE = re.compile(r"^Project-\d{2,}$")


def _mask_snippet(value: str) -> str:
    """Return a non-sensitive masked preview so audit output never echoes secrets."""
    s = value.strip()
    if len(s) <= 6:
        return "***"
    return f"{s[:3]}***{s[-2:]} (len={len(s)})"


def redact_text(
    text: str,
    repo_aliases: dict[str, str] | None = None,
    extra_forbidden: Sequence[str] | None = None,
) -> str:
    """Redact all sensitive patterns, optional repo names, and extra forbidden terms."""
    out = text
    for _, pattern, replacement in _REDACTION_RULES:
        out = pattern.sub(replacement, out)

    if repo_aliases:
        # Longest names first so prefix collisions do not cause partial replacements.
        for orig in sorted(repo_aliases.keys(), key=len, reverse=True):
            alias = repo_aliases[orig]
            if not orig or orig == alias:
                continue
            escaped = re.escape(orig)
            if len(orig) < 4 and orig.isalpha():
                # Short alpha repo names still get redacted in colon/path warning contexts (e.g. git_scan_error:ops:...)
                short_pat = re.compile(rf"(?<=[:/\\]){escaped}(?=[:/\\]|$)")
                out = short_pat.sub(alias, out)
                continue
            pattern = re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)
            out = pattern.sub(alias, out)

    if extra_forbidden:
        for term in sorted({t.strip() for t in extra_forbidden if t and t.strip()}, key=len, reverse=True):
            out = re.sub(re.escape(term), "[REDACTED]", out, flags=re.IGNORECASE)

    return out


def _collect_repo_names(report: WrappedReport) -> list[str]:
    """Collect distinct repository names in deterministic priority order."""
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(name: Any) -> None:
        s = str(name or "").strip()
        if s and s not in seen and not _ALIASED_REPO_RE.fullmatch(s):
            seen.add(s)
            ordered.append(s)

    # 1. Highest-commit repos first from git summary (supports repos, top_repos, repo_lifecycle)
    if isinstance(report.git, dict):
        for g_key in ("repos", "top_repos", "repo_lifecycle", "sustained_repos", "burst_repos"):
            git_repos = report.git.get(g_key)
            if isinstance(git_repos, list):
                for item in git_repos:
                    if isinstance(item, str):
                        _add(item)
                    elif isinstance(item, dict):
                        _add(item.get("repo") or item.get("name"))

    # 2. Category repo lists
    cat_list = report.categories.get("categories") if isinstance(report.categories, dict) else None
    if isinstance(cat_list, list):
        for cat in cat_list:
            if isinstance(cat, dict) and isinstance(cat.get("repos"), list):
                for r in cat["repos"]:
                    _add(r)

    # 3. Idea funnel repo lists (if present)
    if isinstance(report.idea_funnel, dict):
        for key in (
            "repos",
            "top_repos",
            "top_shipped",
            "shipped_repos",
            "active_repos",
            "sustained_repos",
            "burst_repos",
            "highlights",
        ):
            val = report.idea_funnel.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        _add(item)
                    elif isinstance(item, dict):
                        _add(item.get("repo") or item.get("name"))

    # 4. Daily / weekly top_repo fields (if present)
    for series in (report.daily, report.weekly):
        if isinstance(series, list):
            for row in series:
                if isinstance(row, dict) and row.get("top_repo"):
                    _add(row.get("top_repo"))

    return ordered


def build_repo_alias_map(repo_names: Sequence[str], prefix: str = "Project") -> dict[str, str]:
    """Deterministically map real repository names to ``Project-01``..``Project-NN``."""
    unique: list[str] = []
    seen: set[str] = set()
    for name in repo_names:
        s = str(name or "").strip()
        if s and s not in seen:
            seen.add(s)
            unique.append(s)

    width = max(2, len(str(len(unique))))
    return {name: f"{prefix}-{idx:0{width}d}" for idx, name in enumerate(unique, start=1)}


def _scrub_value(
    value: Any,
    repo_aliases: dict[str, str],
    extra_forbidden: Sequence[str],
    parent_key: str = "",
    in_repo_list: bool = False,
) -> Any:
    if isinstance(value, str):
        if (
            parent_key in {"repo", "workspace", "top_repo", "repo_name", "project"}
            or (in_repo_list and parent_key == "name")
        ) and value in repo_aliases:
            return repo_aliases[value]
        return redact_text(value, repo_aliases=repo_aliases, extra_forbidden=extra_forbidden)

    if isinstance(value, list):
        is_repo_container = parent_key in {
            "repos",
            "top_repos",
            "top_shipped",
            "repo_lifecycle",
            "shipped_repos",
            "active_repos",
            "sustained_repos",
            "burst_repos",
        }
        out_list: list[Any] = []
        for elem in value:
            if is_repo_container and isinstance(elem, str) and elem in repo_aliases:
                out_list.append(repo_aliases[elem])
                continue
            out_list.append(
                _scrub_value(
                    elem,
                    repo_aliases,
                    extra_forbidden,
                    parent_key=parent_key,
                    in_repo_list=is_repo_container,
                )
            )
        return out_list

    if isinstance(value, dict):
        out_dict: dict[str, Any] = {}
        for k, v in value.items():
            k_str = str(k)
            if k_str.lower() in PUBLIC_DROP_KEYS:
                continue
            new_key = repo_aliases.get(k_str, k_str) if repo_aliases else k_str
            new_key = redact_text(new_key, repo_aliases=repo_aliases, extra_forbidden=extra_forbidden)
            out_dict[new_key] = _scrub_value(
                v,
                repo_aliases,
                extra_forbidden,
                parent_key=k_str.lower(),
                in_repo_list=in_repo_list,
            )
        return out_dict

    return value


def audit_text_for_leaks(
    text: str,
    extra_forbidden: Sequence[str] | None = None,
    max_findings: int = 100,
    forbidden_patterns: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Scan serialized JSON, HTML, SVG, or text for privacy/OPSEC leaks.

    Pass custom forbidden literals (e.g., private repo names, internal project
    terms, or release-policy words) via ``extra_forbidden``, or custom regexes
    via ``forbidden_patterns``.

    Returns ``{"passed": bool, "finding_count": int, "findings": [...], "rules_checked": [...]}``.
    """
    content = str(text or "")
    findings: list[dict[str, Any]] = []
    rules_checked = [rule_name for rule_name, _, _ in _REDACTION_RULES]
    if extra_forbidden:
        rules_checked.append("extra_forbidden")
    if forbidden_patterns:
        rules_checked.append("forbidden_pattern")

    for rule_name, pattern, _ in _REDACTION_RULES:
        for match in pattern.finditer(content):
            findings.append(
                {
                    "rule": rule_name,
                    "position": match.start(),
                    "masked_match": _mask_snippet(match.group(0)),
                }
            )
            if len(findings) >= max_findings:
                break
        if len(findings) >= max_findings:
            break

    if extra_forbidden and len(findings) < max_findings:
        for term in sorted({t.strip() for t in extra_forbidden if t and t.strip()}, key=len, reverse=True):
            for match in re.finditer(re.escape(term), content, flags=re.IGNORECASE):
                findings.append(
                    {
                        "rule": "extra_forbidden",
                        "position": match.start(),
                        "masked_match": _mask_snippet(match.group(0)),
                    }
                )
                if len(findings) >= max_findings:
                    break
            if len(findings) >= max_findings:
                break

    if forbidden_patterns and len(findings) < max_findings:
        for raw_pat in forbidden_patterns:
            pat_s = str(raw_pat or "").strip()
            if not pat_s:
                continue
            try:
                compiled = re.compile(pat_s, flags=re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"Invalid forbidden_pattern regex {pat_s!r}: {exc}") from exc
            for match in compiled.finditer(content):
                findings.append(
                    {
                        "rule": "forbidden_pattern",
                        "position": match.start(),
                        "masked_match": _mask_snippet(match.group(0)),
                    }
                )
                if len(findings) >= max_findings:
                    break
            if len(findings) >= max_findings:
                break

    return {
        "passed": len(findings) == 0,
        "finding_count": len(findings),
        "findings": findings,
        "rules_checked": rules_checked,
    }


def assert_public_safe(
    text: str,
    extra_forbidden: Sequence[str] | None = None,
    context: str = "public output",
    forbidden_patterns: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Fail-closed privacy gate: raises ``PrivacyLeakError`` on any detected leak."""
    audit = audit_text_for_leaks(
        text, extra_forbidden=extra_forbidden, forbidden_patterns=forbidden_patterns
    )
    if not audit["passed"]:
        rule_counts: dict[str, int] = {}
        for f in audit["findings"]:
            rule_counts[f["rule"]] = rule_counts.get(f["rule"], 0) + 1
        summary = ", ".join(f"{rule}={cnt}" for rule, cnt in sorted(rule_counts.items()))
        raise PrivacyLeakError(
            f"Privacy audit FAILED for {context}: {audit['finding_count']} leak(s) detected ({summary})."
        )
    return audit


def apply_privacy_gate(
    report: WrappedReport,
    mode: str = "public",
    anon_repos: bool = True,
    extra_forbidden: Sequence[str] | None = None,
) -> WrappedReport:
    """Return a privacy-processed copy of ``report``.

    In ``"public"`` mode, strips raw prompt/path/email/secret data, optionally
    aliases repo names deterministically to ``Project-01..Project-NN``, and
    populates ``report.privacy_audit`` by scanning the scrubbed JSON payload.
    """
    out = copy.deepcopy(report)
    norm_mode = (mode or "public").strip().lower()
    if norm_mode not in {"public", "private"}:
        raise ValueError(f"Unsupported privacy_mode {mode!r}; expected 'public' or 'private'.")
    out.privacy_mode = norm_mode
    forbidden = list(extra_forbidden or [])

    if norm_mode == "private":
        out.privacy_audit = {
            "mode": "private",
            "passed": None,
            "finding_count": 0,
            "findings": [],
            "anon_repos": False,
            "redacted": False,
        }
        return out

    repo_names = _collect_repo_names(out)
    repo_aliases = build_repo_alias_map(repo_names) if anon_repos else {}

    # Scrub top-level text fields
    out.title = redact_text(out.title, repo_aliases=repo_aliases, extra_forbidden=forbidden)
    out.subtitle = redact_text(out.subtitle, repo_aliases=repo_aliases, extra_forbidden=forbidden)

    # Scrub all structured sections recursively
    for attr in (
        "headline",
        "tokens",
        "source_windows",
        "anchors",
        "agents",
        "models",
        "daily",
        "weekly",
        "hourly_clock",
        "git",
        "harness_dna",
        "spend",
        "categories",
        "prompts",
        "idea_funnel",
        "health_overlay",
        "highlights",
    ):
        current = getattr(out, attr)
        setattr(out, attr, _scrub_value(current, repo_aliases=repo_aliases, extra_forbidden=forbidden))

    # Drop retail list-price leverage highlight cards in public mode
    if isinstance(out.highlights, list):
        out.highlights = [
            h
            for h in out.highlights
            if not (isinstance(h, dict) and str(h.get("id") or "") == "spend_leverage")
        ]

    # Extra safeguard: verify aliased repos cannot linger in serialized public JSON.
    # Use boundary-aware patterns so a short repo like "code" does not false-positive
    # against schema keys such as "code_lines", while catching any leaked repo token.
    repo_leak_patterns: list[str] = []
    if anon_repos:
        for r_name in repo_names:
            if len(r_name) >= 4 or "-" in r_name or "_" in r_name:
                repo_leak_patterns.append(rf"(?<![A-Za-z0-9_]){re.escape(r_name)}(?![A-Za-z0-9_])")

    # Clear privacy_audit before serializing so audit checks only actual report payload
    out.privacy_audit = {}
    serialized = json.dumps(out.to_dict(), ensure_ascii=False)
    audit = audit_text_for_leaks(
        serialized,
        extra_forbidden=forbidden,
        forbidden_patterns=repo_leak_patterns or None,
    )
    out.privacy_audit = {
        "mode": "public",
        "anon_repos": bool(anon_repos),
        "aliased_repo_count": len(repo_aliases),
        "redacted": True,
        **audit,
    }
    return out
