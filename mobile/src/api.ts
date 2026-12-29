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
  draft_id: string | null;
  requester_user_id: string;
  designated_approver_id: string | null;
  has_quote: boolean;
  effective_settlement_date: string | null;
  is_scheduled: boolean;
  rejection_code: string | null;
};
export type PaymentResults = {
  workspace_id: string;
  schedule_enabled: boolean;
  payments: PaymentRow[];
  counts: Dashboard['payments']['counts'];
};

export type Timing = { timing: 'now' } | { timing: 'schedule'; settlement_date: string };
export type Bill = { payee_name: string; payee_document: string; due_date: string; amount_centavos: string };
export type Fields = Bill & { payment_code: string; expense_details: string };
export type Lookup = {
  payment_code: string;
  source: 'typed' | 'upload';
  bill: Bill | null;
  encoded_amount_centavos?: string | null;
  demo?: Bill & { expense_details: string; settlement_date: string };
};
export type SavedDraft = {
  draft_id: string;
  payment_id: string;
  payment_code: string;
  expense_details: string;
  bill: Bill;
};
type Terms = Omit<Bill, 'amount_centavos'> & {
  payment_id: string;
  quote_id: string;
  settlement_date: string;
  is_scheduled: boolean;
  principal_centavos: string;
  fine_centavos: string;
  interest_centavos: string;
};
export type Quote = Terms & {
  effective_due_date: string;
  requested_date: string;
  cutoff_rolled: boolean;
  quote_centavos: string;
  interest_days: number;
  days_late: number;
};
export type Challenge = Terms & {
  challenge_id: string;
  mock_code: string;
  expires_at_sp: string;
  approval_rule: 'none' | 'one_approver';
  approver_email: string | null;
  execution_enabled: boolean;
  schedule_enabled: boolean;
  schedule_paused: boolean;
  amount_centavos: string;
};
export type PaymentOutcome = {
  payment_id: string;
  status: string;
  schedule_paused: boolean;
  rejection_code?: string | null;
};

export type WeeklyBill = {
  bill_id: string;
  payee_name: string | null;
  payee_document: string | null;
  due_date: string;
  amount_centavos: string;
  reason: string | null;
};
export type WeeklyQuote = {
  bill_id: string;
  quote_centavos: string | null;
  fine_centavos: string | null;
  interest_centavos: string | null;
  rejection_code: string | null;
  message: string | null;
};
export type WeeklyData = {
  workspace_id: string;
  viewer_user_id: string;
  viewer_email: string;
  viewer_role: 'operator';
  today: string;
  week_start: string;
  week_end: string;
  previous_week: string | null;
  next_week: string | null;
  requested_date: string;
  execution_enabled: boolean;
  schedule_enabled: boolean;
  eligible: WeeklyBill[];
  excluded: WeeklyBill[];
  selected: string[];
  review: null | {
    batch_id: string;
    stale: boolean;
    is_scheduled: boolean;
    requested_date: string;
    effective_settlement_date: string;
    total_centavos: string | null;
    retry_of_batch_id: string | null;
    retry_eligible_ids?: string[];
    quotes: WeeklyQuote[];
  };
};
export type WeeklyRequest = {
  request_id: string;
  week_start: string;
  requested_date: string;
  bill_id: string[];
  prior_batch_id?: string;
  new_run?: 'yes';
};
export type WeeklyReceipt = {
  action: 'review';
  applied: true;
  request_id: string;
  batch_id: string;
  week_start: string;
};

export type ApprovalRef = { kind: 'batch' | 'payment'; id: string };
export type ApprovalTask = ApprovalRef & {
  requester_email: string;
  item_count: number;
  total_centavos: string;
  effective_settlement_date: string;
};
export type Inbox = {
  workspace_id: string;
  signer_user_id: string;
  signer_email: string;
  approvals: ApprovalTask[];
};
export type ApprovalItem = {
  id: string;
  payee_name: string | null;
  payee_document: string;
  due_date: string;
  effective_due_date: string | null;
  principal_centavos: string;
  fine_centavos: string | null;
  interest_centavos: string | null;
  amount_centavos: string;
  status: string;
  rejection_code: string | null;
};
 export type ApprovalDetail = ApprovalRef & {
   submission_code_active?: boolean;
   cancel_scope?: string;
  viewer_user_id: string;
  viewer_role: Role;
  viewer_email: string;
  requester_email: string;
  approver_email: string | null;
  approval_rule: 'one_approver' | 'none';
  can_retry: boolean;
  week_start: string | null;
  requested_date: string;
  effective_settlement_date: string;
  total_centavos: string;
  paid_centavos: string | null;
  status: string;
  execution_enabled: boolean;
  schedule_enabled: boolean;
  schedule_paused: boolean;
  is_scheduled: boolean;
  locked: boolean;
  invalidated: boolean;
  quote_id: string | null;
  items: ApprovalItem[];
};
export type ApprovalCode = { challenge_id: string; mock_code: string; expires_at_sp: string };
export type RejectReason = 'INCORRECT_AMOUNT' | 'WRONG_PAYEE' | 'DUPLICATE' | 'OTHER';

