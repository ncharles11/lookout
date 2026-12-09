"use client";

import { useCallback, useEffect, useState } from "react";
import { Dashboard } from "@/components/Dashboard";
import { Login } from "@/components/Login";
import { getToken } from "@/lib/auth";

export default function Home() {
  const [token, setToken] = useState<string | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    setToken(getToken());
    setReady(true);
  }, []);

  const loggedOut = useCallback(() => setToken(null), []);

  if (!ready) return null;
  if (!token) return <Login onLoggedIn={() => setToken(getToken())} />;
  return <Dashboard token={token} onLoggedOut={loggedOut} />;
}
