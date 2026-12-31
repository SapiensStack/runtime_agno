"""Opt-in Linux benchmark. Run one SIZE and BIG case per pytest process.

Requires AGNO_TEST_POSTGRES_URL and tiktoken. See docs/agno-3.3.7-history.md.
"""

import base64
import json
import os
import statistics
import time

import httpx
import tiktoken
from agno.agent import Agent
from agno.agent._default_tools import get_search_past_sessions_function
from agno.models.message import Message
from agno.models.openai import OpenAIChat
from agno.run.agent import RunOutput
from agno.session import AgentSession
from openai import AsyncOpenAI
from test_history import history_database  # noqa: F401 - pytest fixture


def rss():
    with open("/proc/self/status") as status:
        return int(status.read().split("VmRSS:")[1].split()[0]) / 1024


async def test_history_cost(history_database):  # noqa: F811
    n = int(os.environ.get("SIZE", "30"))
    big = int(os.environ.get("BIG", "0"))
    db = history_database()
    owner = {"session_id": "s", "user_id": "u", "agent_id": "a"}
    db.upsert_session(AgentSession(**owner, created_at=int(time.time())))
    for i in range(n):
        msgs = [Message(role="user", content="请检查项目的构建日志。" * 10)]
        if big and i % 10 == 9:
            msgs.extend(
                [
                    Message(
                        role="assistant",
                        tool_calls=[
                            {
                                "id": "c",
                                "type": "function",
                                "function": {"name": "log", "arguments": "{}"},
                            }
                        ],
                    ),
                    Message(
                        role="tool",
                        tool_call_id="c",
                        content=base64.b64encode(os.urandom(49152)).decode(),
                    ),
                ]
            )
        msgs.append(Message(role="assistant", content="已经完成测试，全部通过。" * 20))
        db.upsert_run(
            RunOutput(**owner, run_id=str(i), messages=msgs, content=msgs[-1].content),
            session_id="s",
            user_id="u",
            run_index=i,
        )
    start = time.perf_counter()
    times = []
    bodies = []

    def handle(req):
        times.append((time.perf_counter() - start) * 1000)
        bodies.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "id": "x",
                "model": "gpt-4o",
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        model = OpenAIChat(
            id="gpt-4o", async_client=AsyncOpenAI(api_key="mock", http_client=http)
        )
        a = Agent(
            id="a",
            model=model,
            db=db,
            add_history_to_context=True,
            num_history_runs=5,
            max_tool_calls_from_history=0,
            store_history_messages=False,
            search_past_sessions=True,
            read_chat_history=True,
            read_tool_call_history=True,
        )
        await a.arun("warm", session_id="warm", user_id="other")
        times.clear()
        bodies.clear()
        base = rss()
        loads = []
        for _ in range(4):
            start = time.perf_counter()
            assert len(db.get_session(session_id="s").runs) == n
            loads.append((time.perf_counter() - start) * 1000)
        mem = rss() - base
        search = get_search_past_sessions_function(a, 10, 5, "u", "other")
        searches = []
        for _ in range(3):
            start = time.perf_counter()
            assert json.loads(search())
            searches.append((time.perf_counter() - start) * 1000)
        for _ in range(3):
            start = time.perf_counter()
            await a.arun("请继续", session_id="s", user_id="u")
        assert len(times) == 3
        b = bodies[0]
        enc = tiktoken.get_encoding("o200k_base")
        tokens = len(
            enc.encode(
                json.dumps(
                    {k: b[k] for k in ("messages", "tools") if k in b},
                    ensure_ascii=False,
                )
            )
        )
        print("runs big first_ms warm_ms rss_mib search_ms prepare_ms tokens messages")
        print(
            "RESULT",
            n,
            big,
            *[
                round(x, 1)
                for x in (
                    loads[0],
                    statistics.median(loads[1:]),
                    mem,
                    statistics.median(searches),
                    statistics.median(times),
                )
            ],
            tokens,
            len(b["messages"]),
            flush=True,
        )
