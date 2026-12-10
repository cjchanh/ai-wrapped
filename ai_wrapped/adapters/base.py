"""Shared base class and stdlib IO helpers for all ai-wrapped adapters."""

from __future__ import annotations

import datetime as _dt
import io
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
from abc import ABC, abstractmethod
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ai_wrapped.schema import AdapterResult, TokenBucket, TokenEvent

MAX_JSONL_FILE_BYTES = 256 * 1024 * 1024  # 256 MiB raw file cap
MAX_DECOMPRESSED_BYTES = 512 * 1024 * 1024  # 512 MiB zstd stream cap

_MIN_PLAUSIBLE_YEAR = 2015
_MAX_PLAUSIBLE_YEAR = _dt.date.today().year + 2

_ISO_FRAC_RE = re.compile(r"(\.\d+)")
_ISO_COMPACT_TZ_RE = re.compile(r"([+-]\d{2})(\d{2})$")

# Canonical fixed vocabulary for opt-in prompt topic aggregation (never stores raw user text).
_PROMPT_TOPIC_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("debugging", re.compile(r"\b(?:bug|fix|error|fail|crash|traceback|exception|debug|broken|issue)\b", re.I)),
    ("testing", re.compile(r"\b(?:test|pytest|jest|vitest|unit\s+test|spec|assert|coverage|mock)\b", re.I)),
    ("refactor", re.compile(r"\b(?:refactor|clean\s*up|simplify|rename|extract|dedupe|restructure)\b", re.I)),
    ("architecture", re.compile(r"\b(?:architect|design|schema|contract|interface|pipeline|migration|plan)\b", re.I)),
    ("security", re.compile(r"\b(?:security|audit|auth|token|secret|privacy|redact|vuln|xss|inject|opsec)\b", re.I)),
    ("performance", re.compile(r"\b(?:perf|optimiz|latency|speed|fast|cache|memory|profile|benchmark)\b", re.I)),
    ("frontend", re.compile(r"\b(?:ui|css|html|svg|react|canvas|layout|button|chart|theme|component)\b", re.I)),
    ("backend", re.compile(r"\b(?:api|server|endpoint|database|sql|sqlite|query|cli|adapter|parser)\b", re.I)),
    ("git", re.compile(r"\b(?:git|commit|branch|merge|rebase|diff|pr|pull\s+request|release|tag)\b", re.I)),
    ("docs", re.compile(r"\b(?:doc|readme|changelog|guide|comment|explain|summarize|write\s+up)\b", re.I)),
    ("ops", re.compile(r"\b(?:deploy|docker|ci|github\s+action|build|package|install|env|config)\b", re.I)),
    ("data", re.compile(r"\b(?:csv|json|jsonl|export|import|metric|analytics|report|ledger|spend)\b", re.I)),
)

PROMPT_TOPIC_BUCKETS: frozenset[str] = frozenset(name for name, _ in _PROMPT_TOPIC_RULES) | {"general"}


def extract_prompt_topics(text: Any) -> list[str]:
    """Map prompt text to fixed coarse topic buckets. Never returns raw user text."""
    s = str(text or "").strip()
    if not s:
        return []
    sample = s[:2000]
    matched: list[str] = []
    for bucket, pat in _PROMPT_TOPIC_RULES:
        if pat.search(sample):
            matched.append(bucket)
            if len(matched) >= 3:
                break
    return matched or ["general"]


def safe_float(value: Any, default: float | None = None) -> float | None:
    """Convert value to a finite float, rejecting booleans, NaN, and Infinity."""
    if value is None or isinstance(value, bool):
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(out):
        return default
    return out


def quote_sqlite_ident(name: str) -> str:
    """Safely double-quote a SQLite table or column identifier."""
    return '"' + str(name).replace('"', '""') + '"'


def _plausible_date(year: int) -> bool:
    return _MIN_PLAUSIBLE_YEAR <= year <= _MAX_PLAUSIBLE_YEAR


def _normalize_iso_for_py310(text: str) -> str:
    """Normalize ISO-8601 strings so Python 3.10 datetime.fromisoformat handles Z/ns/+HHMM."""
    norm = text.strip()
    if norm.endswith(("Z", "z")):
        norm = norm[:-1] + "+00:00"
    norm = _ISO_COMPACT_TZ_RE.sub(r"\1:\2", norm)

    def _fix_frac(match: re.Match[str]) -> str:
        digits = match.group(1)[1:]
        if len(digits) > 6:
            return "." + digits[:6]
        if len(digits) in (3, 6):
            return "." + digits
        return "." + digits.ljust(6, "0")

    return _ISO_FRAC_RE.sub(_fix_frac, norm, count=1)


