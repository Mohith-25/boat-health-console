import { useCallback, useEffect, useMemo, useState } from "react";
import { setSession } from "./api";
import { ALERT_LABEL, StateBadge, clock, effectiveState } from "./components/ui";
import { Alerts, Overview, Sensors, SimulatorPage, overallHealth } from "./pages/Dashboard";
import { Login } from "./pages/Login";
import { SystemPage } from "./pages/System";
import type { Alert, User } from "./types";
import { TICK_STALE_MS, useLive, useNow } from "./useLive";

const TABS = ["Overview", "Sensors", "Alerts", "Simulator", "System"] as const;
type Tab = (typeof TABS)[number];

function loadUser(): User | null {
  try {
    return JSON.parse(sessionStorage.getItem("user") ?? "null");
  } catch {
    return null;
  }
}

export default function App() {
  const [user, setUser] = useState<User | null>(loadUser);
  const logout = useCallback(() => {
    sessionStorage.removeItem("user");
    setUser(null);
  }, []);
  setSession(user?.token ?? null, logout);

  if (!user) {
    return <Login onLogin={(u) => { sessionStorage.setItem("user", JSON.stringify(u)); setUser(u); }} />;
  }
  return <Console user={user} onLogout={logout} />;
}

function Console({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [tab, setTab] = useState<Tab>("Overview");
  const [toast, setToast] = useState<{ text: string; bad: boolean } | null>(null);
  const live = useLive(user.token);
  const now = useNow();

  const fresh = live.conn === "open" && now - live.lastTickAt.current < TICK_STALE_MS;
  const serverNow = now / 1000 + live.offset.current;
  const alerts = useMemo(() => [...live.alerts.values()].sort((a, b) => b.id - a.id), [live.alerts]);
  const { mergeAlerts } = live;
  const onAlert = useCallback((a: Alert) => mergeAlerts([a], false), [mergeAlerts]);
  const onMessage = useCallback((text: string, bad = false) => setToast({ text, bad }), []);

  useEffect(() => {
    if (live.newAlert) setToast({ text: `New alert: ${ALERT_LABEL[live.newAlert.type]} (${live.newAlert.sensor_id ?? "link"}). ${live.newAlert.message}`, bad: true });
  }, [live.newAlert]);
  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 6000);
    return () => window.clearTimeout(t);
  }, [toast]);

  const snap = live.snapshot;
  const health = snap ? overallHealth(snap.sensors.map((s) => effectiveState(s, fresh, serverNow)), fresh) : "unknown";
  const openCount = alerts.filter((a) => a.status === "open").length;
  const props = snap && { snapshot: snap, fresh, serverNow, history: live.history, alerts, user, onAlert, onMessage };

  return (
    <div className="flex min-h-full flex-col">
      <header className="sticky top-0 z-10 border-b border-slate-800 bg-slate-950/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1500px] flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3">
          <div>
            <div className="text-[10px] font-semibold uppercase tracking-[0.2em] text-sky-400">USV-01 · Shore station</div>
            <div className="text-sm font-semibold text-slate-100">Boat Health Console</div>
          </div>
          <nav className="flex gap-1" aria-label="Sections">
            {TABS.map((t) => (
              <button key={t} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}
                className={`rounded px-3 py-1.5 text-sm ${tab === t ? "bg-slate-800 text-slate-50" : "text-slate-400 hover:text-slate-200"}`}>
                {t}
                {t === "Alerts" && openCount > 0 && <span className="num ml-1.5 rounded bg-red-500/80 px-1.5 text-[11px] text-white">{openCount}</span>}
              </button>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-4 text-xs">
            <span className="flex items-center gap-2 text-slate-400">
              Boat
              <StateBadge state={health === "healthy" ? "live" : health === "degraded" ? "stale" : health === "fault" ? "silent" : "unknown"}
                label={health.toUpperCase()} />
            </span>
            <span className="num text-slate-500">{clock(serverNow, false)}</span>
            <span className="text-slate-400">
              {user.username} <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-slate-300">{user.role}</span>
            </span>
            <button onClick={onLogout} className="text-slate-400 hover:text-slate-100">Sign out</button>
          </div>
        </div>
        {fresh && snap && !snap.db_ok && (
          <div role="alert" className="border-t border-red-500/30 bg-red-500/10 px-5 py-2 text-center text-xs text-red-200">
            The console database is unavailable. Sensor states below are still live, but new alerts are not being stored.
          </div>
        )}
        {!fresh && (
          <div role="alert" className="border-t border-amber-500/30 bg-amber-500/10 px-5 py-2 text-center text-xs text-amber-200">
            {live.conn === "open" ? "No update from the console server for over 1.5 s." : `Live connection to the console server is ${live.conn}.`}{" "}
            Nothing on screen is live. Values shown are the last known, from {clock(live.lastTickAt.current ? live.lastTickAt.current / 1000 + live.offset.current : null, false)}. Reconnecting automatically.
          </div>
        )}
      </header>

      <main className="mx-auto w-full max-w-[1500px] flex-1 p-5">
        {!props ? (
          <p className="py-20 text-center text-sm text-slate-500">Connecting to the console server…</p>
        ) : tab === "Overview" ? <Overview {...props} />
          : tab === "Sensors" ? <Sensors {...props} />
          : tab === "Alerts" ? <Alerts {...props} />
          : tab === "Simulator" ? <SimulatorPage {...props} />
          : <SystemPage conn={live.conn} user={user} />}
      </main>

      {toast && (
        <div role="status" aria-live="polite" className={`fixed bottom-5 right-5 z-20 max-w-md rounded-md px-4 py-3 text-sm shadow-xl ring-1 ${toast.bad ? "bg-red-950/95 text-red-100 ring-red-500/40" : "bg-slate-800/95 text-slate-100 ring-slate-600"}`}>
          {toast.text}
        </div>
      )}
    </div>
  );
}
