"""Rendezvous and local API tests. No listener, game, external service or desktop is started."""

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from backend import party
from backend.main import create_app
from backend.party_hub import HOST_TTL, JOIN_TTL, MAX_SDP, PairError, PairHub

SDP = (
    "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"
    "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
    "a=ice-ufrag:demo\r\na=ice-pwd:testing-only\r\n"
    "a=fingerprint:sha-256 " + ":".join(["42"] * 32) + "\r\n"
)
CREATE = {"op": "create", "capacity": 5}
ADDRESS = "192.168.123.4"


def command(who, op, **kw):
    return {k: who[k] for k in ("code", "id", "token")} | {"op": op} | kw


def invite(host):
    return {"code": host["code"], "op": "join", "sdp": SDP}


@pytest.mark.parametrize("limit", [None, "5", False, 1, 0, -1, 2.5, 11, 100])
def test_capacity_bounds(limit):
    with pytest.raises(PairError, match="capacity"):
        PairHub().handle({"op": "create", "capacity": limit})


def test_seats_include_host_in_atomic_join():
    hub = PairHub()
    host = hub.handle({**CREATE, "capacity": 10})

    def attempt(_):
        try:
            return hub.handle(invite(host))
        except PairError as e:
            assert str(e) == "full"
            return None

    with ThreadPoolExecutor(max_workers=20) as pool:
        peers = list(filter(None, pool.map(attempt, range(40))))
    assert len({p["id"] for p in peers}) == len(peers) == 9
    assert len({p["token"] for p in [host, *peers]}) == 10
    with pytest.raises(PairError, match="occupied"):
        hub.handle(command(host, "resize", capacity=9))
    hub.handle(command(peers[0], "leave"))
    assert hub.handle(command(host, "resize", capacity=9)) == {"capacity": 9}
    with pytest.raises(PairError, match="full"):
        hub.handle(invite(host))
    hub.handle(command(host, "resize", capacity=10))
    assert hub.handle(invite(host))["capacity"] == 10


def test_only_host_can_control_or_answer_and_leases_purge_sdp():
    clock = [0]
    hub = PairHub(clock=lambda: clock[0])
    host = hub.handle(CREATE)
    guest = hub.handle(invite(host))
    second = hub.handle(invite(host))
    for op, kw in (
        ("resize", {"capacity": 9}),
        ("drop", {"peer": second["id"]}),
        ("answer", {"peer": second["id"], "sdp": SDP}),
    ):
        with pytest.raises(PairError, match="denied"):
            hub.handle(command(guest, op, **kw))
    with pytest.raises(PairError, match="expired"):
        hub.handle(command(host, "leave") | {"token": guest["token"]})
    with pytest.raises(PairError, match="expired"):
        hub.handle(command(second, "poll") | {"token": guest["token"]})
    batch = hub.handle(command(host, "poll", active=[]))
    assert batch["peers"][0] == {"id": guest["id"], "offer": SDP}
    assert "token" not in str(batch)
    hub.handle(command(host, "answer", peer=guest["id"], sdp=SDP))
    assert hub.handle(command(guest, "poll")) == {"sdp": SDP}
    assert hub.handle(command(second, "poll")) == {"sdp": ""}
    hub.handle(command(host, "poll", active=[guest["id"]]))
    assert hub.handle(command(guest, "poll")) == {"sdp": ""}
    clock[0] += JOIN_TTL + 1
    assert hub.handle(command(host, "poll", active=[guest["id"]]))["peers"] == [
        {"id": guest["id"], "offer": ""}
    ]
    clock[0] += HOST_TTL + 1
    assert hub.sweep() == 0
    with pytest.raises(PairError, match="expired"):
        hub.handle(invite(host))


def test_closed_room_and_disconnected_seats():
    hub = PairHub(limit=1)
    host = hub.handle(CREATE)
    with pytest.raises(PairError, match="busy"):
        hub.handle(CREATE)
    member = hub.handle(invite(host))
    hub.handle(command(host, "drop", peer=member["id"]))
    with pytest.raises(PairError, match="expired"):
        hub.handle(command(member, "poll"))
    hub.handle(command(host, "leave"))
    assert not hub.rooms
    other = hub.handle(CREATE)
    assert other["code"] != host["code"]
    with pytest.raises(PairError, match="expired"):
        hub.handle(invite(host))


