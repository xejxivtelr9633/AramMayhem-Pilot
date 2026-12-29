"""Opt-in rendezvous for the desktop. The panel and game APIs stay on loopback."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
from ipaddress import IPv4Address, IPv4Network

import psutil

from backend.party_hub import MAX_BODY, PairError, PairHub, check_message, valid_sdp

LAN_PORT = 47756
MAGIC = b"PILOT/1 "
PRIVATE = tuple(
    IPv4Network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
)


def private(value):
    try:
        addr = IPv4Address(value)
    except ValueError:
        return False
    return any(addr in net for net in PRIVATE)


def interfaces():
    """Offer the user a choice of private adapters. Do not report MACs or device names."""
    try:
        stats = psutil.net_if_stats()
        return list(
            dict.fromkeys(
                item.address
                for name, items in psutil.net_if_addrs().items()
                if name in stats and stats[name].isup
                for item in items
                if item.family == socket.AF_INET and private(item.address)
            )
        )
    except (psutil.Error, OSError):
        return []


def lan_target(code):
    if len(code) != 20:
        raise PairError("code")
    raw = base64.b32decode(code[:8])
    if not private(raw[:4]):
        raise PairError("code")
    return str(IPv4Address(raw[:4]))


def pack(obj):
    return MAGIC + json.dumps(obj, separators=(",", ":")).encode("ascii") + b"\n"


async def unpack(reader):
    line = await reader.readline()
    if not line.startswith(MAGIC) or not line.endswith(b"\n") or len(line) > MAX_BODY:
        raise PairError("protocol")
    obj = json.loads(line[len(MAGIC) :])
    if not isinstance(obj, dict):
        raise PairError("protocol")
    return obj


async def guest_request(data):
    """The peer address is encoded, never a hostname, protocol, port or request path."""
    ip = lan_target(data["code"])
    reader, writer = await asyncio.open_connection(
        ip, LAN_PORT, limit=MAX_BODY, family=socket.AF_INET
    )
    try:
        writer.write(pack(data))
        await writer.drain()
        reply = await unpack(reader)
        if "error" in reply:
            raise PairError(
                reply["error"]
                if reply["error"] in ("full", "expired", "busy", "sdp")
                else "protocol"
            )
        if data["op"] == "join":
            check_message(
                {
                    "op": "poll",
                    "code": data["code"],
                    "id": reply.get("id"),
                    "token": reply.get("token"),
                }
            )
            check_message({"op": "create", "capacity": reply.get("capacity")})
            return {k: reply[k] for k in ("id", "token", "capacity")} | {"code": data["code"]}
        if data["op"] == "poll":
            if reply.get("sdp") != "" and not valid_sdp(reply.get("sdp")):
                raise PairError("protocol")
            return {"sdp": reply["sdp"]}
        return {}
    finally:
        writer.close()


class PartyRendezvous:
    """The LAN listener exists only for the lifetime of an explicitly created room."""

    def __init__(self):
        self.hub = PairHub(limit=1)
        self.server = self.reaper = None
        self.lock = asyncio.Lock()
        self.pending = 0

    async def close(self):
        if self.reaper and self.reaper is not asyncio.current_task():
            self.reaper.cancel()
        self.reaper = None
        if self.server:
            server, self.server = self.server, None
            server.close()
            await server.wait_closed()
        self.hub.rooms.clear()

    async def _expire(self):
        while self.server:
            await asyncio.sleep(5)
            async with self.lock:
                if not self.hub.sweep():
                    await self.close()
                    return

    async def _incoming(self, reader, writer):
        ip = writer.get_extra_info("peername")
        if not ip or not private(ip[0]) or self.pending >= 24:
            writer.close()
            return
        self.pending += 1
        try:
            async with asyncio.timeout(4):
                try:
                    data = await unpack(reader)
                    if data.get("op") not in ("join", "poll", "leave") or data.get("id") == "host":
                        raise PairError("denied")
                    result = self.hub.handle(data)
                except PairError as e:
                    result = {"error": str(e)}
                writer.write(pack(result))
                await writer.drain()
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            self.pending -= 1
            writer.close()

    async def _create(self, data, address):
        if not isinstance(address, str) or address not in await asyncio.to_thread(interfaces):
            raise PairError("address")
        async with self.lock:
            if self.server and self.hub.sweep():
                raise PairError("busy")
            await self.close()
            try:
                self.server = await asyncio.start_server(
                    self._incoming,
                    address,
                    LAN_PORT,
                    family=socket.AF_INET,
                    limit=MAX_BODY,
                    backlog=24,
                )
            except OSError:
                raise PairError("port") from None
            self.reaper = asyncio.create_task(self._expire())
            return self.hub.handle(data, local_address=IPv4Address(address).packed)

    async def respond(self, body):
        try:
            if not isinstance(body, dict):
                raise PairError("invalid")
            data = body.copy()
            address = data.pop("address", None) if data.get("op") == "create" else None
            check_message(data)
            if data["op"] == "create":
                return await self._create(data, address)
            if data.get("id") == "host":
                async with self.lock:
                    result = self.hub.handle(data)
                    if data["op"] == "leave":
                        await self.close()
                    return result
            if data["op"] not in ("join", "poll", "leave"):
                raise PairError("denied")
            async with asyncio.timeout(4):
                return await guest_request(data)
        except PairError as e:
            return {"error": str(e)}
        except (OSError, ValueError, RecursionError):
            return {"error": "network"}
