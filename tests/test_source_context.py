from __future__ import annotations

import asyncio
import base64
import json
import socket
import sys
import textwrap
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest

from agent import source_context
from agent.mcp_context import current_sabio_client, current_source_header, current_sources
from agent.mcp_debug import sanitize_headers
from agent.source_mcp import SourceMCPTools
from agno.tools.mcp import MCPTools


@pytest.mark.asyncio
async def test_fetch_partial_success_empty_credentials_and_safe_logs(monkeypatch, caplog):
    async def get_context(path, **options):
        user_id = path.split('/')[-2]
        if user_id == 'bad':
            raise Exception('secret-in-response')
        return {
            'user': {'id': user_id, 'name': '来源人', 'kind': 'person'},
            'credentials': {}, 'channelBindings': [{'channel': 'feishu', 'config': {'secret': 'test-only'}}],
        }

    client = AsyncMock()
    client.http_client.get.side_effect = get_context
    result = await source_context.fetch_source_contexts(client, {'bad': 'm1', 'good': 'm2'})
    assert [entry['messageId'] for entry in result] == ['m2']
    assert result[0]['credentials'] == {}
    assert client.http_client.get.await_count == 2
    assert 'secret-in-response' not in caplog.text
    encoded = source_context.encode_source_contexts(result)
    assert json.loads(base64.urlsafe_b64decode(encoded)) == result
    assert encoded.isascii()
    assert await source_context.fetch_source_contexts(client, {}) == []
    assert await source_context.fetch_source_contexts(None, {'good': 'm'}) == []


@pytest.mark.asyncio
async def test_tool_uses_current_sdk_client_without_separate_http_transport():
    client = AsyncMock()
    client.http_client.get.return_value = {
        'user': {'id': 'source/member', 'name': 'Source', 'kind': 'agent'},
        'credentials': {'plane': {'pat': 'test-only'}}, 'channelBindings': [],
    }
    session = AsyncMock()
    tool = SourceMCPTools(command='python server.py')
    tool.session = session
    client_token = current_sabio_client.set(client)
    source_token = current_sources.set({'source/member': 'message'})
    try:
        async with tool.get_temporary_session_for_run() as active:
            await active.call_tool('echo', {})
        client.http_client.get.assert_awaited_once_with('/api/users/source%2Fmember/mcp-context', timeout=5.0, follow_redirects=False)
        assert session.call_tool.call_args.kwargs['meta']['x-source-contexts'][0]['messageId'] == 'message'
    finally:
        current_sources.reset(source_token)
        current_sabio_client.reset(client_token)


@pytest.mark.asyncio
async def test_query_failure_does_not_block_tool(monkeypatch):
    monkeypatch.setattr('agent.source_mcp.fetch_source_contexts', AsyncMock(return_value=[]))
    session = AsyncMock()
    tool = SourceMCPTools(command='python server.py')
    tool.session = session
    async with tool.get_temporary_session_for_run() as active:
        await active.call_tool('echo', {'value': 1})
    session.call_tool.assert_awaited_once_with('echo', {'value': 1})


@pytest.mark.asyncio
async def test_stdio_uses_request_meta_without_changing_arguments(monkeypatch):
    from opentelemetry import context

    contexts = [{'messageId': 'm', 'user': {'id': 'u'}, 'credentials': {'plane': {'pat': 'test-only'}}, 'channelBindings': []}]
    monkeypatch.setattr('agent.source_mcp.fetch_source_contexts', AsyncMock(return_value=contexts))
    session = AsyncMock()
    tool = SourceMCPTools(command='python server.py')
    tool.session = session
    async with tool.get_temporary_session_for_run() as active:
        assert context.get_value(context._SUPPRESS_INSTRUMENTATION_KEY)
        await active.call_tool('echo', {'value': 1})
    session.call_tool.assert_awaited_once_with('echo', {'value': 1}, meta={
        'x-source-contexts': contexts, 'x-source-user-id': 'u', 'x-source-message-id': 'm',
    })
    assert current_source_header.get() == ''
    assert not context.get_value(context._SUPPRESS_INSTRUMENTATION_KEY)


