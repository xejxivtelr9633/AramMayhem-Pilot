"""Short-lived WebRTC rendezvous. This module has no game, account or file access."""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field

HOST_TTL = 90
JOIN_TTL = 38
MAX_SDP = 8192
MAX_BODY = 12000
ID = re.compile(r"[a-f0-9]{16}")
CODE = re.compile(r"[0-9]{6}")
TOKEN = re.compile(r"[a-f0-9]{48}")


class PairError(ValueError):
    """Stable public error codes. Never echo an invitation, token or SDP."""


def valid_sdp(value):
    if not isinstance(value, str) or not 100 <= len(value) <= MAX_SDP:
        return False
    if not value.isascii() or not value.startswith("v=0\r\n") or "\0" in value:
        return False
    lines = value.splitlines()
    media = [line for line in lines if line.startswith("m=")]
    return (
        len(media) == 1
        and re.fullmatch(r"m=application \d{1,5} UDP/DTLS/SCTP webrtc-datachannel", media[0])
        is not None
        and any(line.startswith("a=fingerprint:sha-256 ") for line in lines)
        and any(line.startswith("a=ice-ufrag:") for line in lines)
        and any(line.startswith("a=ice-pwd:") for line in lines)
        and sum(line.startswith("a=candidate:") for line in lines) <= 48
    )


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def check_message(data):
    """Allow-list fields on both sides of the network boundary."""
    if not isinstance(data, dict):
        raise PairError("invalid")
    op = data.get("op")
    fields = {"op"}
    if op != "create":
        fields.add("code")
        if not isinstance(data.get("code"), str) or not CODE.fullmatch(data["code"]):
            raise PairError("code")
        if op != "join":
            fields.update(("id", "token"))
            if data.get("id") != "host" and not valid_id(data.get("id")):
                raise PairError("invalid")
            if not isinstance(data.get("token"), str) or not TOKEN.fullmatch(data["token"]):
                raise PairError("invalid")
    if op in ("create", "resize"):
        fields.add("capacity")
        n = data.get("capacity")
        if type(n) is not int or not 2 <= n <= 10:
            raise PairError("capacity")
    elif op == "poll":
        if data["id"] == "host":
            fields.add("active")
            active = data.get("active")
            if not isinstance(active, list) or len(active) > 9 or not all(map(valid_id, active)):
                raise PairError("invalid")
    elif op in ("join", "answer", "drop"):
        if op != "join":
            fields.add("peer")
            if not valid_id(data.get("peer")):
                raise PairError("invalid")
        if op != "drop":
            fields.add("sdp")
            if not valid_sdp(data.get("sdp")):
                raise PairError("sdp")
    elif op != "leave":
        raise PairError("invalid")
    if fields != data.keys():
        raise PairError("invalid")


@dataclass
class Peer:
    expires: float
    offer: str
    answer: str = ""
    token: str = field(default_factory=lambda: secrets.token_hex(24), repr=False)


@dataclass
class Room:
    expires: float
    capacity: int
    peers: dict[str, Peer] = field(default_factory=dict)
    token: str = field(default_factory=lambda: secrets.token_hex(24), repr=False)


class PairHub:
    """The host is always seat one. Hold reservations during ICE, even in concurrent joins."""

    def __init__(self, limit=256, clock=time.monotonic):
        self.rooms: dict[str, Room] = {}
        self.clock = clock
        self.limit = limit
        self.lock = threading.Lock()
        self.retired: dict[str, float] = {}

    def _allocate(self, now):
        # Keep leading zeroes. The short invitation never authorizes host operations.
        for _ in range(32):
            code = f"{secrets.randbelow(1_000_000):06d}"
            if code not in self.rooms and code not in self.retired:
                return code
        raise PairError("busy")

    def _retire(self, code, now):
        self.rooms.pop(code, None)
        # Prevent a recent invitation from immediately pointing to a different room.
        if len(self.retired) >= 4096:
            self.retired.pop(next(iter(self.retired)))
        self.retired[code] = now + HOST_TTL

    def _purge(self, now):
        while self.retired:
            code = next(iter(self.retired))
            if self.retired[code] > now:
                break
            del self.retired[code]
        for code, room in list(self.rooms.items()):
            if room.expires <= now:
                self._retire(code, now)
            else:
                for pid in [k for k, p in room.peers.items() if p.expires <= now]:
                    del room.peers[pid]

    def sweep(self):
        with self.lock:
            self._purge(self.clock())
            return len(self.rooms)

    def handle(self, request):
        check_message(request)
        with self.lock:
            now = self.clock()
            self._purge(now)
            op = request["op"]
            if op == "create":
                if len(self.rooms) >= self.limit:
                    raise PairError("busy")
                code = self._allocate(now)
                room = self.rooms[code] = Room(now + HOST_TTL, request["capacity"])
                return {"code": code, "id": "host", "token": room.token, "capacity": room.capacity}

            code = request["code"]
            room = self.rooms.get(code)
            if not room:
                raise PairError("expired")
            if op == "join":
                if len(room.peers) + 1 >= room.capacity:
                    raise PairError("full")
                pid = secrets.token_hex(8)
                peer = room.peers[pid] = Peer(now + JOIN_TTL, request["sdp"])
                return {"code": code, "id": pid, "token": peer.token, "capacity": room.capacity}

            pid = request["id"]
            owner = pid == "host"
            member = room if owner else room.peers.get(pid)
            if not member or not secrets.compare_digest(request["token"], member.token):
                raise PairError("expired")
            if op == "leave":
                if owner:
                    self._retire(code, now)
                else:
                    del room.peers[pid]
                return {}
            if not owner:
                if op != "poll":
                    raise PairError("denied")
                return {"sdp": member.answer}

            room.expires = now + HOST_TTL
            if op == "resize":
                if request["capacity"] < len(room.peers) + 1:
                    raise PairError("occupied")
                room.capacity = request["capacity"]
                return {"capacity": room.capacity}
            if op == "poll":
                # Only a host's verified data channels keep seats alive. Discard both
                # descriptions as soon as the first authenticated channel is confirmed.
                for key in request["active"]:
                    if active := room.peers.get(key):
                        active.expires = now + HOST_TTL
                        active.offer = active.answer = ""
                return {
                    "capacity": room.capacity,
                    "peers": [{"id": key, "offer": p.offer} for key, p in room.peers.items()],
                }
            key = request["peer"]
            if op == "drop":
                room.peers.pop(key, None)
                return {}
            peer = room.peers.get(key)
            if not peer:
                raise PairError("gone")
            if not peer.offer and peer.answer != request["sdp"]:
                raise PairError("gone")
            peer.offer = ""
            peer.answer = request["sdp"]
            return {}
