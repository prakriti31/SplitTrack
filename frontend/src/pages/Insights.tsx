import { FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, type ChatResponse, type Insights as InsightsT } from "../api";
import { useAuth } from "../context/AuthContext";
import { useProfile } from "../context/ProfileContext";

type ChatMsg = { role: "user" | "assistant"; content: string };

type DailyRow = { day: string; category: string; total: number; count: number };

const SUGGESTIONS = [
  "How much did I spend last week?",
  "What's my biggest category this month?",
  "Which merchant did I spend the most at?",
  "How much do I owe in total?",
  "What was my average daily spend in the last 30 days?",
];

export function Insights() {
  const { token } = useAuth();
  const { isPro } = useProfile();

  const [insights, setInsights] = useState<InsightsT | null>(null);
  const [daily, setDaily] = useState<DailyRow[]>([]);
  const [err, setErr] = useState<string | null>(null);

  const [msgs, setMsgs] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const feedRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    async function load() {
      try {
        const [i, d] = await Promise.all([
          api<InsightsT>("/api/ai/insights", { token }),
          api<DailyRow[]>("/api/analytics/daily?days=30", { token }),
        ]);
        setInsights(i);
        setDaily(d);
      } catch (e: any) {
        setErr(e.message);
      }
    }
    load();
  }, [token]);

  useEffect(() => {
    if (feedRef.current) feedRef.current.scrollTop = feedRef.current.scrollHeight;
  }, [msgs]);

  async function ask(q: string) {
    if (!q.trim() || busy) return;
    if (!isPro) {
      setErr("Chat is a Pro feature.");
      return;
    }
    setErr(null);
    const nextMsgs: ChatMsg[] = [...msgs, { role: "user", content: q }];
    setMsgs(nextMsgs);
    setInput("");
    setBusy(true);
    try {
      const res = await api<ChatResponse>("/api/ai/chat", {
        method: "POST",
        token,
        json: {
          question: q,
          history: nextMsgs.slice(-6).map((m) => ({ role: m.role, content: m.content })),
        },
      });
      setMsgs([...nextMsgs, { role: "assistant", content: res.answer }]);
    } catch (e: any) {
      setMsgs([...nextMsgs, { role: "assistant", content: `(error: ${e.message})` }]);
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    await ask(input);
  }

  const byDay = daily.reduce<Record<string, number>>((acc, r) => {
    acc[r.day] = (acc[r.day] || 0) + r.total;
    return acc;
  }, {});
  const days = Object.keys(byDay).sort();
  const maxDay = Math.max(1, ...Object.values(byDay));

  return (
    <div className="page">
      <header className="page-header">
        <h1>AI Insights</h1>
        <p className="muted">
          Gemini-powered analysis of your spending — ask anything about your history.
        </p>
      </header>

      {err && <div className="alert error">{err}</div>}

      <section className="card highlight">
        <h2>Recommendation</h2>
        <p className="lead">{insights?.recommendation ?? "Add expenses to unlock insights."}</p>
      </section>

      <section className="grid-2">
        <div className="card">
          <h2>Top categories</h2>
          {(insights?.top_categories ?? []).length === 0 ? (
            <p className="muted">No data yet.</p>
          ) : (
            <ul className="bar-list">
              {(insights?.top_categories ?? []).map((c) => {
                const pct =
                  insights && insights.total_spend > 0
                    ? Math.round((c.total / insights.total_spend) * 100)
                    : 0;
                return (
                  <li key={c.category}>
                    <div className="row">
                      <span>{c.category}</span>
                      <span className="muted">
                        ${c.total.toFixed(2)} · {c.count} tx
                      </span>
                    </div>
                    <div className="bar">
                      <div className="bar-fill" style={{ width: `${pct}%` }} />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="card">
          <h2>Last 30 days</h2>
          {days.length === 0 ? (
            <p className="muted">No daily data yet.</p>
          ) : (
            <div className="spark">
              {days.map((d) => (
                <div key={d} className="spark-col" title={`${d}: $${byDay[d].toFixed(2)}`}>
                  <div
                    className="spark-fill"
                    style={{ height: `${(byDay[d] / maxDay) * 100}%` }}
                  />
                </div>
              ))}
            </div>
          )}
        </div>
      </section>

      <section className="card chat-card">
        <div className="row between">
          <h2>Ask TrackSplitAI</h2>
          {!isPro && (
            <Link to="/pricing" className="chip" style={{ cursor: "pointer" }}>
              Pro feature — upgrade
            </Link>
          )}
        </div>
        <p className="muted small" style={{ marginTop: -6 }}>
          Questions are answered with real numbers from your own expenses.
        </p>

        <div className="chat-feed" ref={feedRef}>
          {msgs.length === 0 ? (
            <div className="chat-suggestions">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  className="chip suggestion"
                  disabled={!isPro}
                  onClick={() => ask(s)}
                >
                  {s}
                </button>
              ))}
            </div>
          ) : (
            msgs.map((m, i) => (
              <div key={i} className={`chat-msg chat-${m.role}`}>
                <div className="chat-bubble">{m.content}</div>
              </div>
            ))
          )}
          {busy && (
            <div className="chat-msg chat-assistant">
              <div className="chat-bubble thinking">
                <span className="dot" />
                <span className="dot" />
                <span className="dot" />
              </div>
            </div>
          )}
        </div>

        <form className="chat-form" onSubmit={submit}>
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              isPro ? "Ask a question about your spending…" : "Upgrade to Pro to unlock chat"
            }
            disabled={!isPro || busy}
          />
          <button className="btn btn-primary" disabled={!isPro || busy || !input.trim()}>
            Send
          </button>
        </form>
      </section>
    </div>
  );
}
