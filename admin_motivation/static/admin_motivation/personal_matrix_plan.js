/* Expand the plan/fact of one period without changing the saved calculation. */
(() => {
 const matrices = [...document.querySelectorAll('[data-matrix-plan-toggle][data-matrix-periods]')];
 function layout(matrix) {
  const basic = matrix.dataset.mode === 'basic';
  const forecast = Number(matrix.dataset.forecastColumns) || 0;
  const count = Number(matrix.dataset.matrixPeriods);
  const header = matrix.querySelector('.nr-matrix-header');
  const buttons = [...header.querySelectorAll('[data-matrix-plan-button]')];
  let columns = count * ((basic ? 2 : 4) + forecast) + (basic ? 3 : 5) + forecast;
  // Catch-up is an optional column and only exists when Year is selected.
  if (header.textContent.includes('Годовая доплата')) columns++;
  const headings = [...matrix.querySelector('.nr-matrix-periods').querySelectorAll('strong')];
  buttons.forEach((button, index) => {
   const expanded = !basic && button.getAttribute('aria-expanded') === 'true';
   const key = button.dataset.matrixPlanButton;
   matrix.querySelectorAll('[data-matrix-plan-cell]').forEach(cell => {
    if (cell.dataset.matrixPlanCell === key) cell.hidden = !expanded;
   });
   const base = index < count ? (basic ? 2 : 4) + forecast : (basic ? 3 : 5) + forecast + (header.textContent.includes('Годовая доплата') ? 1 : 0);
   headings[index].style.gridColumn = `span ${base + (expanded ? 2 : 0)}`;
   if (expanded) columns += 2;
  });
  matrix.style.setProperty('--nr-matrix-metrics', columns);
 }
 matrices.forEach(layout);
 document.addEventListener('click', event => {
  const clicked = event.target.closest('[data-matrix-plan-button]');
  if (!clicked) return;
  const box = clicked.closest('.nr-matrix');
  const matrix = box?.classList.contains('nr-matrix-floating') ? box.previousElementSibling : box;
  if (!matrices.includes(matrix)) return;
  const key = clicked.dataset.matrixPlanButton;
  const button = [...matrix.querySelectorAll('[data-matrix-plan-button]')].find(item => item.dataset.matrixPlanButton === key);
  const expanded = button.getAttribute('aria-expanded') !== 'true';
  button.setAttribute('aria-expanded', String(expanded));
  button.innerHTML = `Осталось до<br>100%, USD ${expanded ? '−' : '＋'}`;
  layout(matrix);
 });
 document.querySelector('[data-matrix-details]')?.addEventListener('change', () => matrices.forEach(layout));
})();
