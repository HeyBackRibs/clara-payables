(() => {
  const dialog = document.getElementById('payment-editor');
  const form = document.getElementById('capture-form');
  const fields = form.elements;
  const token = fields.csrf_token.value;
  const find = id => document.getElementById(id);
  const identifier = fields.payment_code;
  const bill = find('bill-fields');
  const dropzone = find('dropzone');
  const picker = find('boleto-file');
  const status = find('capture-status');
  const error = find('capture-error');
  const save = find('save-draft');
  const review = find('review-draft');
  const reviewForm = find('review-form');
  const timing = find('timing');
  const date = find('settlement-date');
  const quote = find('quote');
  const proceed = find('continue-payment');
  const cancel = find('cancel-draft');
  const close = find('close-editor');
  const check = find('check-code');
  const demo = find('demo-fill');
  let draftId, saved, savedHere, busy;

  async function request(path, data) {
    const options = { method: 'GET' };
    if (data instanceof File) {
      const suffix = data.name.match(/\.[a-z]+$/i)?.[0] || '';
      options.headers = { 'X-CSRF-Token': token, 'X-File-Extension': suffix.slice(0, 12), 'Content-Type': 'application/octet-stream' };
      options.method = 'POST';
      options.body = data;
    } else if (data) {
      options.method = 'POST';
      options.body = new URLSearchParams({ ...data, csrf_token: token });
    }
    const response = await fetch(path, options);
    if (response.status === 403) throw new Error('Your session has changed. Reload the page and sign in as an operator.');
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw new Error('The draft could not be updated. Reload the page and try again.');
    }
    const result = await response.json();
    if (!response.ok) throw new Error(result.message, { cause: result.error });
    return result;
  }

  const path = action => `/drafts/${encodeURIComponent(draftId)}${action ? '/' + action : ''}`;

  async function run(task, ...args) {
    if (busy) return;
    busy = true;
    clearQuote();
    form.setAttribute('aria-busy', 'true');
    find('capture-fields').disabled = find('choose-file').disabled = true;
    close.disabled = cancel.disabled = save.disabled = review.disabled = true;
    try {
      await task(...args);
    } catch (problem) {
      if (problem.cause === 'DRAFT_SAVED') {
        location.assign('/?tab=drafts');
        return;
      }
      error.textContent = problem instanceof TypeError ? 'Connection failed. Check your connection and try again.' : problem.message;
      error.hidden = false;
    } finally {
      busy = false;
      form.setAttribute('aria-busy', 'false');
      find('capture-fields').disabled = find('choose-file').disabled = cancel.disabled = !draftId;
      save.disabled = review.disabled = !draftId || bill.disabled;
      if (!quote.hidden) review.textContent = 'Refresh quote';
      else review.textContent = saved ? 'Review' : 'Save & review';
      close.disabled = false;
    }
  }

  function brl(centavos) {
    const digits = centavos.padStart(3, '0');
    const reais = digits.slice(0, -2).replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return `R$ ${reais},${digits.slice(-2)}`;
  }

  function updateTotal() {
    const amount = fields.amount.value.trim().match(/^([0-9]{1,17})(?:[.,]([0-9]{1,2}))?$/);
    find('draft-total').textContent = amount ? brl(amount[1] + (amount[2] || '').padEnd(2, '0')) : '—';
  }

  function clearQuote() {
    error.hidden = quote.hidden = proceed.hidden = true;
    review.className = 'primary';
    find('bill-details').hidden = false;
    review.textContent = saved ? 'Review' : 'Save & review';
    find('total-label').textContent = 'Principal';
    updateTotal();
  }

  function changeTiming() {
    if (date) date.disabled = find('schedule-field').hidden = timing.value !== 'schedule';
    clearQuote();
  }

  timing.addEventListener('input', changeTiming);
  timing.addEventListener('change', changeTiming);
  date?.addEventListener('input', clearQuote);
  date?.addEventListener('change', clearQuote);

  const formatDate = iso => iso.split('-').reverse().join('/');
  const days = count => `${count} ${count === 1 ? 'day' : 'days'}`;

  function percent(ppm) {
    const digits = String(ppm).padStart(5, '0');
    const fraction = digits.slice(-4).replace(/0+$/, '');
    return `${digits.slice(0, -4)}${fraction ? '.' + fraction : ''}%`;
  }

  function displayQuote(result) {
    find('quote-payee').textContent = `${result.payee_name || 'Payee not listed'} · ${result.payee_document}`;
    find('quote-due').textContent = formatDate(result.due_date);
    find('quote-grace').textContent = result.settlement_date < result.due_date
      ? 'Not needed for early payment' : formatDate(result.effective_due_date);
    find('quote-date').textContent = formatDate(result.settlement_date);
    const rollover = find('quote-rollover');
    rollover.hidden = !result.cutoff_rolled;
    rollover.textContent = result.cutoff_rolled
      ? `${formatDate(result.requested_date)} was ${result.is_scheduled ? 'a closed day' : 'outside the provider’s payment window'}. The quote uses the next business day in São Paulo.`
      : '';
    find('quote-principal').textContent = brl(result.principal_centavos);
    find('quote-contract-fine').textContent = result.pricing_version !== 2 ? 'Unavailable'
      : result.fine_ppm === null ? brl(result.nominal_fine_centavos) : percent(result.fine_ppm);
    find('quote-fine').textContent = brl(result.fine_centavos);
    find('quote-interest').textContent = brl(result.interest_centavos);
    const rate = result.daily_interest_ppm === null
      ? brl(result.daily_interest_centavos) : percent(result.daily_interest_ppm);
    find('quote-rate').textContent = `${days(result.days_late)} late · ${days(result.interest_days)} of interest at ${rate} per day`;
    find('total-label').textContent = 'Total Requested';
    find('draft-total').textContent = brl(result.quote_centavos);
    find('bill-details').hidden = true;
    proceed.onclick = () => window.openConfirmation(result.payment_id, 'submit', result.quote_id);
    review.className = 'control';
    quote.hidden = proceed.hidden = false;
    quote.focus({ preventScroll: true });
    dialog.querySelector('.editor-body').scrollTop = 0;
  }

  find('show-bill').addEventListener('click', () => {
    clearQuote();
    dialog.querySelector('.editor-body').scrollTop = 0;
    timing.focus({ preventScroll: true });
  });

  function resetBill() {
    for (const input of bill.elements) input.value = '';
    bill.disabled = save.disabled = review.disabled = true;
    check.disabled = false;
    status.textContent = '';
    find('file-label').textContent = '';
    clearQuote();
  }

  function display(result) {
    identifier.value = result.payment_code.replace(
      /^(\d{5})(\d{5})(\d{5})(\d{6})(\d{5})(\d{6})(\d)(\d{14})$/, '$1.$2 $3.$4 $5.$6 $7 $8'
    );
    check.disabled = true;
    for (const input of bill.elements) input.readOnly = !!result.bill;
    const amount = result.bill?.amount_centavos ?? result.encoded_amount_centavos;
    if (amount) {
      const cents = amount.padStart(3, '0');
      fields.amount.value = `${cents.slice(0, -2)},${cents.slice(-2)}`;
      fields.amount.readOnly = true;
    }
    if (result.bill) {
      fields.due_date.value = result.bill.due_date;
      fields.payee_document.value = result.bill.payee_document;
      fields.payee_name.value = (result.bill.payee_name || '').replace(/[\r\n]+/g, ' ');
      status.textContent = saved ? `Saved draft · ${result.source === 'upload' ? 'Uploaded' : 'Typed'}` : 'Boleto found in this workspace.';
    } else {
      status.textContent = 'Check the payee, amount and printed due date. Saving locks these details, even if you cancel the draft later.';
    }
    if (saved) fields.expense_details.value = result.expense_details;
    bill.disabled = false;
    updateTotal();
  }

  function setSaved(value) {
    saved = value;
    dialog.classList.toggle('saved', saved);
    find('editor-title').textContent = saved ? 'Payment draft' : 'New Payment';
    demo.hidden = save.hidden = check.hidden = identifier.readOnly = fields.expense_details.readOnly = saved;
    cancel.textContent = saved ? 'Cancel draft' : 'Cancel';
  }

  async function openEditor(id) {
    form.reset();
    reviewForm.reset();
    changeTiming();
    resetBill();
    draftId = null;
    savedHere = false;
    setSaved(!!id);
    status.textContent = 'Opening draft…';
    dialog.showModal();
    dialog.querySelector('.editor-body').scrollTop = 0;
    await run(async () => {
      const result = id ? await request(`/drafts/${encodeURIComponent(id)}`) : await request('/drafts', {});
      draftId = result.draft_id;
      if (saved) display(result);
    });
    if (!draftId || !saved) status.textContent = '';
    if (!saved && draftId) identifier.focus({preventScroll: true});
    else close.focus();
  }

  find('new-payment').addEventListener('click', () => openEditor());
  document.querySelectorAll('.open-draft').forEach(button => {
    button.addEventListener('click', () => openEditor(button.dataset.draft));
  });
  identifier.addEventListener('input', resetBill);
  fields.amount.addEventListener('input', updateTotal);
  check.addEventListener('click', () => run(async () => {
    resetBill();
    display(await request(path('lookup'), { payment_code: identifier.value, rail: fields.rail.value }));
  }));

  demo.addEventListener('click', () => run(async () => {
    const result = await request(path('lookup'), { demo: '1', rail: fields.rail.value, timing: timing.value });
    resetBill();
    display(result);
    const sample = result.demo;
    fields.payee_name.value = sample.payee_name;
    fields.payee_document.value = sample.payee_document;
    fields.due_date.value = sample.due_date;
    fields.expense_details.value = sample.expense_details;
    if (date && !date.value) date.value = timing.value === 'schedule' ? sample.settlement_date : date.min;
    status.textContent = 'Demo boleto ready. Review the details or auto-fill again for a new example.';
  }));

  function upload(files) {
    if (!files.length || busy || saved || !draftId) return;
    run(async () => {
      resetBill();
      identifier.value = '';
      if (files.length !== 1) throw new Error('Choose one file at a time.');
      const file = files[0];
      find('file-label').textContent = 'Reading file…';
      try {
        display(await request(path('upload'), file));
      } finally {
        find('file-label').textContent = bill.disabled ? '' : file.name;
      }
    });
  }
  find('choose-file').addEventListener('click', () => picker.click());
  picker.addEventListener('change', () => { upload(picker.files); picker.value = ''; });
  dropzone.addEventListener('dragover', event => { event.preventDefault(); dropzone.classList.add('dragging'); });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragging'));
  dropzone.addEventListener('drop', event => {
    event.preventDefault();
    dropzone.classList.remove('dragging');
    upload(event.dataTransfer.files);
  });

  function draftValues() {
    const values = Object.fromEntries(new FormData(form));
    // A single-line input cannot round-trip a legacy multiline supplier name.
    if (fields.payee_name.readOnly) delete values.payee_name;
    return values;
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (saved || save.disabled) return;
    const values = draftValues();
    run(async () => {
      await request(path('save'), values);
      location.assign('/?tab=drafts');
    });
  });

  async function reviewQuote(values, terms) {
    review.textContent = 'Checking…';
    if (!saved) {
      await request(path('save'), values);
      savedHere = true;
      setSaved(true);
      for (const input of bill.elements) input.readOnly = true;
      status.textContent = 'Saved draft';
    }
    const result = await request('/mock-registry/boletos/quote', {
      draft_id: draftId, canonical_payment_code: identifier.value, rail: fields.rail.value, ...terms
    });
    if (terms.timing !== timing.value || (terms.timing === 'schedule' && terms.settlement_date !== date.value)) return;
    displayQuote(result);
  }

  reviewForm.addEventListener('submit', event => {
    event.preventDefault();
    if (review.disabled || (!saved && !form.reportValidity())) return;
    run(reviewQuote, saved ? null : draftValues(), Object.fromEntries(new FormData(reviewForm)));
  });

  const discard = () => run(async () => {
    await request(path(saved ? 'cancel' : 'discard'), {});
    if (saved) location.assign('/?tab=overview');
    else dialog.close();
  });
  cancel.addEventListener('click', () => {
    if (!saved || window.confirm('Cancel this saved draft? It will remain in Overview as canceled.')) discard();
  });
  function dismiss() {
    if (busy) return;
    if (savedHere) location.assign('/?tab=drafts');
    else if (saved || !draftId) dialog.close();
    else discard();
  }
  close.addEventListener('click', dismiss);
  dialog.addEventListener('cancel', event => {
    if (event.target !== dialog) return;
    event.preventDefault();
    dismiss();
  });
})();
