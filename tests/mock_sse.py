"""HTTP/1.1 test double bound to an ephemeral loopback port."""

import asyncio
import json


class MockSSE:
    def __init__(self, pieces=(), status=200, delay=0.0, finish=True):
        self.pieces = pieces
        self.status = status
        self.delay = delay
        self.finish = finish
        self.requests = []
        self.tasks = set()

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        port = self.server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/v1"
        return self

    async def __aexit__(self, *_):
        self.server.close()
        await self.server.wait_closed()
        for job in list(self.tasks):
            job.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            headers = (await reader.readuntil(b"\r\n\r\n")).decode()
            length = next(
                int(line.split(":", 1)[1])
                for line in headers.splitlines()
                if line.lower().startswith("content-length:")
            )
            payload = json.loads(await reader.readexactly(length))
            self.requests.append((headers, payload))
            writer.write(
                (
                    f"HTTP/1.1 {self.status} Test\r\nContent-Type: text/event-stream; charset=utf-8"
                    "\r\nConnection: close\r\n\r\n"
                ).encode()
            )
            await writer.drain()
            if self.status != 200:
                writer.write(b"private_error_response")
                return
            writer.write(b': comment\r\n\r\ndata: {"choices":[]}\n\n')
            await writer.drain()
            for piece in self.pieces:
                if self.delay:
                    await asyncio.sleep(self.delay)
                part = json.dumps({"choices": [{"delta": {"content": piece}}]}, ensure_ascii=False)
                event = f"data: {part}\r\n\r\n".encode()
                # Arbitrary TCP splits, including inside a UTF-8 character.
                writer.write(event[:37])
                await writer.drain()
                writer.write(event[37:])
                await writer.drain()
            if self.finish:
                writer.write(b"data: [DONE]\n\n")
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            self.tasks.discard(task)
