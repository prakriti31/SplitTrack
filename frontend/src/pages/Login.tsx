import { FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

export function Login() {
  const { login } = useAuth();
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    setLoading(true);
    try {
      await login(email, password);
      nav("/", { replace: true });
    } catch (e: any) {
      setErr(e?.message || "We couldn't sign you in. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="auth-wrap">
      <main className="auth-card" aria-labelledby="login-heading">
        <div className="brand big" aria-hidden="true">
          <span className="brand-mark" />
          <span>TrackSplit<strong>AI</strong></span>
        </div>
        <h1 id="login-heading">Welcome back</h1>
        <p className="muted">Sign in to pick up where you left off.</p>
        <form onSubmit={onSubmit} className="form" noValidate>
          <label htmlFor="login-email">
            Email
            <input
              id="login-email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@tracksplitai.com"
              aria-invalid={err ? "true" : "false"}
            />
          </label>
          <label htmlFor="login-password">
            Password
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              aria-invalid={err ? "true" : "false"}
            />
          </label>
          {err && (
            <div className="alert error" role="alert" aria-live="assertive">
              {err}
            </div>
          )}
          <button className="btn btn-primary" disabled={loading} aria-busy={loading}>
            {loading ? "Signing in…" : "Sign in"}
          </button>
        </form>
        <div className="auth-foot">
          No account? <Link to="/signup">Create one</Link>
        </div>
      </main>
    </div>
  );
}
