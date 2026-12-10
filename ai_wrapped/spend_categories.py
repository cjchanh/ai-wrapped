"""Real cash spend analytics, API list-price equivalent, and work category classifier.

Pure Python 3.10+ stdlib implementation supporting CSV/JSON spend ledgers,
built-in public API list-price tables, and customizable JSON/TOML work category
allocation rules.
"""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

from ai_wrapped.adapters.base import in_date_range, parse_timestamp
from ai_wrapped.schema import AdapterResult, CommitRecord, SpendRecord, TokenBucket

try:
    import tomllib as _tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    _tomllib = None  # type: ignore[assignment]


# Built-in public API list-price estimates in USD per 1,000,000 tokens.
# Ordered from most specific model identifiers to broader family prefixes.
MODEL_LIST_PRICES_PER_MTOK: list[tuple[str, dict[str, float]]] = [
    # Anthropic Claude
    ("claude-opus-4-6", {"input": 5.0, "output": 25.0, "cache_read": 0.50, "cache_write": 6.25}),
    ("claude-opus-4.6", {"input": 5.0, "output": 25.0, "cache_read": 0.50, "cache_write": 6.25}),
    ("claude-opus-4-5", {"input": 5.0, "output": 25.0, "cache_read": 0.50, "cache_write": 6.25}),
    ("claude-opus-4.5", {"input": 5.0, "output": 25.0, "cache_read": 0.50, "cache_write": 6.25}),
    ("claude-opus-4", {"input": 15.0, "output": 75.0, "cache_read": 1.50, "cache_write": 18.75}),
    ("claude-4-opus", {"input": 15.0, "output": 75.0, "cache_read": 1.50, "cache_write": 18.75}),
    ("claude-3-opus", {"input": 15.0, "output": 75.0, "cache_read": 1.50, "cache_write": 18.75}),
    ("claude-opus", {"input": 15.0, "output": 75.0, "cache_read": 1.50, "cache_write": 18.75}),
    ("claude-sonnet-4", {"input": 3.0, "output": 15.0, "cache_read": 0.30, "cache_write": 3.75}),
    ("claude-4-sonnet", {"input": 3.0, "output": 15.0, "cache_read": 0.30, "cache_write": 3.75}),
    ("claude-3-7-sonnet", {"input": 3.0, "output": 15.0, "cache_read": 0.30, "cache_write": 3.75}),
    ("claude-3-5-sonnet", {"input": 3.0, "output": 15.0, "cache_read": 0.30, "cache_write": 3.75}),
    ("claude-sonnet", {"input": 3.0, "output": 15.0, "cache_read": 0.30, "cache_write": 3.75}),
    ("claude-haiku-4-5", {"input": 1.0, "output": 5.0, "cache_read": 0.10, "cache_write": 1.25}),
    ("claude-haiku-4.5", {"input": 1.0, "output": 5.0, "cache_read": 0.10, "cache_write": 1.25}),
    ("claude-haiku-4", {"input": 0.80, "output": 4.0, "cache_read": 0.08, "cache_write": 1.0}),
    ("claude-3-5-haiku", {"input": 0.80, "output": 4.0, "cache_read": 0.08, "cache_write": 1.0}),
    ("claude-haiku", {"input": 0.80, "output": 4.0, "cache_read": 0.08, "cache_write": 1.0}),
    # OpenAI GPT & o-series
    ("gpt-5.4", {"input": 2.50, "output": 15.0, "cache_read": 0.25, "cache_write": 2.50}),
    ("gpt-5.3", {"input": 1.75, "output": 14.0, "cache_read": 0.175, "cache_write": 1.75}),
    ("gpt-5.2", {"input": 1.75, "output": 14.0, "cache_read": 0.175, "cache_write": 1.75}),
    ("gpt-5-mini", {"input": 0.25, "output": 2.0, "cache_read": 0.025, "cache_write": 0.25}),
    ("gpt-5-nano", {"input": 0.05, "output": 0.40, "cache_read": 0.005, "cache_write": 0.05}),
    ("gpt-5-codex", {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 1.25}),
    ("gpt-5", {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 1.25}),
    ("gpt-4.1-mini", {"input": 0.40, "output": 1.60, "cache_read": 0.10, "cache_write": 0.40}),
    ("gpt-4.1-nano", {"input": 0.10, "output": 0.40, "cache_read": 0.025, "cache_write": 0.10}),
    ("gpt-4.1", {"input": 2.0, "output": 8.0, "cache_read": 0.50, "cache_write": 2.0}),
    ("gpt-4o-mini", {"input": 0.15, "output": 0.60, "cache_read": 0.075, "cache_write": 0.15}),
    ("gpt-4o", {"input": 2.50, "output": 10.0, "cache_read": 1.25, "cache_write": 2.50}),
    ("o4-mini", {"input": 1.10, "output": 4.40, "cache_read": 0.275, "cache_write": 1.10}),
    ("o3-mini", {"input": 1.10, "output": 4.40, "cache_read": 0.275, "cache_write": 1.10}),
    ("o3-pro", {"input": 20.0, "output": 80.0, "cache_read": 5.0, "cache_write": 20.0}),
    ("o3", {"input": 2.0, "output": 8.0, "cache_read": 0.50, "cache_write": 2.0}),
    ("o1-mini", {"input": 1.10, "output": 4.40, "cache_read": 0.55, "cache_write": 1.10}),
    ("o1", {"input": 15.0, "output": 60.0, "cache_read": 7.50, "cache_write": 15.0}),
    ("codex", {"input": 1.50, "output": 10.0, "cache_read": 0.15, "cache_write": 1.50}),
    # Google Gemini
    ("gemini-3-pro", {"input": 2.0, "output": 12.0, "cache_read": 0.20, "cache_write": 2.0}),
    ("gemini-3.1-pro", {"input": 2.0, "output": 12.0, "cache_read": 0.20, "cache_write": 2.0}),
    ("gemini-3-flash", {"input": 0.50, "output": 3.0, "cache_read": 0.05, "cache_write": 0.50}),
    ("gemini-2.5-pro", {"input": 1.25, "output": 10.0, "cache_read": 0.3125, "cache_write": 1.25}),
    ("gemini-2.5-flash", {"input": 0.30, "output": 2.50, "cache_read": 0.075, "cache_write": 0.30}),
    ("gemini-2.0-flash", {"input": 0.10, "output": 0.40, "cache_read": 0.025, "cache_write": 0.10}),
    ("gemini-pro", {"input": 1.25, "output": 10.0, "cache_read": 0.3125, "cache_write": 1.25}),
    ("gemini-flash", {"input": 0.30, "output": 2.50, "cache_read": 0.075, "cache_write": 0.30}),
    ("gemini", {"input": 1.25, "output": 5.0, "cache_read": 0.25, "cache_write": 1.25}),
    # xAI Grok
    ("grok-4", {"input": 3.0, "output": 15.0, "cache_read": 0.75, "cache_write": 3.0}),
    ("grok-3-mini", {"input": 0.30, "output": 0.50, "cache_read": 0.075, "cache_write": 0.30}),
    ("grok-3", {"input": 3.0, "output": 15.0, "cache_read": 0.75, "cache_write": 3.0}),
    ("grok-code", {"input": 0.20, "output": 1.50, "cache_read": 0.02, "cache_write": 0.20}),
    ("grok", {"input": 3.0, "output": 15.0, "cache_read": 0.75, "cache_write": 3.0}),
    # DeepSeek
    ("deepseek-r1", {"input": 0.55, "output": 2.19, "cache_read": 0.14, "cache_write": 0.55}),
    ("deepseek-reasoner", {"input": 0.55, "output": 2.19, "cache_read": 0.14, "cache_write": 0.55}),
    ("deepseek-v4", {"input": 0.30, "output": 1.20, "cache_read": 0.075, "cache_write": 0.30}),
    ("deepseek-v3", {"input": 0.27, "output": 1.10, "cache_read": 0.07, "cache_write": 0.27}),
    ("deepseek", {"input": 0.27, "output": 1.10, "cache_read": 0.07, "cache_write": 0.27}),
    # Open-weight / multi-provider models
    ("qwen", {"input": 0.20, "output": 0.60, "cache_read": 0.05, "cache_write": 0.20}),
    ("llama", {"input": 0.20, "output": 0.60, "cache_read": 0.05, "cache_write": 0.20}),
    ("mistral", {"input": 0.30, "output": 0.90, "cache_read": 0.08, "cache_write": 0.30}),
    ("devstral", {"input": 0.30, "output": 0.90, "cache_read": 0.08, "cache_write": 0.30}),
    ("codestral", {"input": 0.30, "output": 0.90, "cache_read": 0.08, "cache_write": 0.30}),
    ("kimi", {"input": 0.60, "output": 2.50, "cache_read": 0.15, "cache_write": 0.60}),
    ("moonshot", {"input": 0.60, "output": 2.50, "cache_read": 0.15, "cache_write": 0.60}),
    ("glm", {"input": 0.50, "output": 2.0, "cache_read": 0.10, "cache_write": 0.50}),
    ("minimax", {"input": 0.40, "output": 1.60, "cache_read": 0.10, "cache_write": 0.40}),
    ("swe-", {"input": 1.50, "output": 8.0, "cache_read": 0.20, "cache_write": 1.50}),
]

