import { Pencil, Plus, Trash2, UserPlus, X } from "lucide-react";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { api, type Balances, type Group, type Person, type SplitExpense } from "../api";
import { GroupIcon, ICON_KEYS, ICON_REGISTRY } from "../components/GroupIcon";
import { Modal } from "../components/Modal";
import { useAuth } from "../context/AuthContext";

type GroupFormState = {
  name: string;
  description: string;
  icon: string;
  member_ids: string[];
};

const EMPTY_FORM: GroupFormState = {
  name: "",
  description: "",
  icon: "people",
  member_ids: [],
};

export function Groups() {
  const { token } = useAuth();
  const [groups, setGroups] = useState<Group[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [groupBalance, setGroupBalance] = useState<Balances | null>(null);
  const [groupExpenses, setGroupExpenses] = useState<SplitExpense[]>([]);
  const [err, setErr] = useState<string | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [form, setForm] = useState<GroupFormState>(EMPTY_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [memberFilter, setMemberFilter] = useState("");

  const load = useCallback(async () => {
    try {
      const [g, p] = await Promise.all([
        api<Group[]>("/api/groups", { token }),
        api<Person[]>("/api/people?limit=500", { token }),
      ]);
      setGroups(g);
      setPeople(p);
      if (!selected && g[0]) setSelected(g[0].group_id);
    } catch (e: any) {
      setErr(e.message);
    }
  }, [token, selected]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!selected) {
      setGroupBalance(null);
      setGroupExpenses([]);
      return;
    }
    (async () => {
      try {
        const [b, es] = await Promise.all([
          api<Balances>(`/api/balances?group_id=${selected}`, { token }),
          api<SplitExpense[]>(`/api/expenses?group_id=${selected}&limit=50`, { token }),
        ]);
        setGroupBalance(b);
        setGroupExpenses(es);
      } catch (e: any) {
        setErr(e.message);
      }
    })();
  }, [selected, token]);

  const personMap = useMemo(() => {
    const m = new Map<string, Person>();
    for (const p of people) m.set(p.person_id, p);
    return m;
  }, [people]);

  const nameOf = (id: string) =>
    id === "self" ? "You" : personMap.get(id)?.name ?? "Someone";

  const filteredPeople = useMemo(() => {
    const q = memberFilter.trim().toLowerCase();
    if (!q) return people;
    return people.filter((p) => p.name.toLowerCase().includes(q));
  }, [memberFilter, people]);

  function openCreate() {
    setForm(EMPTY_FORM);
    setMemberFilter("");
    setCreateOpen(true);
  }
  function openEdit(g: Group) {
    setForm({
      name: g.name,
      description: g.description ?? "",
      icon: g.icon ?? "people",
      member_ids: g.member_ids,
    });
    setMemberFilter("");
    setEditOpen(true);
  }

  function toggleMember(id: string) {
    setForm((f) => ({
      ...f,
      member_ids: f.member_ids.includes(id)
        ? f.member_ids.filter((x) => x !== id)
        : [...f.member_ids, id],
    }));
  }

  async function create(e: FormEvent) {
    e.preventDefault();
    if (!form.name.trim()) return;
    setSubmitting(true);
    setErr(null);
    try {
      const g = await api<Group>("/api/groups", {
        method: "POST",
        token,
        json: {
          name: form.name.trim(),
          description: form.description || undefined,
          icon: form.icon,
          member_ids: form.member_ids,
        },
      });
      setGroups((xs) => [...xs, g]);
      setSelected(g.group_id);
      setCreateOpen(false);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function update(e: FormEvent) {
    e.preventDefault();
    if (!selected) return;
    setSubmitting(true);
    setErr(null);
    try {
      const updated = await api<Group>(`/api/groups/${selected}`, {
        method: "PATCH",
        token,
        json: {
          name: form.name.trim(),
          description: form.description,
          icon: form.icon,
          member_ids: form.member_ids,
        },
      });
      setGroups((xs) => xs.map((g) => (g.group_id === updated.group_id ? updated : g)));
      setEditOpen(false);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function remove(id: string) {
    if (!confirm("Delete this group? Expenses linked to it remain.")) return;
    try {
      await api(`/api/groups/${id}`, { method: "DELETE", token });
      setGroups((xs) => xs.filter((g) => g.group_id !== id));
      if (selected === id) setSelected(null);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  const active = groups.find((g) => g.group_id === selected);

  return (
    <div className="page">
      <header className="page-header row between">
        <div>
          <h1>Groups</h1>
          <p className="muted">Shared expenses with a fixed circle — roommates, trips, office.</p>
        </div>
        <button className="btn btn-primary" onClick={openCreate}>
          <Plus size={16} strokeWidth={2.5} />
          New group
        </button>
      </header>

      {err && <div className="alert error">{err}</div>}

      <div className="groups-layout">
        <aside className="card groups-list-card">
          <h3>Your groups ({groups.length})</h3>
          {groups.length === 0 ? (
            <div className="empty-state">
              <GroupIcon name="people" size={32} />
              <div>No groups yet.</div>
              <button className="btn btn-primary small" onClick={openCreate}>
                Create your first group
              </button>
            </div>
          ) : (
            <ul className="group-list">
              {groups.map((g) => (
                <li
                  key={g.group_id}
                  className={`group-list-item ${selected === g.group_id ? "active" : ""}`}
                  onClick={() => setSelected(g.group_id)}
                >
                  <span className="group-list-icon">
                    <GroupIcon name={g.icon} size={20} />
                  </span>
                  <div className="group-list-meta">
                    <div className="group-list-name">{g.name}</div>
                    <div className="muted small">
                      {g.member_ids.length} member{g.member_ids.length === 1 ? "" : "s"}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <section className="card groups-detail-card">
          {!active ? (
            <div className="empty-state large">
              <GroupIcon name="people" size={48} />
              <div className="lead">Select a group to view activity.</div>
            </div>
          ) : (
            <>
              <div className="row between">
                <div className="row" style={{ gap: 12, justifyContent: "flex-start" }}>
                  <span className="group-detail-icon">
                    <GroupIcon name={active.icon} size={24} />
                  </span>
                  <div>
                    <h2 style={{ margin: 0 }}>{active.name}</h2>
                    {active.description && (
                      <div className="muted small">{active.description}</div>
                    )}
                  </div>
                </div>
                <div className="row" style={{ gap: 6 }}>
                  <button className="btn btn-ghost small" onClick={() => openEdit(active)}>
                    <Pencil size={14} />
                    Edit
                  </button>
                  <button
                    className="btn btn-ghost small"
                    onClick={() => remove(active.group_id)}
                    style={{ color: "var(--danger)", borderColor: "rgba(255,107,107,0.3)" }}
                  >
                    <Trash2 size={14} />
                    Delete
                  </button>
                </div>
              </div>

              <div className="stats" style={{ marginTop: 18 }}>
                <div className="stat">
                  <span className="label">Owed to you</span>
                  <span className="value" style={{ color: "var(--success)" }}>
                    +${(groupBalance?.total_owed_to_me ?? 0).toFixed(2)}
                  </span>
                </div>
                <div className="stat">
                  <span className="label">You owe</span>
                  <span className="value" style={{ color: "var(--danger)" }}>
                    −${(groupBalance?.total_i_owe ?? 0).toFixed(2)}
                  </span>
                </div>
                <div className="stat">
                  <span className="label">Net</span>
                  <span
                    className="value"
                    style={{
                      color: (groupBalance?.net ?? 0) >= 0 ? "var(--success)" : "var(--danger)",
                    }}
                  >
                    {(groupBalance?.net ?? 0) >= 0 ? "+" : ""}$
                    {(groupBalance?.net ?? 0).toFixed(2)}
                  </span>
                </div>
                <div className="stat">
                  <span className="label">Expenses</span>
                  <span className="value">{groupExpenses.length}</span>
                </div>
              </div>

              <h3 style={{ marginTop: 24 }}>Members</h3>
              <div className="member-chips">
                {active.member_ids.map((id) => (
                  <span key={id} className="chip">
                    {nameOf(id)}
                  </span>
                ))}
              </div>

              <h3 style={{ marginTop: 24 }}>Activity</h3>
              {groupExpenses.length === 0 ? (
                <div className="empty-state">
                  <div>No expenses in this group yet.</div>
                </div>
              ) : (
                <div className="table-scroll">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>When</th>
                        <th>Merchant</th>
                        <th>Paid by</th>
                        <th>Split with</th>
                        <th className="right">Amount</th>
                      </tr>
                    </thead>
                    <tbody>
                      {groupExpenses.map((e) => (
                        <tr key={e.expense_id}>
                          <td data-label="When" className="muted small">
                            {new Date(e.occurred_at || e.created_at).toLocaleDateString()}
                          </td>
                          <td data-label="Merchant">{e.merchant || "—"}</td>
                          <td data-label="Paid by">{nameOf(e.paid_by)}</td>
                          <td data-label="Split with" className="muted small">
                            {e.splits
                              .slice(0, 3)
                              .map((s) => nameOf(s.person_id))
                              .join(", ")}
                            {e.splits.length > 3 && ` +${e.splits.length - 3}`}
                          </td>
                          <td data-label="Amount" className="right mono">${e.amount.toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {/* Create modal */}
      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Create a group"
        size="lg"
      >
        <GroupForm
          form={form}
          setForm={setForm}
          people={people}
          filteredPeople={filteredPeople}
          memberFilter={memberFilter}
          setMemberFilter={setMemberFilter}
          toggleMember={toggleMember}
          onCancel={() => setCreateOpen(false)}
          onSubmit={create}
          submitting={submitting}
          submitLabel="Create group"
        />
      </Modal>

      {/* Edit modal */}
      <Modal open={editOpen} onClose={() => setEditOpen(false)} title="Edit group" size="lg">
        <GroupForm
          form={form}
          setForm={setForm}
          people={people}
          filteredPeople={filteredPeople}
          memberFilter={memberFilter}
          setMemberFilter={setMemberFilter}
          toggleMember={toggleMember}
          onCancel={() => setEditOpen(false)}
          onSubmit={update}
          submitting={submitting}
          submitLabel="Save changes"
        />
      </Modal>
    </div>
  );
}

function GroupForm({
  form,
  setForm,
  people,
  filteredPeople,
  memberFilter,
  setMemberFilter,
  toggleMember,
  onCancel,
  onSubmit,
  submitting,
  submitLabel,
}: {
  form: GroupFormState;
  setForm: (u: (f: GroupFormState) => GroupFormState) => void;
  people: Person[];
  filteredPeople: Person[];
  memberFilter: string;
  setMemberFilter: (s: string) => void;
  toggleMember: (id: string) => void;
  onCancel: () => void;
  onSubmit: (e: FormEvent) => void;
  submitting: boolean;
  submitLabel: string;
}) {
  return (
    <form onSubmit={onSubmit} className="form">
      <div className="grid-2">
        <label>
          Name
          <input
            value={form.name}
            onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
            placeholder="Weekend trip"
            required
          />
        </label>
        <label>
          Description (optional)
          <input
            value={form.description}
            onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))}
            placeholder="Gas, AirBnB, and food"
          />
        </label>
      </div>

      <div>
        <div className="muted small" style={{ marginBottom: 8 }}>
          Icon
        </div>
        <div className="icon-picker">
          {ICON_KEYS.map((k) => {
            const Cmp = ICON_REGISTRY[k];
            return (
              <button
                key={k}
                type="button"
                className={`icon-swatch ${form.icon === k ? "active" : ""}`}
                onClick={() => setForm((f) => ({ ...f, icon: k }))}
                title={k}
              >
                <Cmp size={18} strokeWidth={2} />
              </button>
            );
          })}
        </div>
      </div>

      <div>
        <div className="row between" style={{ marginBottom: 8 }}>
          <div className="muted small">
            Members — {form.member_ids.length} selected
          </div>
          <input
            className="filter small"
            placeholder="Search..."
            value={memberFilter}
            onChange={(e) => setMemberFilter(e.target.value)}
            style={{ maxWidth: 200 }}
          />
        </div>
        <div className="member-picker">
          {filteredPeople.slice(0, 80).map((p) => {
            const checked = form.member_ids.includes(p.person_id);
            return (
              <button
                key={p.person_id}
                type="button"
                className={`member-chip ${checked ? "active" : ""}`}
                onClick={() => toggleMember(p.person_id)}
              >
                <span className="member-chip-avatar">
                  {p.name.split(" ").map((n) => n[0]).slice(0, 2).join("")}
                </span>
                <span className="member-chip-name">{p.name}</span>
                {checked ? <X size={14} /> : <UserPlus size={14} />}
              </button>
            );
          })}
          {filteredPeople.length > 80 && (
            <span className="muted small">
              +{filteredPeople.length - 80} more — refine your search
            </span>
          )}
          {people.length === 0 && (
            <span className="muted small">No people yet — add some on /people.</span>
          )}
        </div>
      </div>

      <div className="row between" style={{ marginTop: 8 }}>
        <button type="button" className="btn btn-ghost" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="btn btn-primary" disabled={submitting}>
          {submitting ? "Saving…" : submitLabel}
        </button>
      </div>
    </form>
  );
}
