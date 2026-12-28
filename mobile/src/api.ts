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

export type LedgerEntry = {
  entry_id: string;
  payment_id: string | null;
  entry_type: 'FUNDING' | 'HOLD' | 'DEBIT' | 'RELEASE' | 'REVERSAL';
  amount_centavos: string;
  created_at_sp: string;
};
export type AccountData = Dashboard['account'] & { workspace_id: string; entries: LedgerEntry[] };

export const paymentStatuses = [
  'DRAFT', 'PENDING_APPROVAL', 'AUTHORIZED', 'SCHEDULED', 'PROCESSING', 'CANCELED',
  'REJECTED', 'RETRY_SCHEDULED', 'PAID', 'FAILED', 'REVERSED',
] as const;
export type PaymentFilters = {
  tab: 'overview' | 'pending' | 'drafts';
  q?: string;
  status?: string;
  due_from?: string;
  due_to?: string;
};
export type PaymentRow = Dashboard['payments']['payments'][number] & {
  payee_document: string;
  source: string;
  entry_channel: 'web' | 'mobile';
  batch_id: string | null;
  effective_settlement_date: string | null;
  is_scheduled: boolean;
  rejection_code: string | null;
};
export type PaymentResults = { payments: PaymentRow[]; counts: Dashboard['payments']['counts'] };

export const origin = Platform.OS === 'web' ? '' :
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

async function request(path: string, signal?: AbortSignal, token?: string, body?: Record<string, string | undefined>) {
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

function isoDate(value: unknown): string {
  const day = text(value);
  valid(/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(day));
  const date = new Date(day);
  valid(Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === day);
  return day;
}

function nullableText(value: unknown): string | null {
  return value === null ? null : text(value);
}

function payment(value: unknown) {
  const row = object(value);
  const status = text(row.status);
  valid(paymentStatuses.some(known => known === status));
  valid(typeof row.schedule_paused === 'boolean');
  return {
    payment_id: text(row.payment_id),
    payee_name: nullableText(row.payee_name),
    status,
    schedule_paused: row.schedule_paused,
    amount_centavos: cents(row.amount_centavos),
    due_date: isoDate(row.due_date),
  };
}

function balances(funds: Record<string, unknown>): Dashboard['account'] {
  const posted = cents(funds.posted_balance_centavos);
  const available = cents(funds.available_balance_centavos);
  const holds = cents(funds.active_holds_centavos);
  valid(BigInt(posted) === BigInt(available) + BigInt(holds));
  return {
    posted_balance_centavos: posted,
    available_balance_centavos: available,
    active_holds_centavos: holds,
  };
}

function tabCounts(value: unknown) {
  const counts = object(value);
  return {
    overview: count(counts.overview),
    pending: count(counts.pending),
    drafts: count(counts.drafts),
  };
}

export async function getDashboard(token: string, signal: AbortSignal): Promise<Dashboard> {
  const data = await request('/dashboard', signal, token);
  const result = object(data.payments);
  valid(Array.isArray(result.payments) && result.payments.length <= 3);
  return {
    account: balances(object(data.account)),
    payments: {
      counts: tabCounts(result.counts),
      sent_centavos: cents(result.sent_centavos),
      pending_centavos: cents(result.pending_centavos),
      payments: result.payments.map(payment),
    },
  };
}

function ledgerEntry(value: unknown): LedgerEntry {
  const row = object(value);
  const { entry_type } = row;
  valid(entry_type === 'FUNDING' || entry_type === 'HOLD' || entry_type === 'DEBIT' ||
    entry_type === 'RELEASE' || entry_type === 'REVERSAL');
  const payment_id = nullableText(row.payment_id);
  valid((entry_type === 'FUNDING') === (payment_id === null));
  const amount_centavos = cents(row.amount_centavos);
  valid(amount_centavos !== '0');
  const created_at_sp = text(row.created_at_sp);
  isoDate(created_at_sp.slice(0, 10));
  valid(/^T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?[+-](?:[01]\d|2[0-3]):[0-5]\d$/
    .test(created_at_sp.slice(10)));
  return { entry_id: text(row.entry_id), payment_id, entry_type, amount_centavos, created_at_sp };
}

export async function getAccount(signal: AbortSignal): Promise<AccountData> {
  const data = await request('/account', signal);
  const workspace_id = text(data.workspace_id);
  valid(/^[0-9a-f]{32}$/.test(workspace_id) && Array.isArray(data.entries));
  return { ...balances(data), workspace_id, entries: data.entries.map(ledgerEntry) };
}

function searchRow(value: unknown): PaymentRow {
  const row = object(value);
  valid(row.rail === 'boleto' && (row.entry_channel === 'web' || row.entry_channel === 'mobile'));
  valid(typeof row.is_scheduled === 'boolean');
  return {
    ...payment(row),
    payee_document: text(row.payee_document),
    source: text(row.source),
    entry_channel: row.entry_channel,
    batch_id: nullableText(row.batch_id),
    effective_settlement_date: row.effective_settlement_date === null ? null : isoDate(row.effective_settlement_date),
    is_scheduled: row.is_scheduled,
    rejection_code: nullableText(row.rejection_code),
  };
}

export async function searchPayments(
  token: string, filters: PaymentFilters, signal: AbortSignal,
): Promise<PaymentResults> {
  const { tab, q, status, due_from, due_to } = filters;
  const data = await request('/payments/search', signal, token, { tab, q, status, due_from, due_to });
  valid(Array.isArray(data.payments));
  return { counts: tabCounts(data.counts), payments: data.payments.map(searchRow) };
}

export function isRequestId(value: string): boolean {
  return typeof value === 'string' &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
}

function verifyFunding(data: Record<string, unknown>, requestId: string, method: 'POST' | 'GET') {
  valid(data.request_id === requestId && data.action === 'fund' && data.applied === true);
  // Only POST carries a result (either a credit or a replay acknowledgement).
  valid(Object.keys(data).length === (method === 'POST' ? 4 : 3));
}

export async function fundAccount(token: string, requestId: string): Promise<void> {
  valid(isRequestId(requestId));
  const data = await request('/demo/fund', undefined, token, { request_id: requestId });
  verifyFunding(data, requestId, 'POST');
  if (data.already_applied === true) return;
  const credit = BigInt(cents(data.amount_centavos));
  valid(credit >= BigInt(20000) && credit <= BigInt(50000));
}

export async function getFundingReceipt(requestId: string): Promise<void> {
  valid(isRequestId(requestId));
  const data = await request(`/requests/${requestId}`);
  verifyFunding(data, requestId, 'GET');
}
