"""Comprehensive 24-adapter coverage suite (detect, scan, corrupt resilience, read-only).

Covers all 14 supported and 10 experimental adapters with real on-disk schemas
in isolated temporary home directories (zero PII, zero real user paths).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from ai_wrapped.adapters import load_adapters
from ai_wrapped.schema import AdapterResult, TokenBucket
from conftest import make_sqlite, write_jsonl

ALL_24_ADAPTERS: tuple[str, ...] = (
    # 14 supported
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
    # 10 experimental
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
)

OPT_IN_ADAPTERS = frozenset({"generic", "upstream"})
EXPERIMENTAL_10 = (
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
)


def _get_adapter(name: str):
    adapters = load_adapters(only=[name])
    assert len(adapters) == 1, f"Adapter {name!r} failed to load"
    return adapters[0]


def _assert_non_negative_bucket(bucket: TokenBucket) -> None:
    assert bucket.input_tokens >= 0
    assert bucket.output_tokens >= 0
    assert bucket.cache_read_tokens >= 0
    assert bucket.cache_write_tokens >= 0
    assert bucket.reasoning_tokens >= 0
    assert bucket.fresh_io_tokens >= 0
    assert bucket.total_tokens >= 0


def _assert_result_invariants(res: AdapterResult) -> None:
    for ev in res.events:
        assert ev.input_tokens >= 0
        assert ev.output_tokens >= 0
        assert ev.cache_read_tokens >= 0
        assert ev.cache_write_tokens >= 0
        assert ev.reasoning_tokens >= 0
    for bucket in res.daily_tokens.values():
        _assert_non_negative_bucket(bucket)
    for bucket in res.models.values():
        _assert_non_negative_bucket(bucket)
    for sess in res.sessions:
        _assert_non_negative_bucket(sess.tokens)
    for count in res.hourly_tokens.values():
        assert count >= 0


def _snapshot_files(paths: list[Path]) -> dict[Path, tuple[str, int]]:
    snap: dict[Path, tuple[str, int]] = {}
    for p in paths:
        if p.is_file():
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            mtime_ns = p.stat().st_mtime_ns
            snap[p] = (digest, mtime_ns)
    return snap


def _populate_adapter_fixture(
    name: str,
    home: Path,
) -> tuple[list[Path], list[Path] | None, bool, bool]:
    """Create a realistic on-disk fixture for `name` under `home`.

    Returns ``(watched_files, extra_paths, expect_tokens, expect_sessions)``.
    """
    ts = 1781524800.0  # 2026-06-15T12:00:00Z
    ts_ms = int(ts * 1000)
    ts_us = int(ts * 1_000_000)

    if name == "claude":
        f = home / ".claude" / "projects" / "-synth-app" / "cl-1.jsonl"
        write_jsonl(
            f,
            [
                {
                    "type": "user",
                    "uuid": "u-1",
                    "sessionId": "cl-1",
                    "cwd": "/synth/app",
                    "timestamp": "2026-06-15T12:00:00Z",
                    "message": {"role": "user", "content": "Add unit tests for parser"},
                },
                {
                    "type": "assistant",
                    "uuid": "a-1",
                    "parentUuid": "u-1",
                    "sessionId": "cl-1",
                    "requestId": "req-1",
                    "timestamp": "2026-06-15T12:00:08Z",
                    "message": {
                        "id": "msg-1",
                        "role": "assistant",
                        "model": "claude-sonnet-4-5",
                        "content": [{"type": "tool_use", "id": "tu-1", "name": "Read", "input": {}}],
                        "usage": {
                            "input_tokens": 1200,
                            "output_tokens": 400,
                            "cache_read_input_tokens": 3000,
                            "cache_creation_input_tokens": 200,
                        },
                    },
                },
            ],
        )
        return ([f], None, True, True)

    if name == "codex":
        f = home / ".codex" / "sessions" / "2026" / "06" / "15" / "rollout-2026-06-15-c1.jsonl"
        write_jsonl(
            f,
            [
                {
                    "timestamp": "2026-06-15T12:00:00Z",
                    "type": "turn_context",
                    "payload": {"model": "gpt-5-codex", "cwd": "/synth/api"},
                },
                {
                    "timestamp": "2026-06-15T12:00:10Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "total_token_usage": {
                                "input_tokens": 2000,
                                "cached_input_tokens": 800,
                                "cache_write_input_tokens": 0,
                                "output_tokens": 500,
                                "reasoning_output_tokens": 150,
                                "total_tokens": 3450,
                            }
                        },
                    },
                },
            ],
        )
        return ([f], None, True, True)

    if name == "antigravity":
        conv_dir = home / ".gemini" / "antigravity" / "brain" / "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        conv_dir.mkdir(parents=True)
        task_md = conv_dir / "task.md"
        task_md.write_text("# Demo Task\n- verify adapters\n", encoding="utf-8")
        transcript = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
        write_jsonl(
            transcript,
            [
                {
                    "timestamp": "2026-06-15T14:00:00Z",
                    "role": "assistant",
                    "model": "gemini-2.5-pro",
                    "usage": {"input_tokens": 3000, "output_tokens": 900, "cache_read_tokens": 2000},
                    "tool_name": "read_file",
                }
            ],
        )
        db = make_sqlite(
            home / ".gemini" / "antigravity" / "conversation_summaries.db",
            ["CREATE TABLE summaries (conversation_id TEXT PRIMARY KEY, title TEXT, updated_at TEXT)"],
            [("INSERT INTO summaries VALUES (?, ?, ?)", ("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "Demo", "2026-06-15T14:05:00Z"))],
        )
        return ([task_md, transcript, db], None, False, True)

    if name == "gemini-cli":
        f = home / ".gemini" / "tmp" / "demo-proj" / "chats" / "session-2026-06-15-g1.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            json.dumps(
                {
                    "sessionId": "gem-1",
                    "startTime": "2026-06-15T11:00:00Z",
                    "lastUpdated": "2026-06-15T11:10:00Z",
                    "messages": [
                        {"id": "m1", "type": "user", "timestamp": "2026-06-15T11:00:05Z", "content": "Check tests"},
                        {
                            "id": "m2",
                            "type": "gemini",
                            "timestamp": "2026-06-15T11:01:00Z",
                            "model": "gemini-2.5-pro",
                            "content": "Done.",
                            "tokens": {"input": 2200, "output": 600, "cached": 1200, "thoughts": 200, "total": 3000},
                            "toolCalls": [{"name": "read_file", "status": "success"}],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        return ([f], None, True, True)

    if name == "opencode":
        db = home / ".local" / "share" / "opencode" / "opencode.db"
        msg_data = json.dumps(
            {
                "role": "assistant",
                "modelID": "claude-sonnet-4-5",
                "providerID": "anthropic",
                "cost": 0.08,
                "path": {"cwd": "/synth/app", "root": "/synth/app"},
                "tokens": {"input": 2500, "output": 700, "reasoning": 100, "cache": {"read": 5000, "write": 300}},
                "time": {"created": ts_ms, "completed": ts_ms + 30_000},
            }
        )
        make_sqlite(
            db,
            [
                "CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT NOT NULL, name TEXT, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, sandboxes TEXT NOT NULL)",
                "CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, parent_id TEXT, slug TEXT NOT NULL, directory TEXT NOT NULL, title TEXT NOT NULL, version TEXT NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, model TEXT, cost REAL DEFAULT 0, tokens_input INTEGER DEFAULT 0, tokens_output INTEGER DEFAULT 0, tokens_reasoning INTEGER DEFAULT 0, tokens_cache_read INTEGER DEFAULT 0, tokens_cache_write INTEGER DEFAULT 0)",
                "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL)",
                "CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL)",
            ],
            [
                ("INSERT INTO project VALUES (?, ?, ?, ?, ?, ?)", ("p1", "/synth/app", "app", ts_ms, ts_ms + 30_000, "[]")),
                ("INSERT INTO session VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("oc-1", "p1", None, "demo", "/synth/app", "Fix", "1.0", ts_ms, ts_ms + 30_000, "claude-sonnet-4-5", 0.08, 2500, 700, 100, 5000, 300)),
                ("INSERT INTO message VALUES (?, ?, ?, ?, ?)", ("m-1", "oc-1", ts_ms, ts_ms + 30_000, msg_data)),
                ("INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)", ("pt-1", "m-1", "oc-1", ts_ms, ts_ms + 30_000, json.dumps({"type": "tool", "tool": "bash", "state": {"status": "completed"}}))),
            ],
        )
        return ([db], None, True, True)

    if name == "cursor":
        db = home / ".cursor" / "ai-tracking" / "ai-code-tracking.db"
        make_sqlite(
            db,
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
                ("INSERT INTO scored_commits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("abc1234", "main", ts_ms, 120, 20, 40, 5, 60, 10, 20, 5, 0, 0, "feat: add tests", "2026-06-15T12:00:00Z", "80.0", "80.0")),
                ("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("conv-1", "Test", "Summary", "Overview", "[]", "claude-4-sonnet", "agent", ts_ms)),
            ],
        )
        csv_file = home / ".cursor" / "usage-events.csv"
        csv_file.write_text(
            "Date,Kind,Model,Input (w/ Cache Write),Input (w/o Cache Write),Cache Read,Output Tokens,Total Tokens,Cost\n"
            "2026-06-15T12:00:00Z,Included,claude-4-sonnet,1000,2000,4000,700,7700,0.04\n",
            encoding="utf-8",
        )
        return ([db, csv_file], [csv_file], True, False)

    if name == "devin":
        db = home / ".local" / "share" / "devin" / "cli" / "sessions.db"
        billed = json.dumps(
            {
                "metadata": {
                    "request_id": "dev-req-1",
                    "generation_model": "swe-2-max",
                    "started_generation_at": ts,
                    "metrics": {
                        "input_tokens": 3000,
                        "output_tokens": 800,
                        "cache_read_tokens": 6000,
                        "cache_creation_tokens": 400,
                    },
                },
                "tool_calls": [{"name": "exec"}],
            }
        )
        make_sqlite(
            db,
            [
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, working_directory TEXT, model TEXT, created_at REAL, last_activity_at REAL, metadata TEXT)",
                "CREATE TABLE message_nodes (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, created_at REAL, chat_message TEXT)",
            ],
            [
                ("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)", ("dev-1", "/synth/app", "swe-2-max", ts, ts + 90, '{"total_acu_cost": 0.15}')),
                ("INSERT INTO message_nodes (session_id, created_at, chat_message) VALUES (?, ?, ?)", ("dev-1", ts + 10, billed)),
            ],
        )
        return ([db], None, True, True)

    if name == "grok":
        f = home / ".grok" / "sessions" / "%2Fsynth%2Fapp" / "grok-1" / "updates.jsonl"
        write_jsonl(
            f,
            [
                {
                    "timestamp": "2026-06-15T12:00:00Z",
                    "params": {
                        "sessionId": "grok-1",
                        "update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "Inspect parser"}},
                    },
                },
                {
                    "timestamp": "2026-06-15T12:00:15Z",
                    "params": {
                        "sessionId": "grok-1",
                        "update": {
                            "sessionUpdate": "turn_completed",
                            "stop_reason": "end_turn",
                            "usage": {
                                "modelUsage": {
                                    "grok-4.7-build": {
                                        "inputTokens": 2400,
                                        "cachedReadTokens": 1000,
                                        "outputTokens": 600,
                                        "reasoningTokens": 200,
                                        "totalTokens": 3000,
                                        "costUsdTicks": 250_000_000,
                                    }
                                }
                            },
                        },
                    },
                },
            ],
        )
        return ([f], None, True, True)

    if name == "muse":
        muse_root = home / ".local" / "share" / "muse"
        sess_dir = muse_root / "sessions" / "muse-1"
        log_path = sess_dir / "session.jsonl"
        write_jsonl(
            log_path,
            [
                {
                    "timestamp": "2026-06-15T12:00:00Z",
                    "payload_type": "turn.usage",
                    "payload": {
                        "model_id": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 1800, "output_tokens": 500, "cache_read_tokens": 3200},
                    },
                }
            ],
        )
        db = make_sqlite(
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
                    ("muse-1", "st-1", str(sess_dir), str(log_path), "v1", "/synth/app", "anthropic", "claude-sonnet-4-5", "Demo", "demo", ts_us, ts_us + 60_000_000, 2, "idle", 1, ts_us, "claude-sonnet-4-5", 2, None, None),
                )
            ],
        )
        return ([log_path, db], None, True, True)

    if name == "hermes":
        db = home / ".hermes" / "state.db"
        make_sqlite(
            db,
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
                "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL NOT NULL, token_count INTEGER)",
            ],
            [
                ("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("h-1", "cli", "claude-sonnet-4-5", None, ts, ts + 300, 4, 1, 1500, 500, 2000, 200, 100, "anthropic", 0.05, 0.05, "/synth/app", "Demo")),
                ("INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", ("h-1", "claude-sonnet-4-5", "anthropic", "", "api", "main", 2, 1500, 500, 2000, 200, 100, 0.05, 0.05, ts, ts + 300)),
                ("INSERT INTO messages (session_id, role, content, tool_name, timestamp, token_count) VALUES (?, ?, ?, ?, ?, ?)", ("h-1", "tool", "ok", "terminal", ts + 10, 40)),
            ],
        )
        return ([db], None, True, True)

    if name == "pi":
        f = home / ".pi" / "agent" / "sessions" / "demo-proj" / "pi-1.jsonl"
        write_jsonl(
            f,
            [
                {"type": "session", "version": 1, "id": "pi-1", "timestamp": "2026-06-15T12:00:00Z", "cwd": "/synth/app"},
                {
                    "type": "message",
                    "id": "m-1",
                    "timestamp": "2026-06-15T12:00:10Z",
                    "message": {
                        "role": "assistant",
                        "model": "claude-sonnet-4-5",
                        "content": [{"type": "toolCall", "id": "tc-1", "name": "bash", "arguments": {}}],
                        "usage": {"input": 1000, "output": 350, "cacheRead": 2500, "cacheWrite": 150, "totalTokens": 4000, "cost": {"total": 0.02}},
                    },
                },
            ],
        )
        return ([f], None, True, True)

    if name == "cline":
        tdir = home / ".cline" / "tasks" / str(ts_ms)
        tdir.mkdir(parents=True)
        f = tdir / "ui_messages.json"
        f.write_text(
            json.dumps(
                [
                    {
                        "ts": ts_ms,
                        "type": "say",
                        "say": "api_req_started",
                        "text": json.dumps({"tokensIn": 1600, "tokensOut": 450, "cacheWrites": 250, "cacheReads": 2700, "cost": 0.03}),
                    }
                ]
            ),
            encoding="utf-8",
        )
        return ([f], None, True, True)

    if name == "roo-code":
        tdir = home / ".roo" / "tasks" / str(ts_ms)
        tdir.mkdir(parents=True)
        f = tdir / "ui_messages.json"
        f.write_text(
            json.dumps(
                [
                    {
                        "ts": ts_ms,
                        "type": "say",
                        "say": "api_req_started",
                        "text": json.dumps({"tokensIn": 1400, "tokensOut": 400, "cacheWrites": 100, "cacheReads": 2100, "cost": 0.02}),
                    }
                ]
            ),
            encoding="utf-8",
        )
        return ([f], None, True, True)

    if name == "continue":
        sess_f = home / ".continue" / "sessions" / "cont-1.json"
        sess_f.parent.mkdir(parents=True, exist_ok=True)
        sess_f.write_text(
            json.dumps(
                {
                    "sessionId": "cont-1",
                    "title": "Demo",
                    "workspaceDirectory": "/synth/app",
                    "dateCreated": str(ts_ms),
                    "history": [
                        {"message": {"role": "user", "content": "Explain tests"}},
                        {"message": {"role": "assistant", "content": "Tests verify behavior."}},
                    ],
                }
            ),
            encoding="utf-8",
        )
        dev_db = home / ".continue" / "dev_data" / "devdata.sqlite"
        make_sqlite(
            dev_db,
            ["CREATE TABLE tokens_generated (model TEXT, provider TEXT, tokens_prompt INTEGER, tokens_generated INTEGER, timestamp TEXT)"],
            [("INSERT INTO tokens_generated VALUES (?, ?, ?, ?, ?)", ("claude-sonnet-4-5", "anthropic", 1200, 400, "2026-06-15T12:00:00Z"))],
        )
        return ([sess_f, dev_db], None, True, True)

    if name == "aider":
        f = home / ".aider.chat.history.md"
        f.write_text(
            "# aider chat started at 2026-06-15 12:00:00\n\n"
            "#### add parser test\n\n"
            "Added parser test.\n"
            "> Tokens: 2.0k sent, 500 received. Cost: $0.02 message, $0.02 session.\n",
            encoding="utf-8",
        )
        return ([f], None, True, True)

    if name == "goose":
        f = home / ".local" / "share" / "goose" / "sessions" / "goose-1.jsonl"
        write_jsonl(
            f,
            [
                {"id": "goose-1", "working_dir": "/synth/app", "model": "claude-sonnet-4-5"},
                {
                    "timestamp": "2026-06-15T12:00:00Z",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "usage": {"input_tokens": 1100, "output_tokens": 350, "cache_read_tokens": 900},
                },
            ],
        )
        return ([f], None, True, True)

    if name == "zed":
        f = home / ".local" / "share" / "zed" / "conversations" / "zed-1.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            json.dumps(
                {
                    "session_id": "zed-1",
                    "model": "claude-sonnet-4-5",
                    "workspace": "/synth/app",
                    "timestamp": "2026-06-15T12:00:00Z",
                    "messages": [
                        {"role": "user", "timestamp": "2026-06-15T12:00:00Z", "content": "Refactor module"},
                        {
                            "role": "assistant",
                            "timestamp": "2026-06-15T12:00:10Z",
                            "model": "claude-sonnet-4-5",
                            "usage": {"input_tokens": 1300, "output_tokens": 400, "cache_read_tokens": 1500},
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        return ([f], None, True, True)

    if name == "windsurf":
        f = home / ".codeium" / "windsurf" / "cascade" / "ws-1.jsonl"
        write_jsonl(
            f,
            [
                {
                    "timestamp": "2026-06-15T12:00:00Z",
                    "session_id": "ws-1",
                    "workspace": "/synth/app",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "usage": {"input_tokens": 1500, "output_tokens": 500, "cache_read_tokens": 1000},
                }
            ],
        )
        return ([f], None, True, True)

    if name == "copilot":
        f = home / ".copilot" / "sessions" / "cop-1.jsonl"
        write_jsonl(
            f,
            [
                {
                    "timestamp": "2026-06-15T12:00:00Z",
                    "session_id": "cop-1",
                    "workspace": "/synth/app",
                    "role": "assistant",
                    "model": "gpt-4.1",
                    "usage": {"prompt_tokens": 1400, "completion_tokens": 450},
                }
            ],
        )
        return ([f], None, True, True)

    if name == "kiro":
        f = home / ".kiro" / "sessions" / "kiro-1.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            json.dumps(
                {
                    "session_id": "kiro-1",
                    "timestamp": "2026-06-15T12:00:00Z",
                    "model": "claude-sonnet-4-5",
                    "messages": [
                        {
                            "role": "assistant",
                            "timestamp": "2026-06-15T12:00:05Z",
                            "usage": {"input_tokens": 1200, "output_tokens": 300},
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return ([f], None, True, True)

    if name == "crush":
        db = home / ".local" / "share" / "crush" / "crush.db"
        make_sqlite(
            db,
            [
                """CREATE TABLE sessions (
                    id TEXT PRIMARY KEY, model TEXT, workspace TEXT,
                    created_at TEXT, updated_at TEXT,
                    prompt_tokens INTEGER, completion_tokens INTEGER, cost REAL
                )"""
            ],
            [
                ("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("cr-1", "claude-sonnet-4-5", "/synth/app", "2026-06-15T12:00:00Z", "2026-06-15T12:05:00Z", 1800, 600, 0.03)),
            ],
        )
        return ([db], None, True, True)

    if name == "factory":
        f = home / ".factory" / "sessions" / "fac-1.jsonl"
        write_jsonl(
            f,
            [
                {
                    "timestamp": "2026-06-15T12:00:00Z",
                    "session_id": "fac-1",
                    "workspace": "/synth/app",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "usage": {"input_tokens": 1700, "output_tokens": 550, "cache_read_tokens": 800},
                }
            ],
        )
        return ([f], None, True, True)

    if name == "upstream":
        f = home / "imports" / "ccusage-daily.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            json.dumps(
                {
                    "daily": [
                        {
                            "date": "2026-06-15",
                            "inputTokens": 2000,
                            "outputTokens": 700,
                            "cacheReadTokens": 4000,
                            "cacheCreationTokens": 300,
                            "totalCost": 0.05,
                            "modelsUsed": ["claude-sonnet-4-5"],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        return ([f], [f], True, False)

    if name == "generic":
        f = home / "imports" / "generic-usage.csv"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            "date,agent,model,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,cost_usd\n"
            "2026-06-15,custom-agent,custom-model-1,1500,500,1000,200,0.04\n",
            encoding="utf-8",
        )
        return ([f], [f], True, False)

    raise AssertionError(f"Unhandled adapter fixture: {name}")


def _populate_corrupt_fixture(name: str, home: Path) -> list[Path] | None:
    """Place corrupt/empty files at the exact location `name` expects."""
    if name == "claude":
        p = home / ".claude" / "projects" / "-synth" / "broken.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{not valid json\n\n", encoding="utf-8")
        return None
    if name == "codex":
        p = home / ".codex" / "sessions" / "2026" / "06" / "15" / "rollout-bad.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{corrupt\n", encoding="utf-8")
        return None
    if name == "antigravity":
        p = home / ".gemini" / "antigravity" / "conversation_summaries.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"not a sqlite database")
        return None
    if name == "gemini-cli":
        p = home / ".gemini" / "tmp" / "proj" / "chats" / "session-bad.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{broken json", encoding="utf-8")
        return None
    if name == "opencode":
        p = home / ".local" / "share" / "opencode" / "opencode.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"corrupt sqlite bytes")
        return None
    if name == "cursor":
        p = home / ".cursor" / "ai-tracking" / "ai-code-tracking.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"corrupt db")
        return None
    if name == "devin":
        p = home / ".local" / "share" / "devin" / "cli" / "sessions.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"corrupt db")
        return None
    if name == "grok":
        p = home / ".grok" / "sessions" / "proj" / "s1" / "updates.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{corrupt jsonl\n", encoding="utf-8")
        return None
    if name == "muse":
        p = home / ".local" / "share" / "muse" / "session-index.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"corrupt db")
        return None
    if name == "hermes":
        p = home / ".hermes" / "state.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"corrupt db")
        return None
    if name == "pi":
        p = home / ".pi" / "agent" / "sessions" / "proj" / "bad.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("", encoding="utf-8")
        return None
    if name == "cline":
        p = home / ".cline" / "tasks" / "1781524800000" / "ui_messages.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{broken", encoding="utf-8")
        return None
    if name == "roo-code":
        p = home / ".roo" / "tasks" / "1781524800000" / "ui_messages.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("", encoding="utf-8")
        return None
    if name == "continue":
        p = home / ".continue" / "sessions" / "bad.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bad", encoding="utf-8")
        return None
    if name == "aider":
        p = home / ".aider.chat.history.md"
        p.write_text("", encoding="utf-8")
        return None
    if name == "goose":
        p = home / ".local" / "share" / "goose" / "sessions" / "bad.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{corrupt\n", encoding="utf-8")
        return None
    if name == "zed":
        p = home / ".local" / "share" / "zed" / "conversations" / "bad.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bad json", encoding="utf-8")
        return None
    if name == "windsurf":
        p = home / ".codeium" / "windsurf" / "cascade" / "bad.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bad\n", encoding="utf-8")
        return None
    if name == "copilot":
        p = home / ".copilot" / "sessions" / "bad.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bad\n", encoding="utf-8")
        return None
    if name == "kiro":
        p = home / ".kiro" / "sessions" / "bad.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("", encoding="utf-8")
        return None
    if name == "crush":
        p = home / ".local" / "share" / "crush" / "crush.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"corrupt db")
        return None
    if name == "factory":
        p = home / ".factory" / "sessions" / "bad.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bad\n", encoding="utf-8")
        return None
    if name == "upstream":
        p = home / "imports" / "bad-upstream.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bad json", encoding="utf-8")
        return [p]
    if name == "generic":
        p = home / "imports" / "bad-generic.csv"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("", encoding="utf-8")
        return [p]
    raise AssertionError(f"Unhandled corrupt fixture: {name}")


def test_registry_exposes_exact_24_adapters() -> None:
    loaded = load_adapters()
    names = [a.name for a in loaded]
    assert len(names) == 24
    assert set(names) == set(ALL_24_ADAPTERS)
    experimental = {a.name for a in loaded if getattr(a, "stability", "") == "experimental"}
    assert experimental == set(EXPERIMENTAL_10)


@pytest.mark.parametrize("name", ALL_24_ADAPTERS)
def test_all24_detect_clean_and_populated(name: str, fake_home: Path) -> None:
    adapter = _get_adapter(name)
    assert adapter.detect(home=fake_home) == []

    _, extra_paths, _, _ = _populate_adapter_fixture(name, fake_home)
    if name in OPT_IN_ADAPTERS:
        assert adapter.detect(home=fake_home) == []
        found = adapter.detect(home=fake_home, extra_paths=extra_paths)
    else:
        found = adapter.detect(home=fake_home)
    assert len(found) >= 1, f"{name}: detect() did not find populated fixture"


@pytest.mark.parametrize("name", ALL_24_ADAPTERS)
def test_all24_scan_real_schema_and_read_only(name: str, fake_home: Path) -> None:
    adapter = _get_adapter(name)
    watched_files, extra_paths, expect_tokens, expect_sessions = _populate_adapter_fixture(name, fake_home)

    before = _snapshot_files(watched_files)
    assert before, f"{name}: no watched fixture files created"

    res = adapter.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=extra_paths,
    )
    assert res.agent == name
    assert res.detected is True
    if expect_tokens:
        assert res.total_tokens > 0, f"{name}: expected non-zero tokens"
    if expect_sessions:
        assert len(res.sessions) >= 1, f"{name}: expected at least one session"
    _assert_result_invariants(res)

    after = _snapshot_files(watched_files)
    assert after == before, f"{name}: read-only guarantee violated (bytes or mtime changed)"


@pytest.mark.parametrize("name", ALL_24_ADAPTERS)
def test_all24_corrupt_or_empty_fixture_never_crashes(name: str, fake_home: Path) -> None:
    adapter = _get_adapter(name)
    extra_paths = _populate_corrupt_fixture(name, fake_home)

    res = adapter.scan(
        since="2026-06-01",
        until="2026-06-30",
        home=fake_home,
        extra_paths=extra_paths,
    )
    assert res.agent == name
    assert res.total_tokens == 0
    _assert_result_invariants(res)
