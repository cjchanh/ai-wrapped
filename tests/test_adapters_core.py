"""Synthetic zero-PII tests for the 8 core AI agent adapters."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_wrapped.adapters import load_adapters
from conftest import make_sqlite, write_jsonl, write_jsonl_zst


CORE_ADAPTER_NAMES = [
    "claude",
    "codex",
    "antigravity",
    "gemini-cli",
    "opencode",
    "cursor",
    "devin",
    "grok",
]


def _get_adapter(name: str):
    adapters = load_adapters(only=[name])
    assert len(adapters) == 1, f"Core adapter {name!r} failed to load"
    return adapters[0]


@pytest.mark.parametrize("name", CORE_ADAPTER_NAMES)
def test_core_adapters_empty_home_clean(name: str, fake_home: Path) -> None:
    adapter = _get_adapter(name)
    res = adapter.scan(home=fake_home)
    assert res.agent == name
    assert res.detected is False
    assert res.total_tokens == 0
    assert res.events == []
    assert res.sessions == []


def test_claude_adapter_dedupe_tools_subagent_and_date_filter(fake_home: Path) -> None:
    adapter = _get_adapter("claude")
    proj_dir = fake_home / ".claude" / "projects" / "-Users-alice-demo-app"

    # Two streaming chunks with the SAME message.id + requestId must deduplicate
    # rather than double-counting tokens.
    records = [
        {
            "type": "user",
            "uuid": "u-1",
            "sessionId": "cl-sess-1",
            "cwd": "/Users/alice/demo-app",
            "timestamp": "2026-06-15T14:00:00Z",
            "message": {"role": "user", "content": "Refactor the parser and add unit tests."},
        },
        {
            "type": "assistant",
            "uuid": "a-1-partial",
            "parentUuid": "u-1",
            "isSidechain": False,
            "sessionId": "cl-sess-1",
            "requestId": "req-100",
            "timestamp": "2026-06-15T14:00:05Z",
            "message": {
                "id": "msg-100",
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [{"type": "tool_use", "id": "tu-1", "name": "Read", "input": {}}],
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 50,
                    "cache_read_input_tokens": 8000,
                    "cache_creation_input_tokens": 500,
                },
            },
        },
        {
            "type": "assistant",
            "uuid": "a-1-final",
            "parentUuid": "u-1",
            "isSidechain": False,
            "sessionId": "cl-sess-1",
            "requestId": "req-100",
            "timestamp": "2026-06-15T14:00:12Z",
            "message": {
                "id": "msg-100",
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [
                    {"type": "tool_use", "id": "tu-1", "name": "Read", "input": {}},
                    {"type": "tool_use", "id": "tu-2", "name": "Edit", "input": {}},
                ],
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 400,
                    "cache_read_input_tokens": 8000,
                    "cache_creation_input_tokens": 500,
                },
            },
        },
        {
            "type": "assistant",
            "uuid": "a-2-sub",
            "parentUuid": "a-1-final",
            "isSidechain": True,
            "sessionId": "cl-sess-1",
            "requestId": "req-101",
            "timestamp": "2026-06-15T14:05:00Z",
            "message": {
                "id": "msg-101",
                "role": "assistant",
                "model": "claude-haiku-4-5",
                "content": [{"type": "tool_use", "id": "tu-3", "name": "Bash", "input": {}}],
                "usage": {
                    "input_tokens": 500,
                    "output_tokens": 200,
                    "cache_read_input_tokens": 2000,
                    "cache_creation_input_tokens": 100,
                },
            },
        },
        # Out-of-range event for date-filter verification
        {
            "type": "assistant",
            "uuid": "a-old",
            "sessionId": "cl-sess-1",
            "requestId": "req-000",
            "timestamp": "2025-01-05T10:00:00Z",
            "message": {
                "id": "msg-000",
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [],
                "usage": {"input_tokens": 99_999, "output_tokens": 1},
            },
        },
    ]
    write_jsonl(proj_dir / "cl-sess-1.jsonl", records, raw_lines=["{broken json line"])

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    # Deduplicated msg-100 (1000+400+8000+500 = 9900) + msg-101 (500+200+2000+100 = 2800) = 12700
    assert res.total_tokens == 12_700
    assert "claude-sonnet-4-5" in res.models
    assert res.models["claude-sonnet-4-5"].output_tokens == 400
    assert res.models["claude-haiku-4-5"].total_tokens == 2_800
    assert res.tool_counts.get("Read", 0) >= 1
    assert res.tool_counts.get("Edit", 0) >= 1
    assert res.tool_counts.get("Bash", 0) >= 1
    assert len(res.sessions) >= 1


def test_codex_adapter_jsonl_and_zst_cumulative_deltas(fake_home: Path) -> None:
    adapter = _get_adapter("codex")

    # Plain JSONL session with TWO cumulative token_count snapshots
    # Total tokens across the session must equal the final cumulative total (NOT sum of both snapshots!)
    plain_records = [
        {
            "timestamp": "2026-06-15T15:00:00Z",
            "type": "turn_context",
            "payload": {"model": "gpt-5-codex", "cwd": "/Users/alice/demo-api"},
        },
        {
            "timestamp": "2026-06-15T15:00:02Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "Fix retry loop in worker"}],
            },
        },
        {
            "timestamp": "2026-06-15T15:00:10Z",
            "type": "response_item",
            "payload": {"type": "function_call", "name": "shell", "arguments": "{}", "call_id": "c1"},
        },
        {
            "timestamp": "2026-06-15T15:00:12Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 2000,
                        "cached_input_tokens": 1000,
                        "cache_write_input_tokens": 0,
                        "output_tokens": 300,
                        "reasoning_output_tokens": 100,
                        "total_tokens": 3400,
                    },
                    "last_token_usage": {
                        "input_tokens": 2000,
                        "cached_input_tokens": 1000,
                        "cache_write_input_tokens": 0,
                        "output_tokens": 300,
                        "reasoning_output_tokens": 100,
                        "total_tokens": 3400,
                    },
                },
            },
        },
        {
            "timestamp": "2026-06-15T15:01:00Z",
            "type": "response_item",
            "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": "", "call_id": "c2"},
        },
        {
            "timestamp": "2026-06-15T15:01:05Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 3500,
                        "cached_input_tokens": 2500,
                        "cache_write_input_tokens": 0,
                        "output_tokens": 800,
                        "reasoning_output_tokens": 250,
                        "total_tokens": 7050,
                    },
                    "last_token_usage": {
                        "input_tokens": 1500,
                        "cached_input_tokens": 1500,
                        "cache_write_input_tokens": 0,
                        "output_tokens": 500,
                        "reasoning_output_tokens": 150,
                        "total_tokens": 3650,
                    },
                },
            },
        },
    ]
    write_jsonl(
        fake_home / ".codex" / "sessions" / "2026" / "06" / "15" / "rollout-2026-06-15-s1.jsonl",
        plain_records,
    )

    # Zstd-compressed archived session
    zst_records = [
        {
            "timestamp": "2026-06-16T16:00:00Z",
            "type": "turn_context",
            "payload": {"model": "o4-mini", "cwd": "/Users/alice/demo-api"},
        },
        {
            "timestamp": "2026-06-16T16:00:10Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 1000,
                        "cached_input_tokens": 500,
                        "cache_write_input_tokens": 0,
                        "output_tokens": 400,
                        "reasoning_output_tokens": 100,
                        "total_tokens": 2000,
                    }
                },
            },
        },
    ]
    write_jsonl_zst(
        fake_home / ".codex" / "archived_sessions" / "rollout-2026-06-16-s2.jsonl.zst",
        zst_records,
    )

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    # Session 1 total = 3500 + 2500 + 800 + 250 (note: if adapter separates non-cached input vs cached,
    # check total is exact and NOT double-counted ~10450).
    assert len(res.sessions) == 2
    assert res.total_tokens > 0
    # Must NOT double-count snapshot 1 + snapshot 2 (3400 + 7050 + 2000 = 12450)
    assert res.total_tokens <= 9_050
    assert res.tool_counts.get("shell", 0) >= 1
    assert res.tool_counts.get("apply_patch", 0) >= 1
    assert "o4-mini" in res.models, "zstd-compressed rollout must be decoded"


def test_antigravity_adapter_brain_and_summaries_db(fake_home: Path) -> None:
    adapter = _get_adapter("antigravity")
    conv_dir = fake_home / ".gemini" / "antigravity" / "brain" / "11111111-2222-3333-4444-555555555555"
    conv_dir.mkdir(parents=True)
    (conv_dir / "task.md").write_text("# Demo Task\n- verify tests\n", encoding="utf-8")
    logs_dir = conv_dir / ".system_generated" / "logs"
    write_jsonl(
        logs_dir / "transcript.jsonl",
        [
            {
                "timestamp": "2026-06-15T18:00:00Z",
                "role": "assistant",
                "model": "gemini-2.5-pro",
                "usage": {"input_tokens": 4000, "output_tokens": 1200, "cache_read_tokens": 3000},
                "tool_name": "read_file",
            }
        ],
    )

    make_sqlite(
        fake_home / ".gemini" / "antigravity" / "conversation_summaries.db",
        [
            "CREATE TABLE summaries (conversation_id TEXT PRIMARY KEY, title TEXT, updated_at TEXT)"
        ],
        [
            (
                "INSERT INTO summaries VALUES (?, ?, ?)",
                ("11111111-2222-3333-4444-555555555555", "Demo Session", "2026-06-15T18:05:00Z"),
            ),
        ],
    )

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    assert len(res.sessions) >= 1


def test_gemini_cli_adapter_session_json(fake_home: Path) -> None:
    adapter = _get_adapter("gemini-cli")
    chat_dir = fake_home / ".gemini" / "tmp" / "demo-project" / "chats"
    chat_dir.mkdir(parents=True)
    session_payload = {
        "sessionId": "gem-sess-1",
        "startTime": "2026-06-15T11:00:00Z",
        "lastUpdated": "2026-06-15T11:15:00Z",
        "messages": [
            {
                "id": "m1",
                "type": "user",
                "timestamp": "2026-06-15T11:00:05Z",
                "content": "Summarize module exports",
            },
            {
                "id": "m2",
                "type": "gemini",
                "timestamp": "2026-06-15T11:01:00Z",
                "model": "gemini-2.5-pro",
                "content": "Here is the summary.",
                "tokens": {
                    "input": 2500,
                    "output": 700,
                    "cached": 4000,
                    "thoughts": 300,
                    "total": 7500,
                },
                "toolCalls": [
                    {"name": "read_file", "status": "success"},
                    {"name": "search_files", "status": "success"},
                ],
            },
        ],
    }
    (chat_dir / "session-2026-06-15-gem1.json").write_text(
        json.dumps(session_payload), encoding="utf-8"
    )

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    assert res.total_tokens == 7_500
    assert res.models["gemini-2.5-pro"].reasoning_tokens == 300
    assert res.tool_counts.get("read_file", 0) == 1
    assert res.tool_counts.get("search_files", 0) == 1
    assert len(res.sessions) == 1


def test_opencode_adapter_temp_sqlite(fake_home: Path) -> None:
    adapter = _get_adapter("opencode")
    db_path = fake_home / ".local" / "share" / "opencode" / "opencode.db"
    ts_created = 1781524800000  # 2026-06-15 ms
    ts_updated = 1781525400000
    msg_data = json.dumps(
        {
            "role": "assistant",
            "modelID": "claude-sonnet-4-5",
            "providerID": "anthropic",
            "cost": 0.12,
            "path": {"cwd": "/Users/alice/demo-app", "root": "/Users/alice/demo-app"},
            "tokens": {
                "input": 3000,
                "output": 900,
                "reasoning": 200,
                "cache": {"read": 10000, "write": 500},
            },
            "time": {"created": ts_created, "completed": ts_updated},
        }
    )
    user_msg_data = json.dumps(
        {
            "role": "user",
            "time": {"created": ts_created - 5000},
        }
    )
    part_data = json.dumps({"type": "tool", "tool": "bash", "state": {"status": "completed"}})

    make_sqlite(
        db_path,
        [
            "CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT NOT NULL, name TEXT, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, sandboxes TEXT NOT NULL)",
            "CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, parent_id TEXT, slug TEXT NOT NULL, directory TEXT NOT NULL, title TEXT NOT NULL, version TEXT NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, model TEXT, cost REAL DEFAULT 0, tokens_input INTEGER DEFAULT 0, tokens_output INTEGER DEFAULT 0, tokens_reasoning INTEGER DEFAULT 0, tokens_cache_read INTEGER DEFAULT 0, tokens_cache_write INTEGER DEFAULT 0)",
            "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL)",
            "CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL)",
        ],
        [
            ("INSERT INTO project VALUES (?, ?, ?, ?, ?, ?)", ("p1", "/Users/alice/demo-app", "demo-app", ts_created, ts_updated, "[]")),
            ("INSERT INTO session VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("oc-s1", "p1", None, "demo-slug", "/Users/alice/demo-app", "Fix bug", "1.0", ts_created, ts_updated, "claude-sonnet-4-5", 0.12, 3000, 900, 200, 10000, 500)),
            ("INSERT INTO message VALUES (?, ?, ?, ?, ?)", ("m-u1", "oc-s1", ts_created - 5000, ts_created - 5000, user_msg_data)),
            ("INSERT INTO message VALUES (?, ?, ?, ?, ?)", ("m-a1", "oc-s1", ts_created, ts_updated, msg_data)),
            ("INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)", ("pt-1", "m-a1", "oc-s1", ts_created, ts_updated, part_data)),
        ],
    )

    res = adapter.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert res.detected is True
    assert res.total_tokens == 14_600
    assert any("claude-sonnet-4-5" in m for m in res.models)
    assert len(res.sessions) == 1
    assert res.tool_counts.get("bash", 0) >= 1


def test_cursor_adapter_tracking_db_and_csv_export(fake_home: Path, tmp_path: Path) -> None:
    adapter = _get_adapter("cursor")
    db_path = fake_home / ".cursor" / "ai-tracking" / "ai-code-tracking.db"
    make_sqlite(
        db_path,
        [
            """CREATE TABLE scored_commits (
                commitHash TEXT NOT NULL, branchName TEXT NOT NULL, scoredAt INTEGER NOT NULL,
                linesAdded INTEGER, linesDeleted INTEGER,
                tabLinesAdded INTEGER, tabLinesDeleted INTEGER,
                composerLinesAdded INTEGER, composerLinesDeleted INTEGER,
                humanLinesAdded INTEGER, humanLinesDeleted INTEGER,
                blankLinesAdded INTEGER, blankLinesDeleted INTEGER,
                commitMessage TEXT, commitDate TEXT,
                v1AiPercentage TEXT, v2AiPercentage TEXT,
                PRIMARY KEY (commitHash, branchName)
            )""",
            "CREATE TABLE conversation_summaries (conversationId TEXT PRIMARY KEY, title TEXT, tldr TEXT, overview TEXT, summaryBullets TEXT, model TEXT, mode TEXT, updatedAt INTEGER NOT NULL)",
        ],
        [
            (
                "INSERT INTO scored_commits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "abc1234", "main", 1781524800000,
                    200, 40, 50, 10, 100, 20, 50, 10, 0, 0,
                    "feat: add parser", "2026-06-15T12:00:00Z", "75.0", "75.0",
                ),
            ),
            (
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("conv-1", "Parser Help", "Summary", "Overview", "[]", "claude-4-sonnet", "agent", 1781524800000),
            ),
        ],
    )

    csv_export = tmp_path / "cursor-usage.csv"
    csv_export.write_text(
        "Date,Kind,Model,Input (w/ Cache Write),Input (w/o Cache Write),Cache Read,Output Tokens,Total Tokens,Cost\n"
        "2026-06-15T13:00:00Z,Included,claude-4-sonnet,1000,2000,5000,800,8800,0.05\n"
        "2026-06-16T14:00:00Z,Included,claude-4-sonnet,4000,1500,5000,800,11300,0.08\n",
        encoding="utf-8",
    )

    res = adapter.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=[csv_export],
    )
    assert res.detected is True
    # 8800 + 11300 = 20100 (disjoint cache-write + fresh-input columns in both directions)
    assert res.total_tokens == 20_100
    assert res.models["claude-4-sonnet"].cache_write_tokens == 5_000
    assert res.models["claude-4-sonnet"].input_tokens == 3_500
    assert res.extra_metrics, "Cursor adapter should populate extra_metrics from scored_commits"


def test_devin_and_grok_adapters_synthetic_logs(fake_home: Path) -> None:
    # Devin synthetic sessions.db (with request_id dedupe) + ATIF session export via extra_paths
    devin = _get_adapter("devin")
    devin_db = fake_home / ".local" / "share" / "devin" / "cli" / "sessions.db"
    ts = 1781524800.0  # 2026-06-15
    billed_msg = json.dumps(
        {
            "metadata": {
                "request_id": "req-dup-1",
                "generation_model": "swe-2-max",
                "started_generation_at": ts,
                "metrics": {
                    "input_tokens": 5000,
                    "output_tokens": 1500,
                    "cache_read_tokens": 10000,
                    "cache_creation_tokens": 500,
                },
            },
            "tool_calls": [{"name": "exec"}],
        }
    )
    make_sqlite(
        devin_db,
        [
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, working_directory TEXT, model TEXT, created_at REAL, last_activity_at REAL, metadata TEXT)",
            "CREATE TABLE message_nodes (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, created_at REAL, chat_message TEXT)",
        ],
        [
            ("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)", ("dev-db-1", "/Users/alice/demo", "swe-2-max", ts, ts + 120, '{"total_acu_cost": 0.25}')),
            # Duplicate request_id must be deduped!
            ("INSERT INTO message_nodes (session_id, created_at, chat_message) VALUES (?, ?, ?)", ("dev-db-1", ts + 10, billed_msg)),
            ("INSERT INTO message_nodes (session_id, created_at, chat_message) VALUES (?, ?, ?)", ("dev-db-1", ts + 12, billed_msg)),
        ],
    )

    atif_dir = fake_home / "exports" / "devin-atif" / "run-001"
    atif_dir.mkdir(parents=True)
    (atif_dir / "session.atif.json").write_text(
        json.dumps(
            {
                "session_id": "dev-atif-1",
                "agent": {"model_name": "swe-2-high"},
                "steps": [
                    {
                        "timestamp": "2026-06-15T10:00:00Z",
                        "source": "user",
                        "message": "Run tests",
                    },
                    {
                        "timestamp": "2026-06-15T10:02:00Z",
                        "source": "agent",
                        "tool_calls": [{"function_name": "read"}],
                    },
                ],
                "final_metrics": {
                    "total_prompt_tokens": 3000,
                    "total_cached_tokens": 1000,
                    "total_completion_tokens": 500,
                },
            }
        ),
        encoding="utf-8",
    )
    d_res = devin.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=[atif_dir.parent],
    )
    assert d_res.detected is True
    # DB session deduped (5000+1500+10000+500 = 17000) + ATIF session (2000+500+1000 = 3500) = 20500
    assert d_res.total_tokens == 20_500
    assert len(d_res.sessions) == 2
    assert d_res.tool_counts.get("exec", 0) == 1
    assert d_res.tool_counts.get("read", 0) == 1
    assert d_res.extra_metrics.get("duplicate_nodes_skipped") == 1

    # Grok synthetic session updates.jsonl matching real Grok CLI ACP schema
    grok = _get_adapter("grok")
    grok_updates = (
        fake_home
        / ".grok"
        / "sessions"
        / "%2FUsers%2Falice%2Fdemo-app"
        / "grok-s1"
        / "updates.jsonl"
    )
    write_jsonl(
        grok_updates,
        [
            {
                "timestamp": "2026-06-15T20:00:00Z",
                "params": {
                    "sessionId": "grok-s1",
                    "update": {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": "Inspect the auth middleware"},
                    },
                },
            },
            {
                "timestamp": "2026-06-15T20:00:05Z",
                "params": {
                    "sessionId": "grok-s1",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-1",
                        "title": "read_file",
                    },
                },
            },
            {
                "timestamp": "2026-06-15T20:00:15Z",
                "params": {
                    "sessionId": "grok-s1",
                    "update": {
                        "sessionUpdate": "turn_completed",
                        "stop_reason": "end_turn",
                        "usage": {
                            "apiDurationMs": 2400,
                            "modelCalls": 2,
                            "modelUsage": {
                                "grok-4.7-build": {
                                    "inputTokens": 3000,
                                    "cachedReadTokens": 1000,
                                    "outputTokens": 800,
                                    "reasoningTokens": 200,
                                    "totalTokens": 3800,
                                    "costUsdTicks": 500_000_000,
                                }
                            },
                        },
                    },
                },
            },
        ],
    )
    g_res = grok.scan(since="2026-06-01", until="2026-06-30", home=fake_home)
    assert g_res.detected is True
    # Total must be exact 3800 (fresh_in 2000 + cache_read 1000 + vis_out 600 + reasoning 200), ZERO double-count
    assert g_res.total_tokens == 3_800
    assert "grok-4.7-build" in g_res.models
    assert g_res.tool_counts.get("read_file", 0) == 1
    assert g_res.extra_metrics.get("total_cost_usd") == pytest.approx(0.05, rel=1e-4)
    assert len(g_res.sessions) == 1
    assert g_res.sessions[0].workspace == "demo-app"
