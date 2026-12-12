"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

export default function AccountMenu({ account }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (!account) return <a className="workspace-account" href="/">Log in</a>;

  async function logout() {
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/auth", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "logout" }) });
      if (!response.ok) throw new Error();
      router.refresh();
    } catch {
      setError("Could not log out. Try again.");
      setBusy(false);
    }
  }

  return <details className="account-menu">
    <summary className="workspace-account">{account.profile?.candidateName || "My account"}</summary>
    <div className="panel account-dropdown">
      <strong>{account.profile?.candidateName || "Signed-in user"}</strong>
      <p className="muted">{account.email}</p>
      {error && <p role="alert">{error}</p>}
      <button className="secondary" type="button" onClick={logout} disabled={busy}>{busy ? "Logging out…" : "Log out"}</button>
    </div>
  </details>;
}
