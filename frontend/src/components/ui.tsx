import type { ReactNode } from "react";
import type { SensorSnap, SensorState } from "../types";

export const STATE_META: Record<SensorState, { label: string; trust: string; cls: string; dot: string }> = {
  live: { label: "LIVE", trust: "Fresh, trustworthy", cls: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/40", dot: "bg-emerald-400" },
  stale: { label: "STALE", trust: "Old data, not live", cls: "bg-amber-500/15 text-amber-300 ring-amber-500/40", dot: "bg-amber-400" },
  frozen: { label: "FROZEN", trust: "Value stuck, do not trust", cls: "bg-fuchsia-500/15 text-fuchsia-300 ring-fuchsia-500/40", dot: "bg-fuchsia-400" },
  silent: { label: "SILENT", trust: "No data arriving", cls: "bg-red-500/15 text-red-300 ring-red-500/40", dot: "bg-red-400" },
  no_link: { label: "NO LINK", trust: "Boat link down", cls: "bg-red-500/15 text-red-300 ring-red-500/40", dot: "bg-red-400" },
  waiting: { label: "WAITING", trust: "No reading yet", cls: "bg-slate-500/15 text-slate-300 ring-slate-500/40", dot: "bg-slate-400" },
  unknown: { label: "UNKNOWN", trust: "Console lost the server", cls: "bg-slate-500/15 text-slate-300 ring-slate-500/40", dot: "bg-slate-500" },
};

export function StateBadge({ state, big = false, label }: { state: SensorState; big?: boolean; label?: string }) {
  const m = STATE_META[state];
  return (
    <span className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 font-semibold tracking-wider ring-1 ring-inset ${m.cls} ${big ? "text-sm" : "text-[11px]"}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${m.dot} ${state === "live" ? "animate-pulse" : ""}`} />
      {label ?? m.label}
    </span>
  );
}

export function Panel({ title, right, children, className = "" }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-slate-800 bg-slate-900/60 ${className}`}>
      {title !== undefined && (
        <header className="flex items-center justify-between border-b border-slate-800 px-4 py-2.5">
          <h2 className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-400">{title}</h2>
          {right}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Stat({ label, value, tone = "default", sub }: { label: string; value: ReactNode; tone?: "default" | "good" | "bad" | "warn"; sub?: ReactNode }) {
  const color = { default: "text-slate-100", good: "text-emerald-300", bad: "text-red-300", warn: "text-amber-300" }[tone];
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/60 px-4 py-3">
      <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-500">{label}</div>
      <div className={`num mt-1 text-2xl font-semibold ${color}`}>{value}</div>
      {sub && <div className="mt-0.5 text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

export function clock(epoch: number | null | undefined, ms = true) {
  if (epoch == null) return "—";
  const d = new Date(epoch * 1000);
  const base = d.toLocaleTimeString([], { hour12: false });
  return ms ? `${base}.${String(d.getMilliseconds()).padStart(3, "0")}` : base;
}

export function secs(v: number | null | undefined, digits = 1) {
  if (v == null) return "—";
  if (v >= 120) return `${Math.floor(v / 60)}m ${Math.round(v % 60)}s`;
  return `${Math.max(0, v).toFixed(digits)}s`;
}

export function isoClock(iso: string | null) {
  return iso ? clock(new Date(iso).getTime() / 1000, false) : "—";
}

/**
 * The state to display: the server's verdict, with two local checks on top.
 * If our own feed from the server has stopped, nothing is live. And the server's
 * verdict is up to 250 ms old, so the live limit is re-applied with the current clock.
 */
export function effectiveState(s: SensorSnap, feedFresh: boolean, serverNow: number): SensorState {
  if (!feedFresh) return "unknown";
  if (s.state === "live" && s.sensor_ts != null && serverNow - s.sensor_ts > s.live_window_s) return "stale";
  return s.state;
}

export const ALERT_LABEL: Record<string, string> = {
  silent: "Sensor silent",
  frozen: "Value frozen",
  stale_burst: "Burst of old readings",
  link_lost: "Link lost",
};