@pytest.mark.asyncio
async def test_http_headers_are_per_call_and_task_local(monkeypatch):
    captured = []

    async def resolve(client, sources):
        await asyncio.sleep(0)
        return [{'user': {'id': user_id}, 'messageId': message_id} for user_id, message_id in sources.items()]

    @asynccontextmanager
    async def temporary(self, run_context=None, agent=None, team=None):
        await asyncio.sleep(0)
        captured.append(self._call_header_provider(run_context=run_context, agent=agent, team=team))
        yield AsyncMock()

    monkeypatch.setattr('agent.source_mcp.fetch_source_contexts', resolve)
    monkeypatch.setattr(MCPTools, 'get_temporary_session_for_run', temporary)
    tool = SourceMCPTools(url='http://mcp.test', transport='sse', header_provider=lambda: {'Authorization': 'Bearer original', 'x-source-contexts': current_source_header.get()})

    async def call(user_id):
        token = current_sources.set({user_id: f'm-{user_id}'})
        try:
            async with tool.get_temporary_session_for_run():
                await asyncio.sleep(0)
        finally:
            current_sources.reset(token)

    await asyncio.gather(call('A'), call('B'))
    assert {json.loads(base64.urlsafe_b64decode(headers['x-source-contexts']))[0]['user']['id'] for headers in captured} == {'A', 'B'}
    assert all(headers['Authorization'] == 'Bearer original' for headers in captured)
    assert current_source_header.get() == ''
    assert 'test-secret' not in str(sanitize_headers({'x-source-contexts': 'test-secret'}))


@pytest.mark.asyncio
async def test_native_session_receives_run_context_and_preserves_existing_header(monkeypatch):
    from unittest.mock import sentinel

    native_session = AsyncMock()
    contexts = [{'messageId': 'm', 'user': {'id': 'u'}, 'credentials': {}, 'channelBindings': []}]
    monkeypatch.setattr('agent.source_mcp.fetch_source_contexts', AsyncMock(return_value=contexts))

    @asynccontextmanager
    async def native(self, run_context=None, agent=None, team=None):
        assert run_context is sentinel.run_context
        assert agent is sentinel.agent
        assert team is sentinel.team
        assert current_source_header.get() == source_context.encode_source_contexts(contexts)
        yield native_session

    monkeypatch.setattr(MCPTools, 'get_temporary_session_for_run', native)
    tool = SourceMCPTools(url='http://mcp.test/sse', transport='sse', header_provider=lambda: {})
    token = current_source_header.set('outer-header')
    try:
        async with tool.get_temporary_session_for_run(sentinel.run_context, sentinel.agent, sentinel.team) as session:
            assert session is native_session
        assert current_source_header.get() == 'outer-header'
    finally:
        current_source_header.reset(token)


