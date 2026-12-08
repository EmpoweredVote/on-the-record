// Client-side auth for the /admin pages, on the shared Empowered Vote sign-in.
// The static bundle holds no secret; real protection is the ev-accounts gate
// (requireAuth + requireMeetingReviewer / requireAdmin).
//
// It used to post an email and password to /api/auth/login and keep the token
// in sessionStorage. That login is the older Supabase password, which members
// who joined through the main site never set, and it ignored a sign-in the
// visitor already had on other EV apps (found in the web-review acceptance
// test, 2026-12-07). Now, like every EV app (@empoweredvote/ev-ui/session,
// audit F6-04): the accounts API keeps the session in an httpOnly cookie,
// `/api/auth/session` trades it for an access token held in memory only, and
// "Sign in" goes to accounts.empowered.vote and back.
import {
  createAccessTokenHolder,
  purgeStoredTokens,
  takeHashToken,
  signOutSession,
} from "@empoweredvote/ev-ui/session";
import { apiBase } from "./apiBase";

export const AUTH_HUB_URL = "https://accounts.empowered.vote";
/** Where the old password sign-in kept its token; deleted on start-up. */
export const LEGACY_TOKEN_KEYS = ["otr_admin_token"];

export type AuthStatus = "authenticated" | "signed_out" | "unavailable";

export class AuthError extends Error {
  code: "UNAUTHORIZED" | "FORBIDDEN" | "NETWORK";
  constructor(code: "UNAUTHORIZED" | "FORBIDDEN" | "NETWORK") {
    super(code);
    this.name = "AuthError";
    this.code = code;
  }
}

type Holder = ReturnType<typeof createAccessTokenHolder>;
let holder: Holder | null = null;
let ready: Promise<AuthStatus> | null = null;

// apiBase() is read at first use, not import time (it depends on the window in dev).
function session(): Holder {
  holder ??= createAccessTokenHolder({ apiBase: `${apiBase()}/api` });
  return holder;
}

/**
 * Start-up, once per page: delete the old stored token, strip any
 * `#access_token=` from the address without using it (audit F6-05), then ask
 * the cookie. Every caller shares the one check.
 */
export function initAuth(): Promise<AuthStatus> {
  ready ??= (async () => {
    purgeStoredTokens(LEGACY_TOKEN_KEYS);
    takeHashToken();
    return (await session().refresh()).status as AuthStatus;
  })();
  return ready;
}

export function getToken(): string | null {
  return session().get();
}

/** The shared sign-in page, returning to `returnUrl` afterwards. */
export function loginUrl(returnUrl: string): string {
  return `${AUTH_HUB_URL}/login?redirect=${encodeURIComponent(returnUrl)}`;
}

/** Signs out of the shared session (every EV app), then forgets the token. */
export async function logout(): Promise<void> {
  await signOutSession({ apiBase: `${apiBase()}/api`, accessToken: session().get() });
  session().clear();
  ready = null;
}

/** For tests: forget the start-up check and the token. */
export function resetAuthForTests(): void {
  holder = null;
  ready = null;
}

function send(path: string, init: RequestInit, token: string): Promise<Response> {
  return fetch(`${apiBase()}${path}`, {
    ...init,
    cache: "no-store",
    headers: { ...(init.headers ?? {}), Authorization: `Bearer ${token}` },
  });
}

export async function authedFetch(path: string, init: RequestInit = {}): Promise<Response> {
  await initAuth();
  let token = session().get();
  if (!token) throw new AuthError("UNAUTHORIZED");
  let res = await send(path, init, token);
  if (res.status === 401) {
    // The in-memory token expired: ask the cookie once for a fresh one.
    const r = await session().refresh();
    token = session().get();
    if (r.status !== "authenticated" || !token) {
      session().clear();
      throw new AuthError("UNAUTHORIZED");
    }
    res = await send(path, init, token);
    if (res.status === 401) {
      session().clear();
      throw new AuthError("UNAUTHORIZED");
    }
  }
  if (res.status === 403) {
    // Signed in, but the account is neither an admin nor a meeting reviewer
    // (or this action is admin-only). Keep the session.
    throw new AuthError("FORBIDDEN");
  }
  return res;
}
