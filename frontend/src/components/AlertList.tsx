import { useState } from "react";
import { ApiError, api } from "../api";
import type { Alert, User } from "../types";
import { ALERT_LABEL, isoClock } from "./ui";

export function AlertRow({ a, user, onChange, onMessage }: {
  a: Alert; user: User; onChange: (a: Alert) => void; onMessage: (text: string, bad?: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const ack = async () => {
    setBusy(true);
    try {
      const updated = await api.acknowledge(a.id);
      onChange(updated);
      onMessage(`Alert #${a.id} acknowledged.`);
    } catch (e) {
      // A viewer can press the button: the refusal comes from the server, not from the page.
      onMessage(e instanceof ApiError ? `Refused by server (${e.status}): ${e.message}` : String(e), true);
    } finally {
      setBusy(false);
    }
  };
  const open = a.status === "open";
  const sev = a.severity === "critical" ? "bg-red-500" : "bg-amber-400";
  return (
    <li className={`flex items-start gap-3 rounded-md border px-3 py-2.5 ${open ? "border-slate-700 bg-slate-800/50" : "border-slate-800 bg-slate-900/40 opacity-75"}`}>
      <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${open ? sev : "bg-slate-600"} ${open && !a.acknowledged_at ? "animate-pulse" : ""}`} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm">
          <span className="font-semibold text-slate-100">{ALERT_LABEL[a.type] ?? a.type}</span>
          <span className="rounded bg-slate-800 px-1.5 text-[11px] uppercase tracking-wider text-slate-400">{a.sensor_id ?? "link"}</span>
          <span className={`text-[11px] uppercase tracking-wider ${a.severity === "critical" ? "text-red-300" : "text-amber-300"}`}>{a.severity}</span>
          <span className="num text-[11px] text-slate-500">#{a.id}</span>
        </div>
        <p className="mt-0.5 text-xs text-slate-400">{a.message}</p>
        <p className="num mt-1 text-[11px] text-slate-500">
          raised {isoClock(a.created_at)}
          {a.resolved_at ? ` · resolved ${isoClock(a.resolved_at)}` : " · still active"}
          {a.acknowledged_at ? ` · acked by ${a.acknowledged_by} at ${isoClock(a.acknowledged_at)}` : ""}
        </p>
      </div>
      {!a.acknowledged_at ? (
        <button
          onClick={ack}
          disabled={busy}
          title={user.role === "operator" ? "Acknowledge this alert" : "Only operators can acknowledge. The server will refuse."}
          className={`shrink-0 rounded px-2.5 py-1 text-xs font-semibold ring-1 ring-inset transition disabled:opacity-50 ${user.role === "operator" ? "bg-sky-500/15 text-sky-200 ring-sky-500/50 hover:bg-sky-500/25" : "text-slate-400 ring-slate-700 hover:bg-slate-800"}`}
        >
          {busy ? "…" : user.role === "operator" ? "Acknowledge" : "Acknowledge (operators only)"}
        </button>
      ) : (
        <span className="shrink-0 text-[11px] font-semibold uppercase tracking-wider text-emerald-400/80">Acked</span>
      )}
    </li>
  );
}

export function AlertList({ alerts, user, onChange, onMessage, empty }: {
  alerts: Alert[]; user: User; onChange: (a: Alert) => void; onMessage: (t: string, bad?: boolean) => void; empty: string;
}) {
  if (!alerts.length) return <p className="py-6 text-center text-sm text-slate-500">{empty}</p>;
  return (
    <ul className="space-y-2">
      {alerts.map((a) => <AlertRow key={a.id} a={a} user={user} onChange={onChange} onMessage={onMessage} />)}
    </ul>
  );
}
