"""Context engineering: budgeting, microcompaction, structured compaction, context resets.

Three escalating mechanisms, matching what works in frontier harnesses:

1. Microcompaction - replace old, large tool outputs with a short digest + spool pointer.
2. Compaction       - summarize the oldest span into a structured STATE block in place
                      (preserves continuity, keeps one agent).
3. Context reset    - write a handoff artifact and start a fresh window with it
                      (fixes "context anxiety" and long-horizon drift; costs a handoff).

The system prompt and tool schemas stay byte-stable at the front to maximize
prompt-cache hits; context is append-only until compaction.
"""
from __future__ import annotations

from collections import Counter
import json
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Sequence

from .tokens import estimate_message, estimate_messages, estimate_tokens
from .types import Message, ToolCall

SUMMARY_PROMPT = """You are compacting the conversation history of an autonomous agent so it can keep working.

Write a dense, structured state document that preserves everything needed to continue the task:
1. GOAL & CONSTRAINTS: the user's actual request, acceptance criteria, explicit preferences.
2. PROGRESS: what has been completed and verified (with file paths / commands).
3. KEY FINDINGS: important facts, data, decisions, and why (include numbers, names, URLs).
4. FILES & ARTIFACTS: every file created/modified and what it contains.
5. TOOLS & ENVIRONMENT: relevant commands, APIs, credentials *names* (never values), quirks.
6. OPEN ISSUES: errors, blockers, failed attempts (do not repeat them), and next steps.
7. USER PREFERENCES: anything the user asked for about style, format, or behavior.

Rules:
- Be specific and information-dense; this replaces the raw history.
- Preserve exact identifiers, paths, numbers, and quotes that matter.
- Do not invent. Mark uncertain items as unverified.
- Output markdown only, no preamble.

CONVERSATION:
{history}
"""

SUMMARY_PROMPT_IDENTIFIERS = """You are compacting an autonomous agent's history. The next agent must be able to
answer exact-value questions, so preserving identifiers is the top priority.

Write:
1. GOAL & CONSTRAINTS (verbatim user request).
2. ONE BULLET PER TOOL RESULT: tool name, arguments, and every raw identifier in the result
   (paths, ids, hashes, numbers, URLs, version strings) copied exactly, even if it looks noisy.
3. PROGRESS / FILES / OPEN ISSUES / NEXT STEPS.

Rules:
- Never paraphrase or round an identifier; copy it character for character.
- Drop prose filler, keep facts.
- Output markdown only.

CONVERSATION:
{history}"""

SUMMARY_PROMPT_EXTRACT = """Extract a raw fact list from this agent history. One line per tool call/result:
`<tool>(<args>) -> <all identifiers and exact values from the result>`.
Do not compress, do not omit numbers or ids. Markdown bullets only.

CONVERSATION:
{history}"""

SUMMARY_PROMPT_TWOPASS = """You are compressing an agent's history into a state document. A raw fact extraction is
provided below; merge it into a dense, non-redundant state document.

1. GOAL & CONSTRAINTS.
2. PROGRESS (files/commands).
3. KEY FACTS: every identifier, path, number and URL from the extraction that could matter later.
4. OPEN ISSUES & NEXT STEPS.

Rules: never drop an identifier; do not invent; markdown only.

RAW FACTS:
{facts}

CONVERSATION TAIL:
{history}"""


def summary_prompt(cfg: Any, history: str, facts: str = "") -> str:
    variant = str(getattr(cfg, "summary_prompt_variant", "default") or "default")
    if variant == "identifiers":
        return SUMMARY_PROMPT_IDENTIFIERS.format(history=history)
    if variant == "twopass":
        return SUMMARY_PROMPT_TWOPASS.format(history=history, facts=facts)
    return SUMMARY_PROMPT.format(history=history)


FACT_LINE_RE = re.compile(r"^\s{0,4}([A-Za-z][A-Za-z0-9_.\-/ ]{0,47})\s*(?::|=)\s*(\S.{0,160})$", re.M)
URL_RE = re.compile(r"https?://[^\s)<>\"']+")
# Identifiers that appear in running prose rather than `key: value` lines. The live 36-step benchmark lost
# checkpoint ids ("Checkpoint id T03-613ad6") because the ledger only matched key/value lines; these patterns
# generalize that case to UUIDs, commit hashes and emails (all paraphrased away by narrative summaries).
IDENTIFIER_RES = [
    re.compile(r"\b[A-Z][A-Z0-9]{0,7}[-_][0-9a-fA-F]{4,32}\b"),      # T03-613ad6, REQ-9f2c11
    re.compile(r"\b[A-Z]{2,8}-\d{2,8}\b"),                          # ticket ids: ENG-1042
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
    re.compile(r"\b(?:sha|commit|rev(?:ision)?)[:=\s]+([0-9a-f]{7,40})\b", re.I),
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b"),
]
MAX_IDENTIFIERS = 60
FACT_LEDGER_CHARS = 6000