export const origin = Platform.OS === 'web' ? '' :
  Platform.OS === 'android' ? 'http://10.0.2.2:8003' : 'http://127.0.0.1:8003';

export class ApiError extends Error {
  constructor(readonly status: number, readonly code?: string, message?: string) {
    super(message ?? `Demo request failed (${status}).`);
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

async function responseError(response: Response, json: boolean) {
  if (json) {
    const data = await response.json().catch(() => null);
    if (typeof data?.error === 'string' && /^[A-Z][A-Z0-9_]{0,63}$/.test(data.error) &&
        typeof data.message === 'string' && data.message.trim() && data.message.length <= 500 &&
        !/[<>\x00-\x1f]/.test(data.message)) {
      return new ApiError(response.status, data.error, data.message);
    }
  }
  return new ApiError(response.status);
}

async function request(
  path: string, signal?: AbortSignal, token?: string, body?: Record<string, string | undefined> | WeeklyRequest,
  upload?: { extension: string; bytes: ArrayBuffer },
) {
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
        headers: {
          'X-CSRF-Token': token,
          ...(upload ? { 'Content-Type': 'application/octet-stream', 'X-File-Extension': upload.extension }
            : { 'Content-Type': 'application/json' }),
        },
        body: upload ? upload.bytes : JSON.stringify(body ?? {}),
      }),
    });
    const json = /^application\/json(?:;|$)/i.test(response.headers.get('content-type') ?? '');
    if (!response.ok) throw await responseError(response, json);
    valid(json);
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

function paymentStatus(value: unknown): string {
  const status = text(value);
  valid(paymentStatuses.some(known => known === status));
  return status;
}