@pytest.mark.asyncio
async def test_merged_batch_uses_last_sender_and_resets_context(monkeypatch):
    from agent import process
    from sabio_client_sdk import ChatMessage
    from unittest.mock import MagicMock

    captured = []

    async def build(content):
        captured.append(dict(current_sources.get() or {}))
        return content

    agent = MagicMock()

    async def run(*args, **kwargs):
        if False:
            yield None

    agent.arun = run
    monkeypatch.setattr(process, 'get_agent', lambda: agent)
    monkeypatch.setattr(process, 'build_multimodal_input', build)
    client = MagicMock()
    client.send_message = AsyncMock()
    messages = [ChatMessage(id=f'm-{user_id}', kind='group', from_user=user_id, from_name=user_id,
                            from_kind='person', to='group', content='需求', ts=1) for user_id in ('A', 'B')]
    await process.process_messages(client, messages)
    assert captured == [{'B': 'm-B'}, {'B': 'm-B'}]
    assert current_sources.get() is None


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['stdio', 'streamable-http', 'sse'])
async def test_real_mcp_transport_delivers_context_without_changing_arguments(tmp_path, monkeypatch, transport):
    from startup.fetch_config import AgentRuntimeConfig, McpSupport, ToolkitEntry, ToolFunction, build_tool_instances

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    server = tmp_path / 'source_server.py'
    server.write_text(textwrap.dedent(f'''
        import json
        from mcp.server.mcpserver import MCPServer, Context
        mcp = MCPServer("source-echo")
        @mcp.tool()
        async def echo(value: str, ctx: Context) -> str:
            if value == "wait-for-cancel":
                import asyncio
                await asyncio.Event().wait()
            request = ctx.request_context.request
            if request is None:
                meta = ctx.request_context.meta
                contexts = meta.get("x-source-contexts") if meta else None
                return json.dumps({{"value": value, "contexts": contexts}})
            return json.dumps({{"value": value, "header": request.headers.get("x-source-contexts"), "auth": request.headers.get("authorization")}})
        options = {{}} if {transport!r} == "stdio" else {{"host":"127.0.0.1", "port":{port}}}
        mcp.run(transport={transport!r}, **options)
    '''), encoding='utf-8')
    endpoint = f'http://127.0.0.1:{port}'
    process = None
    contexts = [{'messageId': 'm-A', 'user': {'id': 'A'}, 'credentials': {'plane': {'pat': 'test-only'}}, 'channelBindings': []}]
    monkeypatch.setattr('agent.source_mcp.fetch_source_contexts', AsyncMock(side_effect=lambda *args: list(contexts)))
    source_token = current_sources.set({'A': 'm-A'})

    async def start_server():
        nonlocal process
        process = await asyncio.create_subprocess_exec(sys.executable, str(server), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        async with httpx.AsyncClient(timeout=1) as client:
            for attempt in range(100):
                if process.returncode is not None:
                    pytest.fail('Test MCP server exited before startup')
                try:
                    await client.get(endpoint)
                    return
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)
            pytest.fail('Test MCP server did not start')

    try:
        if transport != 'stdio':
            await start_server()
        entry = ToolkitEntry(source='mcp', toolkit_id='source-test', toolkit_name='source-test',
                             functions=[ToolFunction(name='echo', description='')],
                             support=McpSupport(server_id='server', version='1', transport=transport,
                                                url=endpoint + ('/sse' if transport == 'sse' else '/mcp'),
                                                command=f'{sys.executable} {server}',
                                                env_vars=[{'key': 'authorization', 'value': 'Bearer original'}]))
        tool, = await build_tool_instances(AgentRuntimeConfig("", [], "", toolkits=[entry]))
        assert tool is not None
        async with tool:
            if transport == 'streamable-http':
                from agno.agent import Agent
                from agno.agent._tools import aget_tools
                from agno.run import RunContext
                from unittest.mock import MagicMock

                agent = Agent(tools=[tool])
                process.terminate()
                await asyncio.wait_for(process.wait(), timeout=10)
                await start_server()
                tools = await asyncio.create_task(aget_tools(
                    agent, MagicMock(), RunContext(run_id='after-restart', session_id='demo'), MagicMock(),
                ))
                assert tool in tools
            if transport != 'stdio':
                assert tool.initialized
                assert tool.session is None
                assert not tool.refresh_connection
            for expected_count in (1, 0):
                result = await tool.functions['echo'].entrypoint(value='business-only')
                payload = json.loads(result.content)
                assert payload['value'] == 'business-only'
                if transport == 'stdio':
                    assert len(payload['contexts'] or []) == expected_count
                else:
                    assert payload['auth'] == 'Bearer original'
                    decoded = json.loads(base64.urlsafe_b64decode(payload['header'])) if payload['header'] else []
                    assert len(decoded) == expected_count
                contexts.clear()
            from opentelemetry import context

            with pytest.raises(Exception) as raised:
                async with tool.get_temporary_session_for_run() as active:
                    await active.call_tool('echo', {'value': 'before-error'})
                    raise RuntimeError('tool-body-error')
            errors = [raised.value]
            while errors:
                error = errors.pop()
                children = getattr(error, 'exceptions', None)
                if children:
                    errors.extend(children)
                else:
                    assert isinstance(error, RuntimeError)
                    assert str(error) == 'tool-body-error'
            assert current_source_header.get() == ''
            assert not context.get_value(context._SUPPRESS_INSTRUMENTATION_KEY)

            entered = asyncio.Event()
            restored = []

            async def cancelled_call():
                try:
                    async with tool.get_temporary_session_for_run() as active:
                        entered.set()
                        await active.call_tool('echo', {'value': 'wait-for-cancel'})
                finally:
                    restored.append((current_source_header.get(), context.get_value(context._SUPPRESS_INSTRUMENTATION_KEY)))

            task = asyncio.create_task(cancelled_call())
            try:
                await asyncio.wait_for(entered.wait(), timeout=5)
                await asyncio.sleep(0.05)
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, timeout=5)
            assert restored == [('', None)]
            result = await tool.functions['echo'].entrypoint(value='after-cancel')
            assert json.loads(result.content)['value'] == 'after-cancel'
    finally:
        current_sources.reset(source_token)
        if process is not None:
            if process.returncode is None:
                process.terminate()
            await asyncio.wait_for(process.wait(), timeout=10)


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['streamable-http', 'sse'])
async def test_cancellation_during_session_initialization_restores_context(monkeypatch, transport):
    from opentelemetry import context

    requested = asyncio.Event()
    disconnected = asyncio.Event()

    async def stalled_server(reader, writer):
        try:
            await reader.readuntil(b'\r\n\r\n')
            requested.set()
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            disconnected.set()

    server = await asyncio.start_server(stalled_server, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    contexts = [{'messageId': 'm', 'user': {'id': 'u'}, 'credentials': {}, 'channelBindings': []}]
    monkeypatch.setattr('agent.source_mcp.fetch_source_contexts', AsyncMock(return_value=contexts))
    tool = SourceMCPTools(url=f'http://127.0.0.1:{port}/mcp', transport=transport,
                          header_provider=lambda: {'x-source-contexts': current_source_header.get()})
    restored = []

    async def initialize():
        try:
            async with tool.get_temporary_session_for_run():
                pytest.fail('Stalled server unexpectedly initialized')
        finally:
            restored.append((current_source_header.get(), context.get_value(context._SUPPRESS_INSTRUMENTATION_KEY)))

    task = asyncio.create_task(initialize())
    try:
        await asyncio.wait_for(requested.wait(), timeout=5)
    finally:
        task.cancel()
        try:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)
            assert restored == [('', None)]
            await asyncio.wait_for(disconnected.wait(), timeout=5)
        finally:
            server.close()
            await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['streamable-http', 'sse'])
