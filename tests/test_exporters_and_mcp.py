"""Comprehensive zero-PII tests for creator exporters, MCP stdio server, themes, and adapter polish."""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ai_wrapped.adapters.cursor import CursorAdapter
from ai_wrapped.adapters.upstream_import import UpstreamImportAdapter
from ai_wrapped.cli import build_demo_report, main as cli_main
from ai_wrapped.exporters import (
    CANVA_CSV_COLUMNS,
    build_canva_bulk_csv,
    build_share_digest_md,
    build_video_storyboard,
    export_creator_pack,
)
from ai_wrapped.privacy import PrivacyLeakError
from ai_wrapped.render_card import render_story_slide_svgs
from ai_wrapped.render_html import render_wrapped_html
from ai_wrapped.spend_categories import compute_spend_summary, load_spend_records


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_build_canva_bulk_csv_rfc4180_and_clean() -> None:
    report = build_demo_report(seed=2026)
    csv_text = build_canva_bulk_csv(report)
    reader = csv.DictReader(io.StringIO(csv_text, newline=""))
    assert reader.fieldnames == list(CANVA_CSV_COLUMNS)
    rows = list(reader)
    assert len(rows) >= 6
    lower = csv_text.lower()
    assert "api equivalent" not in lower
    assert "list_price_usd" not in lower
    assert "leverage_multiplier" not in lower
    assert "raw_prompt" not in lower
    for row in rows:
        assert row["slide_num"].isdigit()
        assert row["slide_id"]
        assert row["headline_big"]
        assert row["receipt_source"]
        assert row["receipt_window"]
        assert row["receipt_method"]


def test_render_story_slide_svgs_editable_and_xml_safe() -> None:
    report = build_demo_report(seed=2026)
    report.title = 'Demo "Quoted" & <Escaped>\x07 Year'
    slides = render_story_slide_svgs(report)
    assert 6 <= len(slides) <= 8
    filenames = [name for name, _ in slides]
    assert filenames[0] == "01_cover.svg"
    assert any("fresh_vs_gross" in n for n in filenames)

    for name, svg_text in slides:
        assert "\x07" not in svg_text
        root = ET.fromstring(svg_text)
        assert root.attrib.get("width") == "1080"
        assert root.attrib.get("height") == "1920"
        assert root.attrib.get("viewBox") == "0 0 1080 1920"
        groups = [
            el.attrib.get("id", "")
            for el in root.iter()
            if el.tag.endswith("g") and el.attrib.get("id", "").startswith("layer-")
        ]
        assert len(groups) >= 4, f"{name} missing semantic layer-* groups: {groups}"
        texts = [el for el in root.iter() if el.tag.endswith("text")]
        assert len(texts) >= 4, f"{name} missing editable <text> nodes"


def test_build_share_digest_and_video_storyboard() -> None:
    report = build_demo_report(seed=2026)
    md = build_share_digest_md(report)
    assert "Fresh I/O" in md
    assert "Gross" in md
    assert "api equivalent" not in md.lower()
    assert "list_price_usd" not in md.lower()
    assert "leverage_multiplier" not in md.lower()

    sb = build_video_storyboard(report, duration_sec=24)
    assert sb["schema_version"] == "ai-wrapped-storyboard/1.0"
    assert sb["aspect"] == "9:16"
    assert sb["fps"] == 30
    assert sb["duration_sec"] == 24
    scenes = sb["scenes"]
    assert len(scenes) == 6
    assert scenes[0]["start_sec"] == 0
    assert scenes[-1]["end_sec"] == 24
    for prev, nxt in zip(scenes, scenes[1:]):
        assert prev["end_sec"] == nxt["start_sec"]
        assert prev["end_sec"] > prev["start_sec"]
    # Fresh + Gross both represented in storyboard payload
    sb_json = json.dumps(sb)
    assert "Fresh" in sb_json
    assert "Gross" in sb_json


