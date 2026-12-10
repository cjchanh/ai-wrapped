"""Adapter registry for ai-wrapped.

Auto-registers every built-in adapter module without crashing if an optional
module has not been loaded yet.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Sequence

from ai_wrapped.adapters.base import BaseAdapter
from ai_wrapped.schema import AdapterResult

# Ordered list of (module_name, class_name) pairs.
_ADAPTER_SPECS: list[tuple[str, str]] = [
    # Core CLI and IDE adapters
    ("ai_wrapped.adapters.claude", "ClaudeAdapter"),
    ("ai_wrapped.adapters.codex", "CodexAdapter"),
    ("ai_wrapped.adapters.antigravity", "AntigravityAdapter"),
    ("ai_wrapped.adapters.gemini_cli", "GeminiCLIAdapter"),
    ("ai_wrapped.adapters.opencode", "OpenCodeAdapter"),
    ("ai_wrapped.adapters.cursor", "CursorAdapter"),
    ("ai_wrapped.adapters.devin", "DevinAdapter"),
    ("ai_wrapped.adapters.grok", "GrokAdapter"),
    # Ecosystem, upstream, and generic adapters
    ("ai_wrapped.adapters.muse", "MuseAdapter"),
    ("ai_wrapped.adapters.hermes", "HermesAdapter"),
    ("ai_wrapped.adapters.pi_agent", "PiAgentAdapter"),
    ("ai_wrapped.adapters.cline_roo", "ClineAdapter"),
    ("ai_wrapped.adapters.cline_roo", "RooCodeAdapter"),
    ("ai_wrapped.adapters.continue_dev", "ContinueAdapter"),
    ("ai_wrapped.adapters.aider", "AiderAdapter"),
    ("ai_wrapped.adapters.goose", "GooseAdapter"),
    ("ai_wrapped.adapters.ide_extra", "ZedAdapter"),
    ("ai_wrapped.adapters.ide_extra", "WindsurfAdapter"),
    ("ai_wrapped.adapters.ide_extra", "CopilotAdapter"),
    ("ai_wrapped.adapters.ide_extra", "KiroAdapter"),
    ("ai_wrapped.adapters.ide_extra", "CrushAdapter"),
    ("ai_wrapped.adapters.ide_extra", "FactoryAdapter"),
    ("ai_wrapped.adapters.upstream_import", "UpstreamImportAdapter"),
    ("ai_wrapped.adapters.generic_csv", "GenericAdapter"),
]


def load_adapters(only: Sequence[str] | None = None) -> list[BaseAdapter]:
    """Instantiate all available adapters, optionally filtered by adapter name."""
    allow = {n.strip().lower() for n in only} if only else None
    loaded: list[BaseAdapter] = []
    for mod_name, cls_name in _ADAPTER_SPECS:
        try:
            mod = importlib.import_module(mod_name)
            cls = getattr(mod, cls_name, None)
            if cls is None:
                continue
            inst = cls()
            if allow is not None and inst.name.lower() not in allow:
                continue
            loaded.append(inst)
        except ModuleNotFoundError:
            continue
    return loaded


def scan_all_adapters(
    since: str | None = None,
    until: str | None = None,
    only: Sequence[str] | None = None,
    home: Path | None = None,
    extra_paths_by_agent: dict[str, list[Path]] | None = None,
    include_prompts: bool = False,
) -> list[AdapterResult]:
    """Run all selected adapters and return their AdapterResult list."""
    results: list[AdapterResult] = []
    extras = extra_paths_by_agent or {}
    for adapter in load_adapters(only=only):
        res = adapter.scan(
            since=since,
            until=until,
            home=home,
            extra_paths=extras.get(adapter.name),
            include_prompts=include_prompts,
        )
        res.stability = getattr(adapter, "stability", res.stability)
        if adapter.category == "upstream":
            res.source_type = "upstream"
        results.append(res)
    return results
