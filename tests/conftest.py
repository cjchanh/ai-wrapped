"""Shared synthetic, zero-PII fixtures and helpers for ai-wrapped tests."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent


def write_jsonl(path: Path, records: list[dict[str, Any]], raw_lines: list[str] | None = None) -> Path:
    """Write JSONL records (plus optional malformed raw lines) to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r) for r in records]
    if raw_lines:
        lines.extend(raw_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_jsonl_zst(path: Path, records: list[dict[str, Any]]) -> Path:
    """Write zstd-compressed JSONL using stdlib compression.zstd or zstd CLI."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = ("\n".join(json.dumps(r) for r in records) + "\n").encode("utf-8")

    try:
        from compression import zstd as stdlib_zstd  # type: ignore[import-not-found]

        path.write_bytes(stdlib_zstd.compress(payload))
        return path
    except ImportError:
        pass

    try:
        import zstandard  # type: ignore[import-not-found]

        cctx = zstandard.ZstdCompressor()
        path.write_bytes(cctx.compress(payload))
        return path
    except ImportError:
        pass

    zstd_bin = shutil.which("zstd")
    if not zstd_bin:
        pytest.skip("zstd compression unavailable in test environment")

    proc = subprocess.run(
        [zstd_bin, "-q", "-f", "-o", str(path)],
        input=payload,
        check=True,
    )
    assert proc.returncode == 0
    return path


def make_sqlite(path: Path, ddl_statements: list[str], inserts: list[tuple[str, tuple[Any, ...]]] | None = None) -> Path:
    """Create a synthetic SQLite database at path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    try:
        cur = con.cursor()
        for ddl in ddl_statements:
            cur.execute(ddl)
        for sql, params in inserts or []:
            cur.execute(sql, params)
        con.commit()
    finally:
        con.close()
    return path


@pytest.fixture
def fake_home(tmp_path: Path) -> Path:
    """Isolated synthetic home directory with zero real user files."""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    return home


@pytest.fixture
def sample_adapter_results() -> list[AdapterResult]:
    """Synthetic multi-agent AdapterResult list for analytics & render tests."""
    claude = AdapterResult(
        agent="claude",
        display_name="Claude Code",
        category="cli",
        detected=True,
        source_paths=["/synthetic/claude/session-1.jsonl"],
        events=[
            TokenEvent(
                agent="claude",
                day="2026-06-10",
                hour=22,
                model="claude-sonnet-4-5",
                session_id="cl-root-1",
                workspace="demo-core",
                input_tokens=10_000,
                output_tokens=4_000,
                cache_read_tokens=80_000,
                cache_write_tokens=6_000,
            ),
            TokenEvent(
                agent="claude",
                day="2026-06-11",
                hour=23,
                model="claude-opus-4-1",
                session_id="cl-sub-1",
                workspace="demo-core",
                input_tokens=5_000,
                output_tokens=2_500,
                cache_read_tokens=40_000,
                cache_write_tokens=2_500,
            ),
        ],
        sessions=[
            SessionRecord(
                agent="claude",
                session_id="cl-root-1",
                day="2026-06-10",
                hour=22,
                started_at=1781128800.0,
                ended_at=1781131200.0,
                duration_sec=2400.0,
                model="claude-sonnet-4-5",
                workspace="demo-core",
                parent_session_id=None,
                message_count=18,
                tool_call_count=20,
                tokens=TokenBucket(10_000, 4_000, 80_000, 6_000, 0),
                tool_counts={"Read": 8, "Edit": 6, "Bash": 4, "Task": 2},
                prompt_lengths=[45, 180, 420],
                prompt_topics=["testing", "refactor"],
                error_count=1,
            ),
            SessionRecord(
                agent="claude",
                session_id="cl-sub-1",
                day="2026-06-11",
                hour=23,
                started_at=1781218800.0,
                ended_at=1781219700.0,
                duration_sec=900.0,
                model="claude-opus-4-1",
                workspace="demo-core",
                parent_session_id="cl-root-1",
                message_count=8,
                tool_call_count=10,
                tokens=TokenBucket(5_000, 2_500, 40_000, 2_500, 0),
                tool_counts={"Grep": 5, "Write": 3, "WebSearch": 2},
                prompt_lengths=[260, 510],
                prompt_topics=["architecture", "security"],
                error_count=0,
            ),
        ],
        daily_tokens={
            "2026-06-10": TokenBucket(10_000, 4_000, 80_000, 6_000, 0),
            "2026-06-11": TokenBucket(5_000, 2_500, 40_000, 2_500, 0),
        },
        hourly_tokens={22: 100_000, 23: 50_000},
        models={
            "claude-sonnet-4-5": TokenBucket(10_000, 4_000, 80_000, 6_000, 0),
            "claude-opus-4-1": TokenBucket(5_000, 2_500, 40_000, 2_500, 0),
        },
        tool_counts={"Read": 8, "Edit": 6, "Grep": 5, "Bash": 4, "Write": 3, "Task": 2, "WebSearch": 2},
    )

    codex = AdapterResult(
        agent="codex",
        display_name="Codex CLI",
        category="cli",
        detected=True,
        source_paths=["/synthetic/codex/rollout-1.jsonl"],
        events=[
            TokenEvent(
                agent="codex",
                day="2026-06-12",
                hour=14,
                model="gpt-5-codex",
                session_id="cx-1",
                workspace="demo-web",
                input_tokens=12_000,
                output_tokens=6_000,
                cache_read_tokens=50_000,
                cache_write_tokens=0,
                reasoning_tokens=3_000,
            ),
        ],
        sessions=[
            SessionRecord(
                agent="codex",
                session_id="cx-1",
                day="2026-06-12",
                hour=14,
                started_at=1781272800.0,
                ended_at=1781274600.0,
                duration_sec=1800.0,
                model="gpt-5-codex",
                workspace="demo-web",
                parent_session_id=None,
                message_count=12,
                tool_call_count=15,
                tokens=TokenBucket(12_000, 6_000, 50_000, 0, 3_000),
                tool_counts={"shell": 8, "apply_patch": 5, "pytest": 2},
                prompt_lengths=[90, 310],
                prompt_topics=["frontend", "testing"],
                error_count=2,
            ),
        ],
        daily_tokens={
            "2026-06-12": TokenBucket(12_000, 6_000, 50_000, 0, 3_000),
        },
        hourly_tokens={14: 71_000},
        models={
            "gpt-5-codex": TokenBucket(12_000, 6_000, 50_000, 0, 3_000),
        },
        tool_counts={"shell": 8, "apply_patch": 5, "pytest": 2},
    )
    return [claude, codex]
