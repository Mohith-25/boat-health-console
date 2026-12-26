"""Deterministic sensor models.

Each sensor has its own random generator seeded from the run seed, and
draws numbers once per sample index. The sequence of values therefore
depends only on the seed and the sample number, not on timing, so the
same seed always produces the same readings.
"""
import math
import random

EARTH_M_PER_DEG_LAT = 111_320.0


class GpsModel:
    hz = 1.0

    def __init__(self, seed: int, lat: float = 9.9667, lon: float = 76.2300):
        # Start off the coast of Kochi, heading roughly north-west at ~2.5 m/s.
        self.rng = random.Random(seed * 10 + 1)
        self.lat, self.lon = lat, lon
        self.heading = 315.0
        self.speed = 2.5

    def sample(self, k: int) -> dict:
        dt = 1.0 / self.hz
        self.heading = (self.heading + self.rng.gauss(0, 1.5)) % 360
        self.speed = min(4.0, max(1.0, self.speed + self.rng.gauss(0, 0.05)))
        h = math.radians(self.heading)
        self.lat += self.speed * dt * math.cos(h) / EARTH_M_PER_DEG_LAT
        self.lon += self.speed * dt * math.sin(h) / (EARTH_M_PER_DEG_LAT * math.cos(math.radians(self.lat)))
        # Receiver noise of about 1.5 m: the last digits change on every fix.
        noise_lat = self.rng.gauss(0, 1.5) / EARTH_M_PER_DEG_LAT
        noise_lon = self.rng.gauss(0, 1.5) / EARTH_M_PER_DEG_LAT
        return {
            "lat": round(self.lat + noise_lat, 7),
            "lon": round(self.lon + noise_lon, 7),
            "speed_mps": round(max(0.0, self.speed + self.rng.gauss(0, 0.1)), 2),
            "heading_deg": round(self.heading, 1) % 360,
            "sats": 9 + self.rng.randint(0, 3),
        }


class BatteryModel:
    hz = 1.0
    DRAIN_PCT_PER_S = 0.008  # about 29 % per hour: a small survey boat on a demo run
    FULL, SWAP_AT = 95.0, 20.0  # at 20 % the pack is swapped for a charged one

    def __init__(self, seed: int, start_pct: float = 87.0):
        self.rng = random.Random(seed * 10 + 2)
        self.start = start_pct

    def sample(self, k: int) -> dict:
        t = k / self.hz
        # Drain, then swap packs, forever: the value never sits still for long, even on a
        # multi-day run (a pack held flat at empty would look exactly like a frozen sensor).
        span = self.FULL - self.SWAP_AT
        used = (self.FULL - self.start) + self.DRAIN_PCT_PER_S * t
        pct = self.FULL - (used % span)
        # Small load wobble, but the BMS reports to 0.1 %, so the value steps every ~12 s.
        pct = min(100.0, max(0.0, pct + self.rng.gauss(0, 0.01)))
        return {"percent": round(pct, 1), "voltage": round(21.0 + 4.2 * pct / 100, 2)}


class MotionModel:
    hz = 20.0

    def __init__(self, seed: int):
        self.rng = random.Random(seed * 10 + 3)

    def sample(self, k: int) -> dict:
        t = k / self.hz
        g = self.rng.gauss
        # Swell at ~0.12 Hz, chop at ~0.6 Hz, plus sensor noise that never stops.
        roll = 0.25 * math.sin(2 * math.pi * 0.12 * t) + 0.05 * math.sin(2 * math.pi * 0.6 * t)
        pitch = 0.15 * math.sin(2 * math.pi * 0.1 * t + 1.0)
        heave = 0.4 * math.sin(2 * math.pi * 0.12 * t + 0.5)
        return {
            "ax": round(9.81 * math.sin(pitch) + g(0, 0.05), 4),
            "ay": round(9.81 * math.sin(roll) + g(0, 0.05), 4),
            "az": round(9.81 + heave + g(0, 0.05), 4),
            "gx": round(0.25 * 2 * math.pi * 0.12 * math.cos(2 * math.pi * 0.12 * t) + g(0, 0.01), 4),
            "gy": round(0.15 * 2 * math.pi * 0.1 * math.cos(2 * math.pi * 0.1 * t + 1.0) + g(0, 0.01), 4),
            "gz": round(g(0, 0.01), 4),
        }


def build_models(seed: int) -> dict:
    return {"gps": GpsModel(seed), "battery": BatteryModel(seed), "motion": MotionModel(seed)}
