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
