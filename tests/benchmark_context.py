"""Agno 3.3.7 context matrix. Explicit pytest invocation, no live model."""

import base64
import json
import random

import httpx
import pytest
import tiktoken
from agno.agent import Agent
from agno.compaction.compaction import Compaction
from agno.models.openai import OpenAIChat
from openai import AsyncOpenAI
from test_history import history_database  # noqa: F401

CASES = {
    "runtime": (5, 2, True, False),
    "runtime_below": (5, 2, True, True),
    "runtime_threshold": (5, 2, True, True),
    "A": (5, 0, False, False),
    "B": (5, 0, True, False),
    "one": (5, 1, True, False),
    "two": (5, 2, True, False),
    "C": (5, 5, True, False),
    "D": (20, 10, True, False),
    "E": (None, 5, True, True),
    "F": (None, None, True, True),
    "threshold": (5, 5, True, True),
    "overflow": (None, 5, True, True),
}
GOAL = "GOAL_417"
DECISION = "DECISION_693"
MARK = "TARGET_938"


@pytest.mark.parametrize("case", CASES)
async def test_context(case, history_database, monkeypatch):  # noqa: F811
    runs, limit, offload, compact = CASES[case]
    db = history_database()
    summary_inputs = []
    probes = []
    responses = []
    turn = 0

    def logs(part: int) -> str:
        """Fetch build output by part."""
        n = 65536 if turn in (0, 19) and part == 1 else 4096
        raw = base64.b64encode(
            random.Random(2 * turn + part).randbytes(3 * n // 4)
        ).decode()
        return raw[:32000] + MARK + raw[32000 + len(MARK) :] if n == 65536 else raw

    def handle(req):
        body = json.loads(req.content)
        msgs = body["messages"]
        full = json.dumps(msgs, ensure_ascii=False)
        calls = []
        content = "ok"
        if not body.get("tools"):
            summary_inputs.append(full)
            content = "Summary: " + " ".join(k for k in [GOAL, DECISION] if k in full)
        elif turn < 20 and msgs[-1]["role"] == "user":
            for part in range(2):
                calls.append(("logs", {"part": part}))
        elif turn == 20 and msgs[-1]["role"] == "user":
            probes.append(body)
            if case == "overflow" and len(probes) == 1:
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "message": "This model's maximum context length is 8192 tokens. However, your messages resulted in 9000 tokens.",
                            "code": "context_length_exceeded",
                            "type": "invalid_request_error",
                        }
                    },
                )
            if rid and rid in full:
                calls.append(
                    (
                        "read_result",
                        {"result_id": rid, "start_char": 31990, "max_chars": 60},
                    )
                )
        elif turn == 20:
            responses.append(msgs[-1]["content"])
        msg = {"role": "assistant", "content": None if calls else content}
        if calls:
            msg["tool_calls"] = [
                {
                    "id": f"call_{turn}_{i}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for i, (name, args) in enumerate(calls)
            ]
        if body.get("stream"):
            for i, call in enumerate(msg.get("tool_calls", [])):
                call["index"] = i
            chunks = [
                {
                    "id": "fixture",
                    "model": "gpt-4o",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
                }
                for delta, reason in [
                    (msg, None),
                    ({}, "tool_calls" if calls else "stop"),
                ]
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content="".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
                + "data: [DONE]\n\n",
            )
        return httpx.Response(
            200,
            json={
                "id": "fixture",
                "model": "gpt-4o",
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "message": msg,
                        "finish_reason": "tool_calls" if calls else "stop",
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        model = OpenAIChat(
            id="gpt-4o", async_client=AsyncOpenAI(api_key="mock", http_client=http)
        )
        if case.startswith("runtime"):
            from unittest.mock import AsyncMock

            from agent import builder
            from startup.fetch_config import AgentRuntimeConfig

            monkeypatch.setattr(builder, "_agent", None)
            monkeypatch.setattr(builder, "_agent_base_additional_context", "")
            monkeypatch.setattr(builder, "get_db", lambda: db)
            monkeypatch.setattr(
                builder, "build_tool_instances", AsyncMock(return_value=[logs])
            )
            monkeypatch.setattr(builder, "_build_model", lambda *_: model)
            monkeypatch.setattr(builder, "OFFLOAD_TOOL_RESULTS", True)
            monkeypatch.setattr(builder, "OFFLOAD_THRESHOLD_CHARS", 16000)
            monkeypatch.setattr(builder, "MAX_TOOL_CALLS_FROM_HISTORY", limit)
            monkeypatch.setattr(builder, "NUM_HISTORY_RUNS", runs)
            monkeypatch.setattr(builder, "COMPACTION_ENABLED", compact)
            monkeypatch.setattr(
                builder, "COMPACTION_AT_TOKENS", 12000 if compact else None
            )
            agent = await builder.init_agent(
                AgentRuntimeConfig("role", ["test"], "ctx")
            )
        else:
            agent = Agent(
                id="a",
                model=model,
                db=db,
                tools=[logs],
                offload_tool_results=offload,
                compaction=Compaction(compact_at_tokens=12000, uncompacted_runs=2)
                if case == "threshold"
                else compact,
                add_history_to_context=True,
                num_history_runs=runs,
                max_tool_calls_from_history=limit,
                store_history_messages=False,
                store_tool_messages=True,
                read_chat_history=True,
                read_tool_call_history=True,
            )

        async def send(prompt):
            async for event in agent.arun(
                prompt, stream=True, user_id="u", session_id="s"
            ):
                assert event.event != "RunError", event.content

        for turn in range(20):
            prompt = f"turn {turn} " + (
                GOAL if turn == 0 else DECISION if turn == 1 else ""
            )
            if case == "runtime_threshold":
                prompt += (
                    "Review the build output and keep the original requirements. " * 100
                )
            await send(prompt)
        rows = db.get_tool_results_for_session("s")
        assert len(rows) == (2 if offload else 0)
        rid = next(
            (r["result_id"] for r in rows if r["tool_call_id"] == "call_19_1"), None
        )
        turn = 20
        await send("continue")
        body = probes[-1]
        if case.startswith("runtime"):
            names = {tool["function"]["name"] for tool in body["tools"]}
            assert {"get_chat_history", "get_tool_call_history"} <= names
            assert not {"search_past_sessions", "read_past_session"} & names
        text = json.dumps(body["messages"], ensure_ascii=False)
        tokens = len(
            tiktoken.get_encoding("o200k_base").encode(
                json.dumps(
                    {k: body[k] for k in ("messages", "tools")}, ensure_ascii=False
                )
            )
        )
        counts = [
            sum(m["role"] == role for m in body["messages"])
            for role in ("user", "tool")
        ]
        recovered = bool(responses and MARK in responses[-1])
        records = db.get_compactions_for_session("s")
        print(
            "MATRIX",
            case,
            agent.num_history_runs,
            counts,
            tokens,
            recovered,
            GOAL in text,
            DECISION in text,
            len(records),
            len(summary_inputs),
            len(probes),
            flush=True,
        )
        assert all(
            row["result_id"] not in text
            for row in rows
            if row["tool_call_id"] == "call_0_1"
        )
        assert (
            (GOAL in text)
            == (DECISION in text)
            == (case in ("D", "threshold", "runtime_threshold", "runtime_below"))
        )
        assert len(probes) == (2 if case == "overflow" else 1)
        assert recovered == (case not in ("A", "B"))
        assert len(db.get_session(session_id="s").runs) == 21
        if case in ("threshold", "overflow", "runtime_threshold"):
            assert summary_inputs and records
        else:
            expected_runs = 20 if case == "runtime_below" else (runs or 3)
            assert counts == [expected_runs + 1, limit if limit is not None else 6]
            assert not records and not summary_inputs
