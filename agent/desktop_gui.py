"""One X11 operation per low-privilege process. No model-supplied command lines."""

import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image
from Xlib import X, Xatom, display, error
from Xlib.ext import res, xtest


def number(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Expected integer in [{low}, {high}]")
    return value


def capture(root, request, width, height):
    if any(request.get(k) is not None for k in ("x", "y", "width", "height")):
        x = number(request.get("x"), 0, width - 1)
        y = number(request.get("y"), 0, height - 1)
        width = number(request.get("width"), 1, width - x)
        height = number(request.get("height"), 1, height - y)
    else:
        x = y = 0
    # Xvfb is configured for 24-bit TrueColor with 32-bit scanline pixels.
    pixels = root.get_image(x, y, width, height, X.ZPixmap, 0xFFFFFFFF)
    image = Image.frombytes("RGB", (width, height), pixels.data, "raw", "BGRX")
    png = io.BytesIO()
    image.save(png, "PNG", compress_level=3)
    if png.tell() > 18 * 1024 * 1024:
        raise ValueError("Image too large. Request a smaller crop.")
    sys.stdout.buffer.write(png.getvalue())


def owner_pid(conn, win):
    # XRes reports the local X client, including embedded icons without _NET_WM_PID.
    ids = conn.res_query_client_ids(
        [{"client": win.id, "mask": res.LocalClientPIDMask}]
    ).ids
    return next((item.value[0] for item in ids if item.value), None)


def windows(conn, root, apps, generation, panel_pid):
    def prop(win, name, kind):
        item = win.get_property(conn.intern_atom(name), kind, 0, 256)
        return item.value if item else []

    def application(pid):
        if pid:
            return apps.get(str(os.getpgid(pid)))

    def describe(win, app, kind):
        geo = win.get_geometry()
        pos = root.translate_coords(win, 0, 0)
        title = prop(win, "_NET_WM_NAME", conn.intern_atom("UTF8_STRING"))
        return {
            "window": f"{generation}:{app}:{win.id}",
            "kind": kind,
            "app": app,
            "title": bytes(title).decode("utf-8", errors="replace"),
            "active": bool(active and active[0] == win.id),
            "visible": win.get_attributes().map_state == X.IsViewable,
            "x": pos.x,
            "y": pos.y,
            "width": geo.width,
            "height": geo.height,
        }

    active = prop(root, "_NET_ACTIVE_WINDOW", Xatom.WINDOW)
    clients = [
        conn.create_resource_object("window", xid)
        for xid in prop(root, "_NET_CLIENT_LIST_STACKING", Xatom.WINDOW)
    ]
    dock = conn.intern_atom("_NET_WM_WINDOW_TYPE_DOCK")
    menus = {
        conn.intern_atom("_NET_WM_WINDOW_TYPE_" + name)
        for name in ("MENU", "POPUP_MENU", "DROPDOWN_MENU")
    }
    gone = (error.BadWindow, error.BadDrawable, ProcessLookupError, OverflowError)
    tray_apps = set()
    popups = []
    for win in clients:
        try:
            types = prop(win, "_NET_WM_WINDOW_TYPE", Xatom.ATOM)
            if dock in types:
                # Tint2 embeds each XEmbed client inside its own socket. Never
                # expose the panel itself, task buttons, clock or unrelated docks.
                if owner_pid(conn, win) != panel_pid:
                    continue
                for socket in win.query_tree().children:
                    if owner_pid(conn, socket) != panel_pid:
                        continue
                    for icon in socket.query_tree().children:
                        app = application(owner_pid(conn, icon))
                        if app and icon.get_attributes().map_state == X.IsViewable:
                            tray_apps.add(app)
                            yield describe(icon, app, "tray")
            elif menus.intersection(types):
                popups.append(win)
            else:
                pid = prop(win, "_NET_WM_PID", Xatom.CARDINAL)
                app = application(pid[0]) if pid else None
                if app:
                    yield describe(win, app, "window")
        except gone:
            continue

    # Override-redirect menus bypass Openbox and its managed client list.
    unmanaged = root.query_tree().children if tray_apps else ()
    for win in unmanaged:
        try:
            if win.get_attributes().override_redirect and menus.intersection(
                prop(win, "_NET_WM_WINDOW_TYPE", Xatom.ATOM)
            ):
                popups.append(win)
        except gone:
            continue
    for win in popups:
        try:
            app = application(owner_pid(conn, win))
            if app in tray_apps and win.get_attributes().map_state == X.IsViewable:
                yield describe(win, app, "tray-menu")
            elif win in clients:
                # Non-tray menus keep the normal focus requirement.
                pid = prop(win, "_NET_WM_PID", Xatom.CARDINAL)
                app = application(pid[0]) if pid else None
                if app:
                    yield describe(win, app, "window")
        except gone:
            continue


def pointer(conn, root, win, request):
    action = request["action"]
    xid = int(win["window"].split(":")[-1])

    def point(prefix):
        screen = conn.screen()
        right = min(screen.width_in_pixels, win["x"] + win["width"])
        bottom = min(screen.height_in_pixels, win["y"] + win["height"])
        return (
            number(request.get(prefix + "x"), max(0, win["x"]), right - 1),
            number(request.get(prefix + "y"), max(0, win["y"]), bottom - 1),
        )

    def move(x, y):
        xtest.fake_input(conn, X.MotionNotify, x=x, y=y)
        conn.sync()

    x, y = point("")
    if action == "drag":
        end_x, end_y = point("end_")
    if action == "scroll":
        steps = number(request.get("steps"), -10, 10)
        if not steps:
            raise ValueError("Scroll steps cannot be zero")
        button, count = (5 if steps > 0 else 4), abs(steps)
    elif action == "click":
        choice = request.get("value") or "left"
        if choice not in ("left", "right", "middle", "double"):
            raise ValueError("Invalid mouse button")
        button = {"left": 1, "right": 3, "middle": 2, "double": 1}[choice]
        count = 2 if choice == "double" else 1
    else:
        button, count = 1, 1

    def check_target(x, y):
        # Walk from root through Openbox's frame to the actual client before pressing.
        node = root
        for _ in range(12):
            node = node.translate_coords(root, x, y).child
            if not node:
                raise ValueError("Point is obscured or outside the desktop")
            if node.id == xid:
                break
        else:
            raise ValueError("Cannot confirm window at point")

    check_target(x, y)
    if action == "drag":
        check_target(end_x, end_y)
    move(x, y)
    if action == "move":
        return
    for _ in range(count):
        check_target(x, y)
        xtest.fake_input(conn, X.ButtonPress, button)
        try:
            conn.sync()
            if action == "drag":
                for index in range(1, 13):
                    time.sleep(0.015)
                    move(x + (end_x - x) * index // 12, y + (end_y - y) * index // 12)
        finally:
            xtest.fake_input(conn, X.ButtonRelease, button)
            conn.sync()
        if count > 1:
            time.sleep(0.05)


def operate(conn, payload):
    request = payload["request"]
    action = request.get("action")
    screen = conn.screen()
    root = screen.root
    width, height = screen.width_in_pixels, screen.height_in_pixels
    if action == "screenshot":
        capture(root, request, width, height)
        return
    items = list(
        windows(
            conn, root, payload["apps"], payload["generation"], payload["panel_pid"]
        )
    )
    if action == "windows":
        return {"width": width, "height": height, "windows": items}
    win = next((w for w in items if w["window"] == request.get("window")), None)
    if not win:
        raise ValueError("Unknown or stale Native window. Refresh windows.")
    xid = win["window"].split(":")[-1]
    value = request.get("value")
    if win["kind"] in ("tray", "tray-menu"):
        if not win["visible"] or action not in ("click", "move"):
            raise ValueError("Tray targets only accept move and click")
        pointer(conn, root, win, request)
    elif action == "focus":
        subprocess.run(
            ["xdotool", "windowactivate", "--sync", xid], check=True, timeout=2
        )
    elif not win["active"] or not win["visible"]:
        raise ValueError("Focus the Native window and recheck the screen first")
    elif action in ("click", "move", "drag", "scroll"):
        pointer(conn, root, win, request)
    elif action == "type":
        if (
            not isinstance(value, str)
            or not 0 < len(value) <= 256
            or not value.isprintable()
        ):
            raise ValueError("Expected 1-256 printable characters")
        subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("desktop_paste.py"))],
            input=value.encode(),
            check=True,
            timeout=3,
        )
    elif action == "key":
        if not isinstance(value, str) or not re.fullmatch(
            r"(?:(?:ctrl|shift|alt)\+){0,3}(?:[a-zA-Z0-9]|F[1-9]|F1[0-2]|Return|Enter|Tab|Escape|BackSpace|Delete|space|Left|Right|Up|Down|Home|End|Page_Up|Page_Down)",
            value,
        ):
            raise ValueError("Unsupported key combination")
        subprocess.run(
            ["xdotool", "key", "--clearmodifiers", value.replace("Enter", "Return")],
            check=True,
            timeout=2,
        )
    else:
        raise ValueError("Unknown GUI action")
    return {"sent": action}


if __name__ == "__main__":
    connection = display.Display()
    try:
        result = operate(connection, json.load(sys.stdin))
        if result is not None:
            print(json.dumps(result))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
    except (subprocess.SubprocessError, error.XError):
        print(
            json.dumps({"error": "X11 operation failed. Recheck windows and screen."})
        )
    finally:
        connection.close()
