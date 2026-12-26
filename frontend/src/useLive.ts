import { useCallback, useEffect, useRef, useState } from "react";
import { api, sessionExpired } from "./api";
import type { Alert, Point, SensorId, Snapshot } from "./types";

/** How long the chart buffers keep, by sensor time. */
export const HISTORY_S: Record<SensorId, number> = { gps: 300, battery: 600, motion: 15 };
/** If no update arrives from the server for this long, nothing on screen is shown as live. */
export const TICK_STALE_MS = 1500;

export type Conn = "connecting" | "open" | "closed";

type Message =
  | ({ type: "hello" } & Snapshot)
  | ({ type: "tick"; points: Record<SensorId, Point[]> } & Snapshot)
  | { type: "alerts"; changed: Alert[] };

export function useLive(token: string | null) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [conn, setConn] = useState<Conn>("connecting");
  const [alerts, setAlerts] = useState<Map<number, Alert>>(new Map());
  const [version, setVersion] = useState(0);
  const [newAlert, setNewAlert] = useState<Alert | null>(null);
  const history = useRef<Record<SensorId, Point[]>>({ gps: [], battery: [], motion: [] });
  const lastTickAt = useRef(0); // client clock, ms
  const offset = useRef(0); // server clock minus client clock, seconds

  const seenAlertIds = useRef<Set<number>>(new Set());

  const mergeAlerts = useCallback((list: Alert[], notify: boolean) => {
    // Side effects stay out of the state updater (React may run updaters twice).
    const fresh = list.filter((a) => !seenAlertIds.current.has(a.id));
    list.forEach((a) => seenAlertIds.current.add(a.id));
    if (notify) {
      const opened = fresh.filter((a) => a.status === "open");
      if (opened.length) setNewAlert(opened[opened.length - 1]);
    }
    setAlerts((prev) => {
      const next = new Map(prev);
      for (const a of list) next.set(a.id, a);
      return next;
    });
  }, []);

  const refreshAlerts = useCallback(async () => {
    try {
      // Merge rather than replace, so an alert pushed while this request was in flight is kept.
      mergeAlerts(await api.alerts(), false);
    } catch {
      /* the connection banner already tells the user */
    }
  }, [mergeAlerts]);

  // Initial history from the database, so charts are not empty after a reload.
  useEffect(() => {
    if (!token) return;
    history.current = { gps: [], battery: [], motion: [] }; // a new login starts clean
    (Object.keys(HISTORY_S) as SensorId[]).forEach(async (sid) => {
      try {
        const { readings } = await api.history(sid, HISTORY_S[sid]);
        // Only readings that arrived on time belong on the live line; backlog is history.
        const live = readings.filter((r) => !r.is_late);
        const buf = history.current[sid];
        // Points already streamed over the WebSocket win; stored history only fills in before them.
        const oldestStreamed = buf.length ? buf[0].sensor_ts : Infinity;
        history.current[sid] = [...live.filter((r) => r.sensor_ts < oldestStreamed), ...buf];
        setVersion((v) => v + 1);
      } catch {
        /* retried on next login */
      }
    });
    refreshAlerts();
  }, [token, refreshAlerts]);

  useEffect(() => {
    if (!token) return;
    let ws: WebSocket | null = null;
    let retry = 0;
    let stopped = false;
    let timer: number | undefined;

    const connect = () => {
      setConn("connecting");
      const proto = location.protocol === "https:" ? "wss" : "ws";
      // The token goes in the first message, not the URL, so it never lands in proxy access logs.
      const sock = new WebSocket(`${proto}://${location.host}/live`);
      ws = sock;
      sock.onopen = () => {
        sock.send(JSON.stringify({ type: "auth", token }));
        retry = 0;
        setConn("open");
        refreshAlerts(); // catch up on anything that changed while we were away
      };
      sock.onmessage = (ev) => {
        const msg: Message = JSON.parse(ev.data);
        if (msg.type === "alerts") {
          mergeAlerts(msg.changed, true);
          return;
        }
        lastTickAt.current = Date.now();
        offset.current = msg.server_time - Date.now() / 1000;
        setSnapshot({ server_time: msg.server_time, link: msg.link, sensors: msg.sensors,
          db_ok: msg.type === "tick" ? msg.db_ok : true });
        if (msg.type === "tick") {
          for (const sid of Object.keys(msg.points) as SensorId[]) {
            const pts = msg.points[sid];
            if (!pts?.length) continue;
            const cutoff = msg.server_time - HISTORY_S[sid];
            history.current[sid] = [...history.current[sid], ...pts].filter((p) => p.sensor_ts >= cutoff);
          }
          setVersion((v) => v + 1);
        }
      };
      sock.onclose = (ev) => {
        setConn("closed");
        if (stopped) return;
        if (ev.code === 4401) {
          sessionExpired(); // token rejected or expired: back to the login screen
          return;
        }
        retry = Math.min(retry + 1, 5);
        timer = window.setTimeout(connect, 500 * 2 ** retry); // 1 s, 2 s ... capped at 16 s
      };
    };
    connect();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      ws?.close();
    };
  }, [token, mergeAlerts, refreshAlerts]);

  return { snapshot, conn, alerts, history: history.current, version, lastTickAt, offset, newAlert, mergeAlerts, refreshAlerts };
}

/** Re-render on a timer so ages keep counting up even when no data arrives. */
export function useNow(intervalMs = 250) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(t);
  }, [intervalMs]);
  return now;
}
