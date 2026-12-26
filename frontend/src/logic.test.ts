import { describe, expect, it } from "vitest";
import { effectiveState, secs } from "./components/ui";
import { overallHealth } from "./pages/Dashboard";
import type { SensorSnap } from "./types";

const base: SensorSnap = {
  id: "motion", name: "Motion", unit: "m/s2", expected_hz: 20, live_window_s: 0.75,
  state: "live", reason: "", value: { ax: 0 }, seq: 1, sensor_ts: 1000, received_ts: 1000.05,
  age_s: 0.1, since_received_s: 0.05, lag_s: 0.05, observed_hz: 20,
  late_total: 0, out_of_order_total: 0, duplicate_total: 0,
};

describe("effectiveState: old data never looks live", () => {
  it("passes the server's verdict through while fresh", () => {
    expect(effectiveState(base, true, 1000.2)).toBe("live");
    expect(effectiveState({ ...base, state: "frozen" }, true, 1000.2)).toBe("frozen");
  });
  it("downgrades LIVE to STALE once the value ages past its limit between ticks", () => {
    expect(effectiveState(base, true, 1000.76)).toBe("stale");
  });
  it("shows UNKNOWN for every sensor when the feed from the server stops", () => {
    expect(effectiveState(base, false, 1000.1)).toBe("unknown");
    expect(effectiveState({ ...base, state: "silent" }, false, 1000.1)).toBe("unknown");
  });
});

describe("overallHealth", () => {
  it("is healthy only when every sensor is live and the feed is fresh", () => {
    expect(overallHealth(["live", "live", "live"], true)).toBe("healthy");
    expect(overallHealth(["live", "live", "live"], false)).toBe("unknown");
  });
  it("calls silent, frozen or no-link a fault, and stale degraded", () => {
    expect(overallHealth(["live", "frozen", "live"], true)).toBe("fault");
    expect(overallHealth(["no_link", "no_link", "no_link"], true)).toBe("fault");
    expect(overallHealth(["live", "stale", "live"], true)).toBe("degraded");
  });
});

describe("secs", () => {
  it("formats ages", () => {
    expect(secs(null)).toBe("—");
    expect(secs(1.234, 2)).toBe("1.23s");
    expect(secs(-0.01)).toBe("0.0s");
    expect(secs(125)).toBe("2m 5s");
  });
});