function payment(value: unknown) {
  const row = object(value);
  const status = paymentStatus(row.status);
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

function timestamp(value: unknown): string {
  const stamp = text(value);
  isoDate(stamp.slice(0, 10));
  valid(/^T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?[+-](?:[01]\d|2[0-3]):[0-5]\d$/
    .test(stamp.slice(10)));
  return stamp;
}

function workspace(value: unknown): string {
  const id = text(value);
  valid(/^[0-9a-f]{32}$/.test(id));
  return id;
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
  const created_at_sp = timestamp(row.created_at_sp);
  return { entry_id: text(row.entry_id), payment_id, entry_type, amount_centavos, created_at_sp };
}

export async function getAccount(signal: AbortSignal): Promise<AccountData> {
  const data = await request('/account', signal);
  const workspace_id = workspace(data.workspace_id);
  valid(Array.isArray(data.entries));
  return { ...balances(data), workspace_id, entries: data.entries.map(ledgerEntry) };
}

function searchRow(value: unknown): PaymentRow {
  const row = object(value);
  valid(row.rail === 'boleto' && (row.entry_channel === 'web' || row.entry_channel === 'mobile'));
  valid(typeof row.is_scheduled === 'boolean' && typeof row.has_quote === 'boolean');
  return {
    ...payment(row),
    payee_document: text(row.payee_document),
    source: text(row.source),
    entry_channel: row.entry_channel,
    batch_id: nullableText(row.batch_id),
    draft_id: nullableText(row.draft_id),
    requester_user_id: text(row.requester_user_id),
    designated_approver_id: row.designated_approver_id === null ? null : identifier(row.designated_approver_id),
    has_quote: row.has_quote,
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
  valid(Array.isArray(data.payments) && typeof data.schedule_enabled === 'boolean');
  return {
    workspace_id: workspace(data.workspace_id), schedule_enabled: data.schedule_enabled,
    counts: tabCounts(data.counts), payments: data.payments.map(searchRow),
  };
}

export function isRequestId(value: string): boolean {
  return typeof value === 'string' &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
}

function verifyDemoAction(
  data: Record<string, unknown>, requestId: string, action: 'fund' | 'ingest', method: 'POST' | 'GET',
) {
  valid(data.request_id === requestId && data.action === action && data.applied === true);
  // Only POST carries a result (either a credit or a replay acknowledgement).
  valid(Object.keys(data).length === (method === 'POST' ? 4 : 3));
}

export async function fundAccount(token: string, requestId: string): Promise<void> {
  valid(isRequestId(requestId));
  const data = await request('/demo/fund', undefined, token, { request_id: requestId });
  verifyDemoAction(data, requestId, 'fund', 'POST');
  if (data.already_applied === true) return;
  const credit = BigInt(cents(data.amount_centavos));
  valid(credit >= BigInt(20000) && credit <= BigInt(50000));
}

export async function getFundingReceipt(requestId: string): Promise<void> {
  valid(isRequestId(requestId));
  const data = await request(`/requests/${requestId}`);
  verifyDemoAction(data, requestId, 'fund', 'GET');
}

export async function ingestBills(token: string, id: string): Promise<void> {
  valid(isRequestId(id));
  const data = await request('/demo/ingest', undefined, token, { request_id: id });
  verifyDemoAction(data, id, 'ingest', 'POST');
  if (data.already_applied === true) return;
  const drafts = count(data.draft_count);
  valid(drafts >= 5 && drafts <= 10);
}

export async function getIngestReceipt(id: string): Promise<void> {
  valid(isRequestId(id));
  verifyDemoAction(await request(`/requests/${id}`), id, 'ingest', 'GET');
}

function identifier(value: unknown): string {
  const id = text(value);
  valid(/^[\w-][\w.:-]*$/.test(id));
  return id;
}

function monday(value: unknown): string {
  const day = isoDate(value);
  valid(new Date(day).getUTCDay() === 1);
  return day;
}

function eligibleIds(value: unknown, bills: Map<string, WeeklyBill>) {
  valid(Array.isArray(value));
  const ids = value.map(identifier);
  const unique = new Set(ids);
  valid(unique.size === ids.length && ids.every(id => bills.get(id)?.reason === null));
  return { ids, unique };
}

function weeklyReview(
  value: unknown, bills: Map<string, WeeklyBill>, selected: Set<string>, requested: string, today: string,
): WeeklyData['review'] {
  if (value === null) {
    valid(!selected.size);
    return null;
  }
  const row = object(value);
  const { stale, is_scheduled } = row;
  const requested_date = isoDate(row.requested_date);
  const effective_settlement_date = isoDate(row.effective_settlement_date);
  valid(typeof stale === 'boolean' && typeof is_scheduled === 'boolean' && effective_settlement_date >= requested_date);
  if (!stale) valid(requested_date === requested && (!is_scheduled || requested_date > today));
  const batch_id = identifier(row.batch_id);
  const retry_of_batch_id = row.retry_of_batch_id === null ? null : identifier(row.retry_of_batch_id);
  valid(batch_id !== retry_of_batch_id && Array.isArray(row.quotes) && (stale || row.quotes.length > 0));
  const seen = new Set<string>();
  let total = BigInt(0);
  let complete = !stale;
  const quotes = row.quotes.map((value): WeeklyQuote => {
    const quote = object(value);
    const bill_id = identifier(quote.bill_id);
    const bill = bills.get(bill_id);
    valid(!seen.has(bill_id) && (stale || bill) && selected.has(bill_id) === (bill?.reason === null));
    seen.add(bill_id);
    const rejection_code = nullableText(quote.rejection_code);
    const message = nullableText(quote.message);
    if (rejection_code !== null) {
      valid(quote.quote_centavos === null && quote.fine_centavos === null && quote.interest_centavos === null);
      complete = false;
      return { bill_id, quote_centavos: null, fine_centavos: null, interest_centavos: null, rejection_code, message };
    }
    const quote_centavos = cents(quote.quote_centavos);
    const fine_centavos = cents(quote.fine_centavos);
    const interest_centavos = cents(quote.interest_centavos);
    valid(message === null && quote_centavos !== '0');
    // A stale snapshot may predate a change to the live principal.
    if (!stale) valid(bill?.reason === null && BigInt(quote_centavos) ===
      BigInt(bill.amount_centavos) + BigInt(fine_centavos) + BigInt(interest_centavos));
    total += BigInt(quote_centavos);
    return { bill_id, quote_centavos, fine_centavos, interest_centavos, rejection_code, message };
  });
  for (const id of selected) valid(seen.has(id));
  // The server keeps individual prices but withholds totals outside PostgreSQL bigint.
  const total_centavos = complete && total <= BigInt('9223372036854775807') ? total.toString() : null;
  valid(row.total_centavos === total_centavos);
  const review = { batch_id, stale, is_scheduled, requested_date, effective_settlement_date, total_centavos, retry_of_batch_id, quotes };
  if (retry_of_batch_id === null) {
    valid(row.retry_eligible_ids === undefined);
    return review;
  }
  const retry = eligibleIds(row.retry_eligible_ids, bills);
  if (!stale) for (const id of selected) valid(retry.unique.has(id));
  return { ...review, retry_eligible_ids: retry.ids };
}

export async function getWeekly(week: string | undefined, signal: AbortSignal): Promise<WeeklyData> {
  const data = await request(week === undefined ? '/weekly' : `/weekly?week_start=${isoDate(week)}`, signal);
  const today = isoDate(data.today);
  const week_start = monday(data.week_start);
  const week_end = isoDate(data.week_end);
  const requested_date = isoDate(data.requested_date);
  const day = week ?? today;
  const start = Date.parse(week_start);
  const previous_week = data.previous_week === null ? null : isoDate(data.previous_week);
  const next_week = data.next_week === null ? null : isoDate(data.next_week);
  valid(week_start <= day && day <= week_end && requested_date >= today &&
    Date.parse(week_end) === start + 6 * 86400000 &&
    (previous_week === null || Date.parse(previous_week) === start - 7 * 86400000) &&
    (next_week === null || Date.parse(next_week) === start + 7 * 86400000));
  const { viewer_role, execution_enabled, schedule_enabled } = data;
  valid(viewer_role === 'operator' && typeof execution_enabled === 'boolean' && typeof schedule_enabled === 'boolean');
  const bills = new Map<string, WeeklyBill>();
  function rows(values: unknown, excluded: boolean) {
    valid(Array.isArray(values));
    return values.map(value => {
      const row = object(value);
      const bill = {
        bill_id: identifier(row.bill_id), payee_name: nullableText(row.payee_name),
        payee_document: nullableText(row.payee_document), due_date: isoDate(row.due_date),
        amount_centavos: cents(row.amount_centavos), reason: nullableText(row.reason),
      };
      valid(!bills.has(bill.bill_id) && bill.due_date >= week_start && bill.due_date <= week_end &&
        (bill.reason !== null) === excluded && (excluded || (bill.payee_document !== null && bill.amount_centavos !== '0')));
      bills.set(bill.bill_id, bill);
      return bill;
    });
  }
  const eligible = rows(data.eligible, false);
  const excluded = rows(data.excluded, true);
  const selected = eligibleIds(data.selected, bills);
  return {
    workspace_id: workspace(data.workspace_id), viewer_user_id: identifier(data.viewer_user_id),
    viewer_email: text(data.viewer_email), viewer_role, today, week_start, week_end, previous_week, next_week,
    requested_date, execution_enabled, schedule_enabled, eligible, excluded, selected: selected.ids,
    review: weeklyReview(data.review, bills, selected.unique, requested_date, today),
  };
}

function reviewReceipt(data: Record<string, unknown>, id: string): WeeklyReceipt {
  valid(data.action === 'review' && data.applied === true && data.request_id === id);
  return {
    action: 'review', applied: true, request_id: id, batch_id: identifier(data.batch_id), week_start: monday(data.week_start),
  };
}

export async function reviewWeekly(token: string, body: WeeklyRequest): Promise<WeeklyReceipt> {
  const { request_id, week_start, requested_date, bill_id, prior_batch_id, new_run } = body;
  valid(isRequestId(request_id) && Array.isArray(bill_id) && bill_id.length > 0 &&
    new Set(bill_id).size === bill_id.length && (new_run === undefined || new_run === 'yes'));
  const data = await request('/weekly/review', undefined, token, {
    request_id, week_start: monday(week_start), requested_date: isoDate(requested_date), bill_id: bill_id.map(identifier),
    prior_batch_id: prior_batch_id === undefined ? undefined : identifier(prior_batch_id), new_run,
  });
  const receipt = reviewReceipt(data, request_id);
  valid(receipt.week_start === week_start && receipt.batch_id !== prior_batch_id);
  return receipt;
}

export async function weeklyReceipt(id: string): Promise<WeeklyReceipt> {
  valid(isRequestId(id));
  return reviewReceipt(await request(`/requests/${id}`), id);
}

function codeLine(value: unknown): string {
  const code = text(value);
  valid(/^\d{47}$/.test(code));
  return code;
}

function payee(data: Record<string, unknown>) {
  return {
    payee_name: text(data.payee_name), payee_document: text(data.payee_document), due_date: isoDate(data.due_date),
  };
}

function encodedAmount(code: string) {
  return code.slice(37).replace(/^0+/, '') || null;
}

function bill(value: unknown, paymentCode: string): Bill {
  const data = object(value);
  const amount_centavos = cents(data.amount_centavos);
  const encoded = encodedAmount(paymentCode);
  valid(amount_centavos !== '0' && (!encoded || amount_centavos === encoded));
  return { ...payee(data), amount_centavos };
}

export async function createDraft(token: string, requestId: string): Promise<string> {
  valid(isRequestId(requestId));
  const data = await request('/drafts', undefined, token, { request_id: requestId });
  valid(Object.keys(data).length === 1);
  return identifier(data.draft_id);
}

export async function draftReceipt(requestId: string): Promise<string> {
  valid(isRequestId(requestId));
  const data = await request(`/requests/${requestId}`);
  valid(data.request_id === requestId && data.action === 'start' && data.applied === true &&
    Object.keys(data).length === 4);
  return identifier(data.draft_id);
}

export async function loadDraft(draftId: string, signal?: AbortSignal): Promise<SavedDraft> {
  const data = await request(`/drafts/${identifier(draftId)}`, signal);
  valid(data.draft_id === draftId && data.status === 'DRAFT' && typeof data.expense_details === 'string');
  const payment_code = codeLine(data.payment_code);
  return {
    draft_id: draftId, payment_id: identifier(data.payment_id), payment_code,
    expense_details: data.expense_details, bill: bill(data.bill, payment_code),
  };
}

function lookup(data: Record<string, unknown>, source: Lookup['source'], demo: boolean): Lookup {
  valid(data.source === source && (data.demo !== undefined) === demo);
  const payment_code = codeLine(data.payment_code);
  if (data.bill !== null) {
    valid(!demo && data.encoded_amount_centavos === undefined);
    return { payment_code, source, bill: bill(data.bill, payment_code) };
  }
  const encoded = encodedAmount(payment_code);
  valid(data.encoded_amount_centavos === encoded);
  const result: Lookup = { payment_code, source, bill: null, encoded_amount_centavos: encoded };
  if (demo) {
    const sample = object(data.demo);
    valid(encoded && (sample.amount_centavos === undefined || sample.amount_centavos === encoded));
    result.demo = {
      ...payee(sample), amount_centavos: encoded, expense_details: text(sample.expense_details),
      settlement_date: isoDate(sample.settlement_date),
    };
  }
  return result;
}

export async function lookupBoleto(
  token: string, draftId: string, input: { payment_code: string } | { demo: '1'; timing: 'now' | 'schedule' },
): Promise<Lookup> {
  const data = await request(`/drafts/${identifier(draftId)}/lookup`, undefined, token,
    'demo' in input ? { demo: input.demo, timing: input.timing } : { payment_code: input.payment_code });
  if ('payment_code' in input) valid(data.payment_code === input.payment_code.replace(/[ .-]/g, ''));
  return lookup(data, 'typed', 'demo' in input);
}

export async function uploadBoleto(
  token: string, draftId: string, extension: string, bytes: Uint8Array,
): Promise<Lookup> {
  valid(['.xml', '.pdf', '.jpg', '.png'].includes(extension) && bytes.byteLength <= 10_000_000);
  const body = bytes.buffer instanceof ArrayBuffer && bytes.byteLength === bytes.buffer.byteLength
    ? bytes.buffer : new Uint8Array(bytes).buffer;
  const data = await request(`/drafts/${identifier(draftId)}/upload`, undefined, token, undefined,
    { extension, bytes: body });
  return lookup(data, 'upload', false);
}

export async function saveDraft(token: string, draftId: string, fields: Fields): Promise<string> {
  const { payment_code, payee_name, payee_document, due_date, amount_centavos, expense_details } = fields;
  const data = await request(`/drafts/${identifier(draftId)}/save`, undefined, token, {
    payment_code, payee_name, payee_document, due_date, amount_centavos: cents(amount_centavos), expense_details,
  });
  valid(data.draft_id === draftId && data.status === 'DRAFT');
  return identifier(data.payment_id);
}

export async function cancelDraft(token: string, draftId: string, saved: boolean): Promise<void> {
  const data = await request(`/drafts/${identifier(draftId)}/${saved ? 'cancel' : 'discard'}`, undefined, token);
  valid(data.draft_id === draftId && data.status === 'CANCELED');
}

function terms(data: Record<string, unknown>): Terms {
  valid(typeof data.is_scheduled === 'boolean');
  const principal_centavos = cents(data.principal_centavos);
  valid(principal_centavos !== '0');
  return {
    ...payee(data), payment_id: identifier(data.payment_id), quote_id: identifier(data.quote_id),
    is_scheduled: data.is_scheduled, settlement_date: isoDate(data.settlement_date),
    principal_centavos, fine_centavos: cents(data.fine_centavos), interest_centavos: cents(data.interest_centavos),
  };
}

export async function quoteDraft(
  token: string, draftId: string, paymentCode: string, timing: Timing,
): Promise<Quote> {
  const data = await request(`/drafts/${identifier(draftId)}/quote`, undefined, token, {
    canonical_payment_code: paymentCode, timing: timing.timing,
    settlement_date: timing.timing === 'schedule' ? timing.settlement_date : undefined,
  });
  const reviewed = terms(data);
  const encoded = encodedAmount(codeLine(paymentCode));
  valid(!encoded || reviewed.principal_centavos === encoded);
  const requested_date = isoDate(data.requested_date);
  const quote_centavos = cents(data.quote_centavos);
  valid(reviewed.is_scheduled === (timing.timing === 'schedule'));
  if (timing.timing === 'schedule') valid(requested_date === timing.settlement_date);
  valid(reviewed.settlement_date >= requested_date && data.cutoff_rolled === (reviewed.settlement_date !== requested_date));
  valid(BigInt(quote_centavos) === BigInt(reviewed.principal_centavos) + BigInt(reviewed.fine_centavos) +
    BigInt(reviewed.interest_centavos));
  return {
    ...reviewed, requested_date, quote_centavos, cutoff_rolled: data.cutoff_rolled,
    effective_due_date: isoDate(data.effective_due_date), days_late: count(data.days_late),
    interest_days: count(data.interest_days),
  };
}

export async function issueCode(token: string, quote: Quote): Promise<Challenge> {
  const data = await request(`/payments/${identifier(quote.payment_id)}/code`, undefined, token, {
    action: 'submit', quote_id: quote.quote_id,
  });
  const confirmed = terms(data);
  valid(Object.entries(confirmed).every(([key, value]) => quote[key as keyof Terms] === value));
  valid(data.amount_centavos === quote.quote_centavos && data.status === 'DRAFT' && data.rail === 'boleto');
  valid(data.approval_rule === 'none' || data.approval_rule === 'one_approver');
  const approver_email = nullableText(data.approver_email);
  valid(data.approval_rule === 'none' || approver_email !== null);
  valid(typeof data.execution_enabled === 'boolean' && typeof data.schedule_enabled === 'boolean' &&
    typeof data.schedule_paused === 'boolean');
  return {
    ...confirmed, amount_centavos: data.amount_centavos, ...approvalCode(data),
    approval_rule: data.approval_rule, approver_email,
    execution_enabled: data.execution_enabled, schedule_enabled: data.schedule_enabled,
    schedule_paused: data.schedule_paused,
  };
}

function outcome(data: Record<string, unknown>, paymentId: string): PaymentOutcome {
  valid(data.payment_id === paymentId && typeof data.schedule_paused === 'boolean');
  return {
    payment_id: paymentId, status: paymentStatus(data.status), schedule_paused: data.schedule_paused,
    ...(data.rejection_code === undefined ? {} : { rejection_code: nullableText(data.rejection_code) }),
  };
}

export async function invalidateCode(token: string, challenge: Challenge): Promise<PaymentOutcome> {
  const data = await request(`/payments/${identifier(challenge.payment_id)}/invalidate`, undefined, token, {
    challenge_id: challenge.challenge_id,
  });
  return outcome(data, challenge.payment_id);
}

export async function confirmPayment(token: string, challenge: Challenge, code: string): Promise<PaymentOutcome> {
  const data = await request(`/payments/${identifier(challenge.payment_id)}/confirm`, undefined, token, {
    action: 'submit', challenge_id: challenge.challenge_id, code,
  });
  return outcome(data, challenge.payment_id);
}

export async function paymentStatusById(paymentId: string, signal?: AbortSignal): Promise<PaymentOutcome> {
  return outcome(await request(`/payments/${identifier(paymentId)}/approval`, signal), paymentId);
}

export async function reconcilePayment(token: string, paymentId: string): Promise<PaymentOutcome> {
  return outcome(await request(`/payments/${identifier(paymentId)}/reconcile`, undefined, token), paymentId);
}

export async function cancelPayment(token: string, paymentId: string): Promise<PaymentOutcome> {
  const result = outcome(await request(`/payments/${identifier(paymentId)}/cancel`, undefined, token), paymentId);
  valid(result.status === 'CANCELED');
  return result;
}

function approvalCode(data: Record<string, unknown>): ApprovalCode {
  const mock_code = text(data.mock_code);
  valid(/^\d{5}$/.test(mock_code));
  return { challenge_id: identifier(data.challenge_id), mock_code, expires_at_sp: timestamp(data.expires_at_sp) };
}

function approvalPath({ kind, id }: ApprovalRef) {
  valid(kind === 'batch' || kind === 'payment');
  return `/${kind === 'batch' ? 'batches' : 'payments'}/${identifier(id)}`;
}

export async function getApprovals(signal: AbortSignal): Promise<Inbox> {
  const data = await request('/approvals', signal);
  valid(Array.isArray(data.approvals));
  const seen = new Set<string>();
  const approvals = data.approvals.map((value): ApprovalTask => {
    const row = object(value);
    const { kind } = row;
    valid(kind === 'batch' || kind === 'payment');
    const id = identifier(kind === 'batch' ? row.batch_id : row.payment_id);
    const key = `${kind}:${id}`;
    valid(!seen.has(key));
    seen.add(key);
    const item_count = count(row.item_count);
    const total_centavos = cents(row.total_centavos);
    valid((kind === 'batch' ? item_count > 0 : item_count === 1) && total_centavos !== '0');
    return {
      kind, id, item_count, total_centavos, requester_email: text(row.requester_email),
      effective_settlement_date: isoDate(row.effective_settlement_date),
    };
  });
  return {
    workspace_id: workspace(data.workspace_id), signer_user_id: text(data.signer_user_id),
    signer_email: text(data.signer_email), approvals,
  };
}

function approvalItem(
  row: Record<string, unknown>, id: string, effective_due_date: string | null, unquoted = false,
): ApprovalItem {
  const principal_centavos = cents(row.principal_centavos);
  const amount_centavos = cents(row.amount_centavos);
  valid(principal_centavos !== '0' && amount_centavos !== '0');
  const missing = unquoted && row.fine_centavos === null && row.interest_centavos === null;
  const fine_centavos = missing ? null : cents(row.fine_centavos);
  const interest_centavos = missing ? null : cents(row.interest_centavos);
  if (fine_centavos !== null && interest_centavos !== null) {
    valid(BigInt(amount_centavos) === BigInt(principal_centavos) + BigInt(fine_centavos) + BigInt(interest_centavos));
  }
  const status = paymentStatus(row.status);
  valid(status !== 'DRAFT' || (effective_due_date !== null && row.rejection_code === null));
  return {
    id, payee_name: nullableText(row.payee_name), payee_document: text(row.payee_document),
    due_date: isoDate(row.due_date), effective_due_date, principal_centavos, fine_centavos, interest_centavos,
    amount_centavos, status, rejection_code: nullableText(row.rejection_code),
  };
}

function approvalDetail(data: Record<string, unknown>, { kind, id }: ApprovalRef): ApprovalDetail {
  const batch = kind === 'batch';
  valid((batch ? data.batch_id : data.payment_id) === id);
  const { viewer_role, approval_rule } = data;
  if (viewer_role === 'admin') throw new ApiError(403);
  const viewer_email = text(data.viewer_email);
  const requester_email = text(data.requester_email);
  const approver_email = nullableText(data.approver_email);
  valid(approval_rule === 'one_approver' || approval_rule === 'none');
  valid((approval_rule === 'none') === (approver_email === null) && requester_email !== approver_email);
  valid((viewer_role === 'approver' && viewer_email === approver_email) ||
    (batch && viewer_role === 'operator' && viewer_email === requester_email));
  const requested_date = isoDate(data.requested_date);
  const effective_settlement_date = isoDate(batch ? data.effective_settlement_date : data.settlement_date);
  valid(effective_settlement_date >= requested_date);
  const { execution_enabled, schedule_enabled, schedule_paused, is_scheduled, locked } = data;
  const invalidated = batch ? data.invalidated : false;
  valid(typeof execution_enabled === 'boolean' && typeof schedule_enabled === 'boolean' &&
    typeof schedule_paused === 'boolean' && typeof is_scheduled === 'boolean' &&
    typeof locked === 'boolean' && typeof invalidated === 'boolean');
  const common = {
    viewer_user_id: identifier(data.viewer_user_id), viewer_role, viewer_email, approval_rule,
    kind, id, requester_email, approver_email, requested_date, effective_settlement_date,
    execution_enabled, schedule_enabled, schedule_paused, is_scheduled, locked, invalidated,
  } as const;
  if (!batch) {
    valid(data.rail === 'boleto');
    const quote_id = data.quote_id === null ? null : identifier(data.quote_id);
    const item = approvalItem(data, id, null, quote_id === null);
    return {
      ...common, week_start: null, can_retry: false, quote_id, items: [item], status: item.status,
      total_centavos: item.amount_centavos, paid_centavos: null,
    };
  }

  const status = text(data.status);
  const week_start = monday(data.week_start);
  const { can_retry } = data;
  valid(typeof can_retry === 'boolean' && (!can_retry || (viewer_role === 'operator' &&
    ['PROCESSING', 'PARTIALLY_SETTLED', 'FAILED'].includes(status))));
  valid((status === 'DRAFT' && viewer_role === 'operator') ||
    ['PENDING_APPROVAL', 'SCHEDULED', 'PROCESSING', 'CANCELED', 'REJECTED', 'SETTLED',
      'PARTIALLY_SETTLED', 'FAILED'].includes(status));
  if (status === 'PENDING_APPROVAL' || status === 'REJECTED') valid(approval_rule === 'one_approver');
  valid(Array.isArray(data.items) && data.items.length > 0);
  const seen = new Set<string>();
  let total = BigInt(0);
  let paid = BigInt(0);
  const items = data.items.map(value => {
    const row = object(value);
    const effective_due_date = isoDate(row.effective_due_date);
    const item = approvalItem(row, identifier(row.bill_id), effective_due_date);
    valid(effective_due_date >= item.due_date &&
      (effective_settlement_date <= item.due_date || effective_due_date <= effective_settlement_date));
    valid(!seen.has(item.id));
    seen.add(item.id);
    valid((status === 'DRAFT') === (item.status === 'DRAFT'));
    if (status === 'PENDING_APPROVAL') valid(item.status === status);
    const amount = BigInt(item.amount_centavos);
    total += amount;
    if (item.status === 'PAID' || item.status === 'REVERSED') paid += amount;
    return item;
  });
  const total_centavos = cents(data.total_centavos);
  const paid_centavos = data.paid_centavos === null ? null : cents(data.paid_centavos);
  valid(total.toString() === total_centavos && paid.toString() === (paid_centavos ?? '0'));
  if (can_retry) valid(items.some(item => item.status === 'FAILED'));
  return { ...common, week_start, can_retry, quote_id: null, status, total_centavos, paid_centavos, items };
}

function canCancelBatch(detail: ApprovalDetail) {
  return detail.kind === 'batch' && detail.viewer_role === 'operator' && detail.viewer_email === detail.requester_email &&
    (detail.status === 'PENDING_APPROVAL' || detail.status === 'SCHEDULED' ||
      (detail.status === 'PROCESSING' && detail.is_scheduled && detail.items.some(item => item.status === 'RETRY_SCHEDULED')));
}

function cancelScope(value: unknown): string {
  valid(typeof value === 'string' && /^[0-9a-f]{64}$/.test(value));
  return value;
}

export async function getApproval(target: ApprovalRef, signal?: AbortSignal): Promise<ApprovalDetail> {
  const path = approvalPath(target) + (target.kind === 'payment' ? '/approval' : '');
  const data = await request(path, signal);
  const detail = approvalDetail(data, target);
  if (detail.status === 'DRAFT') {
    valid(typeof data.submission_code_active === 'boolean');
    detail.submission_code_active = data.submission_code_active;
  }
  if (canCancelBatch(detail)) detail.cancel_scope = cancelScope(data.cancel_scope);
  return detail;
}

export async function requestApprovalCode(token: string, detail: ApprovalDetail): Promise<ApprovalCode> {
  const submit = detail.viewer_role === 'operator' && detail.kind === 'batch' && detail.status === 'DRAFT';
  valid(submit || (detail.viewer_role === 'approver' && detail.status === 'PENDING_APPROVAL'));
  valid(!detail.locked && !detail.invalidated && (detail.kind !== 'batch' || detail.execution_enabled) &&
    (!detail.is_scheduled || (detail.schedule_enabled && (!detail.schedule_paused || !detail.execution_enabled))));
  const data = await request(`${approvalPath(detail)}/code`, undefined, token, {
    action: submit ? 'submit' : 'approve', quote_id: detail.kind === 'payment' ? identifier(detail.quote_id) : undefined,
  });
  const confirmed = approvalDetail(data, detail);
  valid(Object.entries(confirmed).every(([key, value]) => key === 'items' || detail[key as keyof ApprovalDetail] === value));
  valid(confirmed.items.length === detail.items.length && confirmed.items.every((item, index) =>
    Object.entries(item).every(([key, value]) => detail.items[index][key as keyof ApprovalItem] === value)));
  return approvalCode(data);
}

async function approvalCommand(
  token: string, target: ApprovalRef, command: string, body?: Record<string, string>,
): Promise<void> {
  const data = await request(`${approvalPath(target)}/${command}`, undefined, token, body);
  if (target.kind === 'batch') {
    const detail = approvalDetail(data, target);
    if (command === 'confirm' || command === 'reject') {
      const role = body?.action === 'submit' ? 'operator' : 'approver';
      if (detail.viewer_role !== role) throw new ApiError(403);
    }
  } else outcome(data, target.id);
}

export async function confirmApproval(
  token: string, target: ApprovalRef, challengeId: string, code: string, action: 'approve' | 'submit' = 'approve',
): Promise<void> {
  valid(/^\d{5}$/.test(code) && (action === 'approve' || (action === 'submit' && target.kind === 'batch')));
  await approvalCommand(token, target, 'confirm', { action, challenge_id: identifier(challengeId), code });
}

export async function rejectApproval(token: string, target: ApprovalRef, reason: RejectReason): Promise<void> {
  await approvalCommand(token, target, 'reject', { reason });
}

export async function invalidateApproval(token: string, target: ApprovalRef, challengeId: string): Promise<void> {
  await approvalCommand(token, target, 'invalidate', { challenge_id: identifier(challengeId) });
}

export async function reconcileApproval(token: string, target: ApprovalRef): Promise<void> {
  await approvalCommand(token, target, 'reconcile');
}

export async function cancelBatch(token: string, detail: ApprovalDetail): Promise<void> {
  valid(canCancelBatch(detail));
  const data = await request(`${approvalPath(detail)}/cancel`, undefined, token, {
    cancel_scope: cancelScope(detail.cancel_scope),
  });
  const result = approvalDetail(data, detail);
  const retries = detail.status === 'PROCESSING';
  valid(result.viewer_role === 'operator' && result.viewer_user_id === detail.viewer_user_id &&
    result.viewer_email === detail.viewer_email && result.items.length === detail.items.length &&
    (retries ? ['PROCESSING', 'PARTIALLY_SETTLED', 'FAILED'].includes(result.status) : result.status === 'CANCELED'));
  const reviewed = new Map(detail.items.map(item => [item.id, item]));
  for (const item of result.items) {
    const before = reviewed.get(item.id);
    valid(before && before.amount_centavos === item.amount_centavos);
    const canceled = !retries || before.status === 'RETRY_SCHEDULED' || before.status === 'CANCELED';
    valid((item.status === 'CANCELED') === canceled);
  }
}

export async function retryBatch(token: string, id: string): Promise<{ week_start: string; batch_id: string }> {
  const data = await request(`/batches/${identifier(id)}/retry`, undefined, token);
  valid(data.status === 'DRAFT' && data.batch_id !== id);
  return { week_start: monday(data.week_start), batch_id: identifier(data.batch_id) };
}
