"use client";
import { useCallback, useEffect, useState } from "react";
import { initAuth, loginUrl, logout, type AuthStatus } from "@/lib/adminAuth";

// Uses the shared Empowered Vote sign-in (lib/adminAuth.ts): a visitor already
// signed in on any EV app is let straight in; otherwise "Sign in" goes to
// accounts.empowered.vote and comes back here. Whether the account may review
// is decided by the API (admin or meeting_reviewer), not here.
export default function AdminGate({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthStatus | "checking">("checking");

  const check = useCallback(async () => {
    setStatus("checking");
    setStatus(await initAuth());
  }, []);

  useEffect(() => {
    let live = true;
    void initAuth().then((s) => { if (live) setStatus(s); });
    return () => { live = false; };
  }, []);

  if (status === "checking") return <p className="adminLogin">Checking sign-in…</p>;

  if (status === "unavailable") {
    return (
      <div className="adminLogin">
        <h1>Sign in</h1>
        <p className="adminError">Could not reach the sign-in service. Try again in a moment.</p>
        <button onClick={() => void check()}>Try again</button>
      </div>
    );
  }

  if (status === "signed_out") {
    return (
      <div className="adminLogin">
        <h1>Sign in</h1>
        <p>Sign in with your Empowered Vote account to review meetings.</p>
        <button onClick={() => { window.location.href = loginUrl(window.location.href); }}>
          Sign in
        </button>
      </div>
    );
  }

  return (
    <>
      <div className="adminBar">
        <span>Admin</span>
        <button onClick={async () => { await logout(); setStatus("signed_out"); }}>Sign out</button>
      </div>
      {children}
    </>
  );
}
