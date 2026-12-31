"""Opt-in PostgreSQL and Docker benchmark. Run explicitly via pytest on Linux."""

import asyncio
import base64
import json
import os
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx
from agno.agent import Agent
from agno.agent._default_tools import get_tool_call_history_function
from agno.db.postgres import PostgresDb
from agno.models.openai import OpenAIChat
from agno.offload.tools import get_read_result_function, get_search_result_function
from agno.run import RunContext
from openai import AsyncOpenAI

if __name__ != "__main__":
    import pytest
    from test_history import history_database  # noqa: F401

    @pytest.mark.parametrize("enabled", ["0", "1"])
    def test_offload(history_database, enabled):  # noqa: F811
        image = os.environ.get("OFFLOAD_IMAGE", "runtime-agno:local-337")
        db = history_database()
        env = dict(
            os.environ,
            OFFLOAD_DB=db.db_engine.url.render_as_string(hide_password=False),
        )
        for phase in ("write", "read"):
            subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "host",
                    "--entrypoint",
                    "python",
                    "-e",
                    "OFFLOAD_DB",
                    "-e",
                    "AGNO_TELEMETRY=false",
                    "-v",
                    f"{Path(__file__).resolve()}:/bench.py:ro",
                    image,
                    "/bench.py",
                    phase,
                    enabled,
                    os.environ.get("SIZE", "100"),
                ],
                env=env,
                check=True,
            )


def payload(index):
    return (
        base64.b64encode(random.Random(index).randbytes(49152)).decode()[:-10]
        + "END_MARKER"
    )


def rss():
    return (
        int(Path("/proc/self/status").read_text().split("VmRSS:")[1].split()[0]) / 1024
    )


async def run(phase, enabled, count):
    db = PostgresDb(db_url=os.environ["OFFLOAD_DB"])
    assert db.db_engine.url.database.startswith("test_agno_")
    index = 0
    requests = []
    lengths = []

    def logs() -> str:
        """Read the build log."""
        return payload(index)

    def respond(request):
        body = json.loads(request.content)
        requests.append(True)
        if phase == "read":
            assert rid not in json.dumps(body["messages"])
            print(
                "next turn has result id",
                rid in json.dumps(body["messages"]),
                flush=True,
            )
            assert {"read_result", "search_result"} <= {
                t["function"]["name"] for t in body["tools"]
            }
            delta = {"role": "assistant", "content": "ok"}
            reason = "stop"
        elif len(requests) == 1:
            delta = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": f"call_{index}",
                        "type": "function",
                        "function": {"name": "logs", "arguments": "{}"},
                    }
                ],
            }
            reason = "tool_calls"
        else:
            assert len(requests) == 2
            result = body["messages"][-1]
            assert result["role"] == "tool"
            lengths.append(len(result["content"]))
            delta = {"role": "assistant", "content": "ok"}
            reason = "stop"
        chunks = [
            {
                "id": "fixture",
                "model": "test",
                "object": "chat.completion.chunk",
                "created": 1,
                "choices": [{"index": 0, "delta": d, "finish_reason": r}],
            }
            for d, r in [(delta, None), ({}, reason)]
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
            + "data: [DONE]\n\n",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = OpenAIChat(
            id="gpt-4o", async_client=AsyncOpenAI(api_key="mock", http_client=http)
        )
        agent = Agent(
            id="a",
            model=model,
            db=db,
            tools=[logs],
            offload_tool_results=enabled,
            add_history_to_context=True,
            num_history_runs=5,
            max_tool_calls_from_history=0,
            store_history_messages=False,
            store_tool_messages=True,
            read_tool_call_history=True,
        )
        if phase == "write":
            durations = []
            for index in range(count):
                requests.clear()
                start = time.perf_counter()
                async for _ in agent.arun(
                    "logs", stream=True, user_id="u", session_id="s"
                ):
                    pass
                assert len(requests) == 2
                durations.append(1000 * (time.perf_counter() - start))
            print(
                "enabled",
                enabled,
                "tool chars",
                min(lengths),
                max(lengths),
                "run median ms",
                round(statistics.median(durations), 1),
                flush=True,
            )
            assert all((n < 65536 if enabled else n == 65536) for n in lengths)
            return
        base = rss()
        loads = []
        for _ in range(4):
            start = time.perf_counter()
            session = db.get_session(session_id="s")
            loads.append(round(1000 * (time.perf_counter() - start), 1))
            assert len(session.runs) == count
        print("load ms", loads, "RSS MiB", round(rss() - base, 1))
        with db.db_engine.connect() as con:
            sizes = dict(
                con.exec_driver_sql(
                    "SELECT relname, pg_total_relation_size(oid) FROM pg_class WHERE relnamespace::regnamespace::text IN ('ai','fs') AND relkind='r'"
                ).all()
            )
            print(
                "table bytes",
                {k: v for k, v in sizes.items() if v > 32768},
                "total",
                sum(sizes.values()),
            )
        history = get_tool_call_history_function(agent, session)(1)
        print(
            "history chars",
            len(history),
            "contains tail",
            "END_MARKER" in history,
            flush=True,
        )
        rows = db.get_tool_results_for_session("s")
        assert len(rows) == (count if enabled else 0)
        if enabled:
            store = agent.result_store
            for row in rows:
                i = int(row["tool_call_id"].split("_")[-1])
                assert store.payload(row["result_id"]) == payload(i)
            rid = next(
                row["result_id"]
                for row in rows
                if row["tool_call_id"] == f"call_{count - 1}"
            )
            print("history contains id", rid in history, flush=True)
            assert rid not in history
            ctx = RunContext(run_id="new", session_id="s", user_id="u")
            read = get_read_result_function(agent, ctx).entrypoint
            search = get_search_result_function(agent, ctx).entrypoint
            assert "END_MARKER" in read(rid, start_char=65520)
            assert "END_MARKER" in search(rid, "END_MARKER")
            for sid, uid in [("other", "u"), ("s", "other")]:
                other = RunContext(run_id="new", session_id=sid, user_id=uid)
                assert "different" in get_read_result_function(agent, other).entrypoint(
                    rid
                )
            assert rid in str(session.runs[-1].messages)
            async for _ in agent.arun(
                "continue", stream=True, user_id="u", session_id="s"
            ):
                pass
            assert len(requests) == 1
            assert not store.should_offload("logs", "x" * 16000)
            assert store.should_offload("logs", "x" * 16001)
            refusal = store.offload_for_model(
                session_id="s",
                run_id="oversize",
                tool_call_id="big",
                tool_name="logs",
                tool_args={},
                output="x" * 8000001,
            )
            print("quota response", refusal[:130])
            assert 'stored="false"' in refusal
            assert (
                len(refusal) < 8000001
                and len(db.get_tool_results_for_session("s")) == count
            )
            db.delete_runs([session.runs[-1].run_id])
            assert db.get_run(session.runs[-1].run_id) is None
            assert store.payload(rid) == payload(count - 1)
            print(
                "remaining after deleting one run",
                len(db.get_tool_results_for_session("s")),
                flush=True,
            )
        assert db.delete_session(session_id="s", user_id="u")
        assert not db.get_tool_results_for_session("s")
        if enabled:
            assert store.get_row(rid) is None
            with db.db_engine.connect() as con:
                assert (
                    con.exec_driver_sql("SELECT count(*) FROM fs.agno_fs").scalar() == 0
                )
        print("clear passed", flush=True)


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], sys.argv[2] == "1", int(sys.argv[3])))