_ASSIGNMENT = re.compile(r"([A-Za-z][\w.-]{0,47})\s*[:=]\s*(-?\d+(?:\.\d+)?|(?:/|\./|\.\./)\S{1,160})")
_SUCCESS = re.compile(r"Tool #(\d{1,2}):\s*(?:success|succeeded|passed)\.?", re.I)
HISTORY_LIMIT = 60


def check_summary(summary: str, messages: Sequence[Message]) -> tuple[str, int]:
    """Flag exact contradictions, never interpolate source text into a warning."""
    assignments: dict[str, list[str]] = {}
    errors = []
    for m in messages[-HISTORY_LIMIT:]:
        if m.role == "tool":
            errors.append(m.tool_error)
        elif m.role == "user":
            for line in (m.content or "").splitlines():
                if match := _ASSIGNMENT.fullmatch(line.strip()):
                    key, value = match.groups()
                    assignments.setdefault(key, []).append(value)
    count = 0
    lines = summary.splitlines(keepends=True)
    for i, line in enumerate(lines):
        claim = re.sub(r"^[-*] +", "", line.strip())
        warning = ""
        if match := _ASSIGNMENT.fullmatch(claim):
            key, value = match.groups()
            values = assignments.get(key, [])
            if values and value != values[-1] and value in values:
                warning = "stale user value"
        elif match := _SUCCESS.fullmatch(claim):
            number = int(match[1])
            if 1 <= number <= len(errors) and errors[number - 1] is True:
                warning = "recorded tool failure"
        if warning:
            lines[i] = f"[Verify {warning}] " + line
            count += 1
            if count == 8:
                break
    return "".join(lines), count


def extract_fact_lines(messages: Sequence[Message], limit_chars: int = FACT_LEDGER_CHARS) -> str:
    """Pull verbatim key/value facts out of untrusted tool output before summarization.

    Narrative summaries paraphrase and drop identifiers (measured: compaction cut fact recall from
    12/12 to 2/12). Keeping the raw ``key: value`` lines, newest-wins and bounded, restores the
    details at a fraction of the space. See benchmarks/context_bench.py.
    """
    seen: dict[str, str] = {}
    order: list[str] = []
    for msg in messages:
        if msg.role not in ("tool", "user") or not msg.content:
            continue
        for key, value in FACT_LINE_RE.findall(msg.content):
            key = " ".join(key.split())
            if len(key) < 2 or value.lstrip().startswith(("//", "#")):
                continue
            norm = key.casefold()
            if norm not in seen:
                order.append(norm)
            seen[norm] = f"{key}: {value.strip()}"
        for url in URL_RE.findall(msg.content):
            norm = "url:" + url
            if norm not in seen:
                order.append(norm)
            seen[norm] = f"URL: {url}"
        for pattern in IDENTIFIER_RES:
            for match in pattern.findall(msg.content):
                value = match if isinstance(match, str) else match[0]
                if len(value) < 5 or value.casefold() in seen:
                    continue
                norm = "id:" + value.casefold()
                if norm not in seen:
                    order.append(norm)
                seen[norm] = f"ID: {value}"
        if len(order) > MAX_IDENTIFIERS * 4:  # bound scanning memory on huge tool dumps
            order = order[-MAX_IDENTIFIERS * 4:]
    lines: list[str] = []
    used = 0
    for norm in reversed(order):
        line = seen[norm]
        if used + len(line) + 3 > limit_chars:
            continue
        lines.append(f"- {line}")
        used += len(line) + 3
    lines.reverse()
    return "\n".join(lines)

HANDOFF_PROMPT = """Create a handoff briefing for a FRESH agent instance that will continue this task with an empty context window.

It must be self-contained and actionable:
- The goal and acceptance criteria.
- What is done and verified vs. what is assumed.
- Exact state: files, commands, servers, data locations, branch names.
- Next 3-10 concrete steps, ordered.
- Pitfalls already discovered and how to avoid them.
- Anything the user said about preferences or constraints.

Output markdown only. Be concise but complete. An agent with no prior context must be able to continue immediately.

STATE SUMMARY:
{summary}

RECENT MESSAGES:
{recent}
"""


