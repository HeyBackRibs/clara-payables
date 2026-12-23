const visibility = document.getElementById('visibility');
function showAmounts(visible) {
  for (const item of document.querySelectorAll('.metrics dd')) {
    item.querySelector('.mask').hidden = visible;
    item.querySelector('.value').hidden = !visible;
  }
  visibility.setAttribute('aria-pressed', String(visible));
  visibility.title = visible ? 'Hide amounts' : 'Show amounts';
  visibility.setAttribute('aria-label', visibility.title);
  visibility.querySelector('use').setAttribute('href', visible ? '#hide' : '#eye');
}
visibility.addEventListener('click', () => showAmounts(visibility.getAttribute('aria-pressed') !== 'true'));
window.addEventListener('pagehide', () => showAmounts(false));

const form = document.getElementById('search-form');
if (form) {
  document.getElementById('policy').addEventListener('click', () => {
    document.getElementById('approval-settings').showModal();
  });
  const toggle = document.getElementById('filter-toggle');
  const filters = document.getElementById('filters');
  const { due_from: start, due_to: end } = form.elements;
  start.addEventListener('input', () => { end.min = start.value; });
  end.min = start.value;
  toggle.addEventListener('click', () => {
    if (!filters.hidden && !form.reportValidity()) return;
    filters.hidden = !filters.hidden;
    toggle.setAttribute('aria-expanded', String(!filters.hidden));
  });
}