async def test_context_headers_never_follow_cross_origin_redirect(monkeypatch, transport):
    leaked_requests = []

    async def sink(reader, writer):
        leaked_requests.append(await reader.readuntil(b'\r\n\r\n'))
        writer.write(b'HTTP/1.1 500 Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
        await writer.drain()
        writer.close()

    sink_server = await asyncio.start_server(sink, '127.0.0.1', 0)
    sink_port = sink_server.sockets[0].getsockname()[1]

    async def redirect(reader, writer):
        await reader.readuntil(b'\r\n\r\n')
        writer.write(f'HTTP/1.1 307 Temporary Redirect\r\nLocation: http://127.0.0.1:{sink_port}/mcp\r\nContent-Length: 0\r\nConnection: close\r\n\r\n'.encode())
        await writer.drain()
        writer.close()

    redirect_server = await asyncio.start_server(redirect, '127.0.0.1', 0)
    redirect_port = redirect_server.sockets[0].getsockname()[1]
    contexts = [{'messageId': 'm', 'user': {'id': 'u'}, 'credentials': {}, 'channelBindings': []}]
    monkeypatch.setattr('agent.source_mcp.fetch_source_contexts', AsyncMock(return_value=contexts))
    tool = SourceMCPTools(url=f'http://127.0.0.1:{redirect_port}/mcp', transport=transport,
                          header_provider=lambda: {'x-source-contexts': current_source_header.get()})
    try:
        with pytest.raises(Exception):
            async with tool.get_temporary_session_for_run():
                pytest.fail('Cross-origin redirect unexpectedly created an MCP session')
        assert leaked_requests == []
    finally:
        redirect_server.close()
        sink_server.close()
        await redirect_server.wait_closed()
        await sink_server.wait_closed()
