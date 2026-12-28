(() => {
  const find = id => document.getElementById(id);
  const token = find('search-form').elements.csrf_token.value;
  const settings = find('approval-settings');
  const drawer = find('approval-drawer');
  const confirmation = find('confirmation');
  const policy = find('policy-form');
  const settingsPath = '/approval-settings';
  const path = (id, action) => `/payments/${encodeURIComponent(id)}/${action}`;
  const date = iso => iso.split('-').reverse().join('/');
  const label = value => value[0].toUpperCase() + value.slice(1).toLowerCase().replaceAll('_', ' ');
  let payment;

  async function request(url, data) {
    const response = await fetch(url, data ? {
      method: 'POST', body: new URLSearchParams({ ...data, csrf_token: token }),
      keepalive: url.endsWith('/invalidate')
    } : { cache: 'no-store' });
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw new Error('Reload the page and sign in again before continuing.');
    }
    const result = await response.json();
    if (response.status === 409 && url.endsWith('/invalidate')) return;
    if (!response.ok) throw new Error(result.message, { cause: result.error });
    return result;
  }

  async function run(dialog, task) {
    const fields = dialog.querySelector('fieldset');
    if (fields.disabled) return;
    const error = dialog.querySelector('[role="alert"]');
    const status = dialog.querySelector('[role="status"]');
    const previous = dialog.contains(document.activeElement) ? document.activeElement : null;
    fields.disabled = true;
    fields.setAttribute('aria-busy', 'true');
    error.textContent = '';
    status.textContent = 'Working…';
    let focus;
    try {
      focus = await task();
    } catch (problem) {
      error.textContent = problem instanceof TypeError ? 'Connection failed. Check your connection and try again.' : problem.message;
      focus = error;
    } finally {
      if (status.textContent === 'Working…') status.textContent = '';
      fields.disabled = false;
      fields.setAttribute('aria-busy', 'false');
      if (dialog.open) (focus || previous)?.focus();
    }
  }

  for (const dialog of [settings, drawer]) {
    dialog.querySelector('.dismiss').addEventListener('click', () => dialog.close());
    dialog.addEventListener('cancel', event => {
      if (dialog.querySelector('fieldset').disabled) event.preventDefault();
    });
  }

  function describe(rule, email) {
    if (rule === 'none') return 'Automatic approval';
    if (rule === 'one_approver') return `One approver: ${email || 'not designated'}`;
    return rule ? 'Unsupported approval policy (read-only)' : 'Not set';
  }

  function populate(select, users) {
    select.replaceChildren(new Option(users.length ? 'Choose an approver' : 'No eligible approvers', ''));
    for (const user of users) select.add(new Option(user.email, user.user_id));
  }

  function showPolicyPicker() {
    const automatic = policy.elements.approval_rule.value === 'none';
    find('approver-field').hidden = policy.elements.approver_user_id.disabled = automatic;
  }

  async function loadSettings() {
    const result = await request(settingsPath);
    find('current-policy').textContent = `${describe(result.approval_rule, result.approver_email)}. Requesters cannot approve their own payments.`;
    find('policy-details').hidden = false;
    if (!policy) return;
    policy.hidden = result.approval_rule === 'two_approvers';
    policy.elements.approval_rule.value = result.approval_rule;
    populate(policy.elements.approver_user_id, result.approvers);
    policy.elements.approver_user_id.value = result.approver_user_id || '';
    showPolicyPicker();
    const history = find('approval-history');
    history.replaceChildren();
    for (const change of result.history) {
      const item = document.createElement('li');
      const time = new Date(change.changed_at_sp).toLocaleString('en-GB', { timeZone: 'America/Sao_Paulo' });
      const target = change.reassigned_batch_id ? `Batch ${change.reassigned_batch_id}` :
        change.reassigned_payment_id ? `Payment ${change.reassigned_payment_id}` : 'Policy';
      item.textContent = `${time} (São Paulo) · ${change.changed_by || 'System'} · ${target}: ${describe(change.old_rule, change.old_approver)} → ${describe(change.new_rule, change.new_approver)}`;
      history.append(item);
    }
    if (!result.history.length) history.textContent = 'No changes yet.';
    const locked = find('locked-payments');
    locked.hidden = !result.locked.length;
    const list = locked.querySelector('ul');
    list.replaceChildren();
    for (const entry of result.locked) {
      const item = document.createElement('li');
      const reset = document.createElement('button');
      reset.type = 'button';
      reset.className = 'control';
      reset.textContent = 'Reset code lock';
      reset.addEventListener('click', () => run(settings, async () => {
        await request(path(entry.payment_id, 'reset'), {});
        item.remove();
        locked.hidden = !list.childElementCount;
        settings.querySelector('[role="status"]').textContent = 'Lock reset. Request a fresh code to continue.';
        return settings.querySelector('.dismiss');
      }));
      item.append(`${entry.payee_name || 'Payee not listed'} · ${entry.payment_id} `, reset);
      list.append(item);
    }
    const batches = find('locked-batches');
    batches.hidden = !result.locked_batches.length;
    const batchList = batches.querySelector('ul');
    batchList.replaceChildren();
    for (const entry of result.locked_batches) {
      const item = document.createElement('li');
      const view = document.createElement('button');
      view.type = 'button';
      view.className = 'control';
      view.dataset.batch = entry.batch_id;
      view.setAttribute('aria-haspopup', 'dialog');
      view.textContent = 'View batch';
      item.append(`${entry.requester_email} · ${entry.batch_id} `, view);
      batchList.append(item);
    }
  }

  find('policy').addEventListener('click', () => {
    find('policy-details').hidden = true;
    settings.showModal();
    run(settings, loadSettings);
  });
  policy?.elements.approval_rule.addEventListener('change', showPolicyPicker);
  policy?.addEventListener('submit', event => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(policy));
    run(settings, async () => {
      await request(settingsPath, values);
      await loadSettings();
      settings.querySelector('[role="status"]').textContent = 'Approval settings saved.';
      return settings.querySelector('.dismiss');
    });
  });

  function brl(value) {
    const digits = value.padStart(3, '0');
    const reais = digits.slice(0, -2).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return `R$ ${reais},${digits.slice(-2)}`;
  }

  function showTerms(dialog, terms) {
    const list = dialog.querySelector('dl');
    list.replaceChildren();
    function add(name, value) {
      const key = document.createElement('dt');
      const detail = document.createElement('dd');
      key.textContent = name;
      detail.textContent = value;
      list.append(key, detail);
    }
    add('Payee', terms.payee_name || 'Payee not listed');
    add('CNPJ or CPF', terms.payee_document);
    add('Rail', label(terms.rail));
    add(terms.is_scheduled ? 'Settlement date' : 'Target date', date(terms.settlement_date));
    if (dialog === drawer) {
      add('Due date', date(terms.due_date));
      add('Source', label(terms.source));
      if (terms.expense_details) add('Expense details', terms.expense_details);
      add('Requester', terms.requester_email);
      if (terms.rejection_code) {
        add(terms.status === 'REJECTED' ? 'Rejection reason' : 'Failure reason', label(terms.rejection_code));
      }
    }
    add('Approval', describe(terms.approval_rule, terms.approver_email));
    add('Principal', brl(terms.principal_centavos));
    add('Fine', terms.fine_centavos === null ? 'Not recorded' : brl(terms.fine_centavos));
    add('Interest', terms.interest_centavos === null ? 'Not recorded' : brl(terms.interest_centavos));
    add('Total', brl(terms.amount_centavos));
  }

  function confirmationEffect(terms, manual = false) {
    if (terms.is_scheduled) {
      if (!terms.execution_enabled) {
        const action = manual ? 'submit a paused schedule for approval' : 'authorize a paused schedule';
        return `Confirm to ${action} for 08:00 on ${date(terms.settlement_date)} (São Paulo). Execution is paused. No funds will be reserved and neither the payment nor a 12:00 retry will run. Cancel and submit a new review to pay.`;
      }
      const action = manual ? 'Confirm to request approval to schedule' : 'Confirm to schedule';
      return `${action} this payment for 08:00 on ${date(terms.settlement_date)} (São Paulo). This includes one retry at 12:00 that day only for a confirmed internal provider error and unchanged terms. No funds will be reserved now.`;
    }
    if (manual) return 'Confirm to submit for approval. No money will be sent.';
    if (terms.execution_enabled) return 'Confirm to pay now using simulated funds.';
    return 'Confirm to authorize. Execution is paused; no money will be sent.';
  }

  function showStatus() {
    showTerms(drawer, payment);
    find('decision-status').textContent = label(payment.status);
    const notice = find('payment-effect');
    const blocked = payment.is_scheduled && (payment.schedule_paused || !payment.schedule_enabled);
    const paused = blocked || !payment.execution_enabled;
    const settlement = date(payment.settlement_date);
    const pauseNotice = 'Scheduled execution is paused. No funds were reserved. The requester must cancel this payment and submit a new review.';
    notice.textContent = {
      PENDING_APPROVAL: blocked ? pauseNotice : payment.quote_id && find('approve-payment') ? confirmationEffect(payment)
        : payment.is_scheduled ? `Waiting for approval to schedule this payment for 08:00 on ${settlement} (São Paulo).` : '',
      AUTHORIZED: 'Execution is paused. No funds were reserved.',
      SCHEDULED: paused ? pauseNotice : `Scheduled for 08:00 on ${settlement} (São Paulo). No funds are reserved.`,
      RETRY_SCHEDULED: paused ? 'The retry is paused. The hold was released. The requester must cancel the retry and submit a new review.'
        : `The hold was released. One retry is scheduled for 12:00 on ${settlement} (São Paulo) if the terms are unchanged.`,
      PROCESSING: 'Funds are on hold. Check status for an update without sending another payment.',
      PAID: 'The payment was debited from your demo account.',
      FAILED: 'The hold was released. Your account was not debited.',
      REVERSED: 'The debit was reversed and funds returned to your demo account.'
    }[payment.status] || '';
    notice.hidden = !notice.textContent;
    find('check-status').hidden = !payment.quote_id || !['PROCESSING', 'PAID'].includes(payment.status);
    const cancel = find('cancel-payment');
    if (cancel) {
      cancel.hidden = !['PENDING_APPROVAL', 'AUTHORIZED', 'SCHEDULED', 'RETRY_SCHEDULED'].includes(payment.status);
      cancel.textContent = payment.status === 'RETRY_SCHEDULED' ? 'Cancel retry' : 'Cancel payment';
    }
    const approve = find('approve-payment');
    if (approve) {
      approve.textContent = payment.is_scheduled ? 'Approve and Schedule' : 'Approve and Pay';
      approve.disabled = payment.locked || !payment.quote_id || blocked;
    }
  }

  async function openDrawer(id) {
    payment = await request(path(id, 'approval'));
    showStatus();
    const pending = payment.status === 'PENDING_APPROVAL';
    find('attachment-note').hidden = payment.source !== 'upload';
    find('lock-note').hidden = !payment.locked;
    find('missing-review').hidden = !pending || !!payment.quote_id;
    if (find('decision-actions')) {
      find('decision-actions').hidden = !pending;
      find('reject-payment').reset();
    }
    const reassign = find('reassign-payment');
    if (reassign) {
      reassign.hidden = !pending || payment.schedule_paused;
      if (!reassign.hidden) {
        const { approvers } = await request(settingsPath);
        const eligible = approvers.filter(user => user.email !== payment.requester_email && user.email !== payment.approver_email);
        populate(reassign.elements.approver_user_id, eligible);
        reassign.querySelector('button').disabled = !eligible.length;
      }
    }
    find('approval-details').hidden = false;
    return find('decision-status');
  }

  function showDrawer(id) {
    find('approval-details').hidden = true;
    if (!drawer.open) drawer.showModal();
    run(drawer, () => openDrawer(id));
  }

  for (const row of document.querySelectorAll('tr[data-payment]')) {
    row.addEventListener('click', () => {
      row.querySelector('button').focus();
      showDrawer(row.dataset.payment);
    });
  }

  function finish(status) {
    location.assign(status === 'PENDING_APPROVAL' ? '/?tab=pending' : '/?tab=overview');
  }

  find('check-status').addEventListener('click', () => run(drawer, async () => {
    const result = await request(path(payment.payment_id, 'reconcile'), {});
    if (result.status !== payment.status) drawer.onclose = () => finish(result.status);
    payment.status = result.status;
    payment.rejection_code = result.rejection_code;
    showStatus();
    drawer.querySelector('[role="status"]').textContent = 'Status checked.';
    return find('decision-status');
  }));

  function decide(action, data) {
    run(drawer, async () => {
      const result = await request(path(payment.payment_id, action), data);
      finish(result.status);
    });
  }
  for (const action of ['reject', 'reassign']) {
    find(`${action}-payment`)?.addEventListener('submit', event => {
      event.preventDefault();
      decide(action, Object.fromEntries(new FormData(event.target)));
    });
  }
  find('cancel-payment')?.addEventListener('click', () => {
    const question = payment.status === 'RETRY_SCHEDULED' ? 'Cancel the noon retry?' : 'Cancel this payment?';
    if (window.confirm(`${question} You will need to submit a new request to pay it.`)) decide('cancel', {});
  });
  find('approve-payment')?.addEventListener('click', () => {
    window.openConfirmation(payment.payment_id, 'approve', payment.quote_id);
  });

  if (!confirmation) return;
  const confirmForm = find('confirm-payment');
  const code = confirmForm.elements.code;
  let paymentId, action, quoteId, challenge;

  function clearCode() {
    challenge = null;
    code.value = find('mock-code').textContent = '';
    find('confirmation-details').hidden = true;
  }

  async function issue() {
    find('retry-code').hidden = true;
    const data = quoteId ? { action, quote_id: quoteId } : { action };
    const terms = await request(path(paymentId, 'code'), data);
    challenge = terms.challenge_id;
    showTerms(confirmation, terms);
    const manual = action === 'submit' && terms.approval_rule === 'one_approver';
    find('confirmation-effect').textContent = confirmationEffect(terms, manual);
    find('mock-code').textContent = terms.mock_code;
    find('confirmation-details').hidden = false;
    return code;
  }

  window.openConfirmation = (id, operation, quote) => {
    paymentId = id;
    action = operation;
    quoteId = quote;
    confirmation.showModal();
    run(confirmation, issue);
  };
  find('retry-code').addEventListener('click', () => run(confirmation, issue));
  find('use-mock-code').addEventListener('click', () => {
    code.value = find('mock-code').textContent;
    code.focus();
  });
  confirmForm.addEventListener('submit', event => {
    event.preventDefault();
    run(confirmation, async () => {
      try {
        const result = await request(path(paymentId, 'confirm'), { action, challenge_id: challenge, code: code.value });
        clearCode();
        if (['PROCESSING', 'PAID', 'FAILED', 'REVERSED'].includes(result.status)) {
          confirmation.close();
          find('payment-editor')?.close();
          drawer.onclose = () => finish(result.status);
          showDrawer(result.payment_id);
        } else {
          finish(result.status);
        }
      } catch (problem) {
        code.value = '';
        if (problem.cause === 'INVALID_OTP') {
          confirmation.querySelector('[role="alert"]').textContent = problem.message;
          return code;
        }
        if (problem.cause) {
          clearCode();
          find('retry-code').hidden = problem.cause !== 'OTP_EXPIRED';
        }
        throw problem;
      }
    });
  });

  const invalidate = () => request(path(paymentId, 'invalidate'), { challenge_id: challenge });
  function dismiss() {
    run(confirmation, async () => {
      if (challenge) {
        try {
          await invalidate();
        } catch (problem) {
          if (!window.confirm('The code could not be invalidated and may still work until it expires. Close anyway?')) throw problem;
        }
      }
      clearCode();
      confirmation.close();
    });
  }
  confirmation.querySelector('.dismiss').addEventListener('click', dismiss);
  confirmation.addEventListener('cancel', event => {
    event.preventDefault();
    dismiss();
  });
  window.addEventListener('pagehide', () => {
    if (challenge) invalidate().catch(() => {});
    clearCode();
    confirmation.close();
  });
})();
