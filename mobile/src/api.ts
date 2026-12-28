import { Platform } from 'react-native';

export type Role = 'operator' | 'approver' | 'admin';
export type Credentials = { role: Role; email: string; password: string };
export type Presets = Record<Role, { email: string; password: string }>;
export type User = { user_id: string; email: string; role: Role; company_name: string };
export type Session =
  | { csrf_token: string; user: null; presets: Presets }
  | { csrf_token: string; user: User };
export type Dashboard = {
  account: {
    posted_balance_centavos: string;
    available_balance_centavos: string;
    active_holds_centavos: string;
  };
  payments: {
    counts: { overview: number; pending: number; drafts: number };
    sent_centavos: string;
    pending_centavos: string;
    payments: Array<{
      payment_id: string;
      payee_name: string | null;
      status: string;
      schedule_paused?: boolean;
      amount_centavos: string;
      due_date: string;
    }>;
  };
};

const origin = Platform.OS === 'web' ? '' :
  Platform.OS === 'android' ? 'http://10.0.2.2:8003' : 'http://127.0.0.1:8003';

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`Demo request failed (${status}).`);
  }
}

function valid(condition: unknown): asserts condition {
  if (!condition) throw new TypeError('Invalid demo response.');
}

function object(value: unknown): Record<string, unknown> {
  valid(typeof value === 'object' && value !== null && !Array.isArray(value));
  return value as Record<string, unknown>;
}

function text(value: unknown): string {
  valid(typeof value === 'string' && value.trim() !== '');
  return value;
}

async function request(path: string, signal?: AbortSignal, token?: string, body?: Credentials) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  signal?.addEventListener('abort', abort);
  const timeout = setTimeout(abort, 15000);
  try {
    const response = await fetch(`${origin}/api/demo/v1${path}`, {
      credentials: 'include',
      signal: controller.signal,
      ...(token === undefined ? { method: 'GET' } : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': token },
        body: JSON.stringify(body ?? {}),
      }),
    });
    if (!response.ok) throw new ApiError(response.status);
    valid(/^application\/json(?:;|$)/i.test(response.headers.get('content-type') ?? ''));
    return object(await response.json());
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener('abort', abort);
  }
}

function preset(value: unknown) {
  const { email, password } = object(value);
  return { email: text(email), password: text(password) };
}

function user(value: unknown): User {
  const { user_id, email, role, company_name } = object(value);
  valid(role === 'operator' || role === 'approver' || role === 'admin');
  return { user_id: text(user_id), email: text(email), role, company_name: text(company_name) };
}

export async function getSession(signal: AbortSignal): Promise<Session> {
  const data = await request('/session', signal);
  const csrf_token = text(data.csrf_token);
  if (data.user !== null) return { csrf_token, user: user(data.user) };
  const presets = object(data.presets);
  return {
    csrf_token,
    user: null,
    presets: {
      operator: preset(presets.operator),
      approver: preset(presets.approver),
      admin: preset(presets.admin),
    },
  };
}

export async function signIn(token: string, credentials: Credentials): Promise<Session> {
  const { role, email, password } = credentials;
  const data = await request('/login', undefined, token, { role, email, password });
  const actor = user(data.user);
  valid(actor.role === role && actor.email === email.trim());
  return { csrf_token: text(data.csrf_token), user: actor };
}

export async function signOut(token: string): Promise<void> {
  const data = await request('/logout', undefined, token);
  valid(data.user === null);
}

function cents(value: unknown): string {
  valid(typeof value === 'string' && /^(0|[1-9]\d*)$/.test(value));
  return value;
}

function count(value: unknown): number {
  valid(typeof value === 'number' && Number.isSafeInteger(value) && value >= 0);
  return value;
}

function payment(value: unknown) {
  const row = object(value);
  const due_date = text(row.due_date);
  valid(typeof row.schedule_paused === 'boolean');
  const date = new Date(due_date);
  valid(/^\d{4}-\d{2}-\d{2}$/.test(due_date) && Number.isFinite(date.getTime()) &&
    date.toISOString().slice(0, 10) === due_date);
  return {
    payment_id: text(row.payment_id),
    payee_name: row.payee_name === null ? null : text(row.payee_name),
    status: text(row.status),
    schedule_paused: row.schedule_paused,
    amount_centavos: cents(row.amount_centavos),
    due_date,
  };
}

export async function getDashboard(token: string, signal: AbortSignal): Promise<Dashboard> {
  const data = await request('/dashboard', signal, token);
  const funds = object(data.account);
  const posted = cents(funds.posted_balance_centavos);
  const available = cents(funds.available_balance_centavos);
  const holds = cents(funds.active_holds_centavos);
  valid(BigInt(posted) === BigInt(available) + BigInt(holds));

  const result = object(data.payments);
  const counts = object(result.counts);
  valid(Array.isArray(result.payments) && result.payments.length <= 3);
  return {
    account: {
      posted_balance_centavos: posted,
      available_balance_centavos: available,
      active_holds_centavos: holds,
    },
    payments: {
      counts: {
        overview: count(counts.overview),
        pending: count(counts.pending),
        drafts: count(counts.drafts),
      },
      sent_centavos: cents(result.sent_centavos),
      pending_centavos: cents(result.pending_centavos),
      payments: result.payments.map(payment),
    },
  };
}