@dataclass
class ContextStats:
    compactions: int = 0
    resets: int = 0
    microcompactions: int = 0
    truncated_chars: int = 0
    peak_tokens: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ContextUsage:
    system: int
    tool_schemas: int | None
    conversation: int
    tool_results: int

    @property
    def total(self) -> int:
        return self.system + (self.tool_schemas or 0) + self.conversation + self.tool_results


def estimate_context_usage(messages: Sequence[Message], tool_tokens: int | None) -> ContextUsage:
    """Estimate the model-visible transcript, grouped by its role in the request."""
    system = conversation = tool_results = 0
    for message in messages:
        if message.internal:
            continue
        tokens = estimate_message(message, include_reasoning=False)
        if message.role == "system":
            system += tokens
        elif message.role == "tool":
            tool_results += tokens
        else:
            conversation += tokens
    return ContextUsage(system, tool_tokens, conversation, tool_results)


class ContextManager:
    def __init__(self, cfg: Any, context_window: int | None = None, llm: Any = None,
                 events: Any = None):
        self.cfg = cfg
        self.context_window = context_window or cfg.models.context_window
        self.llm = llm
        self.events = events
        self.stats = ContextStats()
        self.criteria = ""
        self.reserve_output = cfg.models.max_output_tokens
        self.tool_tokens = 0
        self._last_usage: int | None = None
        self._last_usage_messages: int | None = None
        self._last_activity = time.time()
        self._compact_failures = 0
        self._compact_disabled = False
        self._compact_insufficient = False
        self._compact_after = 0  # tokens right after the last successful compaction (hysteresis)
        self._ineffective_compactions = 0
        self.cache_evictions = 0

    def budget(self) -> int:
        return max(4096, self.context_window - self.reserve_output)

    def compaction_threshold(self) -> int:
        """Token count that triggers compaction.

        Config keeps a fraction of the window, but never less headroom than ``compact_reserve_tokens``
        below the window, so a summary is always requested before the provider rejects the prompt.
        """
        budget = self.budget()
        reserve = getattr(self.cfg, "compact_reserve_tokens", 13_000)
        by_fraction = int(budget * self.cfg.compaction_threshold)
        by_reserve = budget - reserve
        if by_reserve <= 0:
            return by_fraction
        return max(1024, min(by_fraction, by_reserve))

    def tokens(self, messages: Sequence[Message]) -> int:
        # Calibrate against the provider's count for the last prompt, then add the messages appended
        # since that call (assistant turn + tool results). Returning the raw prompt count alone
        # under-reports by a full turn, so compaction fires late and can overflow the window.
        if (self._last_usage is not None and self._last_usage_messages is not None
                and self._last_usage_messages <= len(messages)):
            appended = messages[self._last_usage_messages:]
            return self._last_usage + estimate_messages(appended)
        return estimate_messages(messages) + self.tool_tokens

    def observe_usage(self, prompt_tokens: int, message_count: int) -> None:
        if prompt_tokens:
            self._last_usage = prompt_tokens
            self._last_usage_messages = max(0, int(message_count))
            self.stats.peak_tokens = max(self.stats.peak_tokens, prompt_tokens)

    def reset_usage(self) -> None:
        self._last_usage = None
        self._last_usage_messages = None

    def _replace_tool_content(self, message: Message, index: int, content: str) -> None:
        # Estimate only the change to content already counted by the provider.
        # Appended results are estimated from their current content in tokens().
        if (self._last_usage is not None and self._last_usage_messages is not None
                and index < self._last_usage_messages):
            savings = estimate_tokens(message.content) - estimate_tokens(content)
            self._last_usage = max(0, self._last_usage - savings)
        message.content = content

    def _emit(self, kind: str, **data: Any) -> None:
        if self.events:
            self.events.emit(kind, **data)

    def _spill(self, content: str, label: str) -> Path:
        d = Path(self.cfg.spool_dir)
        d.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", prefix=f"ctx_{label}_", suffix=".txt", dir=d,
                                encoding="utf-8", errors="replace", delete=False) as spool:
            spool.write(content)
            return Path(spool.name)

    # ------------------------------------------------------------ microcompact
    def evict_cached_prefix(self, messages: list[Message], now: float | None = None) -> int:
        """Clear old tool results once the prompt cache is certainly cold.

        Mirrors Claude Code's time-based microcompact: the server cache TTL is one hour, so after a
        longer idle gap the prefix will be rewritten regardless. Shrinking it first saves input tokens.
        """
        if not getattr(self.cfg, "time_based_microcompact", True):
            return 0
        gap = (now or time.time()) - self._last_activity
        if gap < float(getattr(self.cfg, "microcompact_gap_minutes", 60.0)) * 60:
            return 0
        keep = int(getattr(self.cfg, "microcompact_keep_recent", 5))
        tool_idx = [i for i, m in enumerate(messages) if m.role == "tool"]
        stale = tool_idx[:-keep] if keep else tool_idx
        changed = 0
        for i in stale:
            msg = messages[i]
            if msg.content and msg.content != "[Old tool result content cleared]":
                self._replace_tool_content(msg, i, "[Old tool result content cleared]")
                changed += 1
        if changed:
            self.cache_evictions += changed
            self._emit("context_cache_eviction", cleared=changed, gap_minutes=round(gap / 60, 1))
        return changed

    def _prune_repeated_reads(self, messages: list[Message], keep: int, limit: int) -> int:
        """Keep the last identical success. Never use a shortened result as evidence."""
        calls = Counter(tc.id for m in messages for tc in m.tool_calls)
        results = Counter(m.tool_call_id for m in messages if m.role == "tool")
        reads = {}
        latest = {}
        changed = 0
        marker = "[Repeated read_file result omitted. Identical output retained later.]"
        for index, msg in enumerate(messages):
            if msg.internal:
                continue
            if msg.role == "assistant":
                for tc in msg.tool_calls:
                    if (tc.name == "read_file" and tc.id and calls[tc.id] == results[tc.id] == 1
                            and isinstance(tc.args().get("path"), str)):
                        reads[tc.id] = tc.arguments
            if msg.role != "tool" or msg.name != "read_file" or msg.tool_call_id not in reads:
                continue
            key = reads[msg.tool_call_id]
            previous = latest.pop(key, None)
            if (msg.tool_error is not False or msg.images or not msg.content
                    or not 160 <= len(msg.content) <= limit or "elided during compaction" in msg.content):
                continue
            latest[key] = index
            if previous is None or previous >= len(messages) - keep:
                continue
            old = messages[previous]
            if old.content == msg.content and estimate_tokens(marker) < estimate_tokens(msg.content):
                self._replace_tool_content(old, previous, marker)
                changed += 1
        return changed

    def microcompact(self, messages: list[Message], keep_recent: int | None = None,
                     limit: int = 1400) -> int:
        if keep_recent is None:
            keep_recent = 8
        changed = 0
        if getattr(self.cfg, "compact_repeated_reads", False):
            changed = self._prune_repeated_reads(messages, keep_recent, limit)
            if changed:
                self._emit("context_repeated_reads", replaced=changed)
        for index, msg in enumerate(messages[:-keep_recent]):
            if msg.role == "tool" and msg.content and len(msg.content) > limit:
                spilled = len(msg.content) - limit
                path = self._spill(msg.content, "tool")
                content = (msg.content[: int(limit * 0.7)] +
                           f"\n\n[... {spilled:,} chars elided during compaction; full output: {path} ...]\n\n" +
                           msg.content[-int(limit * 0.2):])
                self._replace_tool_content(msg, index, content)
                self.stats.truncated_chars += spilled
                changed += 1
            elif msg.role == "assistant" and msg.reasoning and len(msg.reasoning) > 4000:
                msg.reasoning = msg.reasoning[:2000] + "\n…[reasoning elided]"
                changed += 1
        # drop stale reasoning entirely (not sent to provider, but reclaims memory)
        for msg in messages[:-2]:
            if msg.role == "assistant":
                msg.reasoning = None
        self.stats.microcompactions += changed
        if changed:
            self._emit("context_microcompact", replaced=changed)
        return changed

    def question_anchor(self, head: Sequence[Message], limit: int = 4000) -> str:
        """Return the verbatim user question(s) that a summary must not paraphrase away.

        Query-anchored summarization: the head is about to be replaced by a narrative summary,
        and summaries drop exact wording. Re-injecting the original ask (first user turn in the
        head) plus the latest user turn keeps the *question* itself verbatim. Bounded by ``limit``
        chars so a long protocol cannot crowd out the ledger. Off unless
        ``cfg.compact_reinject_question`` is set; see benchmarks/question_anchor.py.
        """
        if not getattr(self.cfg, "compact_reinject_question", False):
            return ""
        users = [m for m in head if m.role == "user" and (m.content or "").strip()]
        if not users:
            return ""
        picked: list[str] = []
        for m in (users[0], users[-1]):
            text = (m.content or "").strip()
            if text and text not in picked:
                picked.append(text)
        return "\n\n".join(text[:limit] for text in picked)

    # ------------------------------------------------------------- compaction
    @staticmethod
    def _tool_safe_cut(messages: Sequence[Message], start: int) -> int:
        """Move a tail boundary back to include the call that produced its first tool result."""
        if start < len(messages) and messages[start].role == "tool":
            first_result = start
            while first_result > 0 and messages[first_result - 1].role == "tool":
                first_result -= 1
            if first_result > 0 and messages[first_result - 1].tool_calls:
                return first_result - 1
        return start

    def _summary_source(self, messages: list[Message]) -> list[Message]:
        """Keep the explicit user block out of generated system summaries and fact ledgers."""
        if not self.criteria:
            return messages
        source = []
        for msg in messages:
            if msg.role == "user" and (msg.content or "").startswith(self.criteria):
                remaining = msg.content[len(self.criteria):].lstrip()
                if not remaining:
                    continue
                msg = replace(msg, content=remaining)
            source.append(msg)
        return source

    def _retain_criteria(self, tail: list[Message]) -> list[Message]:
        # Keep delegated requirements at user authority, outside system summaries.
        if self.criteria and not any(m.role == "user" and (m.content or "").startswith(self.criteria) for m in tail):
            return [Message(role="user", content=self.criteria), *tail]
        return tail

    async def compact(self, messages: list[Message], keep_recent_tokens: int | None = None, *,
                      min_tail_messages: int = 0, require_shrink: bool = False) -> list[Message]:
        keep_recent_tokens = keep_recent_tokens or self.cfg.keep_recent_tokens
        if not self.llm or len(messages) < 4:
            return messages
        # split: system(s) + oldest span to summarize + recent tail
        sys_msgs = [m for m in messages if m.role == "system"]
        convo = [m for m in messages if m.role != "system"]
        tokens = 0
        cut = len(convo)
        while cut:
            t = estimate_message(convo[cut - 1])
            if tokens + t > keep_recent_tokens and cut < len(convo):
                break
            cut -= 1
            tokens += t
        cut = self._tool_safe_cut(convo, min(cut, max(0, len(convo) - min_tail_messages)))
        head, tail = convo[:cut], convo[cut:]
        # Summarizing a 1-2 message head costs a full summary call and buys almost nothing; require a
        # substantive span. This prevents the live-run churn where every turn re-summarized 2 messages.
        if len(head) < int(getattr(self.cfg, "compact_min_head_messages", 3)):
            self._compact_insufficient = True
            return messages
        head = self._summary_source(head)
        check = getattr(self.cfg, "compact_check_evidence", False)
        history = self._render_history(head, evidence=check)
        variant = str(getattr(self.cfg, "summary_prompt_variant", "default") or "default")
        cheap = getattr(self.cfg, "cheap_model", "") or None
        route = self._utility_route()
        facts_pass = ""
        try:
            if variant == "twopass":
                extract = await self.llm.chat(
                    [Message(role="user", content=SUMMARY_PROMPT_EXTRACT.format(history=history[:120_000]))],
                    tools=None, temperature=0.1,
                    max_tokens=min(3000, self.cfg.models.max_output_tokens), model=cheap, **route)
                facts_pass = (extract.message.content or "").strip()
            prompt = summary_prompt(self.cfg, history[:120_000], facts=facts_pass[:40_000])
            if check:
                prompt += ("\nFor changed settings give the latest key=value on its own line. "
                           "Report tool outcomes on separate lines as Tool #N: succeeded or Tool #N: failed "
                           "using only numbered results with known status.")
            resp = await self.llm.chat([Message(role="user", content=prompt)],
                                       tools=None, temperature=0.1,
                                       max_tokens=min(4000, self.cfg.models.max_output_tokens),
                                       model=cheap, **route)
            summary = (resp.message.content or "").strip()
        except Exception:
            summary = ""
        if not summary:
            return messages
        summary, warnings = check_summary(summary, head) if check else (summary, 0)
        facts = extract_fact_lines(head) if getattr(self.cfg, "compact_fact_ledger", True) else ""
        question = self.question_anchor(head)
        block_text = "<compacted_context>\nThe earlier part of this session was compacted."
        if question:
            block_text += ("\n\nTASK / QUESTION (verbatim; answer this exactly, do not paraphrase):\n"
                           + question)
            self._emit("context_question_anchor", chars=len(question))
        block_text += "\n\nState summary:\n\n" + summary
        if facts:
            block_text += ("\n\nVERBATIM FACTS (extracted before summarization; authoritative "
                           "for exact values):\n" + facts)
            self._emit("context_fact_ledger", lines=facts.count("\n") + 1, chars=len(facts))
        block_text += "\n</compacted_context>"
        block = Message(role="system", content=block_text)
        new_messages = sys_msgs[:1] + [block] + sys_msgs[1:] + self._retain_criteria(tail)
        if require_shrink and self._visible_size(new_messages) >= self._visible_size(messages):
            return messages
        self.reset_usage()
        if warnings:
            self._emit("context_summary_conflict", count=warnings)
        self.stats.compactions += 1
        self.stats.history.append({"type": "compaction", "summarized_messages": len(head),
                                   "summary_chars": len(summary), "ts": time.time()})
        self._emit("context_compacted", summarized=len(head), kept=len(tail), chars=len(summary))
        return new_messages

    @staticmethod
    def _visible_size(messages: Sequence[Message]) -> int:
        return sum(len(json.dumps(message.to_openai(), ensure_ascii=False))
                   for message in messages if not message.internal)

    async def recover_overflow(self, messages: list[Message]) -> list[Message]:
        """Shrink the rejected prompt while preserving the latest complete tool exchange."""
        if not getattr(self.cfg, "compaction_enabled", True):
            return messages
        before = self._visible_size(messages)
        latest_call = next((i for i in range(len(messages) - 1, -1, -1)
                            if messages[i].role == "assistant" and messages[i].tool_calls), len(messages))
        keep = max(1, len(messages) - latest_call)
        pruned = [replace(message) for message in messages]
        try:
            self.microcompact(pruned, keep_recent=keep, limit=900)
        except OSError:
            return messages
        finally:
            self.reset_usage()
        shrank = self._visible_size(pruned) < before
        candidate = pruned if shrank else messages
        if not self._compact_disabled and (not shrank or self.tokens(candidate) >= self.compaction_threshold()):
            min_tail = sum(message.role != "system" for message in messages[latest_call:])
            candidate = await self.compact(candidate, min(1_200, self.cfg.keep_recent_tokens),
                                           min_tail_messages=min_tail, require_shrink=True)
        after = self._visible_size(candidate)
        if after >= before:
            return messages
        self._compact_after = self.tokens(candidate)
        self._emit("context_overflow_shrunk", before_chars=before, after_chars=after)
        return candidate

    # ---------------------------------------------------------------- reset
    def _utility_route(self) -> dict[str, Any]:
        if "utility" in getattr(self.cfg, "roles", {}):
            return {"role": "utility", "route_events": self.events}
        return {}

    async def make_handoff(self, messages: list[Message], state_summary: str = "") -> tuple[str, list[Message]]:
        convo = [m for m in messages if m.role != "system"]
        source = self._summary_source(convo)
        recent = self._render_history(source[-12:])[:30_000]
        prompt = HANDOFF_PROMPT.format(summary=state_summary[:4000] or "(see recent messages)", recent=recent)
        try:
            resp = await self.llm.chat([Message(role="user", content=prompt)], tools=None,
                                       temperature=0.1, max_tokens=min(3000, self.cfg.models.max_output_tokens),
                                       model=getattr(self.cfg, "cheap_model", "") or None, **self._utility_route())
            handoff = (resp.message.content or "").strip()
        except Exception:
            handoff = ""
        if not handoff:
            handoff = state_summary or "Continue the task from the recent messages."
        facts = extract_fact_lines(source) if getattr(self.cfg, "compact_fact_ledger", True) else ""
        if facts:
            handoff += ("\n\n## VERBATIM FACTS (authoritative; copied from raw history, do not paraphrase)\n"
                        + facts)
        summary = handoff
        if self.criteria:
            handoff += "\n\n" + self.criteria
        directory = Path(self.cfg.session_dir)
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", prefix="handoff_", suffix=".md", dir=directory,
                                encoding="utf-8", delete=False) as artifact:
            artifact.write(handoff)
            path = Path(artifact.name)
        keep = convo[self._tool_safe_cut(convo, max(0, len(convo) - 4)):]
        note = Message(role="system", content=(
            "<handoff>\nYou are continuing a task in a fresh context window. "
            f"A full handoff was written to {path}. Read it with read_file if you need details.\n\n"
            + summary + "\n</handoff>"))
        self.stats.resets += 1
        self.stats.history.append({"type": "reset", "handoff": str(path), "ts": time.time()})
        self._emit("context_reset", handoff=str(path))
        return handoff, [note] + self._retain_criteria(keep)

    # ---------------------------------------------------------------- policy
    async def manage(self, messages: list[Message], state_summary: str = "") -> list[Message]:
        if not getattr(self.cfg, "compaction_enabled", True):
            return messages
        limit = self.budget()
        threshold = self.compaction_threshold()
        self.evict_cached_prefix(messages)
        tokens = self.tokens(messages)
        growth = int(getattr(self.cfg, "compact_min_growth_tokens", 1200))
        over_budget = tokens >= limit  # hard ceiling: act even inside the hysteresis window
        rearm = max(threshold, self._compact_after + growth)
        if not over_budget and tokens < rearm:
            self._last_activity = time.time()
            return messages
        # 1) reclaim space cheaply
        self.microcompact(messages)
        tokens = self.tokens(messages)
        if tokens < threshold:
            self._last_activity = time.time()
            return messages
        if self._compact_disabled:
            self._last_activity = time.time()
            return messages
        # 2) summarize in place (bounded retries: a failing summary must not burn a call every turn)
        before = messages
        self._compact_insufficient = False
        messages = await self.compact(messages)
        if messages is before and tokens >= limit and not self._compact_insufficient:
            # still full and nothing summarized: shrink the retained tail before giving up
            messages = await self.compact(before, keep_recent_tokens=max(600, int(self.cfg.keep_recent_tokens // 2)))
        if messages is before:
            if not self._compact_insufficient:  # a real failure (empty summary), not "nothing to compact"
                self._compact_failures += 1
                if self._compact_failures >= int(getattr(self.cfg, "compact_max_failures", 3)):
                    self._compact_disabled = True
                    self._emit("context_compact_disabled", failures=self._compact_failures)
        else:
            self._compact_failures = 0
            self._compact_after = estimate_messages(messages) + self.tool_tokens
            if self._compact_after >= threshold:
                # Compaction did not get below the trigger: one more is fine, endless churn is not.
                self._ineffective_compactions += 1
                if self._ineffective_compactions >= 2:
                    self._compact_disabled = True
                    self._emit("context_compact_ineffective", after=self._compact_after, threshold=threshold)
            else:
                self._ineffective_compactions = 0
        tokens = self.tokens(messages)
        # 3) Reset is a last resort: only when the prompt is still above the hard budget after compaction.
        # The live 12k run reset whenever the prompt crossed reset_threshold — including turns where compaction
        # was deliberately deferred by hysteresis — and that discarded recall.
        if tokens > limit:
            _handoff, tail = await self.make_handoff(messages, state_summary)
            system = [m for m in messages if m.role == "system"][:1]
            messages = system + tail
            self.reset_usage()
        self._last_activity = time.time()
        return messages

    # -------------------------------------------------------------- rendering
    def _render_history(self, messages: Sequence[Message], limit: int = HISTORY_LIMIT, *,
                        evidence: bool = False) -> str:
        number = 0
        lines: list[str] = []
        for m in messages[-limit:]:
            if m.role == "tool":
                body = (m.content or "")[:1200]
                number += 1
                tag = ""
                if evidence:
                    status = {True: "failed", False: "succeeded", None: "unknown"}[m.tool_error]
                    tag = f" #{number} ({status})"
                lines.append(f"TOOL{tag}[{m.name or m.tool_call_id}]: {body}")
            elif m.role == "assistant":
                if m.content:
                    lines.append(f"ASSISTANT: {m.content[:1600]}")
                for tc in m.tool_calls:
                    args = tc.arguments[:400]
                    lines.append(f"ASSISTANT->TOOL_CALL {tc.name}({args})")
            else:
                lines.append(f"{m.role.upper()}: {(m.content or '')[:1600]}")
        return "\n".join(lines)