def test_export_creator_pack_and_cli_fail_closed(tmp_path: Path) -> None:
    report = build_demo_report(seed=2026)
    pack_dir = tmp_path / "pack_ok"
    manifest = export_creator_pack(report, pack_dir)
    assert manifest["audit_passed"] is True
    assert manifest["privacy_mode"] == "public"
    assert (pack_dir / "canva_bulk_create.csv").is_file()
    assert (pack_dir / "share_digest.md").is_file()
    assert (pack_dir / "video_storyboard.json").is_file()
    assert (pack_dir / "summary_og.svg").is_file()
    assert (pack_dir / "summary_story.svg").is_file()
    assert (pack_dir / "wrapped_report.json").is_file()
    story_svgs = sorted((pack_dir / "story_cards").glob("*.svg"))
    assert len(story_svgs) >= 6

    # Fail-closed leak injection leaves ZERO files written on disk
    leaky_report = build_demo_report(seed=2026)
    leaky_report.title = "Contact dev-leak@example.org for details"
    leak_dir = tmp_path / "pack_leak"
    with pytest.raises(PrivacyLeakError):
        export_creator_pack(leaky_report, leak_dir)
    assert not leak_dir.exists()

    # CLI: export-pack --demo
    cli_pack = tmp_path / "cli_pack"
    rc = cli_main(["export-pack", "--demo", "--out-dir", str(cli_pack)])
    assert rc == 0
    assert (cli_pack / "canva_bulk_create.csv").is_file()
    assert (cli_pack / "video_storyboard.json").is_file()

    # CLI: build --export-pack on isolated empty home
    build_out = tmp_path / "build_out.html"
    build_pack = tmp_path / "build_pack"
    rc2 = cli_main([
        "build",
        "--home",
        str(tmp_path / "empty_home"),
        "--out",
        str(build_out),
        "--card",
        str(tmp_path / "build_out.svg"),
        "--export-pack",
        str(build_pack),
    ])
    assert rc2 == 0
    assert build_out.is_file()
    assert (build_pack / "canva_bulk_create.csv").is_file()


