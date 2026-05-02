import {
  ArrowDownRight,
  ArrowUpRight,
  Calendar,
  Receipt,
  TrendingUp,
  Users,
  Wallet,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, type Balances, type DashboardData, type Group, type Person, type SplitExpense } from "../api";
import { GroupIcon } from "../components/GroupIcon";
import { useAuth } from "../context/AuthContext";

export function Dashboard() {
  const { token } = useAuth();
  const [dash, setDash] = useState<DashboardData | null>(null);
  const [balances, setBalances] = useState<Balances | null>(null);
  const [recent, setRecent] = useState<SplitExpense[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const [d, b, r, ppl, grps] = await Promise.all([
          api<DashboardData>("/api/dashboard", { token }),
          api<Balances>("/api/balances", { token }),
          api<SplitExpense[]>("/api/expenses?limit=8", { token }),
          api<Person[]>("/api/people?limit=500", { token }),
          api<Group[]>("/api/groups", { token }),
        ]);
        if (!alive) return;
        setDash(d);
        setBalances(b);
        setRecent(r);
        setPeople(ppl);
        setGroups(grps);
      } catch (e: any) {
        if (alive) setErr(e.message);
      }
    }
    load();
    const t = setInterval(load, 15000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [token]);

  const personMap = useMemo(() => {
    const m = new Map<string, Person>();
    for (const p of people) m.set(p.person_id, p);
    return m;
  }, [people]);

  const groupMap = useMemo(() => {
    const m = new Map<string, Group>();
    for (const g of groups) m.set(g.group_id, g);
    return m;
  }, [groups]);

  const nameOf = (id: string) =>
    id === "self" ? "You" : personMap.get(id)?.name ?? "Someone";

  const topDebtors = (balances?.by_person ?? []).filter((b) => b.net > 0).slice(0, 5);
  const topCreditors = (balances?.by_person ?? []).filter((b) => b.net < 0).slice(0, 5);

  return (
    <div className="page">
      <header className="page-header">
        <h1>Dashboard</h1>
        <p className="muted">Where your money went, who owes who, what's next.</p>
      </header>

      {err && <div className="alert error">{err}</div>}

      <section className="stats">
        <StatCard
          label="Total paid by you"
          value={`$${(dash?.total_paid ?? 0).toFixed(2)}`}
          Icon={Wallet}
        />
        <StatCard
          label="Your share"
          value={`$${(dash?.total_my_share ?? 0).toFixed(2)}`}
          Icon={Receipt}
        />
        <StatCard
          label="Incoming"
          value={`+$${(balances?.total_owed_to_me ?? 0).toFixed(2)}`}
          Icon={ArrowDownRight}
          tone="success"
        />
        <StatCard
          label="Outgoing"
          value={`−$${(balances?.total_i_owe ?? 0).toFixed(2)}`}
          Icon={ArrowUpRight}
          tone="danger"
        />
      </section>

      <section className="stats">
        <StatCard
          label="Net position"
          value={`${(balances?.net ?? 0) >= 0 ? "+" : ""}$${(balances?.net ?? 0).toFixed(2)}`}
          Icon={TrendingUp}
          tone={(balances?.net ?? 0) >= 0 ? "success" : "danger"}
        />
        <StatCard
          label="Expenses logged"
          value={String(dash?.expense_count ?? 0)}
          Icon={Calendar}
        />
        <StatCard
          label="Settlements"
          value={String(dash?.settlement_count ?? 0)}
          Icon={Receipt}
        />
        <StatCard
          label="Friends tracked"
          value={String(people.length)}
          Icon={Users}
        />
      </section>

      <section className="grid-2">
        <div className="card">
          <h2>People who owe you</h2>
          {topDebtors.length === 0 ? (
            <div className="empty-state">
              <div>Everyone's settled up. Nice.</div>
            </div>
          ) : (
            <ul className="list">
              {topDebtors.map((b) => (
                <li key={b.person_id}>
                  <div className="row">
                    <div className="row" style={{ gap: 10, justifyContent: "flex-start" }}>
                      <div className="avatar sm">
                        {nameOf(b.person_id)
                          .split(" ")
                          .map((n) => n[0])
                          .slice(0, 2)
                          .join("")
                          .toUpperCase()}
                      </div>
                      <strong>{nameOf(b.person_id)}</strong>
                    </div>
                    <span className="mono" style={{ color: "var(--success)" }}>
                      +${b.net.toFixed(2)}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="card">
          <h2>People you owe</h2>
          {topCreditors.length === 0 ? (
            <div className="empty-state">
              <div>You don't owe anyone. Enjoy that feeling.</div>
            </div>
          ) : (
            <ul className="list">
              {topCreditors.map((b) => (
                <li key={b.person_id}>
                  <div className="row">
                    <div className="row" style={{ gap: 10, justifyContent: "flex-start" }}>
                      <div className="avatar sm">
                        {nameOf(b.person_id)
                          .split(" ")
                          .map((n) => n[0])
                          .slice(0, 2)
                          .join("")
                          .toUpperCase()}
                      </div>
                      <strong>{nameOf(b.person_id)}</strong>
                    </div>
                    <span className="mono" style={{ color: "var(--danger)" }}>
                      −${Math.abs(b.net).toFixed(2)}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <section className="grid-2">
        <div className="card">
          <h2>Spend by category</h2>
          {(dash?.top_categories ?? []).length === 0 ? (
            <div className="empty-state">
              <div>Add an expense to unlock breakdowns.</div>
            </div>
          ) : (
            <ul className="bar-list">
              {(dash?.top_categories ?? []).map((c) => {
                const max = dash?.top_categories[0]?.total || 1;
                const pct = Math.round((c.total / max) * 100);
                return (
                  <li key={c.category}>
                    <div className="row">
                      <span>{c.category}</span>
                      <span className="muted">${c.total.toFixed(2)}</span>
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
          <h2>Recent activity</h2>
          {recent.length === 0 ? (
            <div className="empty-state">
              <div>
                Nothing yet. <Link to="/expenses">Add an expense</Link> to get started.
              </div>
            </div>
          ) : (
            <ul className="list">
              {recent.map((e) => {
                const g = e.group_id ? groupMap.get(e.group_id) : null;
                return (
                  <li key={e.expense_id}>
                    <div className="row">
                      <div className="row" style={{ gap: 10, justifyContent: "flex-start" }}>
                        {g && (
                          <span className="group-list-icon sm">
                            <GroupIcon name={g.icon} size={14} />
                          </span>
                        )}
                        <div>
                          <strong>{e.merchant || "—"}</strong>
                          <div className="muted small">
                            {nameOf(e.paid_by)} paid · {e.splits.length} way split
                            {g && ` · ${g.name}`}
                          </div>
                        </div>
                      </div>
                      <div style={{ textAlign: "right" }}>
                        <div className="mono">${e.amount.toFixed(2)}</div>
                        <div className="muted small">{e.category ?? "categorizing…"}</div>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}

function StatCard({
  label,
  value,
  Icon,
  tone,
}: {
  label: string;
  value: string;
  Icon: typeof Wallet;
  tone?: "success" | "danger";
}) {
  const color =
    tone === "success" ? "var(--success)" : tone === "danger" ? "var(--danger)" : undefined;
  return (
    <div className="stat">
      <div className="row" style={{ marginBottom: 4 }}>
        <span className="label">{label}</span>
        <Icon size={16} className="stat-icon" />
      </div>
      <span className="value" style={{ color }}>
        {value}
      </span>
    </div>
  );
}