DEFAULT_LIST_PRICE_PER_MTOK: dict[str, float] = {
    "input": 2.0,
    "output": 10.0,
    "cache_read": 0.20,
    "cache_write": 2.50,
}

# Generic default work categories and keyword rules (clean-room, customizable).
DEFAULT_CATEGORY_RULES: list[dict[str, Any]] = [
    {
        "name": "AI/ML Infra",
        "priority": 10,
        "repo_keywords": [
            "ai",
            "ml",
            "llm",
            "agent",
            "model",
            "mcp",
            "eval",
            "bench",
            "inference",
            "router",
            "embedding",
            "rag",
            "vector",
            "token",
            "harness",
            "swarm",
            "ollama",
            "vllm",
            "mlx",
            "prompt",
            "wrapped",
        ],
        "subject_keywords": [
            "llm",
            "agent",
            "prompt",
            "model",
            "token",
            "mcp",
            "embedding",
            "inference",
            "eval",
            "benchmark",
            "adapter",
        ],
        "vendor_keywords": ["anthropic", "openai", "deepseek", "xai", "openrouter", "cursor", "claude"],
    },
    {
        "name": "Applications/Products",
        "priority": 20,
        "repo_keywords": [
            "app",
            "web",
            "site",
            "frontend",
            "ui",
            "ux",
            "ios",
            "android",
            "mobile",
            "swift",
            "next",
            "react",
            "landing",
            "saas",
            "studio",
            "product",
            "client",
            "dashboard",
            "portal",
            "store",
            "shop",
            "video",
            "deck",
        ],
        "subject_keywords": [
            "ui",
            "page",
            "screen",
            "component",
            "layout",
            "css",
            "html",
            "render",
            "dashboard",
            "frontend",
            "mobile",
            "checkout",
        ],
        "vendor_keywords": ["vercel", "netlify", "figma", "stripe", "apple developer"],
    },
    {
        "name": "Data/Memory",
        "priority": 30,
        "repo_keywords": [
            "data",
            "db",
            "sql",
            "sqlite",
            "postgres",
            "etl",
            "pipeline",
            "ingest",
            "index",
            "search",
            "memory",
            "archive",
            "vault",
            "knowledge",
            "analytics",
            "warehouse",
            "graph",
            "atlas",
            "chronicle",
            "scrape",
            "crawl",
        ],
        "subject_keywords": [
            "schema",
            "migration",
            "sqlite",
            "sql",
            "ingest",
            "index",
            "query",
            "etl",
            "dataset",
            "analytics",
            "memory",
        ],
        "vendor_keywords": ["supabase", "neon", "snowflake", "firecrawl", "pinecone"],
    },
    {
        "name": "Security/Governance",
        "priority": 40,
        "repo_keywords": [
            "sec",
            "security",
            "auth",
            "oauth",
            "login",
            "secret",
            "crypto",
            "privacy",
            "policy",
            "guard",
            "audit",
            "govern",
            "compliance",
            "rbac",
            "sandbox",
            "firewall",
            "redteam",
            "verify",
        ],
        "subject_keywords": [
            "auth",
            "security",
            "privacy",
            "redact",
            "secret",
            "audit",
            "policy",
            "guard",
            "sanitize",
            "permission",
            "encrypt",
        ],
        "vendor_keywords": ["1password", "cloudflare", "tailscale", "snyk"],
    },
    {
        "name": "DevOps/Tooling",
        "priority": 50,
        "repo_keywords": [
            "cli",
            "tool",
            "tools",
            "script",
            "scripts",
            "infra",
            "deploy",
            "docker",
            "k8s",
            "terraform",
            "ci",
            "build",
            "lint",
            "sdk",
            "lib",
            "pkg",
            "dotfiles",
            "config",
            "automation",
            "daemon",
            "monitor",
            "workflow",
        ],
        "subject_keywords": [
            "ci",
            "docker",
            "deploy",
            "makefile",
            "workflow",
            "lint",
            "refactor",
            "cli",
            "build",
            "package",
            "tooling",
        ],
        "vendor_keywords": ["aws", "gcp", "azure", "fly.io", "railway", "github", "digitalocean"],
    },
    {
        "name": "Docs/Research",
        "priority": 60,
        "repo_keywords": [
            "docs",
            "doc",
            "wiki",
            "paper",
            "research",
            "study",
            "blog",
            "book",
            "course",
            "essay",
            "spec",
            "rfc",
            "guide",
            "thesis",
            "report",
        ],
        "subject_keywords": [
            "readme",
            "docs",
            "documentation",
            "paper",
            "research",
            "spec",
            "rfc",
            "guide",
            "changelog",
            "contributing",
        ],
        "vendor_keywords": ["notion", "readwise", "overleaf"],
    },
    {
        "name": "Personal/Ops",
        "priority": 70,
        "repo_keywords": [
            "personal",
            "life",
            "health",
            "finance",
            "budget",
            "home",
            "journal",
            "calendar",
            "habit",
            "fitness",
            "tax",
            "family",
            "notes",
        ],
        "subject_keywords": [
            "health",
            "workout",
            "sleep",
            "budget",
            "calendar",
            "journal",
            "personal",
            "habit",
        ],
        "vendor_keywords": [],
    },
]

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _parse_usd(raw: Any) -> float | None:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    cleaned = str(raw).strip().replace("$", "").replace(",", "").replace("USD", "").strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        inner = cleaned[1:-1].strip()
        if inner:
            cleaned = f"-{inner}"
    if not cleaned:
        return None
    try:
        val = float(cleaned)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _normalize_spend_category(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if not val:
        return "ai"
    if val in {"ai", "llm", "api", "subscription", "model", "ai_tool", "ai-tools"}:
        return "ai"
    if val in {"infra", "infrastructure", "cloud", "hosting", "compute", "gpu", "devops"}:
        return "infra"
    return val


def load_spend_records(
    path: str | Path,
    since: str | None = None,
    until: str | None = None,
) -> list[SpendRecord]:
    """Load real cash spend records from a CSV or JSON file.

    Expected columns/keys: ``date, vendor, amount_usd, category, note``.
    """
    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"Spend file not found: {src}")

    suffix = src.suffix.lower()
    raw_rows: list[dict[str, Any]] = []

    if suffix == ".json":
        data = json.loads(src.read_text(encoding="utf-8-sig"))
        if isinstance(data, list):
            raw_rows = [r for r in data if isinstance(r, dict)]
        elif isinstance(data, dict):
            for key in ("records", "transactions", "spend", "items", "rows"):
                val = data.get(key)
                if isinstance(val, list):
                    raw_rows = [r for r in val if isinstance(r, dict)]
                    break
    else:
        # Default to CSV
        with src.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if row:
                    raw_rows.append(dict(row))

    records: list[SpendRecord] = []
    for row in raw_rows:
        norm_row = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
        raw_date = (
            norm_row.get("date")
            or norm_row.get("day")
            or norm_row.get("timestamp")
            or norm_row.get("posted_date")
            or ""
        )
        day, _, _ = parse_timestamp(raw_date)
        if not day:
            continue
        if (since or until) and not in_date_range(day, since, until):
            continue

        amount = _parse_usd(
            norm_row.get("amount_usd")
            if norm_row.get("amount_usd") not in (None, "")
            else (
                norm_row.get("amount")
                if norm_row.get("amount") not in (None, "")
                else norm_row.get("cost_usd", norm_row.get("usd"))
            )
        )
        if amount is None or not math.isfinite(amount) or amount == 0.0:
            continue

        vendor = str(
            norm_row.get("vendor")
            or norm_row.get("provider")
            or norm_row.get("merchant")
            or "Unknown"
        ).strip()
        category = _normalize_spend_category(norm_row.get("category") or norm_row.get("type"))
        note = str(norm_row.get("note") or norm_row.get("description") or norm_row.get("memo") or "").strip()

        records.append(
            SpendRecord(
                date=day,
                vendor=vendor or "Unknown",
                amount_usd=round(amount, 4),
                category=category,
                note=note,
            )
        )

    records.sort(key=lambda r: (r.date, r.vendor, r.amount_usd))
    return records


