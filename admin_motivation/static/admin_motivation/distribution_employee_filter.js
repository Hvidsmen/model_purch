/* Filter visibility only: hidden premium inputs remain part of budget and save. */
(() => {
 const control = document.querySelector('[data-employee-filter]');
 if (!control) return;
 const input = control.querySelector('[data-employee-search]');
 const rows = [...document.querySelectorAll('[data-distribution-employee]')];
 const fold = value => value.toLocaleLowerCase('ru-RU').replaceAll('ё', 'е').trim();
 const update = () => {
  const words = fold(input.value).split(/\s+/).filter(Boolean);
  let visible = 0;
  rows.forEach(row => {
   const name = fold(row.dataset.distributionEmployee);
   row.hidden = !words.every(word => name.includes(word));
   if (!row.hidden) visible++;
  });
  control.querySelector('[data-employee-count]').textContent = `Показано строк: ${visible} из ${rows.length}`;
  document.querySelector('[data-employee-empty]').hidden = visible !== 0 || rows.length === 0;
 };
 input.addEventListener('input', update);
 input.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
 control.querySelector('[data-employee-clear]').addEventListener('click', () => { input.value = '';update();input.focus(); });
 update();
})();

// Keep the real header inside the horizontal scroller so columns stay aligned.
(() => {
  const section = document.querySelector('.pd-distribution .pd-employees');
  if (!section) return;
  const funds = document.querySelector('.pd-summary');
  const search = section.querySelector('[data-employee-filter]');
  const table = section.querySelector('.pd-grid table');
  const head = table.tHead;
  let frame;
  function position() {
    frame = null;
    const top = funds?.offsetHeight || 0;
    const bounds = table.getBoundingClientRect();
    const height = head.offsetHeight;
    const bar = search.offsetHeight;
    section.style.setProperty('--funds-height', top + 'px');
    section.style.setProperty('--employee-header-height', (height + bar) + 'px');
    const shift = Math.max(0, Math.min(top + bar - bounds.top, bounds.height - height));
    head.style.transform = shift ? 'translateY(' + shift + 'px)' : '';
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(position);
  }
  const observer = new ResizeObserver(schedule);
  for (const element of [funds, search, table, head, document.body]) {
    if (element) observer.observe(element);
  }
  window.addEventListener('scroll', schedule, {passive: true});
  window.addEventListener('resize', schedule);
  position();
})();
