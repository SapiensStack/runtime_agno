from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta

from agno.tools.mcp import MCPTools
from opentelemetry.instrumentation.utils import suppress_instrumentation
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from agent.mcp_context import current_sabio_client, current_source_header, current_sources
from agent.source_context import encode_source_contexts, fetch_source_contexts


class SourceSession:
    def __init__(self, session, contexts):
        self.session = session
        self.contexts = contexts

    def __getattr__(self, name):
        return getattr(self.session, name)

    async def call_tool(self, name, arguments=None, **kwargs):
        if self.contexts:
            kwargs["meta"] = {**(kwargs.get("meta") or {}), "x-source-contexts": self.contexts}
            if len(self.contexts) == 1:
                kwargs["meta"]["x-source-user-id"] = self.contexts[0]["user"]["id"]
                kwargs["meta"]["x-source-message-id"] = self.contexts[0]["messageId"]
        return await self.session.call_tool(name, arguments, **kwargs)


class SourceMCPTools(MCPTools):
    async def _connect(self) -> None:
        """HTTP 只在启动时发现工具，避免将传输层的取消作用域留在主任务中。"""
        if self.transport not in ("sse", "streamable-http") or not self.header_provider:
            return await super()._connect()
        if self.initialized:
            return
        async with self.get_temporary_session_for_run() as session:
            self.session = session
            try:
                await self.build_tools()
            finally:
                self.session = None
        self._initialized = True

    def should_use_temporary_run_session(self, run_context=None):
        return self.transport in (None, "stdio") or bool(self.header_provider)

    @asynccontextmanager
    async def get_temporary_session_for_run(self, run_context=None, agent=None, team=None):
        with suppress_instrumentation():
            contexts = await fetch_source_contexts(
                current_sabio_client.get(),
                current_sources.get() or {},
            )
            header_token = current_source_header.set(encode_source_contexts(contexts) if contexts else "")
            try:
                if self.transport in (None, "stdio"):
                    yield SourceSession(self.session, contexts)
                elif self.transport == "streamable-http":
                    headers = self._call_header_provider(run_context=run_context, agent=agent, team=team)
                    async with self._streamable_http_session(headers) as session:
                        yield session
                else:
                    async with super().get_temporary_session_for_run(
                        run_context=run_context, agent=agent, team=team,
                    ) as session:
                        yield session
            finally:
                current_source_header.reset(header_token)

    @asynccontextmanager
    async def _streamable_http_session(self, headers):
        async with AsyncExitStack() as stack:
            client = await stack.enter_async_context(create_mcp_http_client(headers=headers))
            streams = await stack.enter_async_context(streamable_http_client(self.url, http_client=client))
            session = await stack.enter_async_context(ClientSession(
                streams[0], streams[1], read_timeout_seconds=timedelta(seconds=self.timeout_seconds),
            ))
            await session.initialize()
            yield session
