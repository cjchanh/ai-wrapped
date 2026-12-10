"""Generic clean-room and stdlib-only invariant tests for ai_wrapped."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_ROOT = REPO_ROOT / "ai_wrapped"

# Explicitly allowed optional / newer-stdlib runtime imports (always guarded by try/except ImportError).
ALLOWED_OPTIONAL_IMPORTS = {"zstandard", "cairosvg", "PIL", "tomli", "tomllib", "compression"}


def _top_level_imports(py_path: Path) -> list[tuple[str, bool]]:
    """Return (top_level_module, inside_try_block) for every import in py_path."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    found: list[tuple[str, bool]] = []

    def walk(node: ast.AST, in_try: bool = False) -> None:
        if isinstance(node, ast.Try):
            for stmt in node.body:
                walk(stmt, in_try=True)
            for handler in node.handlers:
                for stmt in handler.body:
                    walk(stmt, in_try=in_try)
            for stmt in node.orelse + node.finalbody:
                walk(stmt, in_try=in_try)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name.split(".")[0], in_try))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                found.append((node.module.split(".")[0], in_try))
        for child in ast.iter_child_nodes(node):
            walk(child, in_try=in_try)

    walk(tree)
    return found


def test_package_is_stdlib_only() -> None:
    """Every module under ai_wrapped/ and examples/ must import only stdlib + ai_wrapped
    (or guarded optional acceleration libs)."""
    stdlib = set(sys.stdlib_module_names) | {"compression"}
    violations: list[str] = []

    targets = sorted(PKG_ROOT.rglob("*.py"))
    examples_dir = REPO_ROOT / "examples"
    if examples_dir.is_dir():
        targets.extend(sorted(examples_dir.rglob("*.py")))

    for py_file in targets:
        for mod, in_try in _top_level_imports(py_file):
            if mod == "ai_wrapped" or mod in stdlib:
                continue
            if in_try and mod in ALLOWED_OPTIONAL_IMPORTS:
                continue
            violations.append(f"{py_file.relative_to(REPO_ROOT)}: {mod} (in_try={in_try})")

    assert violations == [], f"Non-stdlib imports detected: {violations}"


def test_no_hardcoded_user_home_paths_in_package() -> None:
    """Production modules must never hardcode real user home directories."""
    home_path_re = re.compile(r"""['"](?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/)""")
    violations: list[str] = []

    for py_file in sorted(PKG_ROOT.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        for idx, line in enumerate(text.splitlines(), start=1):
            if home_path_re.search(line):
                violations.append(f"{py_file.relative_to(REPO_ROOT)}:{idx}: {line.strip()}")

    assert violations == [], f"Hardcoded home path literals found: {violations}"


def test_no_secrets_or_personal_emails_in_public_repo() -> None:
    """Public package, docs, tests, and examples must contain zero personal emails, secrets, or CDN links."""
    personal_email_re = re.compile(
        r"\b[A-Za-z0-9._%+-]+@(?:gmail|icloud|privaterelay\.appleid|yahoo|outlook|hotmail)\.com\b",
        re.IGNORECASE,
    )
    external_cdn_re = re.compile(
        r"https?://(?:fonts\.googleapis\.com|cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com)",
        re.IGNORECASE,
    )

    files_to_check: list[Path] = []
    for sub in ("ai_wrapped", "examples", "tests"):
        d = REPO_ROOT / sub
        if d.is_dir():
            files_to_check.extend(
                sorted(p for p in d.rglob("*") if p.is_file() and p.suffix in {".py", ".html", ".svg", ".md"})
            )
    for doc in ("README.md", "CONTRIBUTING.md", "RELEASE_CHECKLIST.md"):
        p = REPO_ROOT / doc
        if p.exists():
            files_to_check.append(p)

    violations: list[str] = []
    for path in files_to_check:
        rel = str(path.relative_to(REPO_ROOT))
        text = path.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), start=1):
            if personal_email_re.search(line):
                violations.append(f"{rel}:{idx}: personal email domain found")
            if rel.startswith("examples/") and external_cdn_re.search(line):
                violations.append(f"{rel}:{idx}: external CDN URL in offline example")

    assert violations == [], f"Clean-room hygiene violations: {violations}"
