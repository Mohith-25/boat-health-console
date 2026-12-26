import { useMemo, useState } from "react";
import { AlertList } from "../components/AlertList";
import { SensorCard } from "../components/SensorCard";
import { Panel, Stat, clock, effectiveState, secs } from "../components/ui";
import type { Alert, Point, SensorId, SensorState, Snapshot, User } from "../types";
import { SimulatorControls } from "./Simulator";

export type Health = "healthy" | "degraded" | "fault" | "unknown";

export function overallHealth(states: SensorState[], fresh: boolean): Health {
  if (!fresh || !states.length) return "unknown";
  if (states.some((s) => s === "silent" || s === "frozen" || s === "no_link")) return "fault";
  if (states.some((s) => s !== "live")) return "degraded";
  return "healthy";
}

interface Props {
  snapshot: Snapshot;
  fresh: boolean;
  serverNow: number;
  history: Record<SensorId, Point[]>;
  alerts: Alert[];
  user: User;
  onAlert: (a: Alert) => void;
  onMessage: (t: string, bad?: boolean) => void;
}

export function Overview({ snapshot, fresh, serverNow, alerts, user, onAlert, onMessage }: Props) {
  const states = snapshot.sensors.map((s) => effectiveState(s, fresh, serverNow));
  const health = overallHealth(states, fresh);
  const open = alerts.filter((a) => a.status === "open");
  const healthy = states.filter((s) => s === "live").length;
  const newest = Math.max(...snapshot.sensors.map((s) => s.received_ts ?? 0));
  const link = fresh ? snapshot.link.state : "unknown";
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Boat health" value={health.toUpperCase()} tone={health === "healthy" ? "good" : health === "degraded" ? "warn" : "bad"} />
        <Stat label="Sensors" value={snapshot.sensors.length} />
        <Stat label="Live" value={`${healthy}/${snapshot.sensors.length}`} tone={healthy === snapshot.sensors.length ? "good" : "warn"} />
        <Stat label="Active alerts" value={open.length} tone={open.length ? "bad" : "good"} sub={`${open.filter((a) => !a.acknowledged_at).length} not acknowledged`} />
        <Stat label="Boat link" value={link.toUpperCase()} tone={link === "up" ? (snapshot.link.backfilling ? "warn" : "good") : "bad"}
          sub={snapshot.link.backfilling ? `receiving backlog (${snapshot.link.late_recent} late)` : undefined} />
        <Stat label="Last received" value={clock(newest || null, false)} sub={newest ? `${secs(serverNow - newest)} ago` : undefined} />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        {snapshot.sensors.map((s) => (
          <SensorCard key={s.id} s={s} state={effectiveState(s, fresh, serverNow)} serverNow={serverNow} compact />
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-[1fr_420px]">
        <Panel title={`Active alerts (${open.length})`}>
          <AlertList alerts={open} user={user} onChange={onAlert} onMessage={onMessage} empty="No active alerts. Every sensor is reporting normally." />
        </Panel>
        <SimulatorControls user={user} onMessage={onMessage} />
      </div>
    </div>
  );
}

export function Sensors({ snapshot, fresh, serverNow, history }: Props) {
  return (
    <div className="grid gap-4 xl:grid-cols-3">
      {snapshot.sensors.map((s) => (
        <SensorCard key={s.id} s={s} state={effectiveState(s, fresh, serverNow)} points={history[s.id]} serverNow={serverNow} />
      ))}
    </div>
  );
}

export function Alerts({ alerts, user, onAlert, onMessage }: Props) {
  const [filter, setFilter] = useState<"open" | "resolved" | "all">("all");
  const shown = useMemo(() => alerts.filter((a) => filter === "all" || a.status === filter), [alerts, filter]);
  const tab = (f: typeof filter, label: string) => (
    <button onClick={() => setFilter(f)}
      className={`rounded px-2.5 py-1 text-xs font-semibold ${filter === f ? "bg-slate-700 text-slate-100" : "text-slate-400 hover:text-slate-200"}`}>
      {label}
    </button>
  );
  return (
    <Panel title="Alerts" right={<div className="flex gap-1">{tab("all", "All")}{tab("open", "Active")}{tab("resolved", "Resolved")}</div>}>
      <AlertList alerts={shown} user={user} onChange={onAlert} onMessage={onMessage} empty="No alerts here yet." />
    </Panel>
  );
}

export function SimulatorPage(props: Props) {
  const open = props.alerts.filter((a) => a.status === "open");
  return (
    <div className="grid gap-4 lg:grid-cols-[420px_1fr]">
      <SimulatorControls user={props.user} onMessage={props.onMessage} />
      <div className="space-y-4">
        <div className="grid gap-3 md:grid-cols-3">
          {props.snapshot.sensors.map((s) => (
            <SensorCard key={s.id} s={s} state={effectiveState(s, props.fresh, props.serverNow)} serverNow={props.serverNow} compact />
          ))}
        </div>
        <Panel title="Watch the alert appear">
          <AlertList alerts={open} user={props.user} onChange={props.onAlert} onMessage={props.onMessage} empty="Inject a fault on the left and its alert shows up here." />
        </Panel>
      </div>
    </div>
  );
}
