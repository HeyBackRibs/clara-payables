(() => {
  const find = id => document.getElementById(id);
  const weekly = find('weekly-form');
  const token = (weekly || find('search-form')).elements.csrf_token.value;
  const dialog = find('batch-dialog');
  const fields = dialog.querySelector('fieldset');
  const status = dialog.querySelector('[role="status"]');
  const error = dialog.querySelector('[role="alert"]');
  const details = find('batch-details');
  const refresh = find('refresh-batch');
  const retryReview = find('batch-retry-review');
  const cancel = find('cancel-batch');
  const confirm = find('confirm-batch');
  const code = confirm?.elements.code;
  const reassign = find('reassign-batch');
  const reject = find('reject-batch');
  const action = weekly ? 'submit' : 'approve';
  const date = iso => iso.split('-').reverse().join('/');
  const label = value => value[0] + value.slice(1).toLowerCase().replaceAll('_', ' ');
  let path, challenge, destination;

  function brl(value) {
    if (value === null) return 'Unavailable';
    const digits = value.padStart(3, '0');
    const reais = digits.slice(0, -2).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return `R$ ${reais},${digits.slice(-2)}`;
  }

  async function request(url, data) {
    const response = await fetch(url, data ? {
      method: 'POST', body: new URLSearchParams({ ...data, csrf_token: token }),
      keepalive: url.endsWith('/invalidate')
    } : { cache: 'no-store' });
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw new Error('Reload the page and sign in again before continuing.');
    }
    const result = await response.json();
    if (result.review_required && weekly) {
      destination = `/weekly?week_start=${encodeURIComponent(weekly.elements.week_start.value)}`;
      throw new Error(`${result.message} Review the batch again.`, { cause: 'REVIEW_REQUIRED' });
    }
    if (!response.ok) throw new Error(result.message, { cause: result.error });
    return result;
  }

  async function run(task) {
    if (fields.disabled) return;
    fields.disabled = true;
    fields.setAttribute('aria-busy', 'true');
    status.textContent = 'Working…';
    error.textContent = '';
    let focus;
    try {
      focus = await task();
    } catch (problem) {
      if (weekly && ['REVIEW_REQUIRED', 'AMOUNT_CHANGED', 'BILL_UNAVAILABLE', 'EXECUTION_PAUSED_BY_FLAG', 'SCHEDULING_DISABLED'].includes(problem.cause)) {
        find('submit-batch').disabled = true;
        refresh.hidden = true;
      }
      error.textContent = problem instanceof TypeError ? 'Connection failed. Check your connection.' : problem.message;
      focus = error;
    } finally {
      if (status.textContent === 'Working…') status.textContent = '';
      fields.disabled = false;
      fields.removeAttribute('aria-busy');
      if (dialog.open) (focus || dialog.querySelector('.dismiss')).focus();
    }
  }

  function terms(batch) {
    const list = find('batch-terms');
    list.replaceChildren();
    function add(name, value) {
      const term = document.createElement('dt');
      const detail = document.createElement('dd');
      term.textContent = name;
      detail.textContent = value;
      list.append(term, detail);
    }
    add('Requester', batch.requester_email);
    add('Approval', batch.approval_rule === 'none' ? 'Automatic' : batch.approver_email || 'Not designated');
    add('Payment date', date(batch.requested_date));
    add('Settlement date', date(batch.effective_settlement_date));
    if (batch.paid_centavos !== null) add('Paid before reversals', brl(batch.paid_centavos));
    add(batch.paid_centavos === null ? 'Batch total' : 'Approved total', brl(batch.total_centavos));
    find('batch-count').textContent = `Boletos (${batch.items.length})`;
    const items = find('batch-items');
    items.replaceChildren();
    for (const bill of batch.items) {
      const item = document.createElement('li');
      const payee = document.createElement('strong');
      payee.textContent = bill.payee_name || 'Payee not listed';
      const amount = document.createElement('strong');
      amount.textContent = brl(bill.amount_centavos);
      const identity = document.createElement('span');
      identity.textContent = `${bill.payee_document} · ${bill.bill_id}`;
      const charges = document.createElement('span');
      charges.textContent = `Principal ${brl(bill.principal_centavos)} · Fine ${brl(bill.fine_centavos)} · Interest ${brl(bill.interest_centavos)}`;
      const result = document.createElement('span');
      result.className = `status ${bill.status.toLowerCase()}`;
      result.textContent = label(bill.status) + (bill.rejection_code ? ` · ${label(bill.rejection_code)}` : '');
      item.append(payee, amount, identity, charges, result);
      items.append(item);
    }
  }

  async function show(batch) {
    const pending = batch.status === 'PENDING_APPROVAL';
    const draft = batch.status === 'DRAFT';
    const paused = batch.is_scheduled && (batch.schedule_paused || !batch.schedule_enabled || !batch.execution_enabled);
    const blocked = batch.invalidated || batch.locked || !batch.execution_enabled || paused;
    const retries = batch.items.some(item => item.status === 'RETRY_SCHEDULED');
    const settlement = date(batch.effective_settlement_date);
    if (weekly && !draft) destination = pending ? '/?tab=pending' : '/?tab=overview';
    find('batch-status').textContent = label(batch.status);
    terms(batch);
    const effect = find('batch-effect');
    effect.textContent = '';
    if (paused && (draft || pending || batch.status === 'SCHEDULED' || retries)) {
      effect.textContent = draft ? 'Scheduling is paused. Review again when scheduling is enabled.'
        : retries ? 'Retries are paused. The requester must cancel the retries and review those boletos again.'
        : 'Scheduled execution is paused. No funds were reserved. The requester must cancel this batch and review again.';
    } else if (draft || pending) {
      if (batch.invalidated) effect.textContent = pending ? 'Terms changed. The requester must cancel this batch and review again.' : 'Terms changed. Review the batch again.';
      else if (batch.locked) effect.textContent = 'Confirmation is locked for 15 minutes or until an admin resets it.';
      else if (!batch.execution_enabled) effect.textContent = 'Payment execution is paused.';
      else if (batch.is_scheduled) {
        const consent = draft && batch.approval_rule === 'one_approver' ? 'Confirm to request approval to schedule' : 'Confirm to schedule';
        const prompt = challenge ? consent : pending ? 'Waiting for approval to schedule' : 'Get a new code to schedule';
        effect.textContent = `${prompt} all boletos for 08:00 on ${settlement} (São Paulo). This includes one retry per boleto at 12:00 that day only for a confirmed internal provider error and unchanged terms. No funds will be reserved now.`;
      } else if (challenge) effect.textContent = draft && batch.approval_rule === 'one_approver'
        ? 'Confirm to submit all boletos for approval. No funds will be reserved.'
        : 'Confirm to pay all boletos now using simulated funds.';
      else if (pending) effect.textContent = 'Waiting for the designated approver. No funds are reserved.';
    } else if (batch.status === 'SCHEDULED') {
      effect.textContent = `Scheduled for 08:00 on ${settlement} (São Paulo). No funds are reserved.`;
    } else if (retries) {
      effect.textContent = `Only boletos marked “Retry scheduled” can retry at 12:00 on ${settlement} (São Paulo). Their holds were released. Other payments are unchanged.`;
    } else if (batch.status === 'PROCESSING') {
      effect.textContent = 'Unresolved payments remain on hold. Check status without sending another payment.';
    }
    effect.hidden = !effect.textContent;
    find('check-batch').hidden = !['PROCESSING', 'SETTLED', 'PARTIALLY_SETTLED'].includes(batch.status);
    if (retryReview) retryReview.hidden = !batch.can_retry;
    if (cancel) {
      cancel.hidden = !pending && batch.status !== 'SCHEDULED' && !retries;
      cancel.textContent = retries ? 'Cancel retries' : 'Cancel batch';
      cancel.onclick = () => {
        const question = retries
          ? 'Cancel all pending noon retries? Other payments will not change.'
          : 'Cancel the entire batch? You will need a new review to pay these boletos.';
        if (window.confirm(question)) decide('cancel');
      };
    }
    if (reject) {
      find('batch-decision').hidden = !pending || !!challenge;
      find('approve-batch').disabled = blocked;
      reject.reset();
    }
    if (reassign) {
      find('reset-batch').hidden = !batch.locked;
      reassign.hidden = !pending || batch.invalidated || paused;
      if (!reassign.hidden) {
        const { approvers } = await request('/approval-settings');
        const select = reassign.elements.approver_user_id;
        const eligible = approvers.filter(user => user.email !== batch.requester_email && user.email !== batch.approver_email);
        select.replaceChildren(new Option(eligible.length ? 'Choose an approver' : 'No eligible approvers', ''));
        for (const user of eligible) select.add(new Option(user.email, user.user_id));
        reassign.querySelector('button').disabled = !eligible.length;
      }
    }
    if (confirm) {
      confirm.hidden = !challenge || blocked;
      find('retry-batch').hidden = !weekly || !draft || !!challenge || blocked;
    }
    refresh.hidden = true;
    details.hidden = false;
    return challenge && !blocked ? code : find('batch-status');
  }

  function clearCode() {
    challenge = null;
    if (!confirm) return;
    confirm.hidden = true;
    code.value = find('batch-mock-code').textContent = '';
    code.removeAttribute('aria-invalid');
  }

  async function invalidate() {
    try {
      await request(`${path}/invalidate`, { challenge_id: challenge });
    } catch (problem) {
      if (!['STALE_OTP', 'OTP_EXPIRED'].includes(problem.cause)) throw problem;
    }
  }
  async function issue() {
    const batch = await request(`${path}/code`, { action });
    challenge = batch.challenge_id;
    find('batch-mock-code').textContent = batch.mock_code;
    return show(batch);
  }

  document.addEventListener('click', event => {
    const trigger = event.target.closest('[data-batch]');
    if (!trigger || trigger.disabled || dialog.open) return;
    (trigger.querySelector('button') || trigger).focus();
    path = `/batches/${encodeURIComponent(trigger.dataset.batch)}`;
    destination = null;
    details.hidden = true;
    refresh.hidden = !!weekly;
    dialog.showModal();
    run(weekly ? issue : async () => show(await request(path)));
  });
  refresh.addEventListener('click', () => run(async () => {
    const batch = await request(path);
    if (challenge && batch.status === (weekly ? 'DRAFT' : 'PENDING_APPROVAL')) await invalidate();
    clearCode();
    return show(batch);
  }));
  find('approve-batch')?.addEventListener('click', () => run(issue));
  find('retry-batch')?.addEventListener('click', () => run(issue));

  function decide(operation, data = {}) {
    run(async () => {
      try {
        const batch = await request(`${path}/${operation}`, data);
        if (operation === 'retry') {
          location.assign(`/weekly?week_start=${encodeURIComponent(batch.week_start)}`);
          return;
        }
        clearCode();
        destination = batch.status === 'PENDING_APPROVAL' ? '/?tab=pending' : '/?tab=overview';
        const focus = await show(batch);
        status.textContent = { reset: 'Code lock reset.', reassign: 'Approver reassigned.', reconcile: 'Status checked.' }[operation] || '';
        return focus;
      } catch (problem) {
        if (problem.cause === 'INVALID_OTP') {
          code.value = '';
          code.setAttribute('aria-invalid', 'true');
          error.textContent = problem.message;
          return code;
        }
        if (['STALE_OTP', 'OTP_EXPIRED', 'OTP_LOCKED'].includes(problem.cause)) clearCode();
        if (!problem.cause) status.textContent = 'Outcome unknown. Reload the batch before taking another action.';
        details.hidden = true;
        refresh.hidden = false;
        throw problem;
      }
    });
  }
  confirm?.addEventListener('submit', event => {
    event.preventDefault();
    decide('confirm', { action, challenge_id: challenge, code: code.value });
  });
  for (const form of [reject, reassign]) {
    form?.addEventListener('submit', event => {
      event.preventDefault();
      decide(form === reject ? 'reject' : 'reassign', Object.fromEntries(new FormData(form)));
    });
  }
  find('reset-batch')?.addEventListener('click', () => decide('reset'));
  find('check-batch').addEventListener('click', () => decide('reconcile'));
  find('retry-failed-items')?.addEventListener('click', () => decide('retry'));

  function dismiss() {
    run(async () => {
      if (challenge) {
        try {
          await invalidate();
        } catch (problem) {
          if (!window.confirm('The code may still work until it expires. Close anyway?')) throw problem;
        }
      }
      clearCode();
      dialog.close();
      if (destination) location.assign(destination);
    });
  }
  dialog.querySelector('.dismiss').addEventListener('click', dismiss);
  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    dismiss();
  });
  window.addEventListener('pagehide', () => {
    if (challenge) invalidate().catch(() => {});
    clearCode();
    dialog.close();
  });
})();
