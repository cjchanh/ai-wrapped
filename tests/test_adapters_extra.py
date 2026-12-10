"""Synthetic zero-PII tests for the 15 extra & ecosystem AI agent adapters."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_wrapped.adapters import load_adapters
from conftest import make_sqlite, write_jsonl


EXTRA_ADAPTER_NAMES = [
    "muse",
    "hermes",
    "pi",
    "cline",
    "roo-code",
    "continue",
    "aider",
    "goose",
    "zed",
    "windsurf",
    "copilot",
    "kiro",
    "crush",
    "factory",
    "generic",
]


def _get_adapter(name: str):
    adapters = load_adapters(only=[name])
    assert len(adapters) == 1, f"Extra adapter {name!r} failed to load"
    return adapters[0]


@pytest.mark.parametrize("name", EXTRA_ADAPTER_NAMES)
def test_extra_adapters_empty_home_clean(name: str, fake_home: Path) -> None:
    adapter = _get_adapter(name)
    res = adapter.scan(home=fake_home)
    assert res.agent == name
    assert res.detected is False
    assert res.total_tokens == 0
    assert res.events == []
    assert res.sessions == []


def test_hermes_adapter_zero_double_count_and_fallback(fake_home: Path) -> None:
    """Verify Hermes prefers session_model_usage when present (zero double-count)
    and falls back to sessions columns when no session_model_usage rows exist."""
    adapter = _get_adapter("hermes")
    db_path = fake_home / ".hermes" / "state.db"

    ts1 = 1781524800.0  # 2026-06-15
    ts2 = 1781611200.0  # 2026-06-16

    make_sqlite(
        db_path,
        [
            """CREATE TABLE sessions (
                id TEXT PRIMARY KEY, source TEXT NOT NULL, model TEXT,
                parent_session_id TEXT, started_at REAL NOT NULL, ended_at REAL,
                message_count INTEGER DEFAULT 0, tool_call_count INTEGER DEFAULT 0,
                input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
                cache_read_tokens INTEGER DEFAULT 0, cache_write_tokens INTEGER DEFAULT 0,
                reasoning_tokens INTEGER DEFAULT 0, billing_provider TEXT,
                estimated_cost_usd REAL, actual_cost_usd REAL, cwd TEXT, title TEXT
            )""",
            """CREATE TABLE session_model_usage (
                session_id TEXT NOT NULL, model TEXT NOT NULL,
                billing_provider TEXT NOT NULL DEFAULT '',
                billing_base_url TEXT NOT NULL DEFAULT '',
                billing_mode TEXT NOT NULL DEFAULT '',
                task TEXT NOT NULL DEFAULT '',
                api_call_count INTEGER NOT NULL DEFAULT 0,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                cache_write_tokens INTEGER NOT NULL DEFAULT 0,
                reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                estimated_cost_usd REAL NOT NULL DEFAULT 0,
                actual_cost_usd REAL NOT NULL DEFAULT 0,
                first_seen REAL, last_seen REAL,
                PRIMARY KEY (session_id, model, billing_provider, billing_base_url, billing_mode, task)
            )""",
            """CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                role TEXT NOT NULL, content TEXT, tool_calls TEXT, tool_name TEXT,
                timestamp REAL NOT NULL, token_count INTEGER
            )""",
        ],
        [
            # Session A has BOTH sessions totals (10_000) AND session_model_usage rows summing to 10_000.
            # Adapter MUST count 10_000 once (from session_model_usage), NEVER 20_000!
            (
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("h-s1", "cli", "claude-sonnet-4-5", None, ts1, ts1 + 600, 10, 3, 2000, 1000, 6000, 500, 500, "anthropic", 0.25, 0.25, "/Users/alice/demo", "Root"),
            ),
            (
                "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("h-s1", "claude-sonnet-4-5", "anthropic", "", "api", "main", 4, 1500, 700, 5000, 400, 400, 0.20, 0.20, ts1, ts1 + 500),
            ),
            (
                "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("h-s1", "claude-haiku-4-5", "anthropic", "", "api", "sub", 2, 500, 300, 1000, 100, 100, 0.05, 0.05, ts1 + 500, ts1 + 600),
            ),
            # Session B has NO session_model_usage rows -> MUST fall back to sessions columns (3000 total).
            (
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("h-s2", "cli", "gpt-5", "h-s1", ts2, ts2 + 300, 4, 1, 1000, 500, 1200, 200, 100, "openai", 0.10, 0.10, "/Users/alice/demo", "Child"),
            ),
            # Messages with tool_name
            ("INSERT INTO messages (session_id, role, content, tool_name, timestamp, token_count) VALUES (?, ?, ?, ?, ?, ?)", ("h-s1", "user", "Check build", None, ts1 + 1, 10)),
            ("INSERT INTO messages (session_id, role, content, tool_name, timestamp, token_count) VALUES (?, ?, ?, ?, ?, ?)", ("h-s1", "tool", "ok", "terminal", ts1 + 20, 50)),
            ("INSERT INTO messages (session_id, role, content, tool_name, timestamp, token_count) VALUES (?, ?, ?, ?, ?, ?)", ("h-s1", "tool", "ok", "read_file", ts1 + 30, 50)),
            ("INSERT INTO messages (session_id, role, content, tool_name, timestamp, token_count) VALUES (?, ?, ?, ?, ?, ?)", ("h-s2", "tool", "ok", "terminal", ts2 + 10, 20)),
        ],
    )

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    # Exact total: 8000 (sonnet) + 2000 (haiku) + 3000 (fallback s2) = 13_000 (NO double count!)
    assert res.total_tokens == 13_000
    assert res.models["claude-sonnet-4-5"].total_tokens == 8_000
    assert res.models["claude-haiku-4-5"].total_tokens == 2_000
    assert res.models["gpt-5"].total_tokens == 3_000
    assert res.tool_counts.get("terminal", 0) == 2
    assert res.tool_counts.get("read_file", 0) == 1
    assert len(res.sessions) == 2
    child_sessions = [s for s in res.sessions if s.parent_session_id == "h-s1"]
    assert len(child_sessions) == 1


def test_muse_adapter_sqlite_and_jsonl(fake_home: Path) -> None:
    adapter = _get_adapter("muse")
    muse_root = fake_home / ".local" / "share" / "muse"
    sess_dir = muse_root / "sessions" / "muse-s1"
    log_path = sess_dir / "session.jsonl"

    ts_us = 1781524800_000_000
    write_jsonl(
        log_path,
        [
            {
                "timestamp": "2026-06-15T12:00:00Z",
                "payload_type": "turn.usage",
                "payload": {
                    "model_id": "claude-sonnet-4-5",
                    "usage": {"input_tokens": 2000, "output_tokens": 600, "cache_read_tokens": 4000},
                },
            },
            {
                "timestamp": "2026-06-15T12:01:00Z",
                "payload_type": "tool.call",
                "payload": {"tool_name": "edit_file"},
            },
        ],
    )

    make_sqlite(
        muse_root / "session-index.db",
        [
            """CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, session_stream_id TEXT NOT NULL,
                session_dir TEXT NOT NULL, session_log_path TEXT NOT NULL UNIQUE,
                layout TEXT NOT NULL, workspace_root TEXT, provider_id TEXT,
                model_id TEXT, title TEXT NOT NULL, search_text TEXT NOT NULL,
                created_at_us INTEGER, updated_at_us INTEGER,
                prompt_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
                status_rank INTEGER NOT NULL, indexed_at_us INTEGER NOT NULL,
                msp_model_id TEXT, msp_turn_count INTEGER,
                msp_parent_session_id TEXT, msp_fork_source_session_id TEXT
            )"""
        ],
        [
            (
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "muse-s1", "stream-1", str(sess_dir), str(log_path), "v1",
                    "/Users/alice/demo-app", "anthropic", "claude-sonnet-4-5",
                    "Build feature", "build feature", ts_us, ts_us + 600_000_000,
                    3, "idle", 1, ts_us, "claude-sonnet-4-5", 3, None, None,
                ),
            ),
            (
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "muse-s2", "stream-2", str(muse_root / "sessions" / "muse-s2"),
                    str(muse_root / "sessions" / "muse-s2" / "session.jsonl"), "v1",
                    "/Users/alice/demo-app", "anthropic", "claude-opus-4-1",
                    "Forked child", "forked child", ts_us + 100_000_000, ts_us + 300_000_000,
                    2, "idle", 1, ts_us, "claude-opus-4-1", 2, "muse-s1", "muse-s1",
                ),
            ),
        ],
    )

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    assert len(res.sessions) >= 2


def test_pi_agent_adapter_jsonl(fake_home: Path) -> None:
    adapter = _get_adapter("pi")
    sess_file = fake_home / ".pi" / "agent" / "sessions" / "demo-proj" / "pi-s1.jsonl"
    write_jsonl(
        sess_file,
        [
            {
                "type": "session",
                "version": 1,
                "id": "pi-s1",
                "timestamp": "2026-06-15T14:00:00Z",
                "cwd": "/Users/alice/demo-proj",
            },
            {
                "type": "model_change",
                "id": "mc-1",
                "timestamp": "2026-06-15T14:00:01Z",
                "provider": "anthropic",
                "modelId": "claude-sonnet-4-5",
            },
            {
                "type": "message",
                "id": "m-1",
                "timestamp": "2026-06-15T14:00:02Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "Run the benchmark suite"}],
                },
            },
            {
                "type": "message",
                "id": "m-2",
                "timestamp": "2026-06-15T14:00:15Z",
                "message": {
                    "role": "assistant",
                    "provider": "anthropic",
                    "model": "claude-sonnet-4-5",
                    "content": [
                        {"type": "toolCall", "id": "tc-1", "name": "bash", "arguments": {}},
                    ],
                    "usage": {
                        "input": 1200,
                        "output": 400,
                        "cacheRead": 5000,
                        "cacheWrite": 300,
                        "totalTokens": 6900,
                        "cost": {"total": 0.04},
                    },
                },
            },
        ],
    )

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    assert res.total_tokens == 6_900
    assert "claude-sonnet-4-5" in res.models
    assert res.tool_counts.get("bash", 0) >= 1
    assert len(res.sessions) == 1


def test_cline_and_roo_code_adapters(fake_home: Path) -> None:
    cline = _get_adapter("cline")
    cline_task = fake_home / ".cline" / "tasks" / "1781524800000"
    cline_task.mkdir(parents=True)
    ui_msgs = [
        {
            "ts": 1781524800000,
            "type": "say",
            "say": "api_req_started",
            "text": json.dumps(
                {
                    "tokensIn": 1500,
                    "tokensOut": 500,
                    "cacheWrites": 200,
                    "cacheReads": 3000,
                    "cost": 0.03,
                }
            ),
        }
    ]
    (cline_task / "ui_messages.json").write_text(json.dumps(ui_msgs), encoding="utf-8")

    c_res = cline.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert c_res.detected is True
    assert c_res.total_tokens == 5_200

    roo = _get_adapter("roo-code")
    roo_task = (
        fake_home
        / "Library"
        / "Application Support"
        / "Code"
        / "User"
        / "globalStorage"
        / "rooveterinaryinc.roo-cline"
        / "tasks"
        / "1781611200000"
    )
    roo_task.mkdir(parents=True)
    (roo_task / "ui_messages.json").write_text(json.dumps(ui_msgs), encoding="utf-8")

    r_res = roo.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=[roo_task.parent],
    )
    assert r_res.detected is True
    assert r_res.total_tokens == 5_200


def test_continue_aider_and_goose_adapters(fake_home: Path, tmp_path: Path) -> None:
    # Continue
    cont = _get_adapter("continue")
    cont_dir = fake_home / ".continue" / "sessions"
    cont_dir.mkdir(parents=True)
    (cont_dir / "sess-1.json").write_text(
        json.dumps(
            {
                "sessionId": "cont-1",
                "title": "Demo Continue",
                "workspaceDirectory": "/Users/alice/demo",
                "dateCreated": "1781524800000",
                "history": [
                    {"message": {"role": "user", "content": "Explain caching"}},
                    {"message": {"role": "assistant", "content": "Caching saves tokens."}},
                ],
            }
        ),
        encoding="utf-8",
    )
    cont_res = cont.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert cont_res.detected is True
    assert len(cont_res.sessions) >= 1

    # Aider
    aider = _get_adapter("aider")
    (fake_home / ".aider.chat.history.md").write_text(
        "# aider chat started at 2026-06-15 10:00:00\n\n"
        "#### add helper function\n\n"
        "Added helper function.\n"
        "> Tokens: 1.5k sent, 400 received. Cost: $0.01 message, $0.01 session.\n",
        encoding="utf-8",
    )
    aider_res = aider.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert aider_res.detected is True
    assert len(aider_res.sessions) >= 1

    # Goose
    goose = _get_adapter("goose")
    goose_extra = tmp_path / "goose-session.jsonl"
    write_jsonl(
        goose_extra,
        [
            {
                "timestamp": "2026-06-15T17:00:00Z",
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "usage": {"input_tokens": 900, "output_tokens": 300},
            }
        ],
    )
    goose_res = goose.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=[goose_extra],
    )
    assert goose_res.detected is True


def test_generic_adapter_csv_and_jsonl(fake_home: Path, tmp_path: Path) -> None:
    adapter = _get_adapter("generic")
    csv_path = tmp_path / "custom_usage.csv"
    csv_path.write_text(
        "date,agent,model,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,cost_usd\n"
        "2026-06-15,my-bot,custom-llm-1,2000,800,1000,200,0.05\n"
        "2026-06-16,my-bot,custom-llm-1,1000,500,500,0,0.02\n",
        encoding="utf-8",
    )
    jsonl_path = tmp_path / "custom_usage.jsonl"
    write_jsonl(
        jsonl_path,
        [
            {
                "date": "2026-06-17",
                "agent": "my-bot",
                "model": "custom-llm-2",
                "input_tokens": 3000,
                "output_tokens": 1000,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "cost_usd": 0.08,
            }
        ],
    )

    res = adapter.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=[csv_path, jsonl_path],
    )
    assert res.detected is True
    # 4000 + 2000 + 4000 = 10_000
    assert res.total_tokens == 10_000
    assert "custom-llm-1" in res.models
    assert "custom-llm-2" in res.models


@pytest.mark.parametrize("name", ["zed", "windsurf", "copilot", "kiro", "crush", "factory"])
def test_ide_extra_adapters_defensive_extra_paths(
    name: str, fake_home: Path, tmp_path: Path
) -> None:
    adapter = _get_adapter(name)
    sample_log = tmp_path / f"{name}-session.jsonl"
    write_jsonl(
        sample_log,
        [
            {
                "timestamp": "2026-06-15T19:00:00Z",
                "session_id": f"{name}-s1",
                "model": "demo-model",
                "usage": {"input_tokens": 500, "output_tokens": 200},
            }
        ],
        raw_lines=["{corrupt json"],
    )
    res = adapter.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=[sample_log],
    )
    assert res.agent == name
    assert res.detected is True

