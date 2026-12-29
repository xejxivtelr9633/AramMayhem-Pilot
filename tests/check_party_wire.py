"""Manual Windows CI round trip with the packaged Python libraries.

Use loopback only in the isolated runner. No Web UI, game API or installed
application, no actual LAN addresses or externally routable listener.
"""

import asyncio
import os
from ipaddress import IPv4Network

from backend import party

SDP = (
    "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
    "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
    "a=ice-ufrag:test\r\na=ice-pwd:testing-only\r\n"
    "a=fingerprint:sha-256 " + ":".join(["43"] * 32) + "\r\n"
)


def request(seat, op, **fields):
    return {k: seat[k] for k in ("id", "token", "code")} | {"op": op} | fields


async def run():
    host = party.PartyRendezvous()
    guest = party.PartyRendezvous()
    loopback = "127.0.0.1"
    assert not party.private(loopback)
    party.PRIVATE = (IPv4Network("127.0.0.1/32"),)
    party.DISCOVERY_BIND = loopback
    party.networks = lambda: {loopback: IPv4Network("127.0.0.1/32")}
    try:
        owner = await host.respond({"op": "create", "address": loopback, "capacity": 10})
        assert owner.get("id") == "host", owner.get("error")
        assert len(owner["code"]) == 6 and owner["code"].isdigit()
        wrong = str((int(owner["code"]) + 1) % 1000000).zfill(6)
        assert await guest.respond({"op": "join", "code": wrong, "sdp": SDP}) == {
            "error": "missing"
        }
        join = {"op": "join", "code": owner["code"], "sdp": SDP}
        members = await asyncio.gather(*(guest.respond(join) for _ in range(9)))
        assert all("id" in m for m in members)
        assert await guest.respond(join) == {"error": "full"}
        poll = await host.respond(request(owner, "poll", active=[]))
        assert len(poll["peers"]) == 9 and all(v["offer"] == SDP for v in poll["peers"])
        for p in members:
            assert await host.respond(request(owner, "answer", peer=p["id"], sdp=SDP)) == {}
            assert await guest.respond(request(p, "poll")) == {"sdp": SDP}
        assert await guest.respond(request(members[0], "leave")) == {}
        assert "id" in await guest.respond(join)
        assert await host.respond(request(owner, "leave")) == {}
        assert not host.server and not host.beacon and not host.hub.sweep()
        print(
            "Packaged six-digit UDP/TCP pairing verified: wrong code, 10 seats, full, answer, leave, rejoin, teardown."
        )
    finally:
        await host.close()


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("This smoke check is reserved for the isolated CI runner.")
    asyncio.run(run())
