"""Opt-in rendezvous for the desktop. The panel and game APIs stay on loopback."""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import socket
import time
from ipaddress import IPv4Address, IPv4Network

import psutil

from backend.party_hub import MAX_BODY, PairError, PairHub, check_message, valid_sdp

LAN_PORT = 47756
MAGIC = b"PILOT/2 "
DISCOVERY_BIND = "0.0.0.0"
FIND = b"AMP2?"
HERE = b"AMP2!"
PRIVATE = tuple(
    IPv4Network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
)


def private(value):
    try:
        addr = IPv4Address(value)
    except ValueError:
        return False
    return any(addr in net for net in PRIVATE)


def networks():
    """Private IPv4 networks only. Do not send a global broadcast or probe hosts."""
    result = {}
    try:
        stats = psutil.net_if_stats()
        for name, items in psutil.net_if_addrs().items():
            if name not in stats or not stats[name].isup:
                continue
            for item in items:
                if item.family != socket.AF_INET or not private(item.address) or not item.netmask:
                    continue
                try:
                    net = IPv4Network((item.address, item.netmask), strict=False)
                except ValueError:
                    continue
                if any(net.subnet_of(area) for area in PRIVATE) and net.prefixlen <= 30:
                    result[item.address] = net
    except (psutil.Error, OSError):
        pass
    return result


def interfaces():
    return list(networks())


def packet(kind, nonce, code):
    # Avoid broadcasting a literal invite, never include a profile or SDP.
    # Six digits are a room locator, not a strong secret. Use a trusted LAN.
    body = kind + nonce
    return body + hmac.digest(code.encode("ascii"), body, "sha256")


class Beacon(asyncio.DatagramProtocol):
    def __init__(self, code, net):
        self.code = code
        self.net = net
        self.tick = self.requests = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if (
            len(data) != len(FIND) + 16 + 32
            or not data.startswith(FIND)
            or not private(addr[0])
            or IPv4Address(addr[0]) not in self.net
            or addr[1] < 1024
        ):
            return
        second = int(time.monotonic())
        if second != self.tick:
            self.tick, self.requests = second, 0
        self.requests += 1
        if self.requests > 48:
            return
        nonce = data[len(FIND) : len(FIND) + 16]
        if hmac.compare_digest(data, packet(FIND, nonce, self.code)):
            self.transport.sendto(packet(HERE, nonce, self.code), addr)


class Replies(asyncio.DatagramProtocol):
    def __init__(self, expected, net, found):
        self.expected, self.net, self.found = expected, net, found

    def datagram_received(self, data, addr):
        if (
            addr[1] == LAN_PORT
            and private(addr[0])
            and IPv4Address(addr[0]) in self.net
            and hmac.compare_digest(self.expected, data)
            and len(self.found) < 2
        ):
            self.found.add(addr[0])


async def listen(code, net):
    # Directed broadcasts arrive on the wildcard UDP socket. Beacon filters them
    # by the selected LAN. Only the selected address can receive TCP signaling.
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: Beacon(code, net), local_addr=(DISCOVERY_BIND, LAN_PORT), family=socket.AF_INET
    )
    return transport


async def discover(code):
    nonce = secrets.token_bytes(16)
    query, expected = packet(FIND, nonce, code), packet(HERE, nonce, code)
    found, sockets = set(), []
    loop = asyncio.get_running_loop()
    try:
        for ip, net in (await asyncio.to_thread(networks)).items():
            try:
                transport, _ = await loop.create_datagram_endpoint(
                    lambda net=net: Replies(expected, net, found),
                    local_addr=(ip, 0),
                    family=socket.AF_INET,
                    allow_broadcast=True,
                )
            except OSError:
                continue
            sockets.append((transport, (str(net.broadcast_address), LAN_PORT)))
        if not sockets:
            raise PairError("address")
        for delay in (0.23, 0.32, 0.55):
            for transport, target in sockets:
                transport.sendto(query, target)
            await asyncio.sleep(delay)
            if found and delay > 0.23:
                break
        if not found:
            raise PairError("missing")
        if len(found) != 1:
            raise PairError("collision")
        return found.pop()
    finally:
        for transport, _ in sockets:
            transport.close()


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


async def guest_request(ip, data):
    """Only use the actual source of a matching LAN discovery reply."""
    if not private(ip):
        raise PairError("address")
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
        self.server = self.reaper = self.beacon = self.net = None
        self.lock = asyncio.Lock()
        self.pending = 0
        self.targets = {}
        self.invalid = {}
        self.attempt_window = 0

    async def close(self):
        self.targets.clear()
        await self._stop_host()

    async def _stop_host(self):
        if self.reaper and self.reaper is not asyncio.current_task():
            self.reaper.cancel()
        self.reaper = None
        if self.beacon:
            self.beacon.close()
            self.beacon = None
        self.net = None
        self.invalid.clear()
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
                    await self._stop_host()
                    return

    async def _incoming(self, reader, writer):
        ip = writer.get_extra_info("peername")
        if (
            not ip
            or not private(ip[0])
            or not self.net
            or IPv4Address(ip[0]) not in self.net
            or self.pending >= 24
        ):
            writer.close()
            return
        self.pending += 1
        try:
            async with asyncio.timeout(4):
                try:
                    data = await unpack(reader)
                    if data.get("op") not in ("join", "poll", "leave") or data.get("id") == "host":
                        raise PairError("denied")
                    if data["op"] == "join":
                        now = time.monotonic()
                        if now >= self.attempt_window:
                            self.attempt_window = now + 30
                            self.invalid.clear()
                        if len(self.invalid) >= 128 or self.invalid.get(ip[0], 0) >= 8:
                            raise PairError("busy")
                        if (
                            not isinstance(data.get("code"), str)
                            or data["code"] not in self.hub.rooms
                        ):
                            self.invalid[ip[0]] = self.invalid.get(ip[0], 0) + 1
                            raise PairError("expired")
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
        adapters = await asyncio.to_thread(networks)
        if not isinstance(address, str) or address not in adapters:
            raise PairError("address")
        async with self.lock:
            if self.server and self.hub.sweep():
                raise PairError("busy")
            await self._stop_host()
            self.net = adapters[address]
            owner = self.hub.handle(data)
            try:
                self.server = await asyncio.start_server(
                    self._incoming,
                    address,
                    LAN_PORT,
                    family=socket.AF_INET,
                    limit=MAX_BODY,
                    backlog=24,
                )
                self.beacon = await listen(owner["code"], self.net)
            except asyncio.CancelledError:
                await self._stop_host()
                raise
            except OSError:
                await self._stop_host()
                raise PairError("port") from None
            self.reaper = asyncio.create_task(self._expire())
            return owner

    async def _guest(self, data):
        if data["op"] == "join":
            ip = await discover(data["code"])
            reply = await guest_request(ip, data)
            if len(self.targets) >= 16:
                self.targets.pop(next(iter(self.targets)))
            self.targets[(reply["code"], reply["id"], reply["token"])] = ip
            return reply
        key = (data["code"], data["id"], data["token"])
        ip = self.targets.get(key)
        if not ip:
            raise PairError("expired")
        if data["op"] == "leave":
            del self.targets[key]
        return await guest_request(ip, data)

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
                        await self._stop_host()
                    return result
            if data["op"] not in ("join", "poll", "leave"):
                raise PairError("denied")
            async with asyncio.timeout(5):
                return await self._guest(data)
        except PairError as e:
            return {"error": str(e)}
        except (OSError, ValueError, RecursionError):
            return {"error": "network"}
