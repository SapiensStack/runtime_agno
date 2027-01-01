"""Offline resident desktop test. Mount over /app/agno_agent.py with the image entrypoint."""

import asyncio
import json
from io import BytesIO
from pathlib import Path

from PIL import Image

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


async def check_tray(app):
    app.write_text("""#!/usr/local/bin/python
import ctypes as c
gtk=c.CDLL("libgtk-3.so.0")
gtk.gtk_init(None,None)
ptr=c.c_void_p
def make(name,*args):
    f=getattr(gtk,name)
    f.restype=ptr
    return ptr(f(*args))
icon=make("gtk_status_icon_new_from_icon_name",b"dialog-information")
window=make("gtk_window_new",0)
menu=make("gtk_menu_new")
item=make("gtk_menu_item_new_with_label",b"Restore")
gtk.gtk_menu_shell_append(menu,item)
gtk.gtk_widget_show_all(menu)
@c.CFUNCTYPE(None,ptr,ptr)
def restore(*_):
    if gtk.gtk_widget_get_visible(window):
        gtk.gtk_widget_hide(window)
    else:
        gtk.gtk_window_present(window)
@c.CFUNCTYPE(None,ptr,c.c_uint,c.c_uint,ptr)
def popup(icon,button,timestamp,user):
    gtk.gtk_menu_popup(menu,None,None,gtk.gtk_status_icon_position_menu,ptr(icon),button,timestamp)
gtk.g_signal_connect_data(icon,b"activate",restore,None,None,0)
gtk.g_signal_connect_data(icon,b"popup-menu",popup,None,None,0)
gtk.g_signal_connect_data(item,b"activate",restore,None,None,0)
gtk.gtk_status_icon_set_visible(icon,1)
gtk.gtk_main()
""")
    app.chmod(0o755)
    result = json.loads(await desktop.desktop_app("start", str(app)))
    assert result["running"], result

    async def windows():
        state = json.loads(await desktop.desktop_gui("windows"))
        assert all(w["app"] == result["id"] for w in state["windows"]), state
        return {w["kind"]: w for w in state["windows"] if w["visible"]}

    async def click(win, button="left"):
        response = await desktop.desktop_gui(
            "click",
            window=win["window"],
            value=button,
            x=win["x"] + win["width"] // 2,
            y=win["y"] + win["height"] // 2,
        )
        assert json.loads(response) == {"sent": "click"}, response

    items = await windows()
    assert set(items) == {"tray"}, items
    icon = items["tray"]
    assert not icon["active"]
    for action in ("focus", "key", "type", "drag", "scroll"):
        response = await desktop.desktop_gui(action, window=icon["window"], value="a")
        assert "error" in json.loads(response), response
    response = await desktop.desktop_gui(
        "click", window=icon["window"], x=icon["x"] - 1, y=icon["y"]
    )
    assert "error" in json.loads(response)
    await click(icon)
    assert "window" in await windows()
    await click(icon)
    assert set(await windows()) == {"tray"}
    await click(icon, "right")
    items = await windows()
    assert "tray-menu" in items, items
    await click(items["tray-menu"])
    assert set(await windows()) == {"tray", "window"}
    await desktop.desktop_app("stop", result["id"])
    assert not await windows()
    print("Native tray PASS", flush=True)


async def check_gui(app, app_id):
    gui = desktop.desktop_gui
    state = json.loads(await gui("windows"))
    assert len(state["windows"]) == 1, state
    win = state["windows"][0]
    assert win["app"] == app_id and win["visible"], win
    target = win["window"]
    x, y = win["x"] + 30, win["y"] + 15
    full = await gui("screenshot")
    screen = Image.open(BytesIO(full.images[0].content))
    assert screen.size == (state["width"], state["height"])
    crop = await gui("screenshot", x=x, y=y, width=100, height=40)
    region = Image.open(BytesIO(crop.images[0].content))
    assert region.size == (100, 40)
    assert region.tobytes() == screen.crop((x, y, x + 100, y + 40)).tobytes()
    assert len(set(region.tobytes())) > 1
    assert f"({x}, {y})" in crop.content
    assert "error" in json.loads(
        await gui("screenshot", x=-1, y=1, width=10, height=10)
    )
    assert "error" in json.loads(await gui("focus", window="stale"))
    assert "error" in json.loads(await gui("click", window=target, x=0, y=0))
    assert "error" in json.loads(
        await gui("key", window=target, value="Return sleep 3")
    )
    second = json.loads(await desktop.desktop_app("start", str(app)))
    both = json.loads(await gui("windows"))["windows"]
    assert {w["app"] for w in both} == {app_id, second["id"]}
    assert next(w for w in both if w["active"])["app"] == second["id"]
    assert "error" in json.loads(await gui("type", window=target, value="wrong window"))
    for action, options in [
        ("focus", {}),
        ("move", {"x": x, "y": y}),
        ("scroll", {"x": x, "y": y, "steps": -2}),
        ("drag", {"x": x, "y": y, "end_x": x + 20, "end_y": y}),
        ("click", {"x": x, "y": y}),
        ("type", {"value": "replace me"}),
        ("key", {"value": "ctrl+a"}),
        ("type", {"value": "桌面测试42"}),
    ]:
        response = json.loads(await gui(action, window=target, **options))
        assert response == {"sent": action}, response
    events = Path("/tmp/entry-events").read_text().split()
    assert events.count("scroll") == 2, events
    assert events.count("press") == events.count("release") == 2, events
    assert "move" in events[events.index("press") : events.index("release")], events
    assert Path("/tmp/entry-text").read_text() == "桌面测试42"
    both = json.loads(await gui("windows"))["windows"]
    assert next(w for w in both if w["active"])["app"] == app_id
    await desktop.desktop_app("stop", second["id"])
    print("Native GUI PASS", flush=True)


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
        await check_tray(app)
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
gtk.gtk_entry_new.restype = c.c_void_p
entry = c.c_void_p(gtk.gtk_entry_new())
gtk.gtk_entry_get_text.restype = c.c_char_p
gtk.gtk_container_add(window, entry)
@c.CFUNCTYPE(None, c.c_void_p, c.c_void_p)
def changed(*_):
    with open("/tmp/entry-text", "wb") as output:
        output.write(gtk.gtk_entry_get_text(entry))
gtk.g_signal_connect_data(entry, b"changed", changed, None, None, 0)
gtk.gtk_widget_add_events(entry, (1 << 21) | (1 << 2))
@c.CFUNCTYPE(c.c_int, c.c_void_p, c.POINTER(c.c_int), c.c_void_p)
def event(widget, data, user):
    name = {3: "move", 4: "press", 7: "release", 31: "scroll"}.get(data[0])
    if name:
        with open("/tmp/entry-events", "a") as output:
            print(name, file=output)
    return 0
gtk.g_signal_connect_data(entry, b"event", event, None, None, 0)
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
        await check_gui(app, result["id"])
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
        assert json.loads(await desktop.desktop_gui("windows"))["windows"] == []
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