@pytest.mark.parametrize(
    "extra",
    [
        {"op": "board"},
        {"sdp": "a" * MAX_SDP},
        {"sdp": SDP + "m=audio 7 RTP/SAVPF 0\r\n"},
        {"sdp": SDP + "m=video 1\r\n"},
        {"sdp": SDP + "a=candidate:a\r\n" * 49},
        {"name": "有人"},
        {"damage": 5},
        {"records": [{"damage": 7}]},
        {"rate": 120},
        {"token": "untrusted"},
        {"code": "127.0.0.1"},
        {"sdp": None},
    ],
)
def test_signaling_carries_no_profiles_or_game_frames(extra):
    hub = PairHub()
    host = hub.handle(CREATE)
    with pytest.raises(PairError):
        hub.handle(invite(host) | extra)
    assert not hub.rooms[host["code"]].peers


@pytest.mark.parametrize(
    "ip", ["127.0.0.1", "8.8.8.8", "0.0.0.0", "169.254.169.254", "224.0.0.1", "255.255.255.255"]
)
async def test_lan_never_connects_to_arbitrary_public_or_loopback_addresses(ip, monkeypatch):
    dial = AsyncMock()
    monkeypatch.setattr(asyncio, "open_connection", dial)
    code = base64.b32encode(IPv4Address(ip).packed + b"x" * 9).decode()[:20]
    result = await party.PartyRendezvous().respond(invite({"code": code}))
    assert result == {"error": "code"}
    dial.assert_not_called()


def stream(blob):
    reader = asyncio.StreamReader(limit=party.MAX_BODY)
    reader.feed_data(blob)
    reader.feed_eof()
    writer = Mock(drain=AsyncMock())
    writer.get_extra_info.return_value = (ADDRESS, 56789)
    return reader, writer


async def test_lan_wire_only_exposes_guest_pairing_and_shuts_down(monkeypatch):
    server = Mock(wait_closed=AsyncMock())
    start = AsyncMock(return_value=server)
    monkeypatch.setattr(asyncio, "start_server", start)
    monkeypatch.setattr(party, "interfaces", lambda: [ADDRESS])
    service = party.PartyRendezvous()
    start.assert_not_called()
    assert (await service.respond(CREATE | {"address": "0.0.0.0"})) == {"error": "address"}
    host = await service.respond(CREATE | {"address": ADDRESS})
    try:
        assert start.call_args.args[1:] == (ADDRESS, party.LAN_PORT)
        assert len(host["code"]) == 20 and party.lan_target(host["code"]) == ADDRESS
        assert (await service.respond(CREATE | {"address": ADDRESS})) == {"error": "busy"}
        for message in (CREATE, command(host, "poll", active=[]), command(host, "leave")):
            reader, writer = stream(party.pack(message))
            await service._incoming(reader, writer)
            assert writer.write.call_args.args[0] == party.pack({"error": "denied"})
        reader, writer = stream(party.pack(invite(host)))
        await service._incoming(reader, writer)
        dial = AsyncMock(return_value=stream(writer.write.call_args.args[0]))
        monkeypatch.setattr(asyncio, "open_connection", dial)
        client = party.PartyRendezvous()
        guest = await client.respond(invite(host))
        assert dial.call_args.args == (ADDRESS, party.LAN_PORT)
        assert (await service.respond(command(host, "poll", active=[])))["peers"][0]["id"] == guest[
            "id"
        ]
        assert await service.respond(command(host, "leave")) == {}
        assert service.server is None and service.reaper is None
        server.close.assert_called_once()
    finally:
        await service.close()


async def test_loopback_token_origin_and_small_messages(monkeypatch):
    app = create_app()
    monkeypatch.setattr("backend.main.interfaces", lambda: [ADDRESS])
    # ASGITransport does not run the application's lifespan or open a port.
    url = "http://127.0.0.1:8765"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=url) as client:
        result = await client.get("/api/panel", headers={"X-Pilot-Panel": "1"})
        hdr = {"Origin": url, "X-Pilot-Token": result.json()["token"]}
        for path in ("/api/party/interfaces", "/api/party/signal"):
            for bad in ({}, {"Origin": url}, hdr | {"Origin": "https://untrusted.invalid"}):
                assert (await client.post(path, headers=bad, json={})).status_code == 403
            assert (
                await client.post(path, headers=hdr, json={"extra": "a" * 25000})
            ).status_code == 413
        assert (await client.post("/api/party/interfaces", headers=hdr, json={})).json() == {
            "addresses": [ADDRESS]
        }
