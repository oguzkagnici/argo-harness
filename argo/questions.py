"""Connection-local clarification futures. Answers never grant tool permissions."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import time
import uuid

from .core.security import redact_text
from .core.types import ToolResult


@dataclass
class Question:
    owner: str
    project: str
    record: dict
    future: asyncio.Future[str]

    def active(self):
        return not self.future.done() and time.time() < self.record["expires_at"]


class Questions:
    def __init__(self, timeout: float):
        self.timeout = timeout
        self.pending: dict[str, Question] = {}

    def visible(self, owner, project=None):
        return [q.record for q in self.pending.values() if q.owner == owner and q.active()
                and (project is None or q.project == project)]

    def handler(self, owner, project):
        async def ask(ctx, question):
            if not isinstance(question, str) or not question.strip() or len(question) > 500:
                return ToolResult("Ask one nonempty question of at most 500 characters.", is_error=True)
            key = "q-" + uuid.uuid4().hex
            now = time.time()
            record = dict(id=key, project=project, session_id=ctx.session.id,
                          question=redact_text(question.strip()), created_at=now, expires_at=now + self.timeout)
            future = asyncio.get_running_loop().create_future()
            self.pending[key] = Question(owner, project, record, future)
            try:
                answer = await asyncio.wait_for(future, self.timeout)
                return ToolResult("User clarification (no tool authorization): " + answer)
            except TimeoutError:
                return ToolResult("Question expired without an answer. Do not assume consent.", is_error=True)
            finally:
                self.pending.pop(key, None)
        return ask

    def answer(self, key, owner, project, session_id, text):
        q = self.pending.get(key)
        if (not q or q.owner != owner or q.project != project
                or q.record["session_id"] != session_id or not q.active()):
            return False
        q.future.set_result(text.strip())
        return True


def register_question(reg, handler, timeout):
    reg.add("ask_user", "Ask one brief clarification when blocked on missing user input. "
            "Never request secrets or tool approval. Wait for the answer before acting.",
            {"type": "object", "properties": {"question": {"type": "string", "maxLength": 500}},
             "required": ["question"], "additionalProperties": False},
            handler, read_only=True, parallel_safe=False,
            timeout=timeout + 1)
