import { useState } from "react";
import { api } from "../api";
import { ProBadge } from "../components/ProBadge";
import { useAuth } from "../context/AuthContext";
import { useProfile } from "../context/ProfileContext";

export function Pricing() {
  const { token } = useAuth();
  const { profile } = useProfile();
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function subscribe() {
    setErr(null);
    setLoading(true);
    try {
      const res = await api<{ checkout_url: string; session_id: string }>(
        "/api/payments/checkout",
        {
          method: "POST",
          token,
          json: {
            success_url: `${window.location.origin}/settings?checkout=success`,
            cancel_url: `${window.location.origin}/pricing?checkout=cancel`,
          },
        },
      );
      window.location.href = res.checkout_url;
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  const tiers = [
    {
      name: "Free",
      price: "$0",
      features: [
        "100 expenses / month",
        "Rule-based categorization",
        "Splitwise-style group splits",
        "Community support",
      ],
      cta: profile?.is_pro ? "—" : "Current plan",
      primary: false,
      disabled: true,
    },
    {
      name: "Pro",
      price: "$12 / mo",
      features: [
        "Unlimited expenses",
        "Gemini-powered AI insights",
        "Receipt scanning with Gemini Vision",
        "Conversational AI chat",
        "Priority support",
        "Email alerts",
      ],
      cta: profile?.is_pro ? "You're Pro" : loading ? "Redirecting…" : "Upgrade to Pro",
      primary: true,
      disabled: Boolean(profile?.is_pro),
    },
    {
      name: "Business",
      price: "Custom",
      features: [
        "Multi-tenant workspaces",
        "SSO / SAML",
        "Dedicated SLA",
        "Custom exports + reporting",
      ],
      cta: "Contact sales",
      primary: false,
      disabled: true,
    },
  ];

  return (
    <div className="page">
      <header className="page-header">
        <h1>
          Pricing {profile?.is_pro && <ProBadge size="md" />}
        </h1>
        <p className="muted">
          Start free. Upgrade when you want receipt scanning and the AI assistant.
        </p>
      </header>

      {err && <div className="alert error">{err}</div>}

      <section className="tiers">
        {tiers.map((t) => (
          <div key={t.name} className={`tier ${t.primary ? "primary" : ""}`}>
            <div className="row">
              <h2>{t.name}</h2>
              {t.primary && <ProBadge />}
            </div>
            <div className="price">{t.price}</div>
            <ul>
              {t.features.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
            <button
              className={`btn ${t.primary ? "btn-primary" : "btn-secondary"}`}
              disabled={t.disabled || (loading && t.primary)}
              onClick={() => t.primary && !profile?.is_pro && subscribe()}
            >
              {t.cta}
            </button>
          </div>
        ))}
      </section>

    </div>
  );
}
