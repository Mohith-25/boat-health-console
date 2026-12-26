import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis,
} from "recharts";
import type { Point, SensorSnap, SensorState } from "../types";
import { STATE_META, StateBadge, clock, secs } from "./ui";

const AXIS = { stroke: "#475569", fontSize: 11, tickLine: false } as const;
const GRID = <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />;

function primary(s: SensorSnap): { main: string; unit: string; extra: [string, string][] } {
  const v = s.value;
  if (!v) return { main: "—", unit: "", extra: [] };
  if (s.id === "battery") return { main: v.percent.toFixed(1), unit: "%", extra: [["Voltage", `${v.voltage.toFixed(2)} V`]] };
  if (s.id === "gps")
    return {
      main: `${v.lat.toFixed(5)}, ${v.lon.toFixed(5)}`, unit: "",
      extra: [["Speed", `${v.speed_mps.toFixed(2)} m/s`], ["Heading", `${v.heading_deg.toFixed(0)}°`], ["Satellites", String(v.sats)]],
    };
  const mag = Math.sqrt(v.ax ** 2 + v.ay ** 2 + v.az ** 2);
  return {
    main: mag.toFixed(3), unit: "m/s² |a|",
    extra: [["ax ay az", `${v.ax.toFixed(2)} ${v.ay.toFixed(2)} ${v.az.toFixed(2)}`], ["gyro z", `${v.gz.toFixed(3)} rad/s`]],
  };
}

