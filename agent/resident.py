"""Resident X11 session for one dedicated Agent. Only the child Agent gets the IPC path."""

import asyncio
import base64
import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx
from agno.media import Image
from agno.tools import ToolResult
from websockets.asyncio.server import unix_serve
from websockets.exceptions import ConnectionClosed, WebSocketException

import config
from agent.desktop import HUMAN_CONTROL, Desktop, terminate

log = logging.getLogger(__name__)
WORKSPACE = Path("/workspace")


class NativeProcess:
    """Keep the group leader waitable until its remaining children are stopped."""

    def __init__(self, args, **options):
        self.process = subprocess.Popen(args, **options)
        self.pid = self.process.pid
        self.watcher = asyncio.create_task(self._reap())

    @property
    def returncode(self):
        return self.process.returncode

    def _leader_exited(self):
        # WNOWAIT pins the PID. Never signal a group after reaping its leader,
        # since the OS could then reuse the ID for an unrelated application.
        flags = os.WEXITED | os.WNOWAIT | os.WNOHANG
        return os.waitid(os.P_PID, self.pid, flags) is not None

    async def _reap(self):
        while not self._leader_exited():
            await asyncio.sleep(0.1)
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return self.process.wait()

    async def wait(self):
        # terminate() can time out while waiting for graceful shutdown.
        return await asyncio.shield(self.watcher)


