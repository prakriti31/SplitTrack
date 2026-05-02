import { HandCoins, Plus, Trash2, UserPlus } from "lucide-react";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { api, type Balances, type Person } from "../api";
import { Modal } from "../components/Modal";
import { useAuth } from "../context/AuthContext";

export function People() {
  const { token } = useAuth();
  const [people, setPeople] = useState<Person[]>([]);
  const [balances, setBalances] = useState<Balances | null>(null);
  const [q, setQ] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    try {
      const [p, b] = await Promise.all([
        api<Person[]>("/api/people?limit=500", { token }),
        api<Balances>("/api/balances", { token }),
      ]);
      setPeople(p);
      setBalances(b);
    } catch (e: any) {
      setErr(e.message);
    }
  }, [token]);

  useEffect(() => {
    load();
  }, [load]);

  const netByPerson = useMemo(() => {
    const m = new Map<string, number>();
    for (const b of balances?.by_person ?? []) m.set(b.person_id, b.net);
    return m;
  }, [balances]);

  const filtered = useMemo(() => {
    const qq = q.trim().toLowerCase();
    if (!qq) return people;
    return people.filter(
      (p) =>
        p.name.toLowerCase().includes(qq) ||
        (p.email && p.email.toLowerCase().includes(qq)),
    );
  }, [q, people]);

  async function add(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setSubmitting(true);
    setErr(null);
    try {
      await api<Person>("/api/people", {
        method: "POST",
        token,
        json: { name: name.trim(), email: email.trim() || undefined },
      });
      setName("");
      setEmail("");
      setOpen(false);
      await load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function remove(id: string) {
    if (!confirm("Remove this person?")) return;
    try {
      await api(`/api/people/${id}`, { method: "DELETE", token });
      setPeople((xs) => xs.filter((x) => x.person_id !== id));
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function settle(personId: string, amount: number) {
    const direction = amount > 0 ? "they_paid_me" : "i_paid_them";
    const verb = direction === "they_paid_me" ? "incoming" : "outgoing";
    if (!confirm(`Mark ${verb} $${Math.abs(amount).toFixed(2)} as settled?`)) return;
    try {
      await api("/api/expenses/settle", {
        method: "POST",
        token,
        json: { person_id: personId, amount: Math.abs(amount), direction },
      });
      await load();
    } catch (e: any) {
      setErr(e.message);
    }
  }

  const owedTotal = balances?.total_owed_to_me ?? 0;
  const oweTotal = balances?.total_i_owe ?? 0;

  return (
    <div className="page">
      <header className="page-header row between">
        <div>
          <h1>People</h1>
          <p className="muted">
            {people.length} contacts · balances recomputed live.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setOpen(true)}>
          <Plus size={16} strokeWidth={2.5} />
          Add person
        </button>
      </header>

      {err && <div className="alert error">{err}</div>}

      <section className="stats">
        <div className="stat">
          <span className="label">Total owed to you</span>
          <span className="value" style={{ color: "var(--success)" }}>
            +${owedTotal.toFixed(2)}
          </span>
        </div>
        <div className="stat">
          <span className="label">Total you owe</span>
          <span className="value" style={{ color: "var(--danger)" }}>
            −${oweTotal.toFixed(2)}
          </span>
        </div>
        <div className="stat">
          <span className="label">Net</span>
          <span
            className="value"
            style={{ color: (owedTotal - oweTotal) >= 0 ? "var(--success)" : "var(--danger)" }}
          >
            {(owedTotal - oweTotal) >= 0 ? "+" : ""}${(owedTotal - oweTotal).toFixed(2)}
          </span>
        </div>
        <div className="stat">
          <span className="label">Active balances</span>
          <span className="value">{(balances?.by_person ?? []).length}</span>
        </div>
      </section>

      <section className="card">
        <div className="row between">
          <h2>All people</h2>
          <input
            className="filter"
            placeholder="Search name or email"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Email</th>
                <th className="right">Balance</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={4} className="muted center empty-row">
                    <div className="empty-state">
                      <UserPlus size={28} />
                      <div>{people.length === 0 ? "No people yet." : "No matches."}</div>
                      {people.length === 0 && (
                        <button className="btn btn-primary small" onClick={() => setOpen(true)}>
                          Add your first person
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ) : (
                filtered.map((p) => {
                  const net = netByPerson.get(p.person_id) ?? 0;
                  return (
                    <tr key={p.person_id}>
                      <td data-label="Name">
                        <div className="row" style={{ gap: 12, justifyContent: "flex-start" }}>
                          <div className="avatar">
                            {p.name
                              .split(" ")
                              .map((n) => n[0])
                              .slice(0, 2)
                              .join("")
                              .toUpperCase()}
                          </div>
                          <strong>{p.name}</strong>
                        </div>
                      </td>
                      <td data-label="Email" className="muted">{p.email || "—"}</td>
                      <td data-label="Balance" className="right mono">
                        {net === 0 ? (
                          <span className="muted">settled</span>
                        ) : net > 0 ? (
                          <span style={{ color: "var(--success)" }}>+${net.toFixed(2)}</span>
                        ) : (
                          <span style={{ color: "var(--danger)" }}>
                            −${Math.abs(net).toFixed(2)}
                          </span>
                        )}
                      </td>
                      <td data-label="">
                        <div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                          {net !== 0 && (
                            <button
                              className="btn btn-secondary small"
                              onClick={() => settle(p.person_id, net)}
                            >
                              <HandCoins size={14} />
                              Settle
                            </button>
                          )}
                          <button
                            className="icon-btn"
                            onClick={() => remove(p.person_id)}
                            aria-label="Remove"
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      <Modal open={open} onClose={() => setOpen(false)} title="Add a person">
        <form onSubmit={add} className="form">
          <label>
            Name
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Aarav Patel"
              required
              autoFocus
            />
          </label>
          <label>
            Email (optional)
            <input
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="aarav@example.com"
              type="email"
            />
          </label>
          <div className="row between" style={{ marginTop: 8 }}>
            <button type="button" className="btn btn-ghost" onClick={() => setOpen(false)}>
              Cancel
            </button>
            <button className="btn btn-primary" disabled={submitting}>
              {submitting ? "Adding…" : "Add person"}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