def lookup_model_pricing(model: str) -> dict[str, float]:
    """Return estimated public API list prices (USD / 1M tokens) for a model name."""
    norm = (model or "").strip().lower()
    # Strip provider prefixes like "anthropic/", "openai/", "openrouter/anthropic/"
    if "/" in norm:
        norm = norm.rsplit("/", 1)[-1]
    if ":" in norm:
        norm = norm.split(":", 1)[0]

    for pattern, rates in MODEL_LIST_PRICES_PER_MTOK:
        if pattern in norm:
            return dict(rates)
    return dict(DEFAULT_LIST_PRICE_PER_MTOK)


def _extract_bucket_counts(bucket: TokenBucket | dict[str, Any]) -> tuple[int, int, int, int, int]:
    if isinstance(bucket, TokenBucket):
        return (
            bucket.input_tokens,
            bucket.output_tokens,
            bucket.cache_read_tokens,
            bucket.cache_write_tokens,
            bucket.reasoning_tokens,
        )
    return (
        max(0, int(bucket.get("input_tokens", 0) or 0)),
        max(0, int(bucket.get("output_tokens", 0) or 0)),
        max(0, int(bucket.get("cache_read_tokens", 0) or 0)),
        max(0, int(bucket.get("cache_write_tokens", 0) or 0)),
        max(0, int(bucket.get("reasoning_tokens", 0) or 0)),
    )


