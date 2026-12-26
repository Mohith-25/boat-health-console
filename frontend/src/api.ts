import type { Alert, Point, SensorId, User } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let token: string | null = null;
let onUnauthorized: () => void = () => {};

export function setSession(t: string | null, onExpired?: () => void) {
  token = t;
  if (onExpired) onUnauthorized = onExpired;
}

/** Called when the server rejects our token (HTTP 401 or WebSocket close 4401). */
export function sessionExpired() {
  if (token) onUnauthorized();
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init.headers,
      },
    });
  } catch {
    throw new ApiError(0, "Cannot reach the console server.");
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && token) onUnauthorized();
    throw new ApiError(res.status, typeof body.detail === "string" ? body.detail : `Request failed (${res.status})`);
  }
  return body as T;
}

export const api = {
  login: (username: string, password: string) =>
    request<{ access_token: string; username: string; role: User["role"] }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  alerts: () => request<Alert[]>("/alerts?limit=300"),
  acknowledge: (id: number, note?: string) =>
    request<Alert>(`/alerts/${id}/acknowledge`, { method: "POST", body: JSON.stringify({ note: note || null }) }),
  history: (sensor: SensorId, seconds: number) =>
    request<{ readings: (Point & { is_late: boolean })[] }>(`/sensors/${sensor}/history?seconds=${seconds}&limit=5000`),
  fault: (body: { fault: string; action: string; sensor?: string; duration_s?: number }) =>
    request<{ fault_event_id: number; simulator: SimStatus }>("/simulator/faults", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  simStatus: () => request<SimStatus>("/simulator/status"),
  system: () => request<SystemStatus>("/system"),
  audit: () => request<AuditRow[]>("/audit?limit=50"),
};

export interface SimStatus {
  reachable: boolean;
  seed?: number;
  uptime_s?: number;
  link_down?: boolean;
  link_restore_in_s?: number | null;
  silent?: string[];
  frozen?: string[];
  backlog?: number;
  sent?: number;
  failed_posts?: number;
  samples?: Record<string, number>;
  message?: string;
}

export interface SystemStatus {
  backend: { ok: boolean; uptime_s: number };
  database: { ok: boolean; error?: string };
  simulator: SimStatus & { ok: boolean };
  websocket_clients: number;
  server_time: number;
}

export interface AuditRow {
  ts: string;
  username: string | null;
  action: string;
  target: string | null;
  outcome: string;
  details: Record<string, unknown>;
}
