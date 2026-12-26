"""Local ACP v1 agent for a trusted editor, scoped to one operator-selected workspace."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import acp
from acp import schema as s

from .core.agent import Agent
from .core.session import Session


class EditorAgent:
    def __init__(self, cfg):
        self.cfg = replace(cfg, mcp_servers=[], policy=replace(
            cfg.policy, read_outside_workspace="deny", write_outside_workspace="deny"))
        self.sessions = {}
        self.running = {}
        self.ready = False

    def on_connect(self, conn):
        self.conn = conn

    async def initialize(self, protocol_version, **kwargs):
        if protocol_version < 1:
            raise acp.RequestError.invalid_params()
        self.ready = True
        return s.InitializeResponse(protocol_version=1, agent_capabilities=s.AgentCapabilities(),
                                    agent_info=s.Implementation(name="argo", version="0.1.0"))

    async def new_session(self, cwd, mcp_servers=None, additional_directories=None, system_prompt=None, **kwargs):
        if (not self.ready or not Path(cwd).is_absolute() or Path(cwd).resolve() != self.cfg.workspace.resolve()
                or mcp_servers or additional_directories or system_prompt):
            raise acp.RequestError.invalid_params()
        session = Session.create(self.cfg)
        self.sessions[session.id] = (session, [])
        return s.NewSessionResponse(session_id=session.id)

    async def prompt(self, session_id, prompt, **kwargs):
        if (session_id not in self.sessions or session_id in self.running
                or not all(isinstance(block, s.TextContentBlock) for block in prompt)):
            raise acp.RequestError.invalid_params()
        text = "\n".join(block.text for block in prompt).strip()
        if not text:
            raise acp.RequestError.invalid_params()
        job = asyncio.create_task(self._turn(session_id, text))
        self.running[session_id] = job
        try:
            return await job
        except asyncio.CancelledError:
            return s.PromptResponse(stop_reason="cancelled")
        except Exception:
            raise acp.RequestError.internal_error() from None
        finally:
            self.running.pop(session_id, None)

    async def _turn(self, sid, text):
        session, previous = self.sessions[sid]
        emitted = False

        async def emit(text):
            nonlocal emitted
            emitted = True
            await self.conn.session_update(session_id=sid, update=s.AgentMessageChunk(
                content=s.TextContentBlock(text=text)))

        async def delta(chunk):
            if chunk.text:
                await emit(chunk.text)

        root = self.cfg.data_dir / "acp" / sid
        root.mkdir(parents=True, exist_ok=True)
        scoped = replace(self.cfg, project_root=root)
        async with Agent(scoped, on_delta=delta, allow_tools={"read_file", "list_dir", "search_history"}) as agent:
            agent.messages = list(previous)
            result = await agent.run(text, session=session, continue_conversation=True, stream=True)
            if result.stop_reason != "final":
                raise RuntimeError("Incomplete turn")
            if not emitted:
                await emit(result.output)
            self.sessions[sid] = (session, agent.messages)
        return s.PromptResponse(stop_reason="end_turn")

    async def cancel(self, session_id, **kwargs):
        if job := self.running.get(session_id):
            job.cancel()


async def serve(cfg):
    agent = EditorAgent(cfg)
    try:
        await acp.run_agent(agent)
    finally:
        jobs = list(agent.running.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
