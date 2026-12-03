/* Reveal saved plan/fact bases independently for each period and metric. */
(() => {
 const matrices = [...document.querySelectorAll('[data-matrix-plan-toggle][data-matrix-periods]')];
 const kinds = ['plan', 'motivation'];
 function layout(matrix) {
  const basic = matrix.dataset.mode === 'basic';
  const forecast = Number(matrix.dataset.forecastColumns) || 0;
  const count = Number(matrix.dataset.matrixPeriods);
  const header = matrix.querySelector('.nr-matrix-header');
  const catchup = header.textContent.includes('Годовая доплата') ? 1 : 0;
  const headings = [...matrix.querySelector('.nr-matrix-periods').querySelectorAll('strong')];
  let columns = 0;
  headings.forEach((heading, index) => {
   const key = index < count ? String(index) : 'total';
   let span = index < count ? (basic ? 2 : 4) + forecast : (basic ? 3 : 5) + forecast + catchup;
   kinds.forEach(kind => {
    const button = header.querySelector(`[data-matrix-${kind}-button="${key}"]`);
    const expanded = !basic && button?.getAttribute('aria-expanded') === 'true';
    matrix.querySelectorAll(`[data-matrix-${kind}-cell="${key}"]`).forEach(cell => { cell.hidden = !expanded; });
    if (expanded) span += 2;
   });
   if (matrix.hasAttribute('data-premium-schema')) {
    span = [...header.querySelectorAll(`[data-period-column="${key}"]`)].filter(cell => !cell.hidden && !(basic && cell.classList.contains('nr-matrix-execution'))).length;
   }
   heading.style.gridColumn = `span ${span}`;
   columns += span;
  });
  matrix.style.setProperty('--nr-matrix-metrics', columns);
 }
 matrices.forEach(layout);
 document.addEventListener('click', event => {
  const clicked = event.target.closest('[data-matrix-plan-button], [data-matrix-motivation-button]');
  if (!clicked) return;
  const box = clicked.closest('.nr-matrix');
  const matrix = box?.classList.contains('nr-matrix-floating') ? box.previousElementSibling : box;
  if (!matrices.includes(matrix)) return;
  const kind = clicked.hasAttribute('data-matrix-motivation-button') ? 'motivation' : 'plan';
  const key = clicked.getAttribute(`data-matrix-${kind}-button`);
  const button = matrix.querySelector(`[data-matrix-${kind}-button="${key}"]`);
  const expanded = button.getAttribute('aria-expanded') !== 'true';
  button.setAttribute('aria-expanded', String(expanded));
  button.innerHTML = `${kind === 'plan' ? 'Осталось до<br>100%, USD' : 'Выполнение<br>мотивации'} ${expanded ? '−' : '＋'}`;
  layout(matrix);
 });
 document.querySelector('[data-matrix-details]')?.addEventListener('change', () => matrices.forEach(layout));
})();
