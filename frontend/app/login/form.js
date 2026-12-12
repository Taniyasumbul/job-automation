"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

export default function LoginForm({ embedded = false }) {
  const router = useRouter();
  const Container = embedded ? "section" : "main";
  const Heading = embedded ? "h2" : "h1";
  const [register, setRegister] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function signIn(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/auth", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: register ? "register" : "login", email: fields.get("email"), password: fields.get("password") }) });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      if (embedded) router.refresh();
      else window.location.replace("/");
    } catch (err) {
      setError(err.message || "Could not sign in.");
      setBusy(false);
    }
  }

  return <>
    {!embedded && <header className="navigation"><div className="brand"><span className="brand-icon" aria-hidden="true">↗</span> Job Search</div></header>}
    <Container className={embedded ? "visitor-login embedded-resume" : "visitor-login"}>
      <Heading>{register ? "Create your account" : embedded ? "Sign in to upload a resume" : "Sign in"}</Heading>
      <p className="muted">Sign in to upload your resume and see job matches.</p>
      <form className="panel login-panel" onSubmit={signIn}>
        <label className="upload-field">Email<input name="email" type="email" autoComplete="email" required maxLength={254} /></label>
        <label className="upload-field">Password<input name="password" type="password" autoComplete={register ? "new-password" : "current-password"} required maxLength={256} minLength={register ? 10 : undefined} /></label>
        {register && <small className="muted">Use at least 10 characters.</small>}
        {error && <p className="alert" role="alert">{error}</p>}
        <button className="primary" disabled={busy} type="submit">{busy ? "Please wait…" : register ? "Create account" : "Sign in"}</button>
        <button className="secondary" disabled={busy} type="button" onClick={() => { setRegister(!register); setError(""); }}>
          {register ? "Back to sign in" : "Create an account"}
        </button>
      </form>
    </Container>
  </>;
}
