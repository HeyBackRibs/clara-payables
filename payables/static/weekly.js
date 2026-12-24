const form = document.getElementById('weekly-form');
const bills = form.querySelectorAll('[name="bill_id"]');
const all = document.getElementById('select-week');
const date = form.elements.requested_date;
const count = document.getElementById('weekly-count');
const submit = document.getElementById('review-week');
const results = form.querySelectorAll('[data-result]');

function updateSelection() {
  let selected = 0;
  for (const bill of bills) {
    if (bill.checked) selected++;
    if (bill.checked !== bill.defaultChecked) invalidate();
  }
  if (all) {
    all.checked = selected === bills.length;
    all.indeterminate = selected > 0 && selected < bills.length;
  }
  count.textContent = `${selected} selected`;
  submit.disabled = !selected || form.hasAttribute('aria-busy');
}

function invalidate() {
  if (!results.length || results[0].hidden) return;
  for (const result of results) result.hidden = true;
  const batch = document.getElementById('submit-batch');
  if (batch) batch.disabled = true;
  document.getElementById('review-again').hidden = false;
}

form.addEventListener('change', event => {
  if (event.target === all) {
    for (const bill of bills) bill.checked = all.checked;
  }
  invalidate();
  updateSelection();
});
date.addEventListener('input', invalidate);
document.querySelector('.week-picker input').addEventListener('input', invalidate);
form.addEventListener('submit', event => {
  if (submit.disabled) {
    event.preventDefault();
    return;
  }
  invalidate();
  form.setAttribute('aria-busy', 'true');
  submit.disabled = true;
  submit.textContent = 'Reviewing…';
  count.textContent = 'Getting quotes…';
});

// History navigation can restore both old quotes and unsaved form values.
window.addEventListener('pageshow', event => {
  if (event.persisted || date.value !== date.defaultValue) invalidate();
  form.removeAttribute('aria-busy');
  submit.textContent = 'Review';
  updateSelection();
});
updateSelection();
