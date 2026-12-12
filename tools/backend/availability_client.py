"""Small REST/SSE reference client. No UI, external dependencies or saved FREE.

Usage: python3 tools/backend/availability_client.py --base http://127.0.0.1:5186
       --parking collingwood-hurontario --seconds 60
Positive evidence is constrained by monotonic timers and a measured clock bound.
"""
import argparse
import base64
from datetime import datetime
import json
import time
import urllib.error
import urllib.request

LIMIT = 8 * 1024**2


def utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


class Client:
    def __init__(self, base, parking):
        token = "~" + base64.urlsafe_b64encode(parking.encode()).decode().rstrip("=")
        self.base = base.rstrip("/")
        self.path = "/api/v1/parkings/" + token + "/availability"
        self.clear()

    def clear(self):
        self.snapshot = None
        self.cursor = None
        self.offset_upper = None
        self.timers = {}
        self.synced_at = 0
        self.clock_anchor = None

    def clock_valid(self):
        if self.clock_anchor is None:
            return False
        wall, monotonic = self.clock_anchor
        elapsed = time.monotonic() - monotonic
        # CLOCK_MONOTONIC can stop during Linux suspend. A wall/monotonic
        # discontinuity also invalidates the offset bound after a clock step.
        return 0 <= elapsed < 60 and abs(time.time() - wall - elapsed) <= .250

    def server_time_upper(self):
        wall, monotonic = self.clock_anchor
        # A small backward wall adjustment must not extend an absolute deadline
        # even while it remains within the discontinuity threshold.
        return max(time.time(), wall + time.monotonic() - monotonic) + self.offset_upper

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as response:
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("snapshot_limit")
            return json.loads(raw)

    def sync(self):
        self.clear()
        start = time.monotonic()
        wall = time.time()
        self.clock_anchor = (wall, start)
        value = self.get(self.path)
        elapsed = time.monotonic() - start
        # Server sample lies somewhere inside the measured full RTT. Add the
        # fixed server clock budget; never start a full TTL at receipt time.
        if elapsed <= 1:
            self.offset_upper = utc(value["server_time"]) - wall + .250
        if value["map_url"]:
            geometry = self.get(value["map_url"])
            if geometry["map"] != value["map"]:
                raise ValueError("map_pin_changed")
        self.apply(value)
        self.synced_at = time.monotonic()
        return self.visible()

    def apply(self, value):
        if not self.clock_valid():
            self.clear()
            raise ValueError("clock_resync")
        if self.snapshot:
            if value["map"] != self.snapshot["map"] or value["configuration_revision"] != self.snapshot["configuration_revision"] or value["stream"]["epoch"] != self.snapshot["stream"]["epoch"]:
                raise ValueError("continuity_changed")
            if int(value["stream"]["sequence"]) <= int(self.snapshot["stream"]["sequence"]):
                return
            if int(value["stream"]["sequence"]) != int(self.snapshot["stream"]["sequence"]) + 1:
                raise ValueError("sequence_gap")
        self.snapshot = value
        self.cursor = value["stream"]["cursor"]
        self.timers = {}
        if self.offset_upper is not None:
            now = time.monotonic()
            for slot in value["slots"]:
                if slot["qualified"] and slot["valid_until"]:
                    remaining = min(slot["remaining_ttl_ms"] / 1000,
                                    utc(slot["valid_until"]) - self.server_time_upper())
                    self.timers[slot["slot_id"]] = now + max(0, remaining)

    def visible(self):
        if not self.clock_valid():
            self.clear()
        if not self.snapshot:
            return {"status": "unknown"}
        now = time.monotonic()
        qualified = [s for s in self.snapshot["slots"] if s["qualified"] and self.timers.get(s["slot_id"], 0) > now
                     and utc(s["valid_until"]) > self.server_time_upper()]
        return {"parking_id": self.snapshot["parking_id"], "sequence": self.snapshot["stream"]["sequence"],
                "quality": self.snapshot["quality"], "qualified_free": sum(s["state"] == "free" for s in qualified),
                "qualified_occupied": sum(s["state"] == "occupied" for s in qualified)}

    def stream(self, until):
        request = urllib.request.Request(self.base + self.path + "/stream", headers={"Last-Event-ID": self.cursor, "Accept": "text/event-stream"})
        with urllib.request.urlopen(request, timeout=15) as response:
            event = ""
            data = []
            size = 0
            while time.monotonic() < until:
                line = response.readline(LIMIT + 1025)
                if not self.clock_valid():
                    self.clear()
                    raise ValueError("clock_resync")
                if not line:
                    raise ConnectionError("stream_closed")
                size += len(line)
                if size > LIMIT + 1024:
                    raise ValueError("event_limit")
                if line in (b"\n", b"\r\n"):
                    value = json.loads(b"".join(data)) if data else None
                    if event in {"reset", "map_changed"}:
                        raise ValueError(event)
                    if event == "snapshot":
                        self.apply(value)
                    # Even a delayed heartbeat cannot refresh any timer.
                    print(json.dumps(self.visible()), flush=True)
                    if time.monotonic() - self.synced_at >= 60:
                        raise ValueError("clock_resync")
                    event, data, size = "", [], 0
                elif line.startswith(b"event:"):
                    event = line[6:].strip().decode()
                elif line.startswith(b"data:"):
                    data.append(line[5:].strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--parking", required=True)
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()
    client = Client(args.base, args.parking)
    until = time.monotonic() + args.seconds
    while time.monotonic() < until:
        try:
            print(json.dumps(client.sync()), flush=True)
            client.stream(until)
        except (OSError, ValueError, KeyError):
            client.clear()
            print('{"status":"unknown","action":"resync"}', flush=True)
            time.sleep(.5)


if __name__ == "__main__":
    main()
