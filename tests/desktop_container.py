"""Offline smoke test for the desktop image. Run with Python inside the test container."""

import asyncio
import json
import os
import re
from pathlib import Path

for key in re.findall(r'_require_env\("([^"]+)"\)', Path("/app/config.py").read_text()):
    os.environ[key] = "5432" if key.endswith("PORT") else "demo"

os.environ.update(
    AGNO_DESKTOP_ORIGINS="http://127.0.0.1:8090",
    AGNO_DESKTOP_ENABLED="true",
    AGNO_NOVNC_ENABLED="false",
)
from agent.resident import ResidentDesktop


async def serve(reader, writer):
    await reader.readuntil(b"\r\n\r\n")
    writer.write(b"""HTTP/1.1 200 OK\r
Content-Type: text/html\r
Connection: close\r
\r
<title>Same</title><input id="draft"><button onclick="document.querySelector('output').textContent++">Add</button>
<output>0</output><a href="/" target="_blank">New</a>""")
    await writer.drain()
    writer.close()


async def main():
    desktop = ResidentDesktop()
    server = await asyncio.start_server(serve, "127.0.0.1", 8090)

    async def call(action, target="", value="", *, error=False):
        data = json.loads(await desktop.execute(action, target, value))
        print(action, str(data)[:240])
        assert ("error" in data) == error, data
        return data

    async def snapshot():
        data = await call("snapshot")
        return dict(
            re.findall(
                r"- (textbox|button) [^\n]*?\[ref=(s\d+:e\d+)\]", data["snapshot"]
            )
        )

    async def control_key(key):
        # XTest sends real desktop events, without asking Playwright to focus a tab.
        script = """
import ctypes as C, sys
x = C.CDLL('libX11.so.6')
xt = C.CDLL('libXtst.so.6')
x.XOpenDisplay.restype = C.c_void_p
d = C.c_void_p(x.XOpenDisplay(None))
assert d
keys = [0xffe3, int(sys.argv[1])]
for down, seq in [(1, keys), (0, keys[::-1])]:
    for k in seq:
        assert xt.XTestFakeKeyEvent(d, x.XKeysymToKeycode(d, k), down, 0)
x.XSync(d, 0)
"""
        process = await desktop.spawn("/usr/local/bin/python", "-c", script, str(key))
        assert await process.wait() == 0
        await asyncio.sleep(0.25)

    async def x11(*args):
        proc = await desktop.spawn(*args, stdout=asyncio.subprocess.PIPE)
        output, _ = await proc.communicate()
        assert proc.returncode == 0, args
        return output.decode().strip()

    try:
        await desktop.setup()
        await call("open", "http://127.0.0.1:8090/")
        window = await x11("xdotool", "getactivewindow")
        desktop.mode = "control"
        desktop.resume.clear()
        async with asyncio.timeout(10):
            assert (await call("tab-list"))["tabs"][0]["active"]
            assert "Add" in (await call("inspect"))["text"]
            await snapshot()
            image = await desktop.execute("screenshot", "", "")
            assert image.images[0].content.startswith(b"\x89PNG")
            assert (await call("close", error=True))["code"] == "DESKTOP_HUMAN_CONTROL"
            assert await desktop.dispatch("complete") == "done"
            assert await x11("xdotool", "getactivewindow") == window
            assert "1920, 1040" in await x11("xprop", "-root", "_NET_WORKAREA")
            await x11("xdotool", "windowminimize", window)
            while "Iconic" not in await x11("xprop", "-id", window, "WM_STATE"):
                await asyncio.sleep(0.1)
            await x11("xdotool", "mousemove", "100", "1060", "click", "1")
            while "Normal" not in await x11("xprop", "-id", window, "WM_STATE"):
                await asyncio.sleep(0.1)
        desktop.mode = "watch"
        desktop.resume.set()
        print("taskbar restore and read-only takeover PASS", flush=True)
        assert (
            "Origin not allowed"
            in (await call("open", "https://example.invalid/", error=True))["error"]
        )
        refs = await snapshot()
        await call("fill", refs["textbox"], "draft")
        await call("click", refs["button"], error=True)
        refs = await snapshot()
        await call("click", refs["button"])
        await call("press", "Tab")
        await call("press", "Control+l", error=True)
        await call("run-code", error=True)
        image = await desktop.execute("screenshot", "", "")
        assert image.images[0].content.startswith(b"\x89PNG")
        print("screenshot ok")
        refs = await snapshot()
        desktop.generation += 1
        desktop.recheck = True
        result = await call("click", refs["button"])
        assert "review" in result and "Add 1" in result["text"]
        await call("click", refs["button"], error=True)
        assert "notice" in await call("click", "a")
        tabs = (await call("tab-list"))["tabs"]
        assert len(tabs) == 2 and tabs[0]["title"] == tabs[1]["title"]
        for tab in tabs:
            await call("tab-select", tab["id"])
            refs = await snapshot()
            await call("fill", refs["textbox"], tab["id"])
        for tab in tabs:
            await call("tab-select", tab["id"])
            assert tab["id"] in (await call("snapshot"))["snapshot"]
        await control_key(0xFF09)  # Ctrl+Tab
        desktop.generation += 1
        desktop.recheck = True
        result = await call("click", "button")
        assert "review" in result and "Add 1" in result["text"]
        assert tabs[0]["id"] in (await call("snapshot"))["snapshot"]
        await control_key(ord("l"))  # Ctrl+L
        ambiguous = await call("click", "button", error=True)
        assert "No unique focused page" in ambiguous["error"]
        await call("tab-select", "missing", error=True)
        worker = desktop.worker
        await control_key(ord("w"))
        assert len((await call("tab-list"))["tabs"]) == 1
        await control_key(ord("w"))
        await asyncio.wait_for(worker.wait(), 6)
        assert not (await call("tab-list"))["tabs"] and desktop.worker is None
        await call("open", "http://127.0.0.1:8090/")
        assert desktop.worker is not worker
        assert (await call("close"))["closed"]
        assert desktop.worker is None
        assert (await call("close"))["closed"]
        print("manual close, reopen and explicit close PASS")
    finally:
        await desktop.shutdown()
        server.close()
        await server.wait_closed()


async def public_mode():
    import config

    original = config.DESKTOP_ORIGINS
    config.DESKTOP_ORIGINS = ""
    desktop = ResidentDesktop()
    contacted = asyncio.Event()

    def local_request(reader, writer):
        contacted.set()
        writer.close()

    server = await asyncio.start_server(local_request, "127.0.0.1", 8090)
    try:
        await desktop.setup()
        result = json.loads(await desktop.execute("open", "http://127.0.0.1:8090/", ""))
        assert "error" in result and not contacted.is_set(), result
        print("loopback denied", flush=True)
        if url := os.getenv("TEST_PUBLIC_WEB"):
            result = json.loads(await desktop.execute("open", url, ""))
            assert result.get("text"), result
            print("public HTTPS ok")
    finally:
        config.DESKTOP_ORIGINS = original
        await desktop.shutdown()
        server.close()
        await server.wait_closed()


async def run():
    await public_mode()
    await main()


asyncio.run(run())
