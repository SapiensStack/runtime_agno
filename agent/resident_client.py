"""One private IPC connection per direct run. Never expose the display to the model."""

import asyncio
import base64
import json
import os

from agno.media import Image
from agno.tools import ToolResult
from websockets.asyncio.client import unix_connect


class ResidentClient:
    def __init__(self, source, person):
        self.source = source
        self.person = person
        self.run = None
        self.channel = None
        self.closed = False
        self.lock = asyncio.Lock()

    @property
    def active(self):
        return self.channel is not None and not self.closed

    async def request(self, op, **fields):
        async with self.lock:
            if self.closed or not self.run:
                raise RuntimeError("Desktop task ended")
            if not self.channel:
                self.channel = await unix_connect(
                    os.environ["SABIO_DESKTOP_SOCKET"],
                    max_size=25 * 1024 * 1024,
                    compression=None,
                    close_timeout=2,
                )
            try:
                async with asyncio.timeout(660):
                    await self.channel.send(
                        json.dumps(
                            {
                                "run": self.run,
                                "op": op,
                                "person": self.person,
                                "source": self.source,
                                **fields,
                            }
                        )
                    )
                    response = json.loads(await self.channel.recv())
            except BaseException:
                await self.close()
                raise
            if "error" in response:
                await self.close()
                raise RuntimeError(response["error"])
            if "png" in response:
                return ToolResult(
                    content="Current browser viewport",
                    images=[
                        Image(
                            content=base64.b64decode(response["png"], validate=True),
                            mime_type="image/png",
                        )
                    ],
                )
            return response["result"]

    async def execute(self, action, target, value):
        return await self.request("browser", action=action, target=target, value=value)

    async def complete(self):
        await self.request("complete")

    async def close(self):
        self.closed = True
        if self.channel:
            await self.channel.close()
