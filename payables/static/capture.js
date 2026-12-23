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
  const cancel = find('cancel-draft');
  const close = find('close-editor');
  const check = find('check-code');
  let draftId, saved, busy;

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

  async function run(task) {
    if (busy) return;
    busy = true;
    error.hidden = true;
    form.setAttribute('aria-busy', 'true');
    find('capture-fields').disabled = find('choose-file').disabled = true;
    close.disabled = cancel.disabled = save.disabled = true;
    try {
      await task();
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
      save.disabled = !draftId || bill.disabled;
      close.disabled = false;
    }
  }

  function updateTotal() {
    const amount = fields.amount.value.trim().match(/^([0-9]{1,17})(?:[.,]([0-9]{1,2}))?$/);
    find('draft-total').textContent = amount
      ? `R$ ${amount[1].replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, '.')},${(amount[2] || '').padEnd(2, '0')}`
      : '—';
  }

  function resetBill() {
    for (const input of bill.elements) input.value = '';
    bill.disabled = save.disabled = true;
    check.disabled = false;
    status.textContent = '';
    find('file-label').textContent = '';
    error.hidden = true;
    updateTotal();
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

  async function openEditor(id) {
    form.reset();
    resetBill();
    draftId = null;
    saved = !!id;
    dialog.classList.toggle('saved', saved);
    find('editor-title').textContent = saved ? 'Payment draft' : 'New Payment';
    save.hidden = check.hidden = identifier.readOnly = fields.expense_details.readOnly = saved;
    cancel.textContent = saved ? 'Cancel draft' : 'Cancel';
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

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (saved || save.disabled) return;
    const values = Object.fromEntries(new FormData(form));
    // A single-line input cannot round-trip a legacy multiline supplier name.
    if (fields.payee_name.readOnly) delete values.payee_name;
    run(async () => {
      await request(path('save'), values);
      location.assign('/?tab=drafts');
    });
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
    if (saved || !draftId) dialog.close();
    else discard();
  }
  close.addEventListener('click', dismiss);
  dialog.addEventListener('cancel', event => {
    if (event.target !== dialog) return;
    event.preventDefault();
    dismiss();
  });
})();
