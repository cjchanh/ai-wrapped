"""Local git repository discovery and commit/churn/language analytics.

Pure Python stdlib implementation. Uses list-argv subprocess calls (never
``shell=True``), deduplicates linked worktrees and commits by
``(canonical_repo, sha)``, and never stores personal email addresses.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

from ai_wrapped.adapters.base import in_date_range, parse_timestamp
from ai_wrapped.schema import CommitRecord

# Directories skipped while walking for git repositories.
SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".cache",
        ".next",
        ".nuxt",
        "target",
        "dist",
        "build",
        "out",
        "vendor",
        "Pods",
        "DerivedData",
        ".gradle",
        ".idea",
        ".vscode",
    }
)

# 50+ language mappings spanning 80+ file extensions.
EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".pyx": "Python",
    ".rs": "Rust",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".go": "Go",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".swift": "Swift",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".hh": "C++",
    ".hxx": "C++",
    ".cs": "C#",
    ".rb": "Ruby",
    ".rake": "Ruby",
    ".php": "PHP",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".fish": "Shell",
    ".ps1": "PowerShell",
    ".psm1": "PowerShell",
    ".sql": "SQL",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sass": "CSS",
    ".less": "CSS",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".astro": "Astro",
    ".md": "Markdown",
    ".mdx": "Markdown",
    ".rst": "reStructuredText",
    ".adoc": "AsciiDoc",
    ".tex": "LaTeX",
    ".typ": "Typst",
    ".json": "JSON",
    ".jsonc": "JSON",
    ".jsonl": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".xml": "XML",
    ".plist": "XML",
    ".ini": "Config",
    ".cfg": "Config",
    ".conf": "Config",
    ".tf": "Terraform",
    ".tfvars": "Terraform",
    ".hcl": "HCL",
    ".dockerfile": "Dockerfile",
    ".mk": "Makefile",
    ".cmake": "CMake",
    ".nix": "Nix",
    ".lua": "Lua",
    ".r": "R",
    ".rmd": "R",
    ".jl": "Julia",
    ".scala": "Scala",
    ".sc": "Scala",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".erl": "Erlang",
    ".hrl": "Erlang",
    ".hs": "Haskell",
    ".ml": "OCaml",
    ".mli": "OCaml",
    ".clj": "Clojure",
    ".cljs": "Clojure",
    ".cljc": "Clojure",
    ".zig": "Zig",
    ".dart": "Dart",
    ".sol": "Solidity",
    ".proto": "Protobuf",
    ".graphql": "GraphQL",
    ".gql": "GraphQL",
    ".svg": "SVG",
    ".asm": "Assembly",
    ".s": "Assembly",
    ".m": "Objective-C",
    ".mm": "Objective-C",
    ".pl": "Perl",
    ".pm": "Perl",
    ".groovy": "Groovy",
    ".gradle": "Groovy",
    ".v": "Verilog",
    ".sv": "SystemVerilog",
    ".nim": "Nim",
    ".cr": "Crystal",
    ".fs": "F#",
    ".fsx": "F#",
    ".vb": "Visual Basic",
    ".bat": "Batch",
    ".cmd": "Batch",
}

SPECIAL_FILENAME_LANGUAGE: dict[str, str] = {
    "dockerfile": "Dockerfile",
    "makefile": "Makefile",
    "gnumakefile": "Makefile",
    "cmakelists.txt": "CMake",
    "justfile": "Just",
    "jenkinsfile": "Groovy",
    "vagrantfile": "Ruby",
    "gemfile": "Ruby",
    "rakefile": "Ruby",
    "podfile": "Ruby",
    "brewfile": "Ruby",
    "build": "Starlark",
    "build.bazel": "Starlark",
    "workspace": "Starlark",
}

DOCS_EXTENSIONS: frozenset[str] = frozenset(
    {".md", ".mdx", ".rst", ".txt", ".adoc", ".tex", ".typ", ".org"}
)

CONFIG_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".json",
        ".jsonc",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".xml",
        ".plist",
        ".lock",
        ".properties",
        ".env",
        ".dockerfile",
        ".tf",
        ".tfvars",
        ".hcl",
        ".nix",
        ".mk",
        ".cmake",
    }
)

CONFIG_FILENAMES: frozenset[str] = frozenset(
    {
        "dockerfile",
        "makefile",
        "gnumakefile",
        "justfile",
        "cmakelists.txt",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "pyproject.toml",
        "cargo.toml",
        "cargo.lock",
        "go.mod",
        "go.sum",
        "uv.lock",
        "poetry.lock",
        "pipfile",
        "pipfile.lock",
        "gemfile",
        "gemfile.lock",
        "composer.json",
        "composer.lock",
        ".gitignore",
        ".gitattributes",
        ".dockerignore",
        ".editorconfig",
        ".npmrc",
        ".prettierrc",
        ".eslintrc",
    }
)

_RENAME_BRACE_RE = re.compile(r"\{([^{}]*?) => ([^{}]*?)\}")
_TEST_FILE_RE = re.compile(
    r"(?:^test_.*|_test\.[^./]+$|\.test\.[^./]+$|\.spec\.[^./]+$|test\.[^./]+$|spec\.[^./]+$|^conftest\.py$)",
    re.IGNORECASE,
)
_DOCS_FILE_RE = re.compile(
    r"^(?:readme|changelog|changes|history|license|licence|contributing|authors|notice|security|code_of_conduct)(?:\.[^.]+)?$",
    re.IGNORECASE,
)

COMMIT_SIZE_BUCKETS: tuple[tuple[str, int | None], ...] = (
    ("micro", 10),
    ("small", 50),
    ("medium", 250),
    ("large", 1000),
    ("mega", None),
)


def _normalize_numstat_path(raw_path: str) -> str:
    """Resolve git --numstat rename syntax to the destination file path."""
    path = raw_path.strip()
    if " => " in path:
        if "{" in path and "}" in path:
            path = _RENAME_BRACE_RE.sub(r"\2", path)
        else:
            path = path.split(" => ", 1)[1].strip()
    return path.replace("//", "/")


def classify_file_language(file_path: str) -> str:
    """Map a relative file path to a human-readable programming language."""
    norm = _normalize_numstat_path(file_path)
    base = os.path.basename(norm)
    base_lower = base.lower()
    if base_lower in SPECIAL_FILENAME_LANGUAGE:
        return SPECIAL_FILENAME_LANGUAGE[base_lower]
    if base_lower.startswith("dockerfile."):
        return "Dockerfile"
    _, ext = os.path.splitext(base_lower)
    if ext in EXTENSION_LANGUAGE_MAP:
        return EXTENSION_LANGUAGE_MAP[ext]
    return "Other"


def classify_file_role(file_path: str) -> str:
    """Classify a file path into 'test', 'docs', 'config', or 'code'."""
    norm = _normalize_numstat_path(file_path).replace("\\", "/")
    parts = [p.lower() for p in norm.split("/") if p]
    if not parts:
        return "code"

    base_lower = parts[-1]
    dir_parts = set(parts[:-1])
    _, ext = os.path.splitext(base_lower)

    # 1. Docs check (README/CHANGELOG/docs folder/doc extensions)
    if _DOCS_FILE_RE.match(base_lower) or ext in DOCS_EXTENSIONS:
        return "docs"
    if dir_parts & {"docs", "doc", "documentation", "wiki"} and ext not in {
        ".py",
        ".ts",
        ".js",
        ".rs",
        ".go",
        ".java",
    }:
        return "docs"

    # 2. Test check
    if dir_parts & {"tests", "test", "__tests__", "spec", "specs", "e2e", "testdata", "fixtures"}:
        return "test"
    if _TEST_FILE_RE.match(base_lower):
        return "test"

    # 3. Config / build / CI / lockfiles check
    if base_lower in CONFIG_FILENAMES or base_lower.startswith("dockerfile."):
        return "config"
    if base_lower.startswith("requirements") and ext == ".txt":
        return "config"
    if ".github" in dir_parts or ".gitlab" in dir_parts or ".circleci" in dir_parts:
        return "config"
    if ext in CONFIG_EXTENSIONS:
        return "config"
    if base_lower.startswith(".") and ext == "":
        return "config"

    return "code"


def classify_commit_size(total_lines: int) -> str:
    """Classify commit size bucket from total changed lines (added + deleted)."""
    n = max(0, int(total_lines))
    for name, upper in COMMIT_SIZE_BUCKETS:
        if upper is None or n <= upper:
            return name
    return "mega"


def _resolve_canonical_repo(repo_path: Path, timeout_sec: int = 10) -> tuple[str, str]:
    """Return (canonical_key, display_name) deduplicating git worktrees."""
    try:
        proc = subprocess.run(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "-C",
                str(repo_path),
                "rev-parse",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode == 0:
            raw_common = proc.stdout.strip()
            if raw_common:
                common_path = Path(raw_common)
                if not common_path.is_absolute():
                    common_path = (repo_path / common_path).resolve()
                else:
                    common_path = common_path.resolve()
                # If common dir is ".../my-repo/.git", parent is "my-repo"
                if common_path.name == ".git" and common_path.parent.name:
                    display = common_path.parent.name
                else:
                    display = common_path.name.removesuffix(".git") or repo_path.name
                return (str(common_path), display)
    except (OSError, subprocess.SubprocessError):
        pass

    resolved = repo_path.resolve()
    return (str(resolved), resolved.name or str(resolved))


def discover_git_repos(roots: Sequence[str | Path], max_depth: int = 4) -> list[Path]:
    """Discover git repositories (including worktrees) under user-supplied roots.

    Returns resolved repository working-tree paths sorted deterministically.
    """
    found: list[Path] = []
    seen_paths: set[str] = set()
    depth_limit = max(0, int(max_depth))

    for raw_root in roots:
        root = Path(raw_root).expanduser()
        if not root.exists() or not root.is_dir():
            continue
        try:
            root_resolved = root.resolve()
        except OSError:
            continue

        # Iterative BFS/DFS respecting max_depth cleanly.
        stack: list[tuple[Path, int]] = [(root_resolved, 0)]
        while stack:
            current, depth = stack.pop()
            git_marker = current / ".git"
            if git_marker.exists():
                key = str(current)
                if key not in seen_paths:
                    seen_paths.add(key)
                    found.append(current)
                # Do not descend inside a discovered git repository by default
                # unless submodules sit deeper? Usually stopping at repo root avoids
                # scanning huge source trees and matches standard repo discovery.
                continue

            if depth >= depth_limit:
                continue

            try:
                entries = sorted(current.iterdir(), key=lambda p: p.name)
            except OSError:
                continue

            for entry in entries:
                if not entry.is_dir() or entry.is_symlink():
                    continue
                if entry.name in SKIP_DIRS or entry.name.startswith("."):
                    continue
                stack.append((entry, depth + 1))

    found.sort(key=lambda p: str(p))
    return found


def _shift_day(day: str, delta_days: int) -> str | None:
    try:
        dt = _dt.date.fromisoformat(day) + _dt.timedelta(days=delta_days)
        return dt.isoformat()
    except ValueError:
        return None


def scan_repo_commits(
    repo_path: str | Path,
    since: str | None = None,
    until: str | None = None,
    author: str | None = None,
    repo_name: str | None = None,
    timeout_sec: int = 45,
    no_merges: bool = False,
) -> list[CommitRecord]:
    """Run ``git log --numstat`` on one repository and parse CommitRecords."""
    path = Path(repo_path).expanduser().resolve()
    if not (path / ".git").exists():
        return []

    if repo_name is None:
        _, repo_name = _resolve_canonical_repo(path)

    cmd: list[str] = [
        "git",
        "-c",
        "log.showSignature=false",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "diff.external=",
        "-c",
        "diff.textconv=false",
        "-C",
        str(path),
        "log",
        "--no-show-signature",
        "--no-ext-diff",
        "--no-textconv",
        "--no-notes",
        "--numstat",
        "--date=iso-strict",
        "--format=%x00%H%x1f%aI%x1f%s%x00",
    ]
    if no_merges:
        cmd.append("--no-merges")
    if since:
        # 1-day buffer for timezone safety; exact filtering applied in Python.
        buf_since = _shift_day(since, -1) or since
        cmd.append(f"--since={buf_since}T00:00:00")
    if until:
        buf_until = _shift_day(until, 1) or until
        cmd.append(f"--until={buf_until}T23:59:59")
    if author:
        cmd.append(f"--author={author}")

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []

    if proc.returncode != 0 or not proc.stdout:
        return []

    raw_out = proc.stdout.decode("utf-8", errors="replace")
    commits: list[CommitRecord] = []
    # Git commit objects forbid NUL (\x00), so pairs of NUL chunks cleanly separate
    # [commit_header] from [numstat_body] with zero subject-injection risk.
    chunks = raw_out.split("\x00")
    for idx in range(1, len(chunks), 2):
        header = chunks[idx]
        body = chunks[idx + 1] if (idx + 1) < len(chunks) else ""
        parts = header.split("\x1f", 2)
        if len(parts) < 2:
            continue

        sha = parts[0].strip()
        iso_date = parts[1].strip()
        subject = "".join(ch if ord(ch) >= 32 else " " for ch in (parts[2] if len(parts) > 2 else "")).strip()

        day, hour, _ = parse_timestamp(iso_date)
        if not day:
            continue
        if (since or until) and not in_date_range(day, since, until):
            continue

        added_total = 0
        deleted_total = 0
        files_changed = 0
        languages: dict[str, int] = defaultdict(int)
        code_lines = 0
        test_lines = 0
        docs_lines = 0

        for stat_line in body.split("\n"):
            stat_line = stat_line.strip()
            if not stat_line or "\t" not in stat_line:
                continue
            cols = stat_line.split("\t", 2)
            if len(cols) != 3:
                continue
            add_s, del_s, file_path = cols
            files_changed += 1
            if add_s == "-" or del_s == "-":
                # Binary file
                continue
            try:
                add_n = max(0, int(add_s))
                del_n = max(0, int(del_s))
            except ValueError:
                continue

            churn = add_n + del_n
            added_total += add_n
            deleted_total += del_n

            lang = classify_file_language(file_path)
            if churn > 0:
                languages[lang] += churn

            role = classify_file_role(file_path)
            if role == "test":
                test_lines += churn
            elif role == "docs":
                docs_lines += churn
            elif role == "code":
                code_lines += churn
            # config lines are implicitly total_churn - (code + test + docs)

        commits.append(
            CommitRecord(
                repo=repo_name,
                sha=sha,
                day=day,
                hour=hour if hour is not None else 0,
                subject=subject,
                lines_added=added_total,
                lines_deleted=deleted_total,
                files_changed=files_changed,
                languages=dict(languages),
                test_lines=test_lines,
                docs_lines=docs_lines,
                code_lines=code_lines,
            )
        )

    return commits


def collect_git_commits(
    roots: Sequence[str | Path],
    since: str | None = None,
    until: str | None = None,
    author: str | None = None,
    max_depth: int = 4,
    timeout_sec: int = 45,
    no_merges: bool = False,
) -> tuple[list[CommitRecord], list[str]]:
    """Discover repos under ``roots`` and return deduplicated CommitRecords + warnings."""
    repo_paths = discover_git_repos(roots, max_depth=max_depth)
    seen_commits: set[tuple[str, str]] = set()
    commits: list[CommitRecord] = []
    warnings: list[str] = []

    for repo_path in repo_paths:
        canonical_key, display_name = _resolve_canonical_repo(repo_path)
        try:
            repo_commits = scan_repo_commits(
                repo_path=repo_path,
                since=since,
                until=until,
                author=author,
                repo_name=display_name,
                timeout_sec=timeout_sec,
                no_merges=no_merges,
            )
        except Exception as exc:  # pragma: no cover - defensive
            warnings.append(f"git_scan_error:{display_name}:{exc.__class__.__name__}")
            continue

        for rec in repo_commits:
            dedupe_key = (canonical_key, rec.sha)
            if dedupe_key in seen_commits:
                continue
            seen_commits.add(dedupe_key)
            commits.append(rec)

    commits.sort(key=lambda c: (c.day, c.hour, c.repo, c.sha))
    return commits, warnings


def _compute_streaks(sorted_days: Sequence[str]) -> tuple[int, str | None, str | None]:
    """Return (longest_streak_days, start_day, end_day) from sorted unique ISO dates."""
    if not sorted_days:
        return (0, None, None)

    best_len = 0
    best_start: str | None = None
    best_end: str | None = None

    cur_len = 0
    cur_start: str | None = None
    prev_date: _dt.date | None = None

    for day_s in sorted_days:
        try:
            d = _dt.date.fromisoformat(day_s)
        except ValueError:
            continue
        if prev_date is not None and (d - prev_date).days == 1:
            cur_len += 1
        else:
            cur_len = 1
            cur_start = day_s
        prev_date = d
        if cur_len > best_len:
            best_len = cur_len
            best_start = cur_start
            best_end = day_s

    return (best_len, best_start, best_end)


def _iso_week_key(day: str) -> str:
    try:
        iso = _dt.date.fromisoformat(day).isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    except ValueError:
        return ""


def summarize_commits(
    commits: Sequence[CommitRecord],
    warnings: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Aggregate deduplicated CommitRecords into full git analytics summary."""
    # Deduplicate defensively even when called directly with raw CommitRecords.
    seen: set[tuple[str, str]] = set()
    unique_commits: list[CommitRecord] = []
    for c in commits:
        key = (c.repo, c.sha)
        if c.sha and key in seen:
            continue
        if c.sha:
            seen.add(key)
        unique_commits.append(c)

    total_commits = len(unique_commits)
    lines_added = 0
    lines_deleted = 0
    files_changed = 0
    lang_totals: Counter[str] = Counter()
    code_lines = 0
    test_lines = 0
    docs_lines = 0
    config_lines = 0

    size_counts: Counter[str] = Counter()
    daily: dict[str, dict[str, int]] = {}
    weekly: dict[str, dict[str, Any]] = {}
    hourly: dict[int, int] = {h: 0 for h in range(24)}

    repo_acc: dict[str, dict[str, Any]] = {}

    for c in unique_commits:
        lines_added += max(0, c.lines_added)
        lines_deleted += max(0, c.lines_deleted)
        files_changed += max(0, c.files_changed)
        commit_churn = max(0, c.lines_added) + max(0, c.lines_deleted)

        for lang, count in c.languages.items():
            if count > 0:
                lang_totals[lang] += count

        c_code = max(0, c.code_lines)
        c_test = max(0, c.test_lines)
        c_docs = max(0, c.docs_lines)
        explicit_sum = c_code + c_test + c_docs
        if explicit_sum == 0 and commit_churn > 0 and c.languages:
            # Fallback if CommitRecord was built manually with languages only.
            c_code = commit_churn
            c_cfg = 0
        else:
            c_cfg = max(0, commit_churn - explicit_sum)

        code_lines += c_code
        test_lines += c_test
        docs_lines += c_docs
        config_lines += c_cfg

        size_counts[classify_commit_size(commit_churn)] += 1

        if 0 <= c.hour <= 23:
            hourly[c.hour] += 1

        if c.day:
            d_entry = daily.setdefault(
                c.day,
                {
                    "commits": 0,
                    "lines_added": 0,
                    "lines_deleted": 0,
                    "net_loc": 0,
                    "files_changed": 0,
                },
            )
            d_entry["commits"] += 1
            d_entry["lines_added"] += max(0, c.lines_added)
            d_entry["lines_deleted"] += max(0, c.lines_deleted)
            d_entry["net_loc"] = d_entry["lines_added"] - d_entry["lines_deleted"]
            d_entry["files_changed"] += max(0, c.files_changed)

            wk = _iso_week_key(c.day)
            if wk:
                w_entry = weekly.setdefault(
                    wk,
                    {
                        "commits": 0,
                        "lines_added": 0,
                        "lines_deleted": 0,
                        "net_loc": 0,
                        "_days": set(),
                    },
                )
                w_entry["commits"] += 1
                w_entry["lines_added"] += max(0, c.lines_added)
                w_entry["lines_deleted"] += max(0, c.lines_deleted)
                w_entry["net_loc"] = w_entry["lines_added"] - w_entry["lines_deleted"]
                w_entry["_days"].add(c.day)

        r_name = c.repo or "unknown"
        r = repo_acc.setdefault(
            r_name,
            {
                "commits": 0,
                "lines_added": 0,
                "lines_deleted": 0,
                "days": set(),
                "weeks": set(),
                "languages": Counter(),
            },
        )
        r["commits"] += 1
        r["lines_added"] += max(0, c.lines_added)
        r["lines_deleted"] += max(0, c.lines_deleted)
        if c.day:
            r["days"].add(c.day)
            wk = _iso_week_key(c.day)
            if wk:
                r["weeks"].add(wk)
        for lang, count in c.languages.items():
            if count > 0:
                r["languages"][lang] += count

    sorted_days = sorted(daily.keys())
    longest_streak, streak_start, streak_end = _compute_streaks(sorted_days)

    net_loc = lines_added - lines_deleted
    total_lines_changed = lines_added + lines_deleted
    churn_ratio = round(lines_deleted / max(1, lines_added), 4) if lines_added or lines_deleted else 0.0

    # Languages breakdown
    lang_sum = sum(lang_totals.values())
    languages_list = [
        {
            "language": lang,
            "lines": count,
            "share": round(count / lang_sum, 4) if lang_sum > 0 else 0.0,
        }
        for lang, count in lang_totals.most_common(20)
    ]

    # Code vs test vs docs vs config share
    role_total = code_lines + test_lines + docs_lines + config_lines
    work_split = {
        "code_lines": code_lines,
        "test_lines": test_lines,
        "docs_lines": docs_lines,
        "config_lines": config_lines,
        "code_share": round(code_lines / role_total, 4) if role_total > 0 else 0.0,
        "test_share": round(test_lines / role_total, 4) if role_total > 0 else 0.0,
        "docs_share": round(docs_lines / role_total, 4) if role_total > 0 else 0.0,
        "config_share": round(config_lines / role_total, 4) if role_total > 0 else 0.0,
    }

    # Commit-size histogram
    commit_size_histogram: dict[str, dict[str, Any]] = {}
    for bucket_name, _ in COMMIT_SIZE_BUCKETS:
        cnt = size_counts.get(bucket_name, 0)
        commit_size_histogram[bucket_name] = {
            "count": cnt,
            "share": round(cnt / total_commits, 4) if total_commits > 0 else 0.0,
        }

    # Repo lifecycle list
    repos_list: list[dict[str, Any]] = []
    sustained_count = 0
    burst_count = 0
    for r_name, r in repo_acc.items():
        r_days = sorted(r["days"])
        first_commit = r_days[0] if r_days else None
        last_commit = r_days[-1] if r_days else None
        if first_commit and last_commit:
            lifespan_days = (_dt.date.fromisoformat(last_commit) - _dt.date.fromisoformat(first_commit)).days + 1
        else:
            lifespan_days = 0
        active_weeks = len(r["weeks"])
        active_days_cnt = len(r_days)
        is_sustained = active_weeks >= 3 or (active_days_cnt >= 5 and lifespan_days >= 14)
        status = "sustained" if is_sustained else "burst"
        if is_sustained:
            sustained_count += 1
        else:
            burst_count += 1

        top_lang = r["languages"].most_common(1)[0][0] if r["languages"] else "Other"
        r_added = r["lines_added"]
        r_deleted = r["lines_deleted"]
        repos_list.append(
            {
                "repo": r_name,
                "commits": r["commits"],
                "active_days": active_days_cnt,
                "active_weeks": active_weeks,
                "first_commit": first_commit,
                "last_commit": last_commit,
                "lifespan_days": lifespan_days,
                "lines_added": r_added,
                "lines_deleted": r_deleted,
                "net_loc": r_added - r_deleted,
                "churn_ratio": round(r_deleted / max(1, r_added), 4) if (r_added or r_deleted) else 0.0,
                "top_language": top_lang,
                "status": status,
            }
        )

    repos_list.sort(key=lambda item: (-item["commits"], -item["lines_added"], item["repo"]))

    # Finalize weekly dict (replace internal set with active_days count)
    weekly_out: dict[str, dict[str, int]] = {}
    for wk in sorted(weekly.keys()):
        w_raw = weekly[wk]
        weekly_out[wk] = {
            "commits": w_raw["commits"],
            "lines_added": w_raw["lines_added"],
            "lines_deleted": w_raw["lines_deleted"],
            "net_loc": w_raw["net_loc"],
            "active_days": len(w_raw["_days"]),
        }

    # Busiest commit day
    busiest_day: dict[str, Any] | None = None
    if daily:
        top_day_key, top_day_val = max(
            daily.items(), key=lambda kv: (kv[1]["commits"], kv[1]["lines_added"])
        )
        busiest_day = {"day": top_day_key, **top_day_val}

    return {
        "total_commits": total_commits,
        "repo_count": len(repos_list),
        "active_commit_days": len(sorted_days),
        "longest_commit_streak": longest_streak,
        "longest_commit_streak_start": streak_start,
        "longest_commit_streak_end": streak_end,
        "lines_added": lines_added,
        "lines_deleted": lines_deleted,
        "net_loc": net_loc,
        "total_lines_changed": total_lines_changed,
        "files_changed": files_changed,
        "churn_ratio": churn_ratio,
        "top_language": languages_list[0]["language"] if languages_list else None,
        "languages": languages_list,
        "work_split": work_split,
        "commit_size_histogram": commit_size_histogram,
        "sustained_repo_count": sustained_count,
        "burst_repo_count": burst_count,
        "repos": repos_list,
        "busiest_day": busiest_day,
        "daily": dict(sorted(daily.items())),
        "weekly": weekly_out,
        "hourly": hourly,
        "warnings": list(warnings) if warnings else [],
    }


def scan_git_repos(
    roots: Sequence[str | Path],
    since: str | None = None,
    until: str | None = None,
    author: str | None = None,
    max_depth: int = 4,
    timeout_sec: int = 45,
    no_merges: bool = False,
    include_commits: bool = False,
) -> dict[str, Any]:
    """Discover, scan, deduplicate, and summarize git repos under ``roots``."""
    commits, warnings = collect_git_commits(
        roots=roots,
        since=since,
        until=until,
        author=author,
        max_depth=max_depth,
        timeout_sec=timeout_sec,
        no_merges=no_merges,
    )
    summary = summarize_commits(commits, warnings=warnings)
    if include_commits:
        summary["commits"] = commits
    return summary
