// Admin session: the JWT returned by POST /api/v1/auth/login, kept in
// sessionStorage (cleared when the tab closes). The WebSocket sends it as a
// subprotocol, because browsers cannot set headers on a WebSocket.
export const WS_SUBPROTOCOL = "lookout.bearer";
const KEY = "lookout.token";

export function getToken(): string | null {
  const token = sessionStorage.getItem(KEY);
  if (!token) return null;
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    if (typeof payload.exp === "number" && payload.exp * 1000 <= Date.now()) {
      sessionStorage.removeItem(KEY);
      return null;
    }
  } catch {
    sessionStorage.removeItem(KEY);
    return null;
  }
  return token;
}

export function clearToken(): void {
  sessionStorage.removeItem(KEY);
}

export async function login(password: string): Promise<string | null> {
  const res = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  if (res.status === 429) return "Too many attempts, wait a minute";
  if (res.status === 503) return "Authentication is not configured on the server";
  if (!res.ok) return "Invalid password";
  const body = (await res.json()) as { access_token: string };
  sessionStorage.setItem(KEY, body.access_token);
  return null;
}

// True if the server still accepts the token (used after a WebSocket failure
// to tell an expired session from a network outage).
export async function tokenAccepted(token: string): Promise<boolean> {
  try {
    const res = await fetch("/api/v1/services/status", {
      headers: { Authorization: `Bearer ${token}` },
    });
    return res.status !== 401;
  } catch {
    return true;
  }
}