function Chart({ s, points, serverNow }: { s: SensorSnap; points: Point[]; serverNow: number }) {
  const data = points.map((p) => ({ t: p.sensor_ts - serverNow, ...p.value }));
  if (s.id === "gps") {
    return (
      <ResponsiveContainer width="100%" height={180}>
        <ScatterChart margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          {GRID}
          <XAxis dataKey="lon" type="number" domain={["auto", "auto"]} {...AXIS} tickFormatter={(x) => x.toFixed(4)} />
          <YAxis dataKey="lat" type="number" domain={["auto", "auto"]} {...AXIS} width={60} tickFormatter={(x) => x.toFixed(4)} />
          <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155" }} formatter={(x) => Number(x).toFixed(6)} />
          <Scatter data={data} fill="#38bdf8" line={{ stroke: "#0ea5e9", strokeWidth: 1 }} isAnimationActive={false}
            shape={(p: { cx?: number; cy?: number; index?: number }) => (
              // The newest fix is drawn larger so the direction of travel is visible.
              <circle cx={p.cx} cy={p.cy} r={p.index === data.length - 1 ? 4 : 1.2} fill={p.index === data.length - 1 ? "#f8fafc" : "#38bdf8"} />
            )} />
        </ScatterChart>
      </ResponsiveContainer>
    );
  }
  const series = s.id === "battery" ? [["percent", "#34d399"]] : [["ax", "#38bdf8"], ["ay", "#a78bfa"], ["az", "#f472b6"]];
  return (
    <ResponsiveContainer width="100%" height={180}>
      <LineChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
        {GRID}
        <XAxis dataKey="t" type="number" domain={["dataMin", 0]} {...AXIS} tickFormatter={(x) => `${Math.round(x)}s`} />
        <YAxis {...AXIS} width={44} domain={["auto", "auto"]} tickFormatter={(x) => Number(x).toFixed(s.id === "battery" ? 1 : 0)} />
        <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155" }} labelFormatter={(x) => `${Number(x).toFixed(2)}s (sensor time)`} />
        {series.map(([key, color]) => (
          <Line key={key} dataKey={key} stroke={color} dot={false} strokeWidth={1.5} isAnimationActive={false} />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

export function SensorCard({ s, state, points, serverNow, compact = false }: {
  s: SensorSnap; state: SensorState; points?: Point[]; serverNow: number; compact?: boolean;
}) {
  const p = primary(s);
  const live = state === "live";
  // Age is counted locally on the server's clock, so it keeps growing even if updates stop.
  const age = s.sensor_ts != null ? serverNow - s.sensor_ts : null;
  const sinceRx = s.received_ts != null ? serverNow - s.received_ts : null;
  const ring = live ? "border-slate-800" : state === "waiting" || state === "unknown" ? "border-slate-700" : "border-red-500/40";

  return (
    <section className={`rounded-lg border bg-slate-900/60 ${ring}`}>
      <header className="flex items-center justify-between border-b border-slate-800 px-4 py-2.5">
        <div className="flex items-baseline gap-2">
          <h3 className="text-sm font-semibold text-slate-100">{s.name}</h3>
          <span className="num text-[11px] text-slate-500">{s.expected_hz} Hz</span>
        </div>
        <StateBadge state={state} />
      </header>
      <div className="space-y-3 p-4">
        <div>
          <div className={`num text-3xl font-semibold leading-tight ${live ? "text-slate-50" : "text-slate-500 line-through decoration-1"}`}>
            {p.main} <span className="text-base font-normal text-slate-500 no-underline">{p.unit}</span>
          </div>
          <div className={`mt-1 text-xs ${live ? "text-emerald-400/80" : "text-amber-300"}`}>
            {live ? STATE_META.live.trust : `${STATE_META[state].trust}. Last known value, taken ${secs(age)} ago.`}
          </div>
          {!live && state !== "unknown" && <div className="mt-0.5 text-xs text-slate-400">{s.reason}</div>}
        </div>

        <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
          <dt className="text-slate-500" title="now − sensor timestamp (boat clock)">Age (sensor time)</dt>
          <dd className={`num text-right ${live ? "text-slate-200" : "text-amber-300"}`}>{secs(age, 2)}</dd>
          <dt className="text-slate-500" title="now − received timestamp (shore clock)">Since received</dt>
          <dd className="num text-right text-slate-200">{secs(sinceRx, 2)}</dd>
          <dt className="text-slate-500" title="received − sensor timestamp">Arrival lag</dt>
          <dd className="num text-right text-slate-200">{secs(s.lag_s, 3)}</dd>
          <dt className="text-slate-500">Rate (last 5 s)</dt>
          <dd className="num text-right text-slate-200">{s.observed_hz.toFixed(1)} / {s.expected_hz} Hz</dd>
          {!compact && (
            <>
              <dt className="text-slate-500">Sensor timestamp</dt>
              <dd className="num text-right text-slate-300">{clock(s.sensor_ts)}</dd>
              <dt className="text-slate-500">Received timestamp</dt>
              <dd className="num text-right text-slate-300">{clock(s.received_ts)}</dd>
              {p.extra.map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="text-slate-500">{k}</dt>
                  <dd className="num text-right text-slate-300">{v}</dd>
                </div>
              ))}
              <dt className="text-slate-500" title="Readings that arrived more than 2 s after they were taken">Late / out of order</dt>
              <dd className="num text-right text-slate-300">{s.late_total} / {s.out_of_order_total}</dd>
            </>
          )}
        </dl>

        {points && (
          <div className="relative -mx-1">
            <div className="mb-1 flex justify-between text-[11px] text-slate-500">
              <span>{s.id === "gps" ? "Track, last 5 min" : s.id === "battery" ? "Percent, last 10 min" : "Acceleration, last 15 s"}</span>
              <span>{s.id === "gps" ? "longitude × latitude · white = newest" : "x-axis: sensor time, seconds before now"}</span>
            </div>
            <Chart s={s} points={points} serverNow={serverNow} />
            {!live && (
              <div className="pointer-events-none absolute inset-0 top-5 flex items-center justify-center">
                <span className="rounded bg-slate-950/85 px-2 py-1 text-xs text-amber-300 ring-1 ring-amber-500/40">
                  No live data · last reading {clock(s.sensor_ts, false)}
                </span>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
