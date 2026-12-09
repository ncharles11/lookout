"use client";

import { useState } from "react";
import { login } from "@/lib/auth";

export function Login({ onLoggedIn }: { onLoggedIn: () => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    const failure = await login(password);
    setBusy(false);
    setPassword("");
    if (failure) setError(failure);
    else onLoggedIn();
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-[hsl(var(--background))] p-6">
      <form onSubmit={submit} className="w-full max-w-xs space-y-4">
        <h1 className="text-2xl font-bold tracking-widest text-[hsl(var(--primary))] uppercase text-center">
          Lookout
        </h1>
        <input
          type="password"
          autoComplete="current-password"
          placeholder="Admin password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="w-full rounded border border-[hsl(var(--border))] bg-transparent px-3 py-2 text-sm"
          autoFocus
          required
        />
        <button
          type="submit"
          disabled={busy}
          className="w-full rounded bg-[hsl(var(--primary))] px-3 py-2 text-sm font-semibold uppercase tracking-wider text-[hsl(var(--background))] disabled:opacity-50"
        >
          {busy ? "..." : "Sign in"}
        </button>
        {error && <p className="text-center text-xs text-red-500">{error}</p>}
      </form>
    </div>
  );
}
