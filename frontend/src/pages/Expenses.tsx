import { Camera, Plus, Receipt, Trash2, UsersRound } from "lucide-react";
import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  api,
  type Group,
  type ParsedReceipt,
  type Person,
  type SplitExpense,
} from "../api";
import { GroupIcon } from "../components/GroupIcon";
import { Modal } from "../components/Modal";
import { useAuth } from "../context/AuthContext";
import { useProfile } from "../context/ProfileContext";

type SplitType = "equal" | "exact" | "percentage" | "share";
type SplitRow = { person_id: string; share: string };

export function Expenses() {
  const { token } = useAuth();
  const { isPro } = useProfile();

  const [items, setItems] = useState<SplitExpense[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  // modal state
  const [open, setOpen] = useState(false);
  const [amount, setAmount] = useState("");
  const [merchant, setMerchant] = useState("");
  const [description, setDescription] = useState("");
  const [occurredAt, setOccurredAt] = useState<string>(
    () => new Date().toISOString().slice(0, 16),
  );
  const [paidBy, setPaidBy] = useState("self");
  const [groupId, setGroupId] = useState<string>("");
  const [splitType, setSplitType] = useState<SplitType>("equal");
  const [participants, setParticipants] = useState<string[]>(["self"]);
  const [rows, setRows] = useState<SplitRow[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [receiptBusy, setReceiptBusy] = useState(false);
  const [receiptInfo, setReceiptInfo] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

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

  const load = useCallback(async () => {
    try {
      const q = filter ? `?category=${encodeURIComponent(filter)}` : "";
      const [rs, ppl, grps] = await Promise.all([
        api<SplitExpense[]>(`/api/expenses${q}`, { token }),
        api<Person[]>("/api/people?limit=500", { token }),
        api<Group[]>("/api/groups", { token }),
      ]);
      setItems(rs);
      setPeople(ppl);
      setGroups(grps);
    } catch (e: any) {
      setErr(e.message);
    }
  }, [token, filter]);

  useEffect(() => {
    load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [load]);

  // When the group changes, auto-select members and reset paidBy.
  useEffect(() => {
    if (!groupId) {
      setParticipants(["self"]);
      setPaidBy("self");
      return;
    }
    const g = groupMap.get(groupId);
    if (!g) return;
    setParticipants(["self", ...g.member_ids]);
    setPaidBy("self");
  }, [groupId, groupMap]);

  // Keep `rows` in sync with `participants` for exact/percentage.
  useEffect(() => {
    if (splitType === "equal") return;
    setRows((prev) =>
      participants.map((pid) => ({
        person_id: pid,
        share: prev.find((r) => r.person_id === pid)?.share ?? "",
      })),
    );
  }, [participants, splitType]);

  function toggleParticipant(id: string) {
    setParticipants((ps) =>
      ps.includes(id) ? ps.filter((x) => x !== id) : [...ps, id],
    );
  }

  function resetForm() {
    setAmount("");
    setMerchant("");
    setDescription("");
    setPaidBy("self");
    setGroupId("");
    setSplitType("equal");
    setParticipants(["self"]);
    setRows([]);
    setReceiptInfo(null);
    setOccurredAt(new Date().toISOString().slice(0, 16));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    if (participants.length < 2) {
      setErr("Pick a group and keep at least one other participant.");
      return;
    }
    const amt = parseFloat(amount);
    if (!isFinite(amt) || amt <= 0) {
      setErr("Amount must be positive.");
      return;
    }
    setSubmitting(true);
    try {
      const body: any = {
        amount: amt,
        merchant: merchant || undefined,
        description: description || undefined,
        paid_by: paidBy,
        group_id: groupId || undefined,
        split_type: splitType,
        occurred_at: new Date(occurredAt).toISOString(),
      };
      if (splitType === "equal") {
        body.participants = participants;
      } else {
        body.splits = rows
          .filter((r) => r.share !== "")
          .map((r) => ({ person_id: r.person_id, share: parseFloat(r.share) }));
        if (splitType === "percentage") {
          const total = body.splits.reduce((a: number, r: any) => a + r.share, 0);
          if (Math.abs(total - 100) > 0.01) {
            setErr(`Percentages must sum to 100 (got ${total.toFixed(2)}).`);
            setSubmitting(false);
            return;
          }
        } else if (splitType === "exact") {
          const total = body.splits.reduce((a: number, r: any) => a + r.share, 0);
          if (Math.abs(total - amt) > 0.01) {
            setErr(`Exact amounts must sum to $${amt.toFixed(2)} (got $${total.toFixed(2)}).`);
            setSubmitting(false);
            return;
          }
        } else if (splitType === "share") {
          const totalShares = body.splits.reduce((a: number, r: any) => a + r.share, 0);
          if (totalShares <= 0) {
            setErr("Total shares must be positive.");
            setSubmitting(false);
            return;
          }
          if (body.splits.some((r: any) => r.share < 0 || !Number.isFinite(r.share))) {
            setErr("Shares must be non-negative numbers.");
            setSubmitting(false);
            return;
          }
        }
      }
      await api<SplitExpense>("/api/expenses", { method: "POST", token, json: body });
      setOpen(false);
      resetForm();
      await load();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function remove(id: string) {
    if (!confirm("Delete this expense?")) return;
    try {
      await api(`/api/expenses/${id}`, { method: "DELETE", token });
      setItems((xs) => xs.filter((x) => x.expense_id !== id));
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function onReceiptPick(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    if (!isPro) {
      setReceiptInfo("Receipt scanning is a Pro feature.");
      return;
    }
    setReceiptBusy(true);
    setReceiptInfo(null);
    setErr(null);
    try {
      const form = new FormData();
      form.append("file", f);
      const res = await fetch(
        `${import.meta.env.VITE_API_BASE || "http://localhost:8000"}/api/ai/parse-receipt`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body: form,
        },
      );
      if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
      const parsed: ParsedReceipt = await res.json();
      if (parsed.merchant) setMerchant(parsed.merchant);
      if (parsed.amount != null) setAmount(String(parsed.amount));
      if (parsed.date) setOccurredAt(parsed.date + "T12:00");
      if (parsed.items?.length)
        setDescription(
          parsed.items.slice(0, 4).map((i) => i.name).filter(Boolean).join(", "),
        );
      setReceiptInfo(
        `Parsed with ${Math.round(parsed.confidence * 100)}% confidence. Verify before saving.`,
      );
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setReceiptBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  const perEqual =
    amount && participants.length
      ? (parseFloat(amount) / participants.length).toFixed(2)
      : "0.00";

  const selectedGroup = groupId ? groupMap.get(groupId) : null;
  // Candidates for paid-by and participant toggling: self + active group's members.
  // No more "all people" dropdown.
  const candidateIds = selectedGroup ? ["self", ...selectedGroup.member_ids] : ["self"];

  return (
    <div className="page">
      <header className="page-header row between">
        <div>
          <h1>Expenses</h1>
          <p className="muted">Track, split, settle. Date-aware, AI-categorized.</p>
        </div>
        <button className="btn btn-primary" onClick={() => setOpen(true)}>
          <Plus size={16} strokeWidth={2.5} />
          Add expense
        </button>
      </header>

      {err && <div className="alert error">{err}</div>}

      <section className="card">
        <div className="row between">
          <h2>All expenses</h2>
          <input
            className="filter"
            placeholder="Filter by category (e.g. Groceries)"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </div>
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>When</th>
                <th>Merchant</th>
                <th>Paid by</th>
                <th>Group</th>
                <th>Category</th>
                <th className="right">Amount</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {items.length === 0 ? (
                <tr>
                  <td colSpan={7} className="muted center empty-row">
                    <div className="empty-state">
                      <Receipt size={32} />
                      <div>No expenses yet.</div>
                      <button className="btn btn-primary small" onClick={() => setOpen(true)}>
                        Add your first expense
                      </button>
                    </div>
                  </td>
                </tr>
              ) : (
                items.map((e) => {
                  const g = e.group_id ? groupMap.get(e.group_id) : null;
                  return (
                    <tr key={e.expense_id}>
                      <td data-label="When" className="muted small">
                        {new Date(e.occurred_at || e.created_at).toLocaleString(undefined, {
                          month: "short",
                          day: "numeric",
                          year: "numeric",
                          hour: "2-digit",
                          minute: "2-digit",
                        })}
                      </td>
                      <td data-label="Merchant">
                        <strong>{e.merchant || "—"}</strong>
                        {e.is_settlement && (
                          <span className="chip" style={{ marginLeft: 8 }}>
                            settlement
                          </span>
                        )}
                        {e.description && <div className="muted small">{e.description}</div>}
                      </td>
                      <td data-label="Paid by">{nameOf(e.paid_by)}</td>
                      <td data-label="Group" className="muted small">
                        {g ? (
                          <span className="row" style={{ gap: 6, justifyContent: "flex-start" }}>
                            <GroupIcon name={g.icon} size={14} />
                            {g.name}
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td data-label="Category">
                        <span className="chip">{e.category || "categorizing…"}</span>
                      </td>
                      <td data-label="Amount" className="right mono">
                        ${e.amount.toFixed(2)}
                      </td>
                      <td data-label="">
                        <button
                          className="icon-btn"
                          aria-label="Delete"
                          onClick={() => remove(e.expense_id)}
                        >
                          <Trash2 size={14} />
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      <Modal open={open} onClose={() => setOpen(false)} title="Add an expense" size="lg">
        <form onSubmit={submit} className="form">
          <div className="grid-2">
            <label>
              Amount (USD)
              <input
                type="number"
                min="0.01"
                step="0.01"
                required
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                placeholder="42.50"
              />
            </label>
            <label>
              When
              <input
                type="datetime-local"
                value={occurredAt}
                onChange={(e) => setOccurredAt(e.target.value)}
              />
            </label>
          </div>

          <div className="grid-2">
            <label>
              Merchant
              <input
                value={merchant}
                onChange={(e) => setMerchant(e.target.value)}
                placeholder="Starbucks"
              />
            </label>
            <label>
              Description
              <input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Latte and a muffin"
              />
            </label>
          </div>

          <div className="receipt-row">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!isPro || receiptBusy}
              onClick={() => fileRef.current?.click()}
              title={isPro ? "Upload a receipt image" : "Pro feature"}
            >
              <Camera size={16} />
              {receiptBusy ? "Scanning…" : "Scan receipt"}
            </button>
            <input
              type="file"
              accept="image/*"
              ref={fileRef}
              style={{ display: "none" }}
              onChange={onReceiptPick}
            />
            {!isPro && (
              <span className="muted small">
                <Link to="/pricing">Upgrade to Pro</Link> to auto-fill from a photo.
              </span>
            )}
            {receiptInfo && <span className="muted small">{receiptInfo}</span>}
          </div>

          <div>
            <div className="muted small" style={{ marginBottom: 8 }}>
              Group
            </div>
            {groups.length === 0 ? (
              <div className="empty-state small">
                <UsersRound size={20} />
                <div>No groups yet.</div>
                <Link to="/groups" className="btn btn-secondary small">
                  Create a group
                </Link>
              </div>
            ) : (
              <div className="group-grid">
                {groups.map((g) => (
                  <button
                    type="button"
                    key={g.group_id}
                    className={`group-tile ${groupId === g.group_id ? "active" : ""}`}
                    onClick={() => setGroupId(g.group_id)}
                  >
                    <span className="group-tile-icon">
                      <GroupIcon name={g.icon} size={22} />
                    </span>
                    <span className="group-tile-name">{g.name}</span>
                    <span className="muted small">
                      {g.member_ids.length} member{g.member_ids.length === 1 ? "" : "s"}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {selectedGroup && (
            <>
              <div className="grid-2">
                <label>
                  Paid by
                  <select value={paidBy} onChange={(e) => setPaidBy(e.target.value)}>
                    <option value="self">You</option>
                    {selectedGroup.member_ids.map((id) => (
                      <option key={id} value={id}>
                        {nameOf(id)}
                      </option>
                    ))}
                  </select>
                </label>
                <div>
                  <div className="muted small" style={{ marginBottom: 6 }}>
                    Split type
                  </div>
                  <div className="seg">
                    {(["equal", "exact", "percentage", "share"] as SplitType[]).map((t) => (
                      <button
                        key={t}
                        type="button"
                        className={`seg-btn ${splitType === t ? "active" : ""}`}
                        onClick={() => setSplitType(t)}
                      >
                        {t === "equal"
                          ? "Equal"
                          : t === "exact"
                            ? "By amount"
                            : t === "percentage"
                              ? "By %"
                              : "By shares"}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div>
                <div className="row between" style={{ marginBottom: 8 }}>
                  <div className="muted small">
                    Split with — {participants.length} selected
                  </div>
                  {splitType === "equal" && amount && (
                    <div className="muted small">Each pays ${perEqual}</div>
                  )}
                </div>
                <div className="participant-picker">
                  {candidateIds.map((id) => (
                    <button
                      type="button"
                      key={id}
                      className={`chip ${participants.includes(id) ? "active" : ""}`}
                      onClick={() => toggleParticipant(id)}
                    >
                      {id === "self" ? "You" : nameOf(id)}
                    </button>
                  ))}
                </div>
              </div>

              {splitType !== "equal" && (
                (() => {
                  const amtNum = parseFloat(amount) || 0;
                  const rowNums = rows.map((r) => parseFloat(r.share) || 0);
                  const totalShares = rowNums.reduce((a, b) => a + b, 0);

                  const previewFor = (idx: number): string => {
                    const v = rowNums[idx] || 0;
                    if (splitType === "exact") return `$${v.toFixed(2)}`;
                    if (splitType === "percentage")
                      return `$${((amtNum * v) / 100).toFixed(2)}`;
                    // shares
                    if (totalShares <= 0) return "$0.00";
                    return `$${((amtNum * v) / totalShares).toFixed(2)}`;
                  };

                  const headerLabel =
                    splitType === "exact"
                      ? "Amount ($)"
                      : splitType === "percentage"
                        ? "Percent (%)"
                        : "Shares";

                  const footNote =
                    splitType === "exact"
                      ? `Sum must equal $${amount || "0.00"} (current ${rowNums
                          .reduce((a, b) => a + b, 0)
                          .toFixed(2)})`
                      : splitType === "percentage"
                        ? `Sum must equal 100 (current ${rowNums
                            .reduce((a, b) => a + b, 0)
                            .toFixed(2)})`
                        : `Total shares: ${totalShares || 0} — each share is $${
                            totalShares > 0 ? (amtNum / totalShares).toFixed(2) : "0.00"
                          }`;

                  return (
                    <div className="share-table">
                      <div className="share-head">
                        <span>Person</span>
                        <span>{headerLabel}</span>
                        <span className="right">Pays</span>
                      </div>
                      {rows.map((r, idx) => (
                        <div className="share-row" key={r.person_id}>
                          <span>{nameOf(r.person_id)}</span>
                          <input
                            type="number"
                            step={splitType === "share" ? "1" : "0.01"}
                            min="0"
                            value={r.share}
                            onChange={(event) => {
                              const val = event.target.value;
                              setRows((prev) => {
                                const copy = [...prev];
                                copy[idx] = { ...copy[idx], share: val };
                                return copy;
                              });
                            }}
                            placeholder={
                              splitType === "exact"
                                ? "0.00"
                                : splitType === "share"
                                  ? "1"
                                  : "0.0"
                            }
                          />
                          <span className="mono muted right">{previewFor(idx)}</span>
                        </div>
                      ))}
                      <div className="share-foot muted small">{footNote}</div>
                    </div>
                  );
                })()
              )}
            </>
          )}

          <div className="row between" style={{ marginTop: 8 }}>
            <button type="button" className="btn btn-ghost" onClick={() => setOpen(false)}>
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={submitting || !selectedGroup}
            >
              {submitting ? "Saving…" : "Save expense"}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

