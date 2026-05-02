const BASE = import.meta.env.VITE_API_BASE || "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string, friendly: string) {
    super(friendly);
    this.status = status;
    this.detail = detail;
  }
}

function friendlyMessage(status: number, detail: string): string {
  if (status === 401) return "Your session expired — please sign in again.";
  if (status === 402) return "This feature requires a Pro subscription.";
  if (status === 403) return "You don't have permission to do that.";
  if (status === 404) return "We couldn't find what you were looking for.";
  if (status === 409) return "That conflicts with existing data.";
  if (status === 413) return "That file is too large.";
  if (status === 429) return "Too many requests — please slow down a bit.";
  if (status >= 500) return "Something went wrong on our side. Please try again.";
  // Surface validation errors verbatim — they are user-actionable.
  return detail || "Request failed.";
}

const RETRY_METHODS = new Set(["GET", "HEAD"]);

export async function api<T = unknown>(
  path: string,
  init: RequestInit & { token?: string | null; json?: unknown; retries?: number } = {},
): Promise<T> {
  const { token, json, headers, retries = 2, ...rest } = init;
  const method = (rest.method || "GET").toUpperCase();
  const h: Record<string, string> = { "Content-Type": "application/json", ...(headers as any) };
  if (token) h.Authorization = `Bearer ${token}`;

  let lastErr: unknown;
  const attempts = RETRY_METHODS.has(method) ? retries + 1 : 1;
  for (let i = 0; i < attempts; i++) {
    try {
      const res = await fetch(`${BASE}${path}`, {
        ...rest,
        headers: h,
        body: json !== undefined ? JSON.stringify(json) : (rest as any).body,
      });
      if (!res.ok) {
        const txt = await res.text().catch(() => "");
        // Retry on transient 5xx (idempotent methods only).
        if (res.status >= 500 && i + 1 < attempts) {
          await new Promise((r) => setTimeout(r, 200 * Math.pow(2, i)));
          continue;
        }
        throw new ApiError(res.status, txt, friendlyMessage(res.status, txt));
      }
      if (res.status === 204) return undefined as T;
      return (await res.json()) as T;
    } catch (e) {
      lastErr = e;
      if (e instanceof ApiError) throw e;
      // Network error — retry idempotent methods.
      if (i + 1 < attempts) {
        await new Promise((r) => setTimeout(r, 200 * Math.pow(2, i)));
        continue;
      }
      throw new ApiError(0, String(e), "Network error — please check your connection.");
    }
  }
  throw lastErr;
}

export type TokenPair = { access_token: string; refresh_token: string; token_type: string };

export type Expense = {
  expense_id: string;
  user_id: string;
  amount: number;
  currency: string;
  merchant?: string | null;
  description?: string | null;
  category?: string | null;
  ai_confidence?: number | null;
  occurred_at?: string | null;
  created_at: string;
};

export type Summary = { user_id: string; total: number; by_category: Record<string, number> };

export type Insights = {
  user_id: string;
  top_categories: { category: string; total: number; count: number }[];
  total_spend: number;
  recommendation: string;
};

export type Profile = {
  user_id: string;
  email: string;
  full_name?: string | null;
  role: string;
  settings: Record<string, unknown>;
  is_pro?: boolean;
  pro_since?: string | null;
  last_payment_failure?: string | null;
  email_verified?: boolean;
};

export type ParsedReceipt = {
  merchant: string | null;
  amount: number | null;
  currency: string;
  date: string | null;
  category: string | null;
  items: { name?: string; qty?: number; price?: number }[];
  confidence: number;
  raw_text: string | null;
};

export type ChatResponse = {
  answer: string;
  facts: {
    window_start: string;
    window_end: string;
    expense_count: number;
    total_amount: number;
    your_share: number;
    top_categories: { category: string; total: number }[];
    top_merchants: { merchant: string; total: number }[];
  };
};

export type Person = {
  person_id: string;
  user_id: string;
  name: string;
  email?: string | null;
  phone?: string | null;
  avatar_url?: string | null;
  created_at: string;
};

export type Group = {
  group_id: string;
  user_id: string;
  name: string;
  description?: string | null;
  icon?: string | null;
  emoji?: string | null;
  member_ids: string[];
  created_at: string;
};

export type Split = { person_id: string; share: number };

export type SplitExpense = Expense & {
  paid_by: string;
  group_id?: string | null;
  split_type: "equal" | "exact" | "percentage";
  splits: Split[];
  is_settlement: boolean;
};

export type PersonBalance = { person_id: string; net: number };
export type Balances = {
  user_id: string;
  by_person: PersonBalance[];
  total_owed_to_me: number;
  total_i_owe: number;
  net: number;
};

export type DashboardData = {
  user_id: string;
  total_paid: number;
  total_my_share: number;
  total_owed_to_me: number;
  total_i_owe: number;
  net: number;
  expense_count: number;
  settlement_count: number;
  top_categories: { category: string; total: number }[];
  recent_expense_ids: string[];
};
