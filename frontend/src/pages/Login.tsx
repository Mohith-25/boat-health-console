import { useState, type FormEvent } from "react";
import { api } from "../api";
import type { User } from "../types";

export function Login({ onLogin }: { onLogin: (u: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api.login(username.trim(), password);
      onLogin({ username: r.username, role: r.role, token: r.access_token });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const input = "num w-full rounded bg-slate-950 px-3 py-2 text-sm text-slate-100 ring-1 ring-slate-700 focus:outline-none focus:ring-sky-500";
  return (
    <div className="flex h-full items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm rounded-lg border border-slate-800 bg-slate-900/70 p-6">
        <div className="mb-6">
          <div className="text-[11px] font-semibold uppercase tracking-[0.2em] text-sky-400">USV-01 · Shore station</div>
          <h1 className="mt-1 text-xl font-semibold text-slate-100">Boat Health Console</h1>
        </div>
        <label className="mb-1 block text-xs text-slate-400" htmlFor="u">Username</label>
        <input id="u" className={input} value={username} onChange={(e) => setUsername(e.target.value)} autoFocus autoComplete="username" />
        <label className="mb-1 mt-3 block text-xs text-slate-400" htmlFor="p">Password</label>
        <input id="p" type="password" className={input} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
        {error && <p className="mt-3 rounded bg-red-500/10 px-3 py-2 text-xs text-red-300 ring-1 ring-red-500/30">{error}</p>}
        <button disabled={busy || !username || !password}
          className="mt-5 w-full rounded bg-sky-600 py-2 text-sm font-semibold text-white hover:bg-sky-500 disabled:opacity-40">
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="mt-4 text-[11px] leading-relaxed text-slate-500">
          Demo accounts: <span className="num text-slate-400">viewer / viewer123</span> (look only) and{" "}
          <span className="num text-slate-400">operator / operator123</span> (can acknowledge alerts and inject faults).
        </p>
      </form>
    </div>
  );
}