def estimate_model_list_price(model: str, bucket: TokenBucket | dict[str, Any]) -> float:
    """Compute estimated public API list-price equivalent in USD for a model's tokens."""
    inp, out, cr, cw, reas = _extract_bucket_counts(bucket)
    rates = lookup_model_pricing(model)
    cost = (
        (inp / 1_000_000.0) * rates["input"]
        + ((out + reas) / 1_000_000.0) * rates["output"]
        + (cr / 1_000_000.0) * rates["cache_read"]
        + (cw / 1_000_000.0) * rates["cache_write"]
    )
    return round(cost, 4)


def compute_spend_summary(
    spend_records: Sequence[SpendRecord] | None = None,
    models: dict[str, TokenBucket | dict[str, Any]] | Sequence[AdapterResult] | None = None,
    total_tokens: int = 0,
    total_commits: int = 0,
    daily_tokens: dict[str, TokenBucket | dict[str, Any] | int] | None = None,
    net_loc: int = 0,
) -> dict[str, Any]:
    """Compute real cash spend, unit economics, and optional private API list-price footnote.

    ``models`` may be either a ``dict[str, TokenBucket | dict]`` mapping model
    names to token buckets, or a ``Sequence[AdapterResult]`` whose model and
    daily token rollups are merged automatically.
    """
    records = list(spend_records or [])

    # Normalize Sequence[AdapterResult] -> merged models dict (and daily tokens if omitted)
    model_map: dict[str, TokenBucket | dict[str, Any]] = {}
    if isinstance(models, dict):
        model_map = models
    elif isinstance(models, (list, tuple)):
        merged_models: dict[str, TokenBucket] = defaultdict(TokenBucket)
        merged_daily: dict[str, TokenBucket] = defaultdict(TokenBucket)
        for item in models:
            if isinstance(item, AdapterResult):
                if item.models:
                    for m_name, m_b in item.models.items():
                        merged_models[m_name].add(m_b)
                elif item.events:
                    for ev in item.events:
                        m_key = (ev.model or "unknown").strip() or "unknown"
                        merged_models[m_key].add_counts(
                            input_tokens=ev.input_tokens,
                            output_tokens=ev.output_tokens,
                            cache_read_tokens=ev.cache_read_tokens,
                            cache_write_tokens=ev.cache_write_tokens,
                            reasoning_tokens=ev.reasoning_tokens,
                        )
                for day_k, d_b in item.daily_tokens.items():
                    merged_daily[day_k].add(d_b)
        model_map = dict(merged_models)
        if daily_tokens is None and merged_daily:
            daily_tokens = dict(merged_daily)

    # Estimated API list price across all models (private footnote reference only)
    list_by_model: list[dict[str, Any]] = []
    estimated_list_price_usd = 0.0
    inferred_tokens = 0
    inferred_fresh_io = 0
    if model_map:
        for m_name, m_bucket in model_map.items():
            inp, out, cr, cw, reas = _extract_bucket_counts(m_bucket)
            m_tok = inp + out + cr + cw + reas
            inferred_tokens += m_tok
            inferred_fresh_io += inp + out + reas
            est = estimate_model_list_price(m_name, m_bucket)
            estimated_list_price_usd += est
            list_by_model.append(
                {
                    "model": m_name,
                    "total_tokens": m_tok,
                    "estimated_usd": round(est, 2),
                }
            )
    list_by_model.sort(key=lambda item: (-item["estimated_usd"], -item["total_tokens"], item["model"]))
    estimated_list_price_usd = round(estimated_list_price_usd, 2)

    if total_tokens <= 0:
        if inferred_tokens > 0:
            total_tokens = inferred_tokens
        elif daily_tokens:
            for val in daily_tokens.values():
                if isinstance(val, TokenBucket):
                    total_tokens += val.total_tokens
                elif isinstance(val, dict):
                    total_tokens += int(val.get("total_tokens", 0) or 0)
                elif isinstance(val, (int, float)):
                    total_tokens += int(val)

    total_cash = 0.0
    ai_cash = 0.0
    infra_cash = 0.0
    other_cash = 0.0

    vendor_acc: dict[str, dict[str, Any]] = {}
    monthly_acc: dict[str, dict[str, Any]] = {}
    daily_spend: dict[str, float] = defaultdict(float)

    for rec in records:
        if isinstance(rec.amount_usd, bool):
            continue
        amt = float(rec.amount_usd)
        if not math.isfinite(amt) or amt == 0.0:
            continue
        total_cash += amt
        cat = _normalize_spend_category(rec.category)
        if cat == "ai":
            ai_cash += amt
        elif cat == "infra":
            infra_cash += amt
        else:
            other_cash += amt

        v_entry = vendor_acc.setdefault(
            rec.vendor,
            {"vendor": rec.vendor, "amount_usd": 0.0, "category": cat, "count": 0},
        )
        v_entry["amount_usd"] += amt
        v_entry["count"] += 1

        if rec.date and len(rec.date) >= 7:
            month = rec.date[:7]
            m_entry = monthly_acc.setdefault(
                month,
                {
                    "month": month,
                    "total_usd": 0.0,
                    "ai_usd": 0.0,
                    "infra_usd": 0.0,
                    "other_usd": 0.0,
                    "transaction_count": 0,
                },
            )
            m_entry["total_usd"] += amt
            if cat == "ai":
                m_entry["ai_usd"] += amt
            elif cat == "infra":
                m_entry["infra_usd"] += amt
            else:
                m_entry["other_usd"] += amt
            m_entry["transaction_count"] += 1
            daily_spend[rec.date] += amt

    total_cash = max(0.0, round(total_cash, 2))
    ai_cash = max(0.0, round(ai_cash, 2))
    infra_cash = max(0.0, round(infra_cash, 2))
    other_cash = max(0.0, round(other_cash, 2))

    by_vendor = [
        {
            "vendor": v["vendor"],
            "amount_usd": max(0.0, round(v["amount_usd"], 2)),
            "share": round(max(0.0, round(v["amount_usd"], 2)) / total_cash, 4) if total_cash > 0 else 0.0,
            "category": v["category"],
            "count": v["count"],
        }
        for v in sorted(vendor_acc.values(), key=lambda x: (-x["amount_usd"], x["vendor"]))
    ]

    monthly: list[dict[str, Any]] = []
    for month in sorted(monthly_acc.keys()):
        m = monthly_acc[month]
        monthly.append(
            {
                "month": month,
                "total_usd": max(0.0, round(m["total_usd"], 2)),
                "ai_usd": max(0.0, round(m["ai_usd"], 2)),
                "infra_usd": max(0.0, round(m["infra_usd"], 2)),
                "other_usd": max(0.0, round(m["other_usd"], 2)),
                "transaction_count": m["transaction_count"],
            }
        )

    peak_month: dict[str, Any] | None = None
    current_run_rate: float | None = None
    peak_vs_current_drop_pct: float | None = None
    avg_monthly_usd: float | None = None

    if monthly:
        pk = max(monthly, key=lambda item: item["total_usd"])
        peak_month = {"month": pk["month"], "amount_usd": pk["total_usd"], "ai_usd": pk["ai_usd"]}
        current_run_rate = monthly[-1]["total_usd"]
        if pk["total_usd"] > 0:
            peak_vs_current_drop_pct = round(
                ((pk["total_usd"] - current_run_rate) / pk["total_usd"]) * 100.0, 1
            )
        avg_monthly_usd = round(sum(m["total_usd"] for m in monthly) / len(monthly), 2)

    # Leverage & unit economics (prefer AI cash spend as denominator when present, else total cash)
    basis_spend = ai_cash if ai_cash > 0 else total_cash
    leverage_multiplier = (
        round(estimated_list_price_usd / basis_spend, 2)
        if basis_spend > 0 and estimated_list_price_usd > 0
        else None
    )
    total_leverage_multiplier = (
        round(estimated_list_price_usd / total_cash, 2)
        if total_cash > 0 and estimated_list_price_usd > 0
        else None
    )
    usd_per_billion_tokens = (
        round(basis_spend / (total_tokens / 1_000_000_000.0), 2)
        if basis_spend > 0 and total_tokens > 0
        else None
    )
    list_usd_per_billion_tokens = (
        round(estimated_list_price_usd / (total_tokens / 1_000_000_000.0), 2)
        if estimated_list_price_usd > 0 and total_tokens > 0
        else None
    )
    usd_per_commit = (
        round(basis_spend / total_commits, 2)
        if basis_spend > 0 and total_commits > 0
        else None
    )
    usd_per_1k_net_loc = (
        round(basis_spend / (net_loc / 1000.0), 3)
        if basis_spend > 0 and net_loc > 0
        else None
    )
    usd_per_million_fresh_io = (
        round(basis_spend / (inferred_fresh_io / 1_000_000.0), 3)
        if basis_spend > 0 and inferred_fresh_io > 0
        else None
    )

    return {
        "has_cash_spend": len(records) > 0,
        "record_count": len(records),
        "total_cash_spend_usd": total_cash,
        "ai_cash_spend_usd": ai_cash,
        "infra_cash_spend_usd": infra_cash,
        "other_cash_spend_usd": other_cash,
        "estimated_list_price_usd": estimated_list_price_usd,
        "leverage_multiplier": leverage_multiplier,
        "total_leverage_multiplier": total_leverage_multiplier,
        "usd_per_billion_tokens": usd_per_billion_tokens,
        "usd_per_million_fresh_io": usd_per_million_fresh_io,
        "usd_per_1m_fresh_io": usd_per_million_fresh_io,
        "list_usd_per_billion_tokens": list_usd_per_billion_tokens,
        "usd_per_commit": usd_per_commit,
        "usd_per_1k_net_loc": usd_per_1k_net_loc,
        "average_monthly_usd": avg_monthly_usd,
        "peak_month": peak_month,
        "current_monthly_run_rate_usd": current_run_rate,
        "peak_vs_current_drop_pct": peak_vs_current_drop_pct,
        "by_vendor": by_vendor,
        "monthly": monthly,
        "list_price_by_model": list_by_model[:15],
        "daily_spend": {d: max(0.0, round(v, 2)) for d, v in sorted(daily_spend.items())},
    }