def parse_timestamp(value: Any) -> tuple[str, int | None, float | None]:
    """Parse ISO-8601 string or Unix s/ms/us/ns epoch into (YYYY-MM-DD, hour, epoch_sec)."""
    if value is None or value == "" or isinstance(value, bool):
        return ("", None, None)

    if isinstance(value, (int, float)):
        ts = float(value)
        if not math.isfinite(ts) or ts <= 0:
            return ("", None, None)
        # Normalize ns / us / ms -> s
        if ts > 1e17:
            ts /= 1e9
        elif ts > 1e14:
            ts /= 1e6
        elif ts > 1e11:
            ts /= 1e3
        # Reject tiny implausible epochs (e.g. 1 -> 1970) before creating datetime
        if ts < 1_420_070_400.0:  # 2015-01-01T00:00:00Z
            return ("", None, None)
        try:
            dt = _dt.datetime.fromtimestamp(ts).astimezone()
            if not _plausible_date(dt.year):
                return ("", None, None)
            return (dt.strftime("%Y-%m-%d"), dt.hour, ts)
        except (OverflowError, OSError, ValueError):
            return ("", None, None)

    text = str(value).strip()
    if not text:
        return ("", None, None)

    # Numeric string
    try:
        num = float(text)
        return parse_timestamp(num)
    except ValueError:
        pass

    # Date-only string YYYY-MM-DD
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            d = _dt.date.fromisoformat(text)
            if not _plausible_date(d.year):
                return ("", None, None)
            dt = _dt.datetime(d.year, d.month, d.day)
            return (text, None, dt.timestamp())
        except ValueError:
            return ("", None, None)

    # ISO-8601 (normalized for Python 3.10 compatibility)
    norm = _normalize_iso_for_py310(text)
    try:
        dt = _dt.datetime.fromisoformat(norm)
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        if not _plausible_date(dt.year):
            return ("", None, None)
        return (dt.strftime("%Y-%m-%d"), dt.hour, dt.timestamp())
    except ValueError:
        # Strict validated fallback to leading YYYY-MM-DD
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            candidate = text[:10]
            try:
                d = _dt.date.fromisoformat(candidate)
                if _plausible_date(d.year):
                    return (candidate, None, None)
            except ValueError:
                return ("", None, None)
        return ("", None, None)


def in_date_range(day: str, since: str | None, until: str | None) -> bool:
    if not day:
        return False
    if since and day < since:
        return False
    if until and day > until:
        return False
    return True


@contextmanager
def open_sqlite_ro(path: Path) -> Iterator[sqlite3.Connection]:
    """Open SQLite read-only with properly percent-encoded URI and query_only pragma."""
    resolved = path.resolve(strict=True)
    uri = f"{resolved.as_uri()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only = ON")
        yield con
    finally:
        con.close()


def iter_jsonl(
    path: Path,
    warnings: list[str] | None = None,
    max_file_bytes: int = MAX_JSONL_FILE_BYTES,
) -> Iterator[dict[str, Any]]:
    """Stream JSON objects from a .jsonl or .jsonl.zst file using stdlib with graceful fallback."""
    try:
        size = path.stat().st_size
        if max_file_bytes > 0 and size > max_file_bytes:
            if warnings is not None:
                warnings.append(f"skipped_oversize:{path.name}")
            return
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"unreadable:{path.name}:{exc.__class__.__name__}")
        return

    suffix = path.suffix.lower()
    if suffix == ".zst":
        yield from _iter_jsonl_zst(path, warnings=warnings)
        return

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        yield obj
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        if warnings is not None:
            warnings.append(f"unreadable:{path.name}:{exc.__class__.__name__}")