class ResidentDesktop(Desktop):
    def __init__(self):
        super().__init__()
        self.scope = None
        self.session = uuid4().hex
        self.apps = {}
        self.pending = {}
        self.manager = self.bus = self.panel = None
        self.deferred_stops = set()
        self.task_lock = asyncio.Lock()

    async def setup(self):
        await self.start_display()
        self.env["XDG_RUNTIME_DIR"] = self.home.name
        self.bus = await self.spawn(
            "dbus-daemon",
            "--session",
            "--nofork",
            "--print-address=1",
            stdout=asyncio.subprocess.PIPE,
        )
        address = (await self.bus.stdout.readline()).decode().strip()
        if not address:
            raise RuntimeError("Desktop session bus unavailable")
        self.env["DBUS_SESSION_BUS_ADDRESS"] = address
        self.manager = await self.spawn(
            "openbox",
            "--config-file",
            str(Path(__file__).with_name("openbox.xml")),
        )
        while True:
            check = await self.spawn(
                "xprop",
                "-root",
                "_NET_SUPPORTING_WM_CHECK",
                stdout=asyncio.subprocess.PIPE,
            )
            output, _ = await check.communicate()
            if b"window id #" in output:
                break
            if self.manager.returncode is not None:
                raise RuntimeError("Openbox failed to start")
            await asyncio.sleep(0.1)
        self.panel = await self.spawn(
            "tint2",
            "-c",
            str(Path(__file__).with_name("tint2rc")),
        )
        if config.NOVNC_ENABLED:
            self.reader = asyncio.create_task(self.relay())

    async def authorize(self, identity):
        # Sabio 校验私聊可见性和原始消息。共享桌面绑定 Agent 身份。
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                result = await client.post(
                    config.SERVER_URL.rstrip("/") + "/api/desktop/runtime/authorize",
                    headers={"Authorization": "Bearer " + config.API_TOKEN},
                    json=identity,
                )
                result.raise_for_status()
                scope = result.json().get("scope")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise RuntimeError("Sabio desktop authorization failed") from exc
        if not isinstance(scope, str) or not scope:
            raise RuntimeError("Missing desktop authorization")
        if self.scope is None:
            self.scope = scope
        if self.scope != scope:
            raise RuntimeError("Desktop ownership changed. Recreate the container.")

    async def relay(self):
        while True:
            try:
                self.epoch = 0
                async with asyncio.timeout(20):
                    await self.authorize({})
                    await self.register({"session": self.session, "scope": self.scope})
                await self.listen()
            except (OSError, WebSocketException, TimeoutError, RuntimeError) as exc:
                log.warning(
                    "Resident desktop registration interrupted (%s)", type(exc).__name__
                )
            finally:
                self.disconnected()
                if self.ws:
                    await self.ws.close()
                    self.ws = None
            await asyncio.sleep(3)

    def disconnected(self):
        self.may_control = False
        if self.mode == "control":
            self.mode = "paused"
            self.resume.clear()

    async def _command(self, action, target, value):
        if action == "close":
            await self.stop_worker()
            return json.dumps({"closed": True})
        if not self.worker:
            if action == "tab-list":
                return json.dumps({"tabs": []})
            if action != "open":
                return json.dumps(
                    {"error": "Browser closed. Use open to start Chrome."}
                )
            async with asyncio.timeout(30):
                await self.start_worker()
        return await super()._command(action, target, value)

    async def visible_window(self, process):
        # X11 clients may omit _NET_WM_PID. No match cannot prove startup failed.
        if process.returncode is not None:
            return False
        probe = await self.spawn(
            "xdotool",
            "search",
            "--onlyvisible",
            "--pid",
            str(process.pid),
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(1):
                output, _ = await probe.communicate()
        except TimeoutError:
            return None
        finally:
            await terminate(probe)
        if probe.returncode == 0 and output.strip():
            return True
        return None

    async def native(self, action, target, args, directory, keep):
        async def status(key):
            visible = await self.visible_window(self.apps[key])
            return {
                "id": key,
                "window_visible": visible,
                "exit_code": self.apps[key].returncode,
                "running": self.apps[key].returncode is None,
            }

        if action == "list":
            return list(await asyncio.gather(*(status(key) for key in self.apps)))
        if action == "start":
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                raise ValueError("Expected an argument array")
            cwd = (WORKSPACE / directory).resolve(strict=True)
            program = (cwd / target).resolve(strict=True)
            if not cwd.is_relative_to(WORKSPACE) or not program.is_relative_to(
                WORKSPACE
            ):
                raise ValueError(
                    "Executable and working directory must be in /workspace"
                )
            if not cwd.is_dir() or not program.is_file():
                raise ValueError("Invalid application or directory")
            if len(self.apps) >= 12:
                raise ValueError(
                    "Desktop application limit reached. Stop unused apps first."
                )
            key = uuid4().hex
            self.apps[key] = NativeProcess(
                [str(program), *args],
                **self.spawn_options(
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                ),
            )
            self.pending[key] = keep is True
            deadline = asyncio.get_running_loop().time() + 2
            while True:
                result = await status(key)
                if (
                    result["window_visible"] is not None
                    or asyncio.get_running_loop().time() >= deadline
                ):
                    return result
                await asyncio.sleep(0.2)
        if target not in self.apps:
            raise ValueError("Unknown application ID")
        if action == "status":
            return await status(target)
        if action == "stop":
            await terminate(self.apps[target])
            result = await status(target)
            del self.apps[target]
            self.pending.pop(target, None)
            return result
        raise ValueError("Unknown application action")

    async def gui(self, request):
        payload = {
            "request": request,
            "generation": self.generation,
            "panel_pid": self.panel.pid,
            "apps": {
                p.pid: key for key, p in self.apps.items() if p.returncode is None
            },
        }
        process = await self.spawn(
            sys.executable,
            "-I",
            str(Path(__file__).with_name("desktop_gui.py")),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(6):
                output, _ = await process.communicate(json.dumps(payload).encode())
        finally:
            await terminate(process)
        if process.returncode or not output:
            raise RuntimeError("Desktop GUI helper failed")
        if output.startswith(b"\x89PNG"):
            x, y = request.get("x") or 0, request.get("y") or 0
            return ToolResult(
                content=f"Desktop PNG, absolute origin ({x}, {y}), 1 pixel per coordinate",
                images=[Image(content=output, mime_type="image/png")],
            )
        return output.decode().strip()

    async def dispatch(self, op, **data):
        if op == "browser":
            return await self.execute(**data)
        if op == "complete":
            return "done"
        if op not in ("app", "gui"):
            raise ValueError("Unknown desktop request")
        reads = ("list", "status") if op == "app" else ("windows", "screenshot")
        write = data.get("action") not in reads
        generation = self.generation
        if write and not self.resume.is_set():
            return HUMAN_CONTROL
        async with self.action:
            if write and not self.resume.is_set():
                return HUMAN_CONTROL
            if write and generation != self.generation:
                return json.dumps(
                    {"error": "Control changed. Recheck the application list."}
                )
            try:
                if op == "gui":
                    # Drain a dispatched gesture before allowing a takeover, even
                    # when the chat run that initiated it has been cancelled.
                    command = asyncio.create_task(self.gui(data))
                    try:
                        return await asyncio.shield(command)
                    except asyncio.CancelledError:
                        await command
                        raise
                return json.dumps(await self.native(**data))
            except (ValueError, OSError) as exc:
                return json.dumps({"error": str(exc)})

    async def release_control(self):
        # The user may still be interacting with a temporary window when its run ends.
        await asyncio.gather(
            *(terminate(self.apps.pop(key)) for key in self.deferred_stops)
        )
        self.deferred_stops.clear()

    async def finish_apps(self, done):
        self.deferred_stops.update(
            key for key, keep in self.pending.items() if not done or not keep
        )
        self.pending.clear()
        if self.resume.is_set():
            await self.release_control()

    async def handle(self, channel):
        if self.task_lock.locked():
            await channel.send(json.dumps({"error": "Desktop busy"}))
            return
        async with self.task_lock:
            done = False
            run = None
            disconnected = asyncio.create_task(channel.wait_closed())
            try:
                async for raw in channel:
                    request = json.loads(raw)
                    identity = {
                        "person": request.pop("person"),
                        "source": request.pop("source"),
                    }
                    if not all(isinstance(v, str) and v for v in identity.values()):
                        raise ValueError("Missing direct message identity")
                    await self.authorize(identity)
                    current_run = request.pop("run")
                    if not current_run or (run and current_run != run):
                        raise ValueError("Task mismatch")
                    run = current_run
                    operation = asyncio.create_task(self.dispatch(**request))
                    await asyncio.wait(
                        [operation, disconnected], return_when=asyncio.FIRST_COMPLETED
                    )
                    if disconnected.done():
                        operation.cancel()
                        await asyncio.gather(operation, return_exceptions=True)
                        break
                    result = operation.result()
                    if isinstance(result, ToolResult):
                        response = {
                            "content": result.content,
                            "png": base64.b64encode(result.images[0].content).decode(),
                        }
                    else:
                        response = {"result": result}
                    if request["op"] == "complete":
                        done = True
                        break
                    await channel.send(json.dumps(response))
            except ConnectionClosed:
                pass
            except (RuntimeError, ValueError, OSError, TimeoutError) as exc:
                if not disconnected.done():
                    await channel.send(
                        json.dumps({"error": str(exc) or "Desktop operation timed out"})
                    )
            finally:
                disconnected.cancel()
                async with self.action:
                    # Only discard an unresponsive worker. A run owns references, not Chrome.
                    if self.closed:
                        await self.stop_worker()
                        self.closed = False
                        self.recheck = False
                    self.browser_run += 1
                    await self.finish_apps(done)

        # A successful completion permits the next run to acquire the desktop immediately.
        if done:
            await channel.send(json.dumps(response))

    async def shutdown(self):
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        await self.stop_stream()
        await self.stop_worker()
        await asyncio.gather(*(terminate(p) for p in self.apps.values()))
        for process in (self.panel, self.manager, self.bus, self.display):
            await terminate(process)
        if hasattr(self, "home"):
            self.home.cleanup()


async def run_agent(path):
    while True:
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "agno_agent.py",
            env={**os.environ, "SABIO_DESKTOP_SOCKET": path},
        )
        try:
            code = await child.wait()
        finally:
            if child.returncode is None:
                child.terminate()
                try:
                    await asyncio.wait_for(child.wait(), 5)
                except TimeoutError:
                    child.kill()
                    await child.wait()
        if code != 75:
            return code if code >= 0 else 128 - code


async def main():
    if not config.DESKTOP_ENABLED:
        raise RuntimeError("Desktop disabled")
    desktop = ResidentDesktop()
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    try:
        async with asyncio.timeout(30):
            await desktop.setup()
        with tempfile.TemporaryDirectory(prefix="sabio-private-") as private:
            path = private + "/desktop.sock"
            async with unix_serve(
                desktop.handle, path, compression=None, close_timeout=2
            ):
                agent = asyncio.create_task(run_agent(path))
                tasks = [agent, asyncio.create_task(stop.wait())]
                tasks.extend(
                    asyncio.create_task(p.wait())
                    for p in (
                        desktop.display,
                        desktop.manager,
                        desktop.panel,
                        desktop.bus,
                    )
                )
                finished, _ = await asyncio.wait(
                    tasks, return_when=asyncio.FIRST_COMPLETED
                )
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if stop.is_set():
                    return 0
                if agent in finished:
                    return agent.result()
                raise RuntimeError("Resident display process stopped")
    finally:
        await desktop.shutdown()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