def _strip_toml_comment(raw_line: str) -> str:
    """Strip unquoted '#' comments without truncating quoted values like 'C#'."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(raw_line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == "#" and not in_single and not in_double:
            return raw_line[:idx]
    return raw_line


def _parse_minimal_toml(text: str) -> dict[str, Any]:
    """Minimal stdlib TOML fallback for Python 3.10 when tomllib is absent."""
    data: dict[str, Any] = {}
    current_table: dict[str, Any] = data

    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            key = line[2:-2].strip()
            lst = data.setdefault(key, [])
            if isinstance(lst, list):
                entry: dict[str, Any] = {}
                lst.append(entry)
                current_table = entry
            continue
        if line.startswith("[") and line.endswith("]"):
            key = line[1:-1].strip()
            tbl = data.setdefault(key, {})
            if isinstance(tbl, dict):
                current_table = tbl
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().strip('"').strip("'")
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            items: list[str] = []
            if inner:
                for piece in inner.split(","):
                    cleaned = piece.strip().strip('"').strip("'")
                    if cleaned:
                        items.append(cleaned)
            current_table[k] = items
        elif (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
            current_table[k] = v[1:-1]
        else:
            try:
                current_table[k] = int(v)
            except ValueError:
                current_table[k] = v
    return data


def _normalize_rules_payload(payload: Any) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("categories"), list):
            items = payload["categories"]
        elif isinstance(payload.get("rules"), list):
            items = payload["rules"]
        else:
            # Map form: {"CategoryName": ["kw1", "kw2"]} or {"CategoryName": {"repo_keywords": [...]}}
            items = []
            for idx, (cat_name, spec) in enumerate(payload.items()):
                if isinstance(spec, list):
                    items.append(
                        {
                            "name": str(cat_name),
                            "priority": (idx + 1) * 10,
                            "repo_keywords": [str(x) for x in spec],
                            "subject_keywords": [str(x) for x in spec],
                        }
                    )
                elif isinstance(spec, dict):
                    merged = dict(spec)
                    merged.setdefault("name", str(cat_name))
                    merged.setdefault("priority", (idx + 1) * 10)
                    items.append(merged)
    else:
        return []

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("category") or "").strip()
        if not name:
            continue
        repo_kws = [
            str(x).strip().lower()
            for x in (item.get("repo_keywords") or item.get("repo_patterns") or item.get("keywords") or [])
            if str(x).strip()
        ]
        subj_kws = [
            str(x).strip().lower()
            for x in (item.get("subject_keywords") or item.get("keywords") or [])
            if str(x).strip()
        ]
        vend_kws = [
            str(x).strip().lower()
            for x in (item.get("vendor_keywords") or [])
            if str(x).strip()
        ]
        rules.append(
            {
                "name": name,
                "priority": int(item.get("priority", (idx + 1) * 10)),
                "repo_keywords": repo_kws,
                "subject_keywords": subj_kws,
                "vendor_keywords": vend_kws,
            }
        )

    rules.sort(key=lambda r: (r["priority"], r["name"]))
    return rules


def load_category_rules(rules_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load custom work-category rules from JSON or TOML, or return defaults."""
    if rules_path is None:
        return [dict(r) for r in DEFAULT_CATEGORY_RULES]

    src = Path(rules_path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"Category rules file not found: {src}")

    suffix = src.suffix.lower()
    raw_text = src.read_text(encoding="utf-8")

    if suffix == ".toml":
        if _tomllib is not None:
            payload = _tomllib.loads(raw_text)
        else:
            payload = _parse_minimal_toml(raw_text)
    else:
        payload = json.loads(raw_text)

    normalized = _normalize_rules_payload(payload)
    return normalized if normalized else [dict(r) for r in DEFAULT_CATEGORY_RULES]


