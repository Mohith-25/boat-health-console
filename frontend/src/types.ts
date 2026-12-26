export type SensorId = "gps" | "battery" | "motion";
export type SensorState = "live" | "stale" | "frozen" | "silent" | "no_link" | "waiting" | "unknown";

export interface SensorSnap {
  id: SensorId;
  name: string;
  unit: string;
  expected_hz: number;
  live_window_s: number;
  state: SensorState;
  reason: string;
  value: Record<string, number> | null;
  seq: number | null;
  sensor_ts: number | null;
  received_ts: number | null;
  age_s: number | null;
  since_received_s: number | null;
  lag_s: number | null;
  observed_hz: number;
  late_total: number;
  out_of_order_total: number;
  duplicate_total: number;
}

export interface LinkSnap {
  state: "up" | "lost" | "waiting";
  since_received_s: number | null;
  backfilling: boolean;
  late_recent: number;
}

export interface Snapshot {
  server_time: number;
  db_ok: boolean; // false while the backend cannot store alerts
  link: LinkSnap;
  sensors: SensorSnap[];
}

export interface Point {
  sensor_ts: number;
  received_ts: number;
  value: Record<string, number>;
}

export interface Alert {
  id: number;
  type: "silent" | "frozen" | "stale_burst" | "link_lost";
  sensor_id: SensorId | null;
  severity: "critical" | "warning";
  status: "open" | "resolved";
  message: string;
  details: Record<string, unknown>;
  created_at: string;
  resolved_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
}

export interface User {
  username: string;
  role: "viewer" | "operator";
  token: string;
}
