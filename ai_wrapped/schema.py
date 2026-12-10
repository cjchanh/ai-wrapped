"""Canonical normalized data structures for ai-wrapped."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class TokenBucket:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
            + self.reasoning_tokens
        )

    @property
    def fresh_io_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.reasoning_tokens

    @property
    def cache_share(self) -> float:
        total = self.total_tokens
        if total <= 0:
            return 0.0
        return (self.cache_read_tokens + self.cache_write_tokens) / total

    def add(self, other: "TokenBucket") -> None:
        self.input_tokens += max(0, int(other.input_tokens or 0))
        self.output_tokens += max(0, int(other.output_tokens or 0))
        self.cache_read_tokens += max(0, int(other.cache_read_tokens or 0))
        self.cache_write_tokens += max(0, int(other.cache_write_tokens or 0))
        self.reasoning_tokens += max(0, int(other.reasoning_tokens or 0))

    def add_counts(
        self,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        reasoning_tokens: int = 0,
    ) -> None:
        self.input_tokens += max(0, int(input_tokens or 0))
        self.output_tokens += max(0, int(output_tokens or 0))
        self.cache_read_tokens += max(0, int(cache_read_tokens or 0))
        self.cache_write_tokens += max(0, int(cache_write_tokens or 0))
        self.reasoning_tokens += max(0, int(reasoning_tokens or 0))

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
            "fresh_io_tokens": self.fresh_io_tokens,
            "cache_share": round(self.cache_share, 4),
        }


@dataclass
class TokenEvent:
    agent: str
    day: str  # YYYY-MM-DD (local time)
    hour: int | None = None  # 0..23
    model: str = "unknown"
    session_id: str = ""
    workspace: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float | None = None

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
            + self.reasoning_tokens
        )


@dataclass
class SessionRecord:
    agent: str
    session_id: str
    day: str = ""
    hour: int | None = None
    started_at: float | None = None
    ended_at: float | None = None
    duration_sec: float = 0.0
    model: str = "unknown"
    workspace: str = ""
    parent_session_id: str | None = None
    message_count: int = 0
    tool_call_count: int = 0
    tokens: TokenBucket = field(default_factory=TokenBucket)
    tool_counts: dict[str, int] = field(default_factory=dict)
    prompt_lengths: list[int] = field(default_factory=list)
    prompt_topics: list[str] = field(default_factory=list)
    error_count: int = 0


@dataclass
class AdapterResult:
    agent: str
    display_name: str
    category: str = "cli"
    stability: str = "experimental"  # "supported" | "experimental"
    source_type: str = "local"  # "local" | "upstream" | "anchor"
    detected: bool = False
    source_paths: list[str] = field(default_factory=list)
    events: list[TokenEvent] = field(default_factory=list)
    sessions: list[SessionRecord] = field(default_factory=list)
    daily_tokens: dict[str, TokenBucket] = field(default_factory=dict)
    hourly_tokens: dict[int, int] = field(default_factory=dict)
    models: dict[str, TokenBucket] = field(default_factory=dict)
    tool_counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    extra_metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        if self.daily_tokens:
            return sum(b.total_tokens for b in self.daily_tokens.values())
        return sum(e.total_tokens for e in self.events)

    def summarize(self) -> dict[str, Any]:
        agg = TokenBucket()
        for b in self.daily_tokens.values():
            agg.add(b)
        days = sorted(self.daily_tokens.keys())
        span_days = 0
        if len(days) >= 2:
            import datetime as _dt

            try:
                d0 = _dt.date.fromisoformat(days[0])
                d1 = _dt.date.fromisoformat(days[-1])
                span_days = max(1, (d1 - d0).days + 1)
            except ValueError:
                span_days = len(days)
        elif len(days) == 1:
            span_days = 1
        return {
            "agent": self.agent,
            "display_name": self.display_name,
            "category": self.category,
            "stability": self.stability,
            "source_type": self.source_type,
            "detected": self.detected,
            "source_count": len(self.source_paths),
            "session_count": len(self.sessions),
            "event_count": len(self.events),
            "active_days": len(days),
            "span_days": span_days,
            "first_day": days[0] if days else None,
            "last_day": days[-1] if days else None,
            "tokens": agg.to_dict(),
            "top_models": [
                {"model": m, **b.to_dict()}
                for m, b in sorted(
                    self.models.items(),
                    key=lambda kv: kv[1].total_tokens,
                    reverse=True,
                )[:10]
            ],
            "tool_counts": dict(
                sorted(self.tool_counts.items(), key=lambda kv: kv[1], reverse=True)[:25]
            ),
            "warnings": list(self.warnings),
            "extra_metrics": dict(self.extra_metrics),
        }


@dataclass
class CommitRecord:
    repo: str
    sha: str
    day: str
    hour: int
    subject: str = ""
    lines_added: int = 0
    lines_deleted: int = 0
    files_changed: int = 0
    languages: dict[str, int] = field(default_factory=dict)
    test_lines: int = 0
    docs_lines: int = 0
    code_lines: int = 0
    category: str = ""


@dataclass
class SpendRecord:
    date: str
    vendor: str
    amount_usd: float
    category: str = "ai"  # "ai" | "infra" | "other"
    note: str = ""


@dataclass
class HealthDayRecord:
    day: str
    sleep_hours: float | None = None
    steps: int | None = None
    resting_hr: float | None = None
    workout_count: int = 0
    workout_minutes: float = 0.0
    recovery_band: str = ""


@dataclass
class WrappedReport:
    """Top-level serializable report consumed by render_html, render_card, and CLI."""

    schema_version: str = "ai-wrapped/1.0"
    generated_at: str = ""
    period_start: str = ""
    period_end: str = ""
    total_days: int = 365
    privacy_mode: str = "public"  # "public" (default) | "private"
    title: str = "Year in AI"
    subtitle: str = "100% Local · Tokens + Git Output + Real Cash · Every Number Sourced"
    headline: dict[str, Any] = field(default_factory=dict)
    tokens: dict[str, Any] = field(default_factory=dict)
    source_windows: list[dict[str, Any]] = field(default_factory=list)
    anchors: list[dict[str, Any]] = field(default_factory=list)
    agents: list[dict[str, Any]] = field(default_factory=list)
    models: list[dict[str, Any]] = field(default_factory=list)
    daily: list[dict[str, Any]] = field(default_factory=list)
    weekly: list[dict[str, Any]] = field(default_factory=list)
    hourly_clock: list[dict[str, Any]] = field(default_factory=list)
    git: dict[str, Any] = field(default_factory=dict)
    harness_dna: dict[str, Any] = field(default_factory=dict)
    spend: dict[str, Any] = field(default_factory=dict)
    categories: dict[str, Any] = field(default_factory=dict)
    prompts: dict[str, Any] = field(default_factory=dict)
    idea_funnel: dict[str, Any] = field(default_factory=dict)
    health_overlay: dict[str, Any] = field(default_factory=dict)
    highlights: list[dict[str, Any]] = field(default_factory=list)
    privacy_audit: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