def _tokenize_text(text: str) -> tuple[str, set[str]]:
    lower = (text or "").strip().lower()
    tokens = {tok for tok in _NON_ALNUM_RE.split(lower) if tok}
    return lower, tokens


def _keyword_matches(keyword: str, raw_lower: str, tokens: set[str]) -> bool:
    kw = keyword.strip().lower()
    if not kw:
        return False
    # Short keywords (<=3 chars like "ai", "ui", "ci", "db") require token boundary match
    # so "main" does not match "ai" and "build" does not match "ui".
    if len(kw) <= 3 and kw.isalnum():
        return kw in tokens
    return kw in tokens or kw in raw_lower


def classify_commit_category(
    commit: CommitRecord | dict[str, Any],
    rules: Sequence[dict[str, Any]] | None = None,
) -> str:
    """Assign a commit to the highest-scoring work category."""
    active_rules = list(rules) if rules is not None else DEFAULT_CATEGORY_RULES

    if isinstance(commit, CommitRecord):
        preset = commit.category.strip()
        repo = commit.repo
        subject = commit.subject
        docs_lines = commit.docs_lines
        code_lines = commit.code_lines
        test_lines = commit.test_lines
    else:
        preset = str(commit.get("category") or "").strip()
        repo = str(commit.get("repo") or "")
        subject = str(commit.get("subject") or "")
        docs_lines = int(commit.get("docs_lines", 0) or 0)
        code_lines = int(commit.get("code_lines", 0) or 0)
        test_lines = int(commit.get("test_lines", 0) or 0)

    if preset:
        return preset

    repo_lower, repo_tokens = _tokenize_text(repo)
    subj_lower, subj_tokens = _tokenize_text(subject)

    best_name = ""
    best_score = 0
    best_priority = 10**9

    for rule in active_rules:
        score = 0
        for kw in rule.get("repo_keywords", ()):
            if _keyword_matches(kw, repo_lower, repo_tokens):
                score += 3
        for kw in rule.get("subject_keywords", ()):
            if _keyword_matches(kw, subj_lower, subj_tokens):
                score += 1
        priority = int(rule.get("priority", 100))
        if score > best_score or (score == best_score and score > 0 and priority < best_priority):
            best_score = score
            best_name = str(rule["name"])
            best_priority = priority

    if best_name:
        return best_name

    # Content-based fallback when repo & subject didn't match any explicit keyword
    if docs_lines > 0 and code_lines == 0 and test_lines == 0:
        return "Docs/Research"
    return "DevOps/Tooling"


