"""Adapter for Aider (.aider.chat.history.md and .aider.llm.history)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from ai_wrapped.adapters.base import (
    BaseAdapter,
    accumulate_event,
    in_date_range,
    parse_timestamp,
    safe_workspace_name,
)
from ai_wrapped.schema import AdapterResult, SessionRecord, TokenBucket, TokenEvent

_CHAT_START_RE = re.compile(
    r"^#\s+aider\s+chat\s+started\s+at\s+([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9:]+)?)",
    re.IGNORECASE,
)
_MODEL_RE = re.compile(
    r"^>\s*(?:Main\s+model|Model)\s*:\s*([^\s,]+)",
    re.IGNORECASE,
)
_TOKEN_LINE_RE = re.compile(r"^>\s*Tokens\s*:\s*(.+)$", re.IGNORECASE)
_TOKEN_PART_RE = re.compile(
    r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*([kKmM])?\s+(sent|received|cache\s+write|cache\s+hit)",
    re.IGNORECASE,
)
_COST_MSG_RE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)\s+message", re.IGNORECASE)
_LLM_TO_RE = re.compile(
    r"^TO\s+(\S+)\s+([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?)",
)

_TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("testing", ("test", "pytest", "unittest", "spec", "assert")),
    ("debugging", ("bug", "fix", "error", "traceback", "fail")),
    ("refactor", ("refactor", "clean", "simplify", "rename")),
    ("architecture", ("design", "architect", "schema", "api")),
    ("docs", ("readme", "docs", "document", "guide")),
    ("git", ("commit", "branch", "diff", "merge")),
)


def _extract_topics(text: str) -> list[str]:
    lowered = text.lower()
    return [topic for topic, words in _TOPIC_KEYWORDS if any(w in lowered for w in words)]


def _parse_scaled_int(num_str: str, suffix: str | None) -> int:
    try:
        val = float(num_str.replace(",", ""))
    except ValueError:
        return 0
    if suffix:
        s = suffix.lower()
        if s == "k":
            val *= 1_000.0
        elif s == "m":
            val *= 1_000_000.0
    return max(0, int(round(val)))


class AiderAdapter(BaseAdapter):
    """Parser for Aider chat history markdown and LLM history logs."""

    name = "aider"
    display_name = "Aider"
    category = "cli"
    stability = "supported"
    description = "Parses ~/.aider.chat.history.md, .aider.llm.history, and repo-level Aider history files via extra_paths."

    def default_paths(self, home: Path | None = None) -> list[Path]:
        base = home or Path.home()
        return [
            base / ".aider.chat.history.md",
            base / ".aider.llm.history",
        ]

    def _discover_files(self, detected: list[Path]) -> tuple[list[Path], list[Path]]:
        chat_files: list[Path] = []
        llm_files: list[Path] = []
        seen: set[str] = set()

        def _add(target: list[Path], p: Path) -> None:
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key not in seen:
                seen.add(key)
                target.append(p)

        for p in detected:
            if p.is_file():
                lname = p.name.lower()
                if "llm.history" in lname:
                    _add(llm_files, p)
                else:
                    _add(chat_files, p)
            elif p.is_dir():
                direct_chat = p / ".aider.chat.history.md"
                direct_llm = p / ".aider.llm.history"
                if direct_chat.is_file():
                    _add(chat_files, direct_chat)
                if direct_llm.is_file():
                    _add(llm_files, direct_llm)
                # Check immediate child repo directories when a workspace root is supplied
                try:
                    for child in sorted(p.iterdir()):
                        if not child.is_dir() or child.name.startswith("."):
                            continue
                        c_chat = child / ".aider.chat.history.md"
                        if c_chat.is_file():
                            _add(chat_files, c_chat)
                        c_llm = child / ".aider.llm.history"
                        if c_llm.is_file():
                            _add(llm_files, c_llm)
                except OSError:
                    continue

        return chat_files, llm_files

    def _parse_chat_history(
        self,
        path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
    ) -> tuple[list[SessionRecord], float]:
        sessions: list[SessionRecord] = []
        total_cost = 0.0
        date_filtered = bool(since or until)
        workspace = safe_workspace_name(str(path.parent))

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            result.warnings.append(f"aider_read_error:{path.name}:{exc.__class__.__name__}")
            return sessions, total_cost

        cur: dict[str, Any] | None = None
        in_user_prompt = False
        user_buf: list[str] = []
        session_idx = 0

        def _flush_prompt() -> None:
            nonlocal in_user_prompt, user_buf
            if cur is not None and in_user_prompt and user_buf:
                ptxt = "\n".join(user_buf).strip()
                if ptxt:
                    cur["message_count"] += 1
                    if include_prompts:
                        cur["prompt_lengths"].append(len(ptxt))
                        cur["prompt_topics"].update(_extract_topics(ptxt))
            in_user_prompt = False
            user_buf = []

        def _flush_session() -> None:
            nonlocal cur
            _flush_prompt()
            if cur is None:
                return
            if not date_filtered or in_date_range(cur["day"], since, until):
                tools: Counter[str] = cur["tools"]
                for tname, cnt in tools.items():
                    result.tool_counts[tname] = result.tool_counts.get(tname, 0) + cnt
                sessions.append(
                    SessionRecord(
                        agent=self.name,
                        session_id=cur["session_id"],
                        day=cur["day"],
                        hour=cur["hour"],
                        started_at=cur["started_at"],
                        model=cur["model"],
                        workspace=workspace,
                        message_count=cur["message_count"],
                        tool_call_count=sum(tools.values()),
                        tokens=cur["tokens"],
                        tool_counts=dict(tools),
                        prompt_lengths=cur["prompt_lengths"],
                        prompt_topics=sorted(cur["prompt_topics"]) if include_prompts else [],
                        error_count=cur["error_count"],
                    )
                )
            cur = None

        for raw_line in text.splitlines():
            line = raw_line.rstrip()
            m_start = _CHAT_START_RE.match(line)
            if m_start:
                _flush_session()
                session_idx += 1
                ts_str = m_start.group(1)
                day, hour, epoch = parse_timestamp(ts_str)
                cur = {
                    "session_id": f"aider-{workspace or 'home'}-{session_idx}-{day or 'unknown'}",
                    "day": day,
                    "hour": hour,
                    "started_at": epoch,
                    "model": "unknown",
                    "message_count": 0,
                    "tokens": TokenBucket(),
                    "tools": Counter(),
                    "prompt_lengths": [],
                    "prompt_topics": set(),
                    "error_count": 0,
                }
                continue

            if cur is None:
                continue

            if line.startswith("#### "):
                _flush_prompt()
                in_user_prompt = True
                user_buf = [line[5:]]
                continue

            if line.startswith(">"):
                _flush_prompt()
                m_mdl = _MODEL_RE.match(line)
                if m_mdl:
                    cur["model"] = m_mdl.group(1).strip()
                    continue

                m_tok = _TOKEN_LINE_RE.match(line)
                if m_tok:
                    body = m_tok.group(1)
                    sent = 0
                    recv = 0
                    c_write = 0
                    c_hit = 0
                    for num_s, suf, label in _TOKEN_PART_RE.findall(body):
                        val = _parse_scaled_int(num_s, suf)
                        lbl = " ".join(label.lower().split())
                        if lbl == "sent":
                            sent += val
                        elif lbl == "received":
                            recv += val
                        elif lbl == "cache write":
                            c_write += val
                        elif lbl == "cache hit":
                            c_hit += val
                    m_cost = _COST_MSG_RE.search(body)
                    ev_cost = float(m_cost.group(1)) if m_cost else None
                    cur["message_count"] += 1
                    if (sent + recv + c_write + c_hit > 0 or ev_cost is not None) and (
                        not date_filtered or in_date_range(cur["day"], since, until)
                    ):
                        ev = TokenEvent(
                            agent=self.name,
                            day=cur["day"],
                            hour=cur["hour"],
                            model=cur["model"],
                            session_id=cur["session_id"],
                            workspace=workspace,
                            input_tokens=sent,
                            output_tokens=recv,
                            cache_read_tokens=c_hit,
                            cache_write_tokens=c_write,
                            cost_usd=ev_cost,
                        )
                        accumulate_event(result, ev)
                        cur["tokens"].add_counts(sent, recv, c_hit, c_write, 0)
                        if ev_cost is not None:
                            total_cost += ev_cost
                    continue

                low = line.lower()
                if "applied edit to" in low or "wrote " in low:
                    cur["tools"]["edit_file"] += 1
                elif "committing " in low or "commit " in low and "git" in low:
                    cur["tools"]["git_commit"] += 1
                elif low.startswith("> run ") or "running " in low:
                    cur["tools"]["shell"] += 1
                elif low.startswith("> error") or low.startswith("> failed"):
                    cur["error_count"] += 1
                continue

            if in_user_prompt:
                if line == "" and user_buf:
                    _flush_prompt()
                else:
                    user_buf.append(line)

        _flush_session()
        return sessions, total_cost

    def _parse_llm_history(
        self,
        path: Path,
        result: AdapterResult,
        since: str | None,
        until: str | None,
        include_prompts: bool,
    ) -> tuple[list[SessionRecord], int]:
        sessions: list[SessionRecord] = []
        llm_requests = 0
        date_filtered = bool(since or until)
        workspace = safe_workspace_name(str(path.parent))

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            result.warnings.append(f"aider_llm_read_error:{path.name}:{exc.__class__.__name__}")
            return sessions, llm_requests

        # Group LLM history calls by (day, model)
        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        current_key: tuple[str, str] | None = None
        in_user = False
        user_buf: list[str] = []

        def _flush_user() -> None:
            nonlocal in_user, user_buf
            if current_key is not None and in_user and user_buf:
                ptxt = "\n".join(user_buf).strip()
                if ptxt and include_prompts:
                    rec = grouped[current_key]
                    rec["prompt_lengths"].append(len(ptxt))
                    rec["prompt_topics"].update(_extract_topics(ptxt))
            in_user = False
            user_buf = []

        for raw_line in text.splitlines():
            line = raw_line.rstrip()
            m_to = _LLM_TO_RE.match(line)
            if m_to:
                _flush_user()
                mdl = m_to.group(1).strip() or "unknown"
                day, hour, epoch = parse_timestamp(m_to.group(2))
                if date_filtered and not in_date_range(day, since, until):
                    current_key = None
                    continue
                llm_requests += 1
                key = (day or "unknown", mdl)
                current_key = key
                if key not in grouped:
                    grouped[key] = {
                        "day": day,
                        "hour": hour,
                        "min_ts": epoch,
                        "max_ts": epoch,
                        "model": mdl,
                        "messages": 0,
                        "prompt_lengths": [],
                        "prompt_topics": set(),
                    }
                else:
                    rec = grouped[key]
                    if epoch is not None:
                        if rec["min_ts"] is None or epoch < rec["min_ts"]:
                            rec["min_ts"] = epoch
                        if rec["max_ts"] is None or epoch > rec["max_ts"]:
                            rec["max_ts"] = epoch
                grouped[key]["messages"] += 1
                continue

            if current_key is None:
                continue

            if line == "USER":
                _flush_user()
                in_user = True
                user_buf = []
            elif line in ("ASSISTANT", "SYSTEM") or line.startswith("----"):
                _flush_user()
            elif in_user:
                user_buf.append(line)

        _flush_user()

        for (day, mdl), rec in sorted(grouped.items()):
            dur = (
                round(max(0.0, rec["max_ts"] - rec["min_ts"]), 3)
                if (rec["min_ts"] is not None and rec["max_ts"] is not None)
                else 0.0
            )
            sessions.append(
                SessionRecord(
                    agent=self.name,
                    session_id=f"aider-llm-{workspace or 'home'}-{day}-{mdl}",
                    day=rec["day"],
                    hour=rec["hour"],
                    started_at=rec["min_ts"],
                    ended_at=rec["max_ts"],
                    duration_sec=dur,
                    model=mdl,
                    workspace=workspace,
                    message_count=rec["messages"],
                    prompt_lengths=rec["prompt_lengths"],
                    prompt_topics=sorted(rec["prompt_topics"]) if include_prompts else [],
                )
            )

        return sessions, llm_requests

    def scan(
        self,
        since: str | None = None,
        until: str | None = None,
        home: Path | None = None,
        extra_paths: list[Path] | None = None,
        include_prompts: bool = False,
    ) -> AdapterResult:
        result = AdapterResult(
            agent=self.name,
            display_name=self.display_name,
            category=self.category,
            stability=self.stability,
            source_type="local",
        )
        detected = self.detect(home=home, extra_paths=extra_paths)
        chat_files, llm_files = self._discover_files(detected)
        if not chat_files and not llm_files:
            return result

        result.detected = True
        all_sessions: list[SessionRecord] = []
        total_cost = 0.0
        llm_requests = 0

        for cf in chat_files:
            result.source_paths.append(str(cf))
            slist, cost = self._parse_chat_history(cf, result, since, until, include_prompts)
            all_sessions.extend(slist)
            total_cost += cost

        for lf in llm_files:
            result.source_paths.append(str(lf))
            slist, reqs = self._parse_llm_history(lf, result, since, until, include_prompts)
            all_sessions.extend(slist)
            llm_requests += reqs

        result.sessions = sorted(
            all_sessions, key=lambda s: (s.day or "", s.started_at or 0.0, s.session_id)
        )
        result.extra_metrics = {
            "total_cost_usd": round(total_cost, 6),
            "chat_history_files": len(chat_files),
            "llm_history_files": len(llm_files),
            "llm_history_requests": llm_requests,
        }
        return result
