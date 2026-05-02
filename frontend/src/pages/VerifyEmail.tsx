import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";

type State = "verifying" | "ok" | "error";

export function VerifyEmail() {
  const [params] = useSearchParams();
  const token = params.get("token") || "";
  const [state, setState] = useState<State>("verifying");
  const [msg, setMsg] = useState<string>("");

  useEffect(() => {
    if (!token) {
      setState("error");
      setMsg("Missing verification token in the URL.");
      return;
    }
    (async () => {
      try {
        await api("/api/auth/verify-email", { method: "POST", json: { token } });
        setState("ok");
      } catch (e: any) {
        setState("error");
        setMsg(e?.message || "Verification failed. Try requesting a new link.");
      }
    })();
  }, [token]);

  return (
    <div className="auth-wrap">
      <main className="auth-card" aria-labelledby="vmail-heading" aria-live="polite">
        <h1 id="vmail-heading">Email verification</h1>
        {state === "verifying" && <p className="muted">Confirming your email…</p>}
        {state === "ok" && (
          <>
            <p>Your email is verified.</p>
            <Link to="/login" className="btn btn-primary">Continue to sign in</Link>
          </>
        )}
        {state === "error" && (
          <>
            <div className="alert error" role="alert">{msg}</div>
            <Link to="/login" className="btn btn-secondary">Back to sign in</Link>
          </>
        )}
      </main>
    </div>
  );
}