def _token_value(val: TokenBucket | dict[str, Any] | int | float) -> int:
    if isinstance(val, TokenBucket):
        return val.total_tokens
    if isinstance(val, dict):
        if "total_tokens" in val:
            return max(0, int(val["total_tokens"] or 0))
        return max(0, int(val.get("tokens", 0) or 0))
    return max(0, int(val or 0))


def _allocate_value(
    amount: float,
    weights: Counter[str],
    fallback_weights: Counter[str],
    global_weights: Counter[str],
    default_cat: str = "Unallocated",
) -> dict[str, float]:
    active = weights if sum(weights.values()) > 0 else (
        fallback_weights if sum(fallback_weights.values()) > 0 else global_weights
    )
    total_w = sum(active.values())
    if total_w <= 0:
        return {default_cat: amount}
    return {cat: amount * (w / total_w) for cat, w in active.items() if w > 0}


def classify_work(
    commits: Sequence[CommitRecord | dict[str, Any]],
    daily_tokens: dict[str, TokenBucket | dict[str, Any] | int] | None = None,
    spend_records: Sequence[SpendRecord] | None = None,
    rules_path: str | Path | None = None,
) -> dict[str, Any]:
    """Classify commits, allocate daily tokens & spend by category, and detect shifts."""
    rules = load_category_rules(rules_path)
    commit_items = list(commits or [])

    day_cat_commits: dict[str, Counter[str]] = defaultdict(Counter)
    month_cat_commits: dict[str, Counter[str]] = defaultdict(Counter)
    global_cat_commits: Counter[str] = Counter()
    cat_repos: dict[str, set[str]] = defaultdict(set)

    for item in commit_items:
        cat = classify_commit_category(item, rules=rules)
        day = item.day if isinstance(item, CommitRecord) else str(item.get("day") or "")
        repo = item.repo if isinstance(item, CommitRecord) else str(item.get("repo") or "")
        if isinstance(item, CommitRecord) and not item.category:
            item.category = cat
        global_cat_commits[cat] += 1
        if repo:
            cat_repos[cat].add(repo)
        if day:
            day_cat_commits[day][cat] += 1
            if len(day) >= 7:
                month_cat_commits[day[:7]][cat] += 1

    # Allocate daily tokens across categories
    cat_tokens: defaultdict[str, float] = defaultdict(float)
    month_cat_tokens: dict[str, defaultdict[str, float]] = defaultdict(lambda: defaultdict(float))
    if daily_tokens:
        for day, raw_tok in daily_tokens.items():
            tok = _token_value(raw_tok)
            if tok <= 0:
                continue
            month = day[:7] if len(day) >= 7 else ""
            alloc = _allocate_value(
                float(tok),
                day_cat_commits.get(day, Counter()),
                month_cat_commits.get(month, Counter()),
                global_cat_commits,
            )
            for cat, part in alloc.items():
                cat_tokens[cat] += part
                if month:
                    month_cat_tokens[month][cat] += part

    # Allocate cash spend across categories
    cat_spend: defaultdict[str, float] = defaultdict(float)
    month_cat_spend: dict[str, defaultdict[str, float]] = defaultdict(lambda: defaultdict(float))
    if spend_records:
        for rec in spend_records:
            amt = max(0.0, float(rec.amount_usd))
            if amt <= 0:
                continue
            day = rec.date
            month = day[:7] if len(day) >= 7 else ""
            vendor_fallback = "Unallocated"
            if not global_cat_commits:
                v_lower, v_tokens = _tokenize_text(rec.vendor)
                for rule in rules:
                    if any(_keyword_matches(kw, v_lower, v_tokens) for kw in rule.get("vendor_keywords", ())):
                        vendor_fallback = str(rule["name"])
                        break
            alloc = _allocate_value(
                amt,
                day_cat_commits.get(day, Counter()),
                month_cat_commits.get(month, Counter()),
                global_cat_commits,
                default_cat=vendor_fallback,
            )
            for cat, part in alloc.items():
                cat_spend[cat] += part
                if month:
                    month_cat_spend[month][cat] += part

    all_cats = set(global_cat_commits.keys()) | set(cat_tokens.keys()) | set(cat_spend.keys())
    total_commits = sum(global_cat_commits.values())
    total_tokens = sum(cat_tokens.values())
    total_spend = sum(cat_spend.values())

    categories_list: list[dict[str, Any]] = []
    for cat in all_cats:
        c_cnt = global_cat_commits.get(cat, 0)
        t_cnt = int(round(cat_tokens.get(cat, 0.0)))
        s_amt = round(cat_spend.get(cat, 0.0), 2)
        repos_sorted = sorted(cat_repos.get(cat, set()))
        categories_list.append(
            {
                "name": cat,
                "commits": c_cnt,
                "commit_share": round(c_cnt / total_commits, 4) if total_commits > 0 else 0.0,
                "tokens": t_cnt,
                "token_share": round(cat_tokens.get(cat, 0.0) / total_tokens, 4)
                if total_tokens > 0
                else 0.0,
                "spend_usd": s_amt,
                "spend_share": round(cat_spend.get(cat, 0.0) / total_spend, 4)
                if total_spend > 0
                else 0.0,
                "repo_count": len(repos_sorted),
                "repos": repos_sorted,
            }
        )

    categories_list.sort(key=lambda x: (-x["commits"], -x["tokens"], -x["spend_usd"], x["name"]))

    # Monthly breakdown + inflection shift detection
    all_months = sorted(
        set(month_cat_commits.keys()) | set(month_cat_tokens.keys()) | set(month_cat_spend.keys())
    )
    monthly_list: list[dict[str, Any]] = []
    inflections: list[dict[str, Any]] = []

    prev_top_cat: str | None = None
    prev_top_share = 0.0

    for month in all_months:
        m_commits = month_cat_commits.get(month, Counter())
        m_tokens = month_cat_tokens.get(month, defaultdict(float))
        m_spend = month_cat_spend.get(month, defaultdict(float))

        m_cats = set(m_commits.keys()) | set(m_tokens.keys()) | set(m_spend.keys())
        m_total_commits = sum(m_commits.values())
        m_total_tokens = sum(m_tokens.values())
        m_total_spend = sum(m_spend.values())

        # Determine dominant metric for ranking this month (commits when present, else tokens)
        rank_metric = "commits" if m_total_commits > 0 else "tokens"
        breakdown: dict[str, dict[str, Any]] = {}
        for cat in sorted(m_cats):
            cc = m_commits.get(cat, 0)
            tt = int(round(m_tokens.get(cat, 0.0)))
            ss = round(m_spend.get(cat, 0.0), 2)
            share = (
                round(cc / m_total_commits, 4)
                if rank_metric == "commits" and m_total_commits > 0
                else (round(m_tokens.get(cat, 0.0) / m_total_tokens, 4) if m_total_tokens > 0 else 0.0)
            )
            breakdown[cat] = {
                "commits": cc,
                "tokens": tt,
                "spend_usd": ss,
                "share": share,
            }

        top_cat = max(
            m_cats,
            key=lambda c: (breakdown[c]["share"], breakdown[c]["commits"], breakdown[c]["tokens"], c),
        ) if m_cats else "Unallocated"
        top_share = breakdown[top_cat]["share"] if top_cat in breakdown else 0.0

        if prev_top_cat is not None and top_cat != prev_top_cat and top_cat != "Unallocated":
            inflections.append(
                {
                    "month": month,
                    "from_category": prev_top_cat,
                    "to_category": top_cat,
                    "from_share": prev_top_share,
                    "to_share": top_share,
                    "metric": rank_metric,
                }
            )
        if top_cat != "Unallocated":
            prev_top_cat = top_cat
            prev_top_share = top_share

        monthly_list.append(
            {
                "month": month,
                "top_category": top_cat,
                "total_commits": m_total_commits,
                "total_tokens": int(round(m_total_tokens)),
                "total_spend_usd": round(m_total_spend, 2),
                "breakdown": breakdown,
            }
        )

    primary_inflection = inflections[-1] if inflections else None

    return {
        "rule_count": len(rules),
        "category_count": len(categories_list),
        "top_category": categories_list[0]["name"] if categories_list else None,
        "categories": categories_list,
        "monthly": monthly_list,
        "inflections": inflections,
        "primary_inflection": primary_inflection,
    }
