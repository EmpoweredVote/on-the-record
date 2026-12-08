import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  initAuth, getToken, logout, authedFetch, AuthError, loginUrl, resetAuthForTests, LEGACY_TOKEN_KEYS,
} from "./adminAuth";

const fetchMock = vi.fn();
const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
const status = (s: number) => ({ ok: false, status: s, json: async () => ({}) });

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubEnv("NEXT_PUBLIC_EV_ACCOUNTS_URL", "https://api.test");
  fetchMock.mockReset();
  resetAuthForTests();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("initAuth (shared Empowered Vote sign-in)", () => {
  it("trades the accounts cookie for a token, sending credentials", async () => {
    fetchMock.mockResolvedValueOnce(ok({ access_token: "tok-1" }));
    expect(await initAuth()).toBe("authenticated");
    expect(getToken()).toBe("tok-1");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("https://api.test/api/auth/session");
    expect(init.credentials).toBe("include");
  });

  it("is signed_out on 401 and holds no token", async () => {
    fetchMock.mockResolvedValueOnce(status(401));
    expect(await initAuth()).toBe("signed_out");
    expect(getToken()).toBeNull();
  });

  it("deletes the token the old password sign-in kept in sessionStorage", async () => {
    // Own storage: CI's Node has no global sessionStorage (newer Node does, so it passed locally).
    const store = new Map<string, string>([["otr_admin_token", "old"]]);
    vi.stubGlobal("sessionStorage", {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    });
    fetchMock.mockResolvedValueOnce(status(401));
    await initAuth();
    expect(LEGACY_TOKEN_KEYS).toContain("otr_admin_token");
    expect(sessionStorage.getItem("otr_admin_token")).toBeNull();
  });

  it("never posts a password (the old /api/auth/login path is gone)", async () => {
    fetchMock.mockResolvedValueOnce(ok({ access_token: "tok-1" }));
    await initAuth();
    expect(fetchMock.mock.calls.map((c) => c[0])).not.toContain("https://api.test/api/auth/login");
  });
});

describe("authedFetch", () => {
  it("asks the cookie first when no token is held, then sends the Bearer header", async () => {
    fetchMock.mockResolvedValueOnce(ok({ access_token: "tok-2" })).mockResolvedValueOnce(ok([]));
    await authedFetch("/api/admin/meetings?status=draft");
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe("https://api.test/api/admin/meetings?status=draft");
    expect(init.headers.Authorization).toBe("Bearer tok-2");
  });

  it("throws UNAUTHORIZED without a request when the visitor is signed out", async () => {
    fetchMock.mockResolvedValueOnce(status(401));
    await expect(authedFetch("/api/admin/meetings")).rejects.toMatchObject({ code: "UNAUTHORIZED" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("on a 401 refreshes once from the cookie and retries with the new token", async () => {
    fetchMock
      .mockResolvedValueOnce(ok({ access_token: "old" }))
      .mockResolvedValueOnce(status(401))
      .mockResolvedValueOnce(ok({ access_token: "new" }))
      .mockResolvedValueOnce(ok({ fine: true }));
    await initAuth();
    const res = await authedFetch("/api/admin/meetings");
    expect(res.status).toBe(200);
    expect(fetchMock.mock.calls[3][1].headers.Authorization).toBe("Bearer new");
  });

  it("clears the token and throws UNAUTHORIZED when the retry is also 401", async () => {
    fetchMock
      .mockResolvedValueOnce(ok({ access_token: "old" }))
      .mockResolvedValueOnce(status(401))
      .mockResolvedValueOnce(status(401));
    await initAuth();
    await expect(authedFetch("/api/admin/meetings")).rejects.toMatchObject({ code: "UNAUTHORIZED" });
    expect(getToken()).toBeNull();
  });

  it("throws FORBIDDEN on a 403 without clearing the token", async () => {
    fetchMock.mockResolvedValueOnce(ok({ access_token: "tok-9" })).mockResolvedValueOnce(status(403));
    await initAuth();
    await expect(authedFetch("/api/admin/meetings")).rejects.toBeInstanceOf(AuthError);
    expect(getToken()).toBe("tok-9");
  });
});

describe("loginUrl and logout", () => {
  it("sends the visitor to the shared sign-in page and back to this page", () => {
    expect(loginUrl("https://ontherecord.empowered.vote/admin/review/")).toBe(
      "https://accounts.empowered.vote/login?redirect=" +
        encodeURIComponent("https://ontherecord.empowered.vote/admin/review/"),
    );
  });

  it("logout ends the shared session and forgets the token", async () => {
    fetchMock.mockResolvedValueOnce(ok({ access_token: "tok-1" })).mockResolvedValueOnce(ok({}));
    await initAuth();
    await logout();
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe("https://api.test/api/auth/logout");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect(getToken()).toBeNull();
  });
});