def _iter_jsonl_zst(
    path: Path,
    warnings: list[str] | None = None,
    max_decompressed_bytes: int = MAX_DECOMPRESSED_BYTES,
) -> Iterator[dict[str, Any]]:
    seen_bytes = 0
    hit_limit = False

    def _stream_lines(handle: Iterator[str]) -> Iterator[dict[str, Any]]:
        nonlocal seen_bytes, hit_limit
        for line in handle:
            seen_bytes += len(line)
            if max_decompressed_bytes > 0 and seen_bytes > max_decompressed_bytes:
                hit_limit = True
                if warnings is not None:
                    warnings.append(f"zstd_limit_exceeded:{path.name}")
                return
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    yield obj
            except json.JSONDecodeError:
                continue

    # 1. Python 3.14+ stdlib compression.zstd
    try:
        from compression import zstd as _stdlib_zstd  # type: ignore[import-not-found]

        with _stdlib_zstd.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            yield from _stream_lines(fh)
        return
    except ImportError:
        pass
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"zstd_error:{path.name}:{exc.__class__.__name__}")
        return

    # 2. Optional zstandard package
    try:
        import zstandard as _zstd_pkg  # type: ignore[import-not-found]

        dctx = _zstd_pkg.ZstdDecompressor()
        with path.open("rb") as raw, dctx.stream_reader(raw) as reader:
            text_stream = io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
            yield from _stream_lines(text_stream)
        return
    except ImportError:
        pass
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"zstd_pkg_error:{path.name}:{exc.__class__.__name__}")
        return

    # 3. Subprocess fallback via `zstd -dc` with guaranteed cleanup
    zstd_bin = shutil.which("zstd")
    if not zstd_bin:
        if warnings is not None:
            warnings.append(f"zstd_unavailable:{path.name}")
        return
    proc: subprocess.Popen[str] | None = None
    completed_stream = False
    try:
        proc = subprocess.Popen(
            [zstd_bin, "-dc", "--", str(path.resolve())],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        yield from _stream_lines(proc.stdout)
        completed_stream = True
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"zstd_cli_error:{path.name}:{exc.__class__.__name__}")
    finally:
        if proc is not None:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except OSError:
                pass
            if completed_stream and not hit_limit:
                try:
                    rc = proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        rc = proc.wait(timeout=5)
                    except Exception:
                        rc = 0
                except Exception:
                    rc = 0
                if rc != 0 and warnings is not None:
                    warnings.append(f"zstd_cli_exit:{path.name}:rc={rc}")
            else:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass


def safe_workspace_name(raw: str | None) -> str:
    """Return a clean short workspace name from a raw path or encoded dir slug."""
    if not raw:
        return ""
    cleaned = str(raw).strip().rstrip("/\\")
    if not cleaned:
        return ""
    base = os.path.basename(cleaned)
    return base or cleaned


def accumulate_event(result: AdapterResult, event: TokenEvent) -> None:
    """Record a normalized TokenEvent into AdapterResult rollups."""
    result.events.append(event)
    if event.day:
        bucket = result.daily_tokens.setdefault(event.day, TokenBucket())
        bucket.add_counts(
            input_tokens=event.input_tokens,
            output_tokens=event.output_tokens,
            cache_read_tokens=event.cache_read_tokens,
            cache_write_tokens=event.cache_write_tokens,
            reasoning_tokens=event.reasoning_tokens,
        )
    if event.hour is not None and 0 <= event.hour <= 23:
        result.hourly_tokens[event.hour] = result.hourly_tokens.get(event.hour, 0) + event.total_tokens
    model_key = (event.model or "unknown").strip() or "unknown"
    mbucket = result.models.setdefault(model_key, TokenBucket())
    mbucket.add_counts(
        input_tokens=event.input_tokens,
        output_tokens=event.output_tokens,
        cache_read_tokens=event.cache_read_tokens,
        cache_write_tokens=event.cache_write_tokens,
        reasoning_tokens=event.reasoning_tokens,
    )


class BaseAdapter(ABC):
    """Contract implemented by every AI coding agent adapter."""

    name: str = ""
    display_name: str = ""
    category: str = "cli"  # "cli" | "ide" | "orchestrator" | "upstream" | "generic"
    stability: str = "experimental"  # "supported" | "experimental"
    description: str = ""

    @abstractmethod
    def default_paths(self, home: Path | None = None) -> list[Path]:
        """Return candidate default paths on disk for this agent."""

    def detect(self, home: Path | None = None, extra_paths: list[Path] | None = None) -> list[Path]:
        """Return existing paths on disk for this agent."""
        found: list[Path] = []
        seen: set[str] = set()
        candidates = list(self.default_paths(home=home))
        if extra_paths:
            candidates.extend(extra_paths)
        for p in candidates:
            try:
                expanded = p.expanduser()
                if expanded.exists():
                    key = str(expanded.resolve())
                    if key not in seen:
                        seen.add(key)
                        found.append(expanded)
            except OSError:
                continue
        return found

    @abstractmethod
    def scan(
        self,
        since: str | None = None,
        until: str | None = None,
        home: Path | None = None,
        extra_paths: list[Path] | None = None,
        include_prompts: bool = False,
    ) -> AdapterResult:
        """Scan local artifacts and return normalized token, session, and tool metrics."""
