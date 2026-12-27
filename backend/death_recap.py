"""One in-memory record per death. Never sum frames or infer fights without a recap."""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import suppress
from dataclasses import dataclass

MAX_DAMAGE = 999_999


class DeathScan:
    """Keep capture, native recognition and optional imports off the service loop."""

    def __init__(self, until, report):
        self.until = until
        self.report = report
        self.loop = asyncio.get_running_loop()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="local-death-recap", daemon=True)

    def active(self):
        return not self.stop.is_set() and time.monotonic() < self.until

    def send(self, status, value=None):
        if self.active():
            with suppress(RuntimeError):  # The desktop may already be shutting down.
                self.loop.call_soon_threadsafe(self.report, self, status, value)

    def run(self):
        try:
            from backend.vision_matcher.recap_reader import monitor_death

            monitor_death(self)
        except Exception:  # noqa: BLE001 - native DLL, display and COM failures stay optional.
            self.send("unavailable")


@dataclass(frozen=True, slots=True)
class Record:
    death: int
    seconds: int
    damage: int


class DeathRecap:
    """The event loop alone owns the log. A scan object is valid for just one death."""

    def __init__(self, publish):
        self.publish = publish
        self.scan: DeathScan | None = None
        self.records: dict[int, Record] = {}
        self.match = self.deaths = self.seconds = self.respawned = 0
        self.status = "waiting"

    def stop(self):
        scan, self.scan = self.scan, None
        if scan:
            scan.stop.set()

    def reset(self, match=0):
        self.stop()
        self.records.clear()
        self.match = match
        self.deaths = self.seconds = self.respawned = 0
        self.status = "waiting"

    def observe(self, match: int, player: dict | None, until: float, *, mock=False):
        if not match or self.match != match:
            self.reset(match)
        if not match:
            return
        if mock or not player or not until:
            self.stop()
            self.status = "mock" if mock else "waiting"
            return
        count = player["kda"][1]
        if count < self.deaths:
            # A partial or older poll must not attach an image to a previous death.
            self.stop()
            self.status = "waiting"
            return
        if count != self.deaths:
            self.stop()
            self.deaths = count
            self.seconds = player["seconds"]
        if not player["is_dead"]:
            self.respawned = count
        if not count or count <= self.respawned:
            # isDead can change just before the scoreboard increments. Never
            # overwrite the previous life with the next fight's first frame.
            self.stop()
            self.status = "missed" if count and count not in self.records else "waiting"
            return
        if until <= time.monotonic():
            self.stop()
            self.status = "waiting"
            return
        if self.scan and self.scan.active():
            self.scan.until = until
            return
        self.stop()
        self.status = "reading"
        try:
            self.scan = DeathScan(until, self.receive)
            self.scan.thread.start()
        except (OSError, RuntimeError):
            self.stop()
            self.status = "unavailable"

    def receive(self, scan, status, value=None):
        if scan is not self.scan or not scan.active():
            return
        prior = self.records.get(self.deaths)
        if value is not None:
            if type(value) is not int or not 0 <= value <= MAX_DAMAGE:
                return
            # A damage-over-time tick can raise the number while still dead.
            # Replace this death's record instead of adding a second observation.
            if prior and prior.damage >= value:
                return
            self.records[self.deaths] = Record(self.deaths, self.seconds, value)
        elif prior or status == self.status:
            return
        self.status = status
        self.publish()

    def view(self):
        if not self.match:
            return None
        last = self.records.get(self.deaths)
        return {
            "status": "read" if last else self.status,
            "deaths": self.deaths,
            "current": last.damage if last else None,
            "total": sum(row.damage for row in self.records.values()),
            "best": max((row.damage for row in self.records.values()), default=None),
            "records": [
                {"death": row.death, "seconds": row.seconds, "damage": row.damage}
                for row in reversed(self.records.values())
            ],
        }
