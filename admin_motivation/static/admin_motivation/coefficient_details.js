(() => {
 document.querySelectorAll('[data-coefficient-details]').forEach(block => {
  let loaded = false, loading = false;
  const content = block.querySelector('[data-coefficient-detail-content]');
  block.addEventListener('toggle', async () => {
   if (!block.open || loaded || loading) return;
   loading = true; content.textContent = 'Загружаем детализацию…';
   try {
    const response = await fetch(block.dataset.coefficientDetails, {credentials:'same-origin', headers:{Accept:'application/json'}});
    if (!response.ok) throw new Error();
    const data = await response.json();
    content.innerHTML = data.html; loaded = true;
   } catch (_) { content.textContent = 'Не удалось загрузить детализацию. Сверните и раскройте блок, чтобы повторить.'; }
   finally { loading = false; }
  });
 });
})();
