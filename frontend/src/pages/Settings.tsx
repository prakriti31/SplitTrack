import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type Profile } from "../api";
import { ProBadge } from "../components/ProBadge";
import { useAuth } from "../context/AuthContext";
import { useProfile } from "../context/ProfileContext";

export function Settings() {
  const { token } = useAuth();
  const { profile, reload } = useProfile();
  const [fullName, setFullName] = useState("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (profile) setFullName(profile.full_name ?? "");
  }, [profile]);

  async function save(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    setErr(null);
    setSaving(true);
    try {
      await api<Profile>("/api/users/me", {
        method: "PATCH",
        token,
        json: { full_name: fullName },
      });
      await reload();
      setMsg("Profile updated.");
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setSaving(false);
    }
  }

  const initials = (profile?.full_name || profile?.email || "?")
    .split(/\s+|@/)
    .filter(Boolean)
    .map((s) => s[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();

  return (
    <div className="page">
      <header className="page-header">
        <h1>Settings</h1>
        <p className="muted">Manage your account and subscription.</p>
      </header>

      <section className="card profile-card">
        <div className="profile-top">
          <div className="avatar lg">{initials}</div>
          <div>
            <div className="profile-name">
              {profile?.full_name || "Your name"}
              {profile?.is_pro && <ProBadge size="md" />}
            </div>
            <div className="muted">{profile?.email}</div>
            {profile?.is_pro && profile?.pro_since && (
              <div className="muted small">
                Pro member since {new Date(profile.pro_since).toLocaleDateString()}
              </div>
            )}
          </div>
        </div>
      </section>

      <section className="card">
        <h2>Profile</h2>
        {!profile ? (
          <p className="muted">Loading…</p>
        ) : (
          <form onSubmit={save} className="form">
            <div className="grid-2">
              <label>
                Email
                <input value={profile.email} disabled />
              </label>
              <label>
                Full name
                <input value={fullName} onChange={(e) => setFullName(e.target.value)} />
              </label>
            </div>
            <div className="grid-2">
              <label>
                Role
                <input value={profile.role} disabled />
              </label>
              <label>
                Plan
                <input value={profile.is_pro ? "Pro" : "Free"} disabled />
              </label>
            </div>
            {msg && <div className="alert success">{msg}</div>}
            {err && <div className="alert error">{err}</div>}
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button className="btn btn-primary" disabled={saving}>
                {saving ? "Saving…" : "Save changes"}
              </button>
            </div>
          </form>
        )}
      </section>

      <section className="card">
        <h2>Subscription</h2>
        {profile?.is_pro ? (
          <div>
            <p className="lead">You're on Pro. Thanks for supporting TrackSplitAI.</p>
            <ul className="list">
              <li>✓ Unlimited expenses</li>
              <li>✓ AI receipt scanning (Gemini Vision)</li>
              <li>✓ Conversational AI spending assistant</li>
              <li>✓ Priority support</li>
            </ul>
            {profile.last_payment_failure && (
              <div className="alert error" style={{ marginTop: 12 }}>
                Last payment attempt failed: {profile.last_payment_failure}
              </div>
            )}
          </div>
        ) : (
          <div>
            <p className="muted">You're on the free plan.</p>
            <p>Upgrade to unlock receipt scanning, AI chat, and unlimited expenses.</p>
            <Link to="/pricing" className="btn btn-primary">
              See Pro plans
            </Link>
          </div>
        )}
      </section>
    </div>
  );
}
