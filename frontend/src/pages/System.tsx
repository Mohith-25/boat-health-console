import { useEffect, useState } from "react";
import { api, type AuditRow, type SystemStatus } from "../api";
import { Panel, secs } from "../components/ui";
import type { Conn } from "../useLive";
import type { User } from "../types";

function Row({ name, ok, detail }: { name: string; ok: boolean | null; detail: string }) {
  return (
    <div className="flex items-center justify-between border-b border-slate-800 py-2 last:border-0">
      <div className="flex items-center gap-2 text-sm">
        <span className={`h-2 w-2 rounded-full ${ok == null ? "bg-slate-500" : ok ? "bg-emerald-400" : "bg-red-400"}`} />
        {name}
      </div>
      <span className="num text-xs text-slate-400">{detail}</span>
    </div>
  );
}

export function SystemPage({ conn, user }: { conn: Conn; user: User }) {
  const [sys, setSys] = useState<SystemStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [audit, setAudit] = useState<AuditRow[] | null>(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const s = await api.system();
        if (!alive) return;
        setSys(s);
        setErr(null);
        if (user.role === "operator") setAudit(await api.audit());
      } catch (e) {
        if (alive) setErr(String((e as Error).message));
      }
    };
    load();
    const t = window.setInterval(load, 2000);
    return () => { alive = false; window.clearInterval(t); };
  }, [user.role]);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Panel title="Services">
        <Row name="Backend API" ok={err ? false : sys ? sys.backend.ok : null} detail={err ?? (sys ? `up ${secs(sys.backend.uptime_s, 0)}` : "…")} />
        <Row name="PostgreSQL" ok={sys ? sys.database.ok : null} detail={sys ? (sys.database.ok ? "connected" : sys.database.error ?? "error") : "…"} />
        <Row name="Live WebSocket (this browser)" ok={conn === "open"} detail={conn} />
        <Row name="Simulator" ok={sys ? sys.simulator.ok : null}
          detail={sys?.simulator.ok ? `seed ${sys.simulator.seed} · up ${secs(sys.simulator.uptime_s, 0)}` : "not reachable"} />
        <Row name="Dashboards connected" ok={null} detail={String(sys?.websocket_clients ?? "—")} />
      </Panel>
      <Panel title="Which clock each part of the screen uses">
        <ul className="space-y-2 text-sm text-slate-300">
          <li><b className="text-slate-100">Age, LIVE/STALE, charts:</b> sensor time (when the boat took the reading). A value is live only if it is young by this clock.</li>
          <li><b className="text-slate-100">Since received, SILENT, NO LINK:</b> received time (when this server got it). Silence means nothing is arriving.</li>
          <li><b className="text-slate-100">Arrival lag:</b> received − sensor time. Over 2 s means backlog, stored as history and never shown as live.</li>
          <li><b className="text-slate-100">Alert times:</b> server clock.</li>
        </ul>
      </Panel>
      {user.role === "operator" && (
        <Panel title="Audit log (latest 50)" className="lg:col-span-2">
          <div className="max-h-96 overflow-auto">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-900 text-slate-500">
                <tr><th className="py-1.5 pr-3">Time</th><th className="pr-3">User</th><th className="pr-3">Action</th><th className="pr-3">Target</th><th>Outcome</th></tr>
              </thead>
              <tbody className="num">
                {audit?.map((r, i) => (
                  <tr key={i} className="border-t border-slate-800">
                    <td className="py-1.5 pr-3 text-slate-400">{new Date(r.ts).toLocaleTimeString([], { hour12: false })}</td>
                    <td className="pr-3">{r.username ?? "—"}</td>
                    <td className="pr-3">{r.action}</td>
                    <td className="pr-3 text-slate-400">{r.target ?? "—"}</td>
                    <td className={r.outcome === "allowed" ? "text-emerald-300" : "text-red-300"}>{r.outcome}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </div>
  );
}
