import { useEffect, useState } from "react";
import { ApiError, api, type SimStatus } from "../api";
import { Panel } from "../components/ui";
import type { SensorId, User } from "../types";

const SENSORS: { id: SensorId; name: string }[] = [
  { id: "gps", name: "GPS" }, { id: "battery", name: "Battery" }, { id: "motion", name: "Motion" },
];

export function SimulatorControls({ user, onMessage }: { user: User; onMessage: (t: string, bad?: boolean) => void }) {
  const [sensor, setSensor] = useState<SensorId>("motion");
  const [duration, setDuration] = useState(10);
  const [status, setStatus] = useState<SimStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () => api.simStatus().then((s) => alive && setStatus(s)).catch(() => alive && setStatus(null));
    load();
    const t = window.setInterval(load, 1000);
    return () => { alive = false; window.clearInterval(t); };
  }, []);

  const send = async (fault: string, action: string, withSensor: boolean) => {
    setBusy(true);
    try {
      const res = await api.fault({ fault, action, ...(withSensor ? { sensor } : {}), ...(fault === "link_drop" && action === "start" ? { duration_s: duration } : {}) });
      setStatus(res.simulator);
      onMessage(`Fault ${fault} ${action}${withSensor ? ` on ${sensor}` : ""} sent (event #${res.fault_event_id}).`);
    } catch (e) {
      onMessage(e instanceof ApiError ? `Refused (${e.status}): ${e.message}` : String(e), true);
    } finally {
      setBusy(false);
    }
  };

  const btn = "rounded px-3 py-2 text-xs font-semibold ring-1 ring-inset transition disabled:opacity-40";
  const start = `${btn} bg-red-500/15 text-red-200 ring-red-500/50 hover:bg-red-500/25`;
  const stop = `${btn} bg-slate-800 text-slate-200 ring-slate-600 hover:bg-slate-700`;
  const isSilent = status?.silent?.includes(sensor);
  const isFrozen = status?.frozen?.includes(sensor);

  return (
    <Panel title="Fault injection" right={user.role !== "operator" && <span className="text-[11px] text-amber-300">viewer: the server will refuse</span>}>
      <div className="space-y-4">
        <div>
          <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-500">Sensor</div>
          <div className="flex gap-1.5">
            {SENSORS.map((s) => (
              <button key={s.id} onClick={() => setSensor(s.id)}
                className={`${btn} ${sensor === s.id ? "bg-sky-500/20 text-sky-100 ring-sky-500/60" : "text-slate-300 ring-slate-700 hover:bg-slate-800"}`}>
                {s.name}
                {(status?.silent?.includes(s.id) || status?.frozen?.includes(s.id)) && <span className="ml-1.5 text-red-300">●</span>}
              </button>
            ))}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <button disabled={busy} className={start} onClick={() => send("silent", "start", true)}>Go silent</button>
          <button disabled={busy || !isSilent} className={stop} onClick={() => send("silent", "stop", true)}>Stop silent</button>
          <button disabled={busy} className={start} onClick={() => send("frozen", "start", true)}>Freeze value</button>
          <button disabled={busy || !isFrozen} className={stop} onClick={() => send("frozen", "stop", true)}>Unfreeze</button>
        </div>
        <div className="border-t border-slate-800 pt-4">
          <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-500">Whole link</div>
          <div className="flex items-center gap-2">
            <button disabled={busy || status?.link_down} className={start} onClick={() => send("link_drop", "start", false)}>Drop link</button>
            <label className="flex items-center gap-1.5 text-xs text-slate-400">
              for
              <input type="number" min={1} max={600} value={duration} onChange={(e) => setDuration(Number(e.target.value))}
                className="num w-16 rounded bg-slate-950 px-2 py-1.5 text-slate-100 ring-1 ring-slate-700 focus:outline-none focus:ring-sky-500" />
              s, then burst the backlog
            </label>
            <button disabled={busy || !status?.link_down} className={stop} onClick={() => send("link_drop", "stop", false)}>Restore now</button>
          </div>
        </div>
        <div className="num grid grid-cols-2 gap-x-4 gap-y-1 border-t border-slate-800 pt-3 text-xs">
          <span className="text-slate-500">Simulator</span>
          <span className={`text-right ${status?.reachable ? "text-emerald-300" : "text-red-300"}`}>{status?.reachable ? `running · seed ${status.seed}` : "not reachable"}</span>
          <span className="text-slate-500">Link</span>
          <span className={`text-right ${status?.link_down ? "text-red-300" : "text-slate-200"}`}>
            {status?.link_down ? `DOWN${status.link_restore_in_s != null ? ` · restores in ${status.link_restore_in_s.toFixed(0)}s` : ""}` : "up"}
          </span>
          <span className="text-slate-500">Silent / frozen</span>
          <span className="text-right text-slate-200">{status?.silent?.join(", ") || "—"} / {status?.frozen?.join(", ") || "—"}</span>
          <span className="text-slate-500">Backlog held on boat</span>
          <span className="text-right text-slate-200">{status?.backlog ?? "—"} readings</span>
          <span className="text-slate-500">Sent total</span>
          <span className="text-right text-slate-200">{status?.sent ?? "—"}</span>
        </div>
      </div>
    </Panel>
  );
}