def _send_lsp(proc: subprocess.Popen[bytes], payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    assert proc.stdin is not None
    proc.stdin.write(header + body)
    proc.stdin.flush()


def _read_lsp(proc: subprocess.Popen[bytes]) -> dict:
    assert proc.stdout is not None
    content_length = None
    while True:
        line = proc.stdout.readline()
        assert line, "EOF while reading MCP Content-Length headers"
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("ascii").strip()
        if decoded.lower().startswith("content-length:"):
            content_length = int(decoded.split(":", 1)[1].strip())
    assert content_length is not None and content_length > 0
    body = proc.stdout.read(content_length)
    assert len(body) == content_length
    return json.loads(body.decode("utf-8"))


def test_mcp_server_stdio_content_length_and_newline_framing(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["AI_WRAPPED_MCP_ROOTS"] = str(tmp_path)

    # 1. Content-Length framing over real subprocess pipes
    proc = subprocess.Popen(
        [sys.executable, "-m", "ai_wrapped", "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        _send_lsp(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        init_resp = _read_lsp(proc)
        assert init_resp["id"] == 1
        assert init_resp["result"]["protocolVersion"] == "2024-11-05"
        assert init_resp["result"]["serverInfo"]["name"] == "ai-wrapped"

        _send_lsp(proc, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        _send_lsp(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        list_resp = _read_lsp(proc)
        tools = {t["name"]: t for t in list_resp["result"]["tools"]}
        expected_tools = {
            "ai_wrapped_adapters",
            "ai_wrapped_summary",
            "ai_wrapped_export_pack",
            "ai_wrapped_audit_privacy",
        }
        assert expected_tools.issubset(tools.keys())
        for name in expected_tools:
            assert "inputSchema" in tools[name]

        # Call ai_wrapped_adapters
        _send_lsp(proc, {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "ai_wrapped_adapters", "arguments": {"home": str(tmp_path / "iso_home")}},
        })
        ad_resp = _read_lsp(proc)
        assert not ad_resp["result"].get("isError", False)
        ad_data = json.loads(ad_resp["result"]["content"][0]["text"])
        assert len(ad_data["adapters"]) >= 24

        # Call ai_wrapped_summary on isolated temp home (privacy ON by default)
        _send_lsp(proc, {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "ai_wrapped_summary", "arguments": {"home": str(tmp_path / "iso_home")}},
        })
        sum_resp = _read_lsp(proc)
        assert not sum_resp["result"].get("isError", False)
        sum_data = json.loads(sum_resp["result"]["content"][0]["text"])
        assert sum_data["privacy_mode"] == "public"

        # Call ai_wrapped_export_pack (demo=True into tmp_path)
        mcp_pack = tmp_path / "mcp_pack"
        _send_lsp(proc, {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_export_pack",
                "arguments": {"demo": True, "out_dir": str(mcp_pack)},
            },
        })
        pack_resp = _read_lsp(proc)
        assert not pack_resp["result"].get("isError", False)
        pack_data = json.loads(pack_resp["result"]["content"][0]["text"])
        assert pack_data["audit_passed"] is True
        assert (mcp_pack / "canva_bulk_create.csv").is_file()

        # Call ai_wrapped_audit_privacy (dirty + clean)
        _send_lsp(proc, {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_audit_privacy",
                "arguments": {
                    "text": "Email alice@example.org with token " + "sk-ant-" + "api03-1234567890abcdefghij",
                },
            },
        })
        dirty_resp = _read_lsp(proc)
        dirty_data = json.loads(dirty_resp["result"]["content"][0]["text"])
        assert dirty_data["passed"] is False
        assert dirty_data["finding_count"] >= 1

        _send_lsp(proc, {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_audit_privacy",
                "arguments": {"text": "Clean synthetic summary: 1.2M Fresh I/O tokens."},
            },
        })
        clean_resp = _read_lsp(proc)
        clean_data = json.loads(clean_resp["result"]["content"][0]["text"])
        assert clean_data["passed"] is True
        assert clean_data["finding_count"] == 0
    finally:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=10)
    assert proc.returncode == 0

    # 2. Newline-delimited JSON-RPC framing over real subprocess pipes
    nl_input = (
        json.dumps({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {}}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 11, "method": "ping", "params": {}}) + "\n"
    ).encode("utf-8")
    nl_run = subprocess.run(
        [sys.executable, "-m", "ai_wrapped", "mcp"],
        input=nl_input,
        capture_output=True,
        env=env,
        timeout=10,
        check=True,
    )
    lines = [ln for ln in nl_run.stdout.decode("utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2
    assert json.loads(lines[0])["id"] == 10
    assert json.loads(lines[1])["id"] == 11


def test_refund_netting_bom_imports_and_themes(tmp_path: Path) -> None:
    # 1. Negative refund netting: $100.00 - $25.00 refund = $75.00
    spend_csv = tmp_path / "spend.csv"
    spend_csv.write_text(
        "\ufeffdate,vendor,amount,category\n"
        "2026-06-01,OpenAI,100.00,ai\n"
        "2026-06-02,OpenAI,-25.00,ai\n",
        encoding="utf-8",
    )
    records = load_spend_records(spend_csv)
    assert len(records) == 2
    summary = compute_spend_summary(records)
    assert summary["total_cash_spend_usd"] == 75.0
    assert summary["ai_cash_spend_usd"] == 75.0

    # 2. BOM CSV on Cursor adapter
    cursor_csv = tmp_path / "cursor_usage.csv"
    cursor_csv.write_text(
        "\ufeffDate,Model,Input (w/ Cache Write),Output Tokens,Cache Read,Cost\n"
        "2026-06-05,claude-sonnet-4,1000,500,2000,0.05\n",
        encoding="utf-8",
    )
    cur_res = CursorAdapter().scan(home=tmp_path, extra_paths=[cursor_csv])
    assert cur_res.total_tokens == 3500

    # 3. BOM JSON on UpstreamImportAdapter (ccusage blocks)
    blocks_json = tmp_path / "ccusage_blocks.json"
    blocks_json.write_text(
        "\ufeff" + json.dumps({
            "blocks": [
                {
                    "startTime": "2026-06-05T10:00:00Z",
                    "isGap": False,
                    "tokenCounts": {
                        "inputTokens": 400,
                        "outputTokens": 100,
                        "cacheReadInputTokens": 1000,
                        "cacheCreationInputTokens": 200,
                    },
                },
                {
                    "startTime": "2026-06-05T15:00:00Z",
                    "isGap": True,
                    "tokenCounts": {"inputTokens": 9999},
                },
            ]
        }),
        encoding="utf-8",
    )
    up_res = UpstreamImportAdapter().scan(home=tmp_path, extra_paths=[blocks_json])
    assert up_res.total_tokens == 1700

    # 4. Themes: --theme editorial vs --theme midnight
    report = build_demo_report(seed=2026)
    html_ed = render_wrapped_html(report, theme="editorial")
    html_mid = render_wrapped_html(report, theme="midnight")
    assert 'data-theme="editorial"' in html_ed
    assert 'data-theme="midnight"' in html_mid
    assert html_ed != html_mid

    out_mid = tmp_path / "demo_mid.html"
    rc = cli_main(["demo", "--theme", "midnight", "--out", str(out_mid), "--card", str(tmp_path / "demo_mid.svg")])
    assert rc == 0
    assert 'data-theme="midnight"' in out_mid.read_text(encoding="utf-8")


def test_csv_formula_injection_and_mcp_content_length_cap() -> None:
    from ai_wrapped.exporters import _csv_safe
    from ai_wrapped.mcp_server import MAX_CONTENT_LENGTH_BYTES, MAX_HEADER_LINES, _read_message

    # 1. CSV formula neutralization on untrusted payloads
    for payload in (
        '=HYPERLINK("https://evil.invalid","click")',
        "+cmd|' /C calc'!A0",
        "@SUM(1+1)*cmd|' /C calc'!A0",
        "-1+cmd|' /C calc'!A0",
        " =1+1",
        "\t=1+1",
    ):
        safe = _csv_safe(payload)
        assert safe.startswith("'"), f"Formula payload was not neutralized: {payload!r} -> {safe!r}"
    assert _csv_safe("-450 net") == "-450 net"
    assert _csv_safe("1,234 net") == "1,234 net"

    report = build_demo_report(seed=2026)
    report.title = '=HYPERLINK("https://evil.invalid","Year")'
    csv_text = build_canva_bulk_csv(report)
    rows = list(csv.DictReader(io.StringIO(csv_text, newline="")))
    for row in rows:
        for val in row.values():
            assert not val.startswith(("=", "+", "@")), f"Unsafe CSV cell: {val!r}"
    assert rows[0]["headline_big"].startswith("'=HYPERLINK")

    # 2. MCP Content-Length OOM cap and header-count cap
    huge = io.BytesIO(f"Content-Length: {MAX_CONTENT_LENGTH_BYTES + 1}\r\n\r\n{{}}".encode("ascii"))
    msg, mode, is_eof = _read_message(huge)
    assert msg is None
    assert mode == "content-length"
    assert is_eof is True

    too_many_headers = io.BytesIO(
        (b"X-Pad: 1\r\n" * (MAX_HEADER_LINES + 5)) + b"Content-Length: 2\r\n\r\n{}"
    )
    msg2, mode2, is_eof2 = _read_message(too_many_headers)
    assert msg2 is None
    assert mode2 == "content-length"
    assert is_eof2 is True


def test_mcp_path_confinement_adversarial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_wrapped.mcp_server import (
        MAX_AUDIT_FILE_BYTES,
        configure_allowed_roots,
        handle_jsonrpc_message,
    )

    monkeypatch.delenv("AI_WRAPPED_MCP_ROOTS", raising=False)

    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    sibling = tmp_path / "allowed_sibling"
    allowed.mkdir()
    outside.mkdir()
    sibling.mkdir()

    outside_file = outside / "outside.txt"
    outside_file.write_text("clean text outside root\n", encoding="utf-8")

    # Symlinks inside allowed pointing outside (existing dir, dangling target, existing file)
    symlink_dir = allowed / "escape_dir"
    symlink_dir.symlink_to(outside)
    dangling_dir = allowed / "dangling_escape"
    dangling_dir.symlink_to(outside / "future_escape")
    symlink_file = allowed / "escape_file.txt"
    symlink_file.symlink_to(outside_file)

    # Oversized file (> 10 MiB) inside allowed root
    oversized = allowed / "oversized.txt"
    with oversized.open("wb") as fh:
        fh.truncate(MAX_AUDIT_FILE_BYTES + 1)

    # Valid leaky file inside allowed root (split secret literal)
    leaky_file = allowed / "leaky.txt"
    leaky_file.write_text(
        "token=" + "sk-ant-" + "api03-9876543210abcdefghij\n",
        encoding="utf-8",
    )

    def _call(tool: str, arguments: dict) -> dict:
        resp = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        )
        assert resp is not None
        return resp["result"]

    configure_allowed_roots([allowed])
    try:
        # (a) out_dir outside allowed roots (and prefix-collision sibling) rejected
        res_out = _call(
            "ai_wrapped_export_pack",
            {"demo": True, "out_dir": str(outside / "escaped_pack")},
        )
        assert res_out["isError"] is True
        assert not (outside / "escaped_pack").exists()

        res_sibling = _call(
            "ai_wrapped_export_pack",
            {"demo": True, "out_dir": str(sibling / "pack")},
        )
        assert res_sibling["isError"] is True
        assert not (sibling / "pack").exists()

        # (b) Symlinks inside allowed root pointing outside rejected (existing + dangling + file)
        res_sym_dir = _call(
            "ai_wrapped_export_pack",
            {"demo": True, "out_dir": str(symlink_dir / "nested_pack")},
        )
        assert res_sym_dir["isError"] is True
        assert not (outside / "nested_pack").exists()

        res_dangling = _call(
            "ai_wrapped_export_pack",
            {"demo": True, "out_dir": str(dangling_dir / "nested_pack")},
        )
        assert res_dangling["isError"] is True
        assert not (outside / "future_escape").exists()

        res_sym_file = _call(
            "ai_wrapped_audit_privacy",
            {"file_path": str(symlink_file)},
        )
        assert res_sym_file["isError"] is True

        # (c) file_path outside allowed roots (/etc/hosts and outside file) rejected
        res_etc = _call("ai_wrapped_audit_privacy", {"file_path": "/etc/hosts"})
        assert res_etc["isError"] is True

        res_outside_f = _call("ai_wrapped_audit_privacy", {"file_path": str(outside_file)})
        assert res_outside_f["isError"] is True

        # (d) file_path > 10 MiB rejected (fail closed), while normal in-root file works
        res_big = _call("ai_wrapped_audit_privacy", {"file_path": str(oversized)})
        assert res_big["isError"] is True

        res_ok_leak = _call("ai_wrapped_audit_privacy", {"file_path": str(leaky_file)})
        assert res_ok_leak["isError"] is False
        assert res_ok_leak["structuredContent"]["passed"] is False
        assert res_ok_leak["structuredContent"]["finding_count"] >= 1

        # (e) home override (and repos/spend/import_upstream + implicit home) outside allowed roots rejected
        for tool in ("ai_wrapped_adapters", "ai_wrapped_summary"):
            res_home = _call(tool, {"home": str(outside)})
            assert res_home["isError"] is True
            res_home_etc = _call(tool, {"home": "/etc"})
            assert res_home_etc["isError"] is True
            # Strict policy: omitting home must not implicitly bypass into Path.home()
            res_implicit = _call(tool, {})
            assert res_implicit["isError"] is True

        res_pack_home = _call(
            "ai_wrapped_export_pack",
            {"out_dir": str(allowed / "pack_bad_home"), "home": str(outside)},
        )
        assert res_pack_home["isError"] is True
        assert not (allowed / "pack_bad_home").exists()

        res_repos = _call(
            "ai_wrapped_summary",
            {"home": str(allowed), "repos": [str(outside)]},
        )
        assert res_repos["isError"] is True

        res_spend = _call(
            "ai_wrapped_summary",
            {"home": str(allowed), "spend": str(outside_file)},
        )
        assert res_spend["isError"] is True

        res_upstream = _call(
            "ai_wrapped_summary",
            {"home": str(allowed), "import_upstream": [str(outside_file)]},
        )
        assert res_upstream["isError"] is True
    finally:
        configure_allowed_roots(None)


def test_mcp_default_policy_and_cli_allow_root_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_wrapped.mcp_server import configure_allowed_roots, handle_jsonrpc_message

    monkeypatch.delenv("AI_WRAPPED_MCP_ROOTS", raising=False)
    configure_allowed_roots(None)

    # 1. Default policy: writes confined to cwd, reads confined to [cwd, home]
    cwd_dir = tmp_path / "work_cwd"
    other_dir = tmp_path / "outside_cwd"
    cwd_dir.mkdir()
    other_dir.mkdir()
    monkeypatch.chdir(cwd_dir)

    resp_bad_write = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_export_pack",
                "arguments": {"demo": True, "out_dir": str(other_dir / "pack")},
            },
        }
    )
    assert resp_bad_write is not None
    assert resp_bad_write["result"]["isError"] is True
    assert not (other_dir / "pack").exists()

    resp_ok_write = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_export_pack",
                "arguments": {"demo": True, "out_dir": str(cwd_dir / "pack_ok")},
            },
        }
    )
    assert resp_ok_write is not None
    assert resp_ok_write["result"]["isError"] is False
    assert (cwd_dir / "pack_ok" / "canva_bulk_create.csv").is_file()

    resp_etc = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_audit_privacy",
                "arguments": {"file_path": "/etc/hosts"},
            },
        }
    )
    assert resp_etc is not None
    assert resp_etc["result"]["isError"] is True

    # 2. Repeatable --allow-root CLI flag via real subprocess
    root_a = tmp_path / "root_a"
    root_b = tmp_path / "root_b"
    root_a.mkdir()
    root_b.mkdir()
    clean_file = root_a / "clean.txt"
    clean_file.write_text("1.2M Fresh I/O tokens\n", encoding="utf-8")

    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    env.pop("AI_WRAPPED_MCP_ROOTS", None)

    nl_requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "ai_wrapped_audit_privacy", "arguments": {"file_path": str(clean_file)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_export_pack",
                "arguments": {"demo": True, "out_dir": str(root_b / "pack")},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "ai_wrapped_export_pack",
                "arguments": {"demo": True, "out_dir": str(other_dir / "denied")},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "ai_wrapped_audit_privacy", "arguments": {"file_path": "/etc/hosts"}},
        },
    ]
    nl_input = ("\n".join(json.dumps(r) for r in nl_requests) + "\n").encode("utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ai_wrapped",
            "mcp",
            "--allow-root",
            str(root_a),
            "--allow-root",
            str(root_b),
        ],
        input=nl_input,
        capture_output=True,
        env=env,
        timeout=15,
        check=True,
    )
    responses = [json.loads(ln) for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
    assert len(responses) == 4
    assert responses[0]["result"]["isError"] is False
    assert responses[0]["result"]["structuredContent"]["passed"] is True
    assert responses[1]["result"]["isError"] is False
    assert (root_b / "pack" / "canva_bulk_create.csv").is_file()
    assert responses[2]["result"]["isError"] is True
    assert not (other_dir / "denied").exists()
    assert responses[3]["result"]["isError"] is True

    # Self-test still passes cleanly with --allow-root
    rc_st = cli_main(["mcp", "--self-test", "--allow-root", str(root_a)])
    assert rc_st == 0
    configure_allowed_roots(None)

