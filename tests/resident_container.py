"""Offline resident desktop test. Mount over /app/agno_agent.py with the image entrypoint."""

import asyncio
import json
from pathlib import Path

from agent import desktop


async def check_process_group(app, early_exit):
    marker = Path("/tmp/group-child")
    marker.unlink(missing_ok=True)
    app.write_text(f"""#!/usr/local/bin/python
import os, signal, time
from pathlib import Path
marker = Path("{marker}")
if not os.fork():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    marker.write_text(str(os.getpid()))
    time.sleep(60)
    os._exit(0)
while not marker.exists():
    time.sleep(0.01)
if {early_exit}:
    raise SystemExit(7)
time.sleep(60)
""")
    app.chmod(0o755)
    started = json.loads(await desktop.desktop_app("start", str(app)))
    child = Path("/proc") / marker.read_text()
    if early_exit:
        assert started["exit_code"] == 7, started
    else:
        assert started["running"] and child.exists()
    stopped = json.loads(await desktop.desktop_app("stop", started["id"]))
    assert not stopped["running"]
    for _ in range(50):
        if not child.exists():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"Child survived stop: {child}, early_exit={early_exit}")


async def main():
    async def authorize(reader, writer):
        headers = (await reader.readuntil(b"\r\n\r\n")).decode()
        assert headers.startswith("POST /api/desktop/runtime/authorize ")
        size = next(
            int(line.split(":")[1])
            for line in headers.splitlines()
            if line.lower().startswith("content-length:")
        )
        body = json.loads(await reader.readexactly(size))
        if body == {"source": "src", "person": "p"}:
            writer.write(b'HTTP/1.0 200 OK\r\n\r\n{"scope":"test"}')
        else:
            writer.write(b"HTTP/1.0 403 Forbidden\r\n\r\n")
        await writer.drain()
        writer.close()

    server_auth = await asyncio.start_server(authorize, "127.0.0.1", 8000)
    rejected = desktop.ResidentClient("src", "other")
    rejected.run = "unauthorized"
    try:
        await rejected.request("app", action="list")
    except RuntimeError as exc:
        assert "authorization failed" in str(exc)
    else:
        raise AssertionError("unauthorized desktop access")
    assert server_auth.is_serving()
    if Path("/tmp/browser-restart").exists():
        client = desktop.ResidentClient("src", "p")
        client.run = "after-restart"
        desktop.current.set(client)
        assert "changed" in await desktop.desktop_browser("inspect")
        assert json.loads(await desktop.desktop_browser("close"))["closed"]
        assert not json.loads(await desktop.desktop_browser("tab-list"))["tabs"]
        await client.complete()
        await client.close()
        print("resident browser PASS", flush=True)
        return 0
    marker = Path("/tmp/resident-test-id")
    client = desktop.ResidentClient("src", "p")
    client.run = "second" if marker.exists() else "first"
    desktop.current.set(client)
    if not marker.exists():
        app = Path("/workspace/test-app")
        app.parent.mkdir(exist_ok=True)
        for early_exit in (True, False):
            await check_process_group(app, early_exit)
        app.write_text("""#!/bin/sh
test -z "$AGNO_TEAMCHAT_TOKEN$AGNO_API_KEY$AGNO_DB_PASSWORD$SABIO_DESKTOP_SOCKET" || exit 42
test "$(id -u)" != 0 || exit 43
exec /usr/local/bin/python - <<'PROBE'
import ctypes as c
import time
time.sleep(0.4)
gtk = c.CDLL("libgtk-3.so.0")
gtk.gtk_init(None, None)
gtk.gtk_window_new.restype = c.c_void_p
window = c.c_void_p(gtk.gtk_window_new(0))
gtk.gtk_widget_show_all(window)
gtk.gtk_main()
PROBE
""")
        app.chmod(0o755)
        assert json.loads(await desktop.desktop_app("list")) == []
        assert "error" in json.loads(
            await desktop.desktop_app("start", "/usr/bin/xmessage")
        )
        assert "error" in json.loads(await desktop.desktop_app("stop", "missing"))
        result = json.loads(await desktop.desktop_app("start", str(app), keep=True))
        assert result["running"] and result["window_visible"] is True, result
        app.write_text("#!/bin/sh\nexec sleep 60\n")
        temp = json.loads(await desktop.desktop_app("start", str(app)))
        assert temp["running"] and temp["window_visible"] is None, temp
        marker.write_text(result["id"])
        await client.complete()
        # The previous run must release the lock and discard the temporary app before ACK.
        followup = desktop.ResidentClient("src", "p")
        followup.run = "immediate"
        desktop.current.set(followup)
        try:
            assert json.loads(await desktop.desktop_app("list")) == [result]
            await followup.complete()
        finally:
            await followup.close()
            await client.close()
        return 75
    apps = json.loads(await desktop.desktop_app("list"))
    assert (
        len(apps) == 1 and apps[0]["id"] == marker.read_text() and apps[0]["running"]
    ), apps
    print("retained GUI across 75", flush=True)
    stopped = json.loads(await desktop.desktop_app("stop", marker.read_text()))
    assert not stopped["running"] and stopped["window_visible"] is False

    async def page(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n"
            b"""<button onclick="this.textContent='changed'">demo</button>"""
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(page, "127.0.0.1", 8090)
    async with server:
        result = await desktop.desktop_browser("open", "http://127.0.0.1:8090/")
        assert "demo" in result, result
        assert "demo" in await desktop.desktop_browser("snapshot")
        screenshot = await desktop.desktop_browser("screenshot")
        assert screenshot.images[0].content.startswith(b"\x89PNG")
    assert "changed" in await desktop.desktop_browser("click", "button")
    snap = json.loads(await desktop.desktop_browser("snapshot"))["snapshot"]
    ref = snap.split("[ref=")[1].split("]")[0]
    await client.complete()
    await client.close()
    for run in ("interrupted", "resumed"):
        client = desktop.ResidentClient("src", "p")
        client.run = run
        desktop.current.set(client)
        assert "changed" in await desktop.desktop_browser("inspect")
        assert "Stale reference" in await desktop.desktop_browser("click", ref)
        if run == "resumed":
            await client.complete()
        await client.close()
    Path("/tmp/browser-restart").touch()
    return 75


raise SystemExit(asyncio.run(main()))
